"""Доступность модели для интерфейса: последний известный результат в Redis.

Проверка — настоящий запрос на один токен. GET /models не годится: прокси (LiteLLM)
отдаёт список из своей конфигурации, даже когда сервер с моделью выключен.
Интерфейс спрашивает статус при каждой загрузке страницы, но от него к модели уходит
не больше одного запроса за PROBE_INTERVAL_S на всю систему. Настоящие обращения к
модели тоже обновляют статус и откладывают проверку.
"""

import logging
import secrets
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from functools import lru_cache

import httpx
from redis import Redis
from redis.exceptions import RedisError

from gosdoc.core.config import Settings, get_settings

log = logging.getLogger(__name__)

PROBE_INTERVAL_S = 60
# Прокси перед выключенным сервером не отвечает минутами — ждать дольше нет смысла.
PROBE_TIMEOUT_S = 20
_STATUS = "llm:available"
_PROBED = "llm:probed"
_BUSY = "llm:busy"


@lru_cache
def _redis() -> Redis:
    # Короткий таймаут: статус справочный и не должен задерживать работу с моделью.
    return Redis.from_url(get_settings().redis_url, socket_timeout=1, socket_connect_timeout=1)


@contextmanager
def busy(timeout_s: float) -> Iterator[None]:
    """Идёт настоящее обращение: статус определит его исход, проверка не нужна."""
    # ponytail: одна отметка на все обращения — первое завершившееся снимает её за всех;
    # счётчик понадобится, если при параллельной работе появятся ложные сбои.
    try:
        _redis().set(_BUSY, 1, ex=int(timeout_s) + 1)
    except (RedisError, ValueError) as e:
        log.warning("Статус модели не записан: %s", type(e).__name__)
    try:
        yield
    finally:
        with suppress(RedisError, ValueError):
            _redis().delete(_BUSY)


def report(ok: bool) -> None:
    """Запоминает исход настоящего обращения к модели; сбой Redis не мешает работе."""
    try:
        _redis().set(_PROBED, 1, ex=PROBE_INTERVAL_S)
        _redis().set(_STATUS, int(ok))
    except (RedisError, ValueError) as e:
        log.warning("Статус модели не записан: %s", type(e).__name__)


def _no_backends(r: httpx.Response) -> bool:
    """LiteLLM отвечает 429 и тогда, когда все серверы модели исключены после сбоев."""
    return r.status_code == 429 and "No deployments available" in r.text


def is_outage(e: httpx.HTTPError) -> bool:
    """Модель недоступна, а не отклонила конкретный запрос (400, 413) или перегружена (429)."""
    if isinstance(e, httpx.HTTPStatusError):
        r = e.response
        return r.status_code >= 500 or r.status_code in (401, 403, 404) or _no_backends(r)
    return isinstance(e, httpx.TransportError)


def probe(s: Settings, transport: httpx.BaseTransport | None = None) -> str | None:
    """Просит у модели один токен. None — модель отвечает, иначе причина сбоя."""
    body = {
        "model": s.llm_model,
        # Текст каждый раз новый, иначе прокси может ответить из кэша.
        "messages": [{"role": "user", "content": f"ping {secrets.token_hex(4)}"}],
        **s.llm_extra_body,
        "max_tokens": 1,
    }
    try:
        with httpx.Client(
            timeout=PROBE_TIMEOUT_S, verify=s.ca_bundle or True, transport=transport
        ) as http:
            r = http.post(
                s.llm_base_url.rstrip("/") + "/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {s.llm_api_key}"},
            )
        if r.status_code == 429 and not _no_backends(r):
            return None  # перегружена, но работает
        if r.status_code == 400 and "max_tokens" in r.text:
            return None  # не принят только параметр проверки, рабочие запросы его не передают
        if r.status_code != 200:
            return f"HTTP {r.status_code}: {r.text[:300].replace(s.llm_api_key, '***')}"
        r.json()["choices"][0]
    except (
        httpx.HTTPError,
        httpx.InvalidURL,
        OSError,  # неверный путь CA_BUNDLE
        ValueError,
        KeyError,
        IndexError,
        TypeError,
    ) as e:
        return type(e).__name__  # без текста: в нём бывает заголовок с ключом
    return None


def is_available(s: Settings) -> bool | None:
    """Последний известный статус (None — ещё не проверяли); устаревший — перепроверяет."""
    r = _redis()
    # Модель занята настоящим запросом — проверка встала бы в очередь и дала ложный сбой.
    # SET NX — атомарно: при одновременных запросах модель проверяет только один.
    token = secrets.token_hex(8)
    if not r.exists(_BUSY) and r.set(_PROBED, token, nx=True, ex=PROBE_INTERVAL_S):
        error = probe(s)
        if error:
            log.warning("Модель недоступна: %s", error)
        # Метку сменил report(): за время проверки завершилось настоящее обращение, верим ему.
        if r.get(_PROBED) == token.encode():
            r.set(_STATUS, int(error is None))
    status = r.get(_STATUS)
    return None if status is None else status == b"1"
