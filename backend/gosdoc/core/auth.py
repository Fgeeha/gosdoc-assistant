"""Аутентификация (ADR-0005): провайдеры local / ldap и сессии в Redis."""

import contextlib
import json
import logging
import secrets
import ssl
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Protocol

import ldap3
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars
from redis import Redis
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gosdoc.core.config import Settings, get_settings
from gosdoc.core.db import User

log = logging.getLogger(__name__)
ROLES = ("user", "manager", "rck_pm", "npa_admin", "sys_admin")
_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")
# Каждая проверка argon2 берёт 64 МиБ: без ограничения два десятка анонимных
# входов одновременно выводят API-процесс за лимит памяти пода.
# ponytail: семафор на процесс; лимит частоты входов — в docs/TODO.md.
_HASH_SLOTS = threading.BoundedSemaphore(4)


def _verify(password_hash: str, password: str) -> None:
    with _HASH_SLOTS:
        _hasher.verify(password_hash, password)


class AuthError(Exception):
    """Сообщение безопасно показывать пользователю."""


def hash_password(password: str) -> str:
    with _HASH_SLOTS:
        return _hasher.hash(password)


def check_password_policy(password: str, s: Settings) -> None:
    if len(password) < s.auth_min_password_length:
        raise AuthError(f"Пароль должен быть не короче {s.auth_min_password_length} символов")
    if password.isdigit() or password.isalpha():
        raise AuthError("Пароль должен содержать буквы и цифры")


def validate_roles(roles: list[str]) -> list[str]:
    unknown = set(roles) - set(ROLES)
    if unknown:
        raise ValueError(f"Неизвестные роли: {', '.join(sorted(unknown))}")
    return sorted(set(roles))


def new_local_user(
    *,
    organization_id: int,
    login: str,
    full_name: str,
    roles: list[str],
    password: str,
    department: str | None = None,
) -> User:
    """Локальный пользователь с временным паролем: при первом входе он его сменит."""
    return User(
        organization_id=organization_id,
        login=login,
        full_name=full_name,
        department=department,
        roles=roles,
        password_hash=hash_password(password),
        auth_source="local",
        must_change_password=True,
        failed_attempts=0,
        is_active=True,
    )


def _burn_time(password: str) -> None:
    """Тратит столько же времени, сколько настоящая проверка (не даём перебирать логины)."""
    with contextlib.suppress(VerifyMismatchError):
        _verify(_DUMMY_HASH, password)


def verify_password(user: User, password: str) -> bool:
    if user.password_hash is None:
        _burn_time(password)
        return False
    try:
        _verify(user.password_hash, password)
    except VerifyMismatchError:
        return False
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    return True


class AuthProvider(Protocol):
    def authenticate(self, db: Session, login: str, password: str) -> User:
        """Возвращает пользователя или бросает AuthError. Изменения пишет в db (без commit)."""
        ...


class LocalAuthProvider:
    def __init__(self, s: Settings) -> None:
        self.s = s

    def authenticate(self, db: Session, login: str, password: str) -> User:
        # FOR UPDATE: параллельные неверные пароли не должны терять приращения счётчика.
        user = db.scalar(
            select(User).where(User.login == login, User.auth_source == "local").with_for_update()
        )
        now = datetime.now(UTC)
        if user is None or not user.is_active:
            _burn_time(password)
            raise AuthError("Неверный логин или пароль")
        if user.locked_until and user.locked_until > now:
            raise AuthError("Учётная запись временно заблокирована, попробуйте позже")
        if not verify_password(user, password):
            user.failed_attempts += 1
            if user.failed_attempts >= self.s.auth_max_failed_attempts:
                user.locked_until = now + timedelta(minutes=self.s.auth_lockout_minutes)
                user.failed_attempts = 0
                raise AuthError("Слишком много неудачных попыток, учётная запись заблокирована")
            raise AuthError("Неверный логин или пароль")
        user.failed_attempts = 0
        user.locked_until = None
        user.last_login_at = now
        return user


ConnectionFactory = Callable[[str, str], ldap3.Connection]


