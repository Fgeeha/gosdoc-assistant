"""Доступность модели для интерфейса: последний известный результат в Redis.

Интерфейс спрашивает статус при каждой загрузке страницы, но от него к модели уходит
не больше одного лёгкого запроса (GET /models, без генерации) за PROBE_INTERVAL_S на
всю систему. Кроме того, статус обновляют настоящие обращения к модели: шлюз может
отвечать на /models, когда сама модель не работает.
"""

import logging
import secrets
from functools import lru_cache

import httpx
from redis import Redis
from redis.exceptions import RedisError

from gosdoc.core.config import Settings, get_settings
from gosdoc.core.health import check_dependencies

log = logging.getLogger(__name__)

PROBE_INTERVAL_S = 60
# После сбоя генерации успешный /models ничего не доказывает — столько ему не верим.
FAILURE_HOLD_S = 300
_STATUS = "llm:available"
_PROBED = "llm:probed"


@lru_cache
def _redis() -> Redis:
    # Короткий таймаут: статус справочный и не должен задерживать работу с моделью.
    return Redis.from_url(get_settings().redis_url, socket_timeout=1, socket_connect_timeout=1)


def report(ok: bool) -> None:
    """Запоминает исход настоящего обращения к модели; сбой Redis не мешает работе."""
    try:
        _redis().set(_PROBED, 1, ex=PROBE_INTERVAL_S if ok else FAILURE_HOLD_S)
        _redis().set(_STATUS, int(ok))
    except (RedisError, ValueError) as e:
        log.warning("Статус модели не записан: %s", type(e).__name__)


def is_outage(e: httpx.HTTPError) -> bool:
    """Модель недоступна, а не отклонила конкретный запрос (400, 413) или перегружена (429)."""
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code >= 500 or e.response.status_code in (401, 403, 404)
    return isinstance(e, httpx.TransportError)


def is_available(s: Settings) -> bool:
    """Последний известный статус; проверяет модель, если прошлая проверка устарела."""
    r = _redis()
    # SET NX — атомарно: при одновременных запросах модель проверяет только один.
    token = secrets.token_hex(8)
    if r.set(_PROBED, token, nx=True, ex=PROBE_INTERVAL_S):
        result = check_dependencies(s, {"llm"})["llm"]
        if result != "ok":
            log.warning("Модель недоступна: %s", result)
        # Метку сменил report(): исход настоящего обращения важнее ответа /models.
        if r.get(_PROBED) == token.encode():
            r.set(_STATUS, int(result == "ok"))
    return r.get(_STATUS) != b"0"  # ещё не проверяли — не пугаем зря
