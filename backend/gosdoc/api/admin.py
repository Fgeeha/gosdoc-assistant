"""Администрирование: пользователи и журнал аудита (роль sys_admin)."""

import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from gosdoc.api.deps import audit_request, check_new_password, require_roles
from gosdoc.core.auth import (
    SessionStore,
    get_session_store,
    hash_password,
    new_local_user,
    validate_roles,
)
from gosdoc.core.config import get_settings
from gosdoc.core.db import AuditLog, Organization, User, get_db
from gosdoc.core.llm import SystemPrompt
from gosdoc.core.repository import OrgRepository
from gosdoc.docs_check import revise
from gosdoc.letters.models import Holiday
from gosdoc.letters.service import (
    DEFAULT_NUMBER_PATTERN,
    letter_types,
    regex_is_safe,
    system_prompt,
    with_system_prompt,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])
admin_only = require_roles("sys_admin")

Login = Annotated[str, Field(min_length=2, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")]
LOGIN_TAKEN = "Пользователь с таким логином уже есть"


def ensure_login_free(db: Session, login: str, user_id: int | None = None) -> None:
    """Логин уникален во всей системе без учёта регистра, а не в организации, поэтому
    проверка без фильтра по организации (ADR-0006): раскрывается только факт занятости."""
    query = select(User.id).where(func.lower(User.login) == login.lower())
    if user_id is not None:
        query = query.where(User.id != user_id)
    if db.scalar(query):
        raise HTTPException(409, LOGIN_TAKEN)


class UserOut(BaseModel):
    id: int
    login: str
    full_name: str
    department: str | None
    roles: list[str]
    auth_source: str
    is_active: bool
    locked_until: datetime | None
    last_login_at: datetime | None

    model_config = {"from_attributes": True}


class UserCreate(BaseModel):
    login: Login
    full_name: str = Field(min_length=1, max_length=300)
    department: str | None = Field(None, max_length=300)
    roles: list[str] = ["user"]
    password: str  # временный, при первом входе пользователь его сменит

    _roles = field_validator("roles")(validate_roles)


class UserPatch(BaseModel):
    # Не переданное поле не меняется; login, full_name, roles и is_active нельзя обнулить.
    login: Login | None = None
    full_name: str | None = Field(None, min_length=1, max_length=300)
    department: str | None = Field(None, max_length=300)
    roles: list[str] | None = None
    is_active: bool | None = None
    unlock: bool = False
    new_password: str | None = None

    @field_validator("login", "full_name", "roles", "is_active")
    @classmethod
    def _not_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("Поле не может быть пустым")
        return v

    @field_validator("roles")
    @classmethod
    def _roles(cls, v: list[str]) -> list[str]:
        return validate_roles(v)


class AuditOut(BaseModel):
    id: int
    at: datetime
    user_id: int | None
    ip: str | None
    action: str
    object_type: str | None
    object_id: str | None
    details: dict[str, Any]

    model_config = {"from_attributes": True}


@router.get("/users", response_model=list[UserOut])
def list_users(
    db: Session = Depends(get_db, scope="function"), admin: User = Depends(admin_only)
) -> list[User]:
    return OrgRepository(User, db, admin.organization_id).list(order_by=User.login, limit=1000)


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    body: UserCreate,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> User:
    ensure_login_free(db, body.login)
    check_new_password(body.password)
    user = OrgRepository(User, db, admin.organization_id).add(
        new_local_user(
            organization_id=admin.organization_id,
            login=body.login,
            full_name=body.full_name,
            department=body.department,
            roles=body.roles,
            password=body.password,
        )
    )
    audit_request(
        db,
        request,
        admin,
        "user.created",
        object_type="user",
        object_id=user.id,
        details={"login": user.login, "roles": user.roles},
    )
    return user


@router.patch("/users/{user_id}", response_model=UserOut)
def patch_user(
    user_id: int,
    body: UserPatch,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    sessions: SessionStore = Depends(get_session_store),
    admin: User = Depends(admin_only),
) -> User:
    user = OrgRepository(User, db, admin.organization_id).get(user_id)
    if user is None:
        raise HTTPException(404, "Пользователь не найден")
    changes = body.model_dump(exclude_unset=True, exclude={"new_password", "unlock"})
    if user.id == admin.id and (
        body.is_active is False or (body.roles is not None and "sys_admin" not in body.roles)
    ):
        raise HTTPException(400, "Нельзя отключить себя или снять с себя роль администратора")
    if body.login is not None and body.login != user.login:
        # Логин пользователя AD приходит из каталога: после переименования вход создал бы двойника.
        if user.auth_source != "local":
            raise HTTPException(400, "Логин пользователя AD меняется в службе каталогов")
        ensure_login_free(db, body.login, user.id)
    else:
        changes.pop("login", None)
    old_login = user.login
    for field, value in changes.items():
        setattr(user, field, value)
    try:
        db.flush()
    except IntegrityError:  # параллельный запрос успел занять тот же логин
        raise HTTPException(409, LOGIN_TAKEN) from None
    if body.unlock:
        user.locked_until, user.failed_attempts = None, 0
    if body.new_password:
        if user.auth_source != "local":
            raise HTTPException(400, "Пароль пользователя AD меняется в службе каталогов")
        check_new_password(body.new_password)
        user.password_hash = hash_password(body.new_password)
        user.must_change_password = True
    if body.new_password or body.is_active is False or body.roles is not None:
        sessions.revoke_user(user.id)
    audit_request(
        db,
        request,
        admin,
        "user.updated",
        object_type="user",
        object_id=user.id,
        details={
            **changes,
            **({"old_login": old_login} if "login" in changes else {}),
            "unlock": body.unlock,
            "password_reset": bool(body.new_password),
        },
    )
    return user


@router.get("/audit", response_model=list[AuditOut])
def list_audit(
    limit: int = 100,
    offset: int = 0,
    action: str | None = None,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> list[AuditLog]:
    criteria = [AuditLog.action == action] if action else []
    return OrgRepository(AuditLog, db, admin.organization_id).list(
        *criteria, order_by=AuditLog.id.desc(), limit=min(limit, 1000), offset=offset
    )


# --- Модели из настроек развёртывания -------------------------------------------


class ModelsOut(BaseModel):
    llm_model: str
    embeddings_model: str
    version: str


@router.get("/models", response_model=ModelsOut)
def get_models(request: Request, admin: User = Depends(admin_only)) -> ModelsOut:
    """Названия моделей из настроек развёртывания и версия сервера — только для просмотра."""
    s = get_settings()
    # Версия одна на всё приложение: её задаёт create_app из метаданных пакета.
    return ModelsOut(
        llm_model=s.llm_model, embeddings_model=s.embeddings_model, version=request.app.version
    )


# --- Настройки организации и производственный календарь -------------------------


class BlankSettings(BaseModel):
    org_name: str = Field(default="", max_length=500)
    details: list[str] = Field(default_factory=list, max_length=10)  # адрес, телефон, e-mail


class OrgSettings(BaseModel):
    blank: BlankSettings = Field(default_factory=BlankSettings)
    # Маска исходящего номера — регулярное выражение, например ^\d{2}-\d{2}/\d+$.
    outgoing_number_pattern: str = Field(default=DEFAULT_NUMBER_PATTERN, max_length=200)
    outgoing_number_example: str = Field(default="", max_length=100)
    signer_position: str = Field(default="", max_length=300)
    signer_name: str = Field(default="", max_length=200)

    @field_validator("outgoing_number_pattern")
    @classmethod
    def _regex(cls, v: str) -> str:
        try:
            re.compile(v)
        except re.error as e:
            raise ValueError(f"Маска номера — некорректное регулярное выражение: {e}") from e
        if not regex_is_safe(v):
            raise ValueError(
                "Маска номера: вложенные повторы вроде (\\d+)+ и альтернативы под повтором "
                "не допускаются — такая проверка может зависнуть"
            )
        return v


class OrgOut(BaseModel):
    id: int
    name: str
    short_name: str
    settings: OrgSettings


class HolidayIn(BaseModel):
    date: date
    is_workday: bool = False
    note: str = Field(default="", max_length=200)


class HolidayOut(HolidayIn):
    model_config = {"from_attributes": True}


def _org(db: Session, admin: User, lock: bool = False) -> Organization:
    # Пишущие ручки блокируют строку: настройки сохраняются целиком, без блокировки
    # одновременные правки реквизитов и промптов затирали бы друг друга.
    org = db.get(Organization, admin.organization_id, with_for_update=lock)
    if org is None:
        raise HTTPException(404, "Организация не найдена")
    return org


@router.get("/organization", response_model=OrgOut)
def get_organization(
    db: Session = Depends(get_db, scope="function"), admin: User = Depends(admin_only)
) -> OrgOut:
    org = _org(db, admin)
    return OrgOut(
        id=org.id,
        name=org.name,
        short_name=org.short_name,
        settings=OrgSettings.model_validate(org.settings or {}),
    )


@router.put("/organization", response_model=OrgOut)
def update_organization(
    body: OrgSettings,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> OrgOut:
    org = _org(db, admin, lock=True)
    org.settings = {**(org.settings or {}), **body.model_dump()}
    audit_request(
        db,
        request,
        admin,
        "organization.settings_updated",
        object_type="organization",
        object_id=org.id,
    )
    return OrgOut(id=org.id, name=org.name, short_name=org.short_name, settings=body)


@router.get("/holidays", response_model=list[HolidayOut])
def list_holidays(
    year: int | None = None,
    db: Session = Depends(get_db, scope="function"),
    _: User = Depends(admin_only),
) -> list[Holiday]:
    stmt = select(Holiday).order_by(Holiday.date)
    if year:
        stmt = stmt.where(Holiday.date >= date(year, 1, 1), Holiday.date <= date(year, 12, 31))
    return list(db.scalars(stmt))


@router.put("/holidays", response_model=HolidayOut)
def set_holiday(
    body: HolidayIn,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> Holiday:
    """Отклонение от календаря по умолчанию (перенос выходного, рабочая суббота)."""
    h = db.merge(Holiday(date=body.date, is_workday=body.is_workday, note=body.note))
    audit_request(db, request, admin, "calendar.updated", details=body.model_dump(mode="json"))
    return h


@router.delete("/holidays/{day}", status_code=204)
def delete_holiday(
    day: date,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> None:
    h = db.get(Holiday, day)
    if h is not None:
        db.delete(h)
        audit_request(
            db,
            request,
            admin,
            "calendar.updated",
            details={"date": day.isoformat(), "removed": True},
        )


# --- Системные промпты писем ------------------------------------------------------
# Правится только системная часть: тон, стиль, запреты. Пользовательская часть с
# плейсхолдерами и форматом JSON остаётся в prompts/<тип>.yaml.

MAX_PROMPT_CHARS = 8000


class PromptOut(BaseModel):
    type: str
    name: str
    default: str
    system: str
    custom: bool
    version: str


class PromptIn(BaseModel):
    system: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)


def _letter_type(letter_type: str) -> dict[str, Any]:
    cfg = letter_types().get(letter_type)
    if cfg is None:
        raise HTTPException(404, "Неизвестный тип письма")
    return cfg


def _prompt_out(letter_type: str, settings: dict[str, Any]) -> PromptOut:
    cfg = letter_types()[letter_type]
    prompt = system_prompt(letter_type, settings)
    return PromptOut(
        type=letter_type,
        name=cfg["name"],
        default=cfg["system"],
        system=prompt.text,
        custom=prompt.custom,
        version=prompt.version,
    )


def _save_prompt(
    db: Session,
    request: Request,
    admin: User,
    *,
    current: Callable[[dict[str, Any]], SystemPrompt],
    update: Callable[[dict[str, Any]], dict[str, Any]],
    module: str,
    object_type: str,
    object_id: str,
) -> dict[str, Any]:
    """Сохраняет правку промпта в настройках организации; журнал — только при изменении:
    `<module>.prompt_updated` / `<module>.prompt_reset`."""
    org = _org(db, admin, lock=True)
    before = current(org.settings or {})
    # JSONB: новый объект, иначе SQLAlchemy не заметит изменения.
    org.settings = update(org.settings or {})
    after = current(org.settings)
    if after.version != before.version:
        audit_request(
            db,
            request,
            admin,
            f"{module}.prompt_updated" if after.custom else f"{module}.prompt_reset",
            object_type=object_type,
            object_id=object_id,
            # Полный текст — чтобы версию из результата можно было восстановить по журналу.
            details={"prompt_version": after.version, "system": after.text if after.custom else ""},
        )
    return org.settings


def _set_letter_prompt(
    db: Session, request: Request, admin: User, letter_type: str, text: str | None
) -> PromptOut:
    """Сохраняет правку (text=None — сброс)."""
    _letter_type(letter_type)
    settings = _save_prompt(
        db,
        request,
        admin,
        current=lambda s: system_prompt(letter_type, s),
        update=lambda s: with_system_prompt(s, letter_type, text),
        module="letters",
        object_type="letter_prompt",
        object_id=letter_type,
    )
    return _prompt_out(letter_type, settings)


@router.get("/letter-prompts", response_model=list[PromptOut])
def list_letter_prompts(
    db: Session = Depends(get_db, scope="function"), admin: User = Depends(admin_only)
) -> list[PromptOut]:
    settings = _org(db, admin).settings or {}
    return [_prompt_out(t, settings) for t in letter_types()]


@router.put("/letter-prompts/{letter_type}", response_model=PromptOut)
def update_letter_prompt(
    letter_type: str,
    body: PromptIn,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> PromptOut:
    text = body.system.strip()
    if not text:
        raise HTTPException(400, "Промпт не может быть пустым")
    return _set_letter_prompt(db, request, admin, letter_type, text)


@router.delete("/letter-prompts/{letter_type}", response_model=PromptOut)
def reset_letter_prompt(
    letter_type: str,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> PromptOut:
    return _set_letter_prompt(db, request, admin, letter_type, None)


# --- Промпт актуализации ИИ ----------------------------------------------------------


def _revise_out(settings: dict[str, Any]) -> PromptOut:
    prompt = revise.system_prompt(settings)
    return PromptOut(
        type=revise.REVISE_JOB,
        name=revise.PROMPT_NAME,
        default=revise.system_prompt({}).text,
        system=prompt.text,
        custom=prompt.custom,
        version=prompt.version,
    )


def _set_revise_prompt(db: Session, request: Request, admin: User, text: str | None) -> PromptOut:
    settings = _save_prompt(
        db,
        request,
        admin,
        current=revise.system_prompt,
        update=lambda s: revise.with_system_prompt(s, text),
        module=revise.REVISE_JOB,
        object_type="revise_prompt",
        object_id=revise.REVISE_JOB,
    )
    return _revise_out(settings)


@router.get("/revise-prompt", response_model=PromptOut)
def get_revise_prompt(
    db: Session = Depends(get_db, scope="function"), admin: User = Depends(admin_only)
) -> PromptOut:
    return _revise_out(_org(db, admin).settings or {})


@router.put("/revise-prompt", response_model=PromptOut)
def update_revise_prompt(
    body: PromptIn,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> PromptOut:
    text = body.system.strip()
    if not text:
        raise HTTPException(400, "Промпт не может быть пустым")
    return _set_revise_prompt(db, request, admin, text)


@router.delete("/revise-prompt", response_model=PromptOut)
def reset_revise_prompt(
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(admin_only),
) -> PromptOut:
    return _set_revise_prompt(db, request, admin, None)