class LdapAuthProvider:
    """Bind пользователем в AD/LDAP, роли — по группам. Пользователь заводится в users."""

    def __init__(self, s: Settings, connection_factory: ConnectionFactory | None = None) -> None:
        self.s = s
        self.connect = connection_factory or self._default_connection

    def _default_connection(self, user_dn: str, password: str) -> ldap3.Connection:
        # Сертификат сервера проверяется всегда: локальным CA, если задан, иначе системными.
        tls = ldap3.Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=self.s.ca_bundle)
        server = ldap3.Server(self.s.ldap_url, tls=tls, connect_timeout=5)
        return ldap3.Connection(server, user=user_dn, password=password, read_only=True)

    def authenticate(self, db: Session, login: str, password: str) -> User:
        if not login or not password:  # пустой пароль в LDAP = анонимный bind
            raise AuthError("Неверный логин или пароль")
        try:
            conn = self.connect(self.s.ldap_user_dn_template.format(login=login), password)
            if not conn.bind():
                raise AuthError("Неверный логин или пароль")
            try:
                conn.search(
                    self.s.ldap_search_base,
                    self.s.ldap_user_filter.format(login=escape_filter_chars(login)),
                    attributes=["displayName", "department", "memberOf"],
                )
                if not conn.entries:
                    raise AuthError("Пользователь не найден в каталоге")
                entry = conn.entries[0]
            finally:
                conn.unbind()
        except LDAPException as e:
            log.warning("Служба каталогов недоступна: %s", e)
            raise AuthError("Служба каталогов недоступна, попробуйте позже") from e

        groups = [str(g) for g in entry.memberOf.values] if "memberOf" in entry else []
        roles = sorted(
            {
                role
                for g in groups
                for key, role in self.s.ldap_group_roles.items()
                if key.lower() == g.lower() or g.lower().startswith(f"cn={key.lower()},")
            }
        )
        if not roles:
            raise AuthError("Нет доступа к системе: учётная запись не входит в разрешённые группы")

        # AD сравнивает логины без учёта регистра: «SIDOROV» — та же учётная запись,
        # иначе отключённый пользователь входит заново под новой строкой.
        user = db.scalar(select(User).where(func.lower(User.login) == login.lower()))
        if user is None:
            user = User(
                login=login,
                organization_id=self.s.default_organization_id,
                auth_source="ldap",
                must_change_password=False,
                failed_attempts=0,
            )
            db.add(user)
        elif user.auth_source != "ldap" or not user.is_active:
            raise AuthError("Неверный логин или пароль")
        user.full_name = str(entry.displayName) if "displayName" in entry else login
        user.department = str(entry.department) if "department" in entry else None
        user.roles = roles
        user.last_login_at = datetime.now(UTC)
        db.flush()
        return user


def get_auth_provider(s: Settings | None = None) -> AuthProvider:
    s = s or get_settings()
    return LdapAuthProvider(s) if s.auth_provider == "ldap" else LocalAuthProvider(s)


@dataclass(frozen=True)
class SessionData:
    user_id: int
    organization_id: int


class SessionStore:
    """Сессия — случайный токен в Redis с TTL; отзывается удалением ключа.

    Токены пользователя дополнительно лежат в множестве `user_sessions:<id>`,
    чтобы при смене пароля или отключении отозвать все его сессии.
    """

    PREFIX = "session:"
    USER_PREFIX = "user_sessions:"

    def __init__(self, redis: Redis, ttl_minutes: int) -> None:
        self.redis = redis
        self.ttl = ttl_minutes * 60

    def create(self, user: User) -> str:
        token = secrets.token_urlsafe(32)
        data = {"user_id": user.id, "organization_id": user.organization_id}
        index = f"{self.USER_PREFIX}{user.id}"
        pipe = self.redis.pipeline()
        pipe.set(self.PREFIX + token, json.dumps(data), ex=self.ttl)
        pipe.sadd(index, token)
        pipe.expire(index, self.ttl)
        pipe.execute()
        return token

    def get(self, token: str) -> SessionData | None:
        raw = self.redis.get(self.PREFIX + token)
        if raw is None:
            return None
        data = SessionData(**json.loads(raw))
        self.redis.expire(self.PREFIX + token, self.ttl)  # скользящий срок
        self.redis.expire(f"{self.USER_PREFIX}{data.user_id}", self.ttl)
        return data

    def delete(self, token: str) -> None:
        self.redis.delete(self.PREFIX + token)

    def revoke_user(self, user_id: int) -> None:
        index = f"{self.USER_PREFIX}{user_id}"
        tokens = [t.decode() if isinstance(t, bytes) else t for t in self.redis.smembers(index)]
        self.redis.delete(index, *(self.PREFIX + t for t in tokens))


@lru_cache
def get_redis() -> Redis:
    return Redis.from_url(get_settings().redis_url)


def get_session_store() -> SessionStore:
    return SessionStore(get_redis(), get_settings().session_ttl_minutes)
