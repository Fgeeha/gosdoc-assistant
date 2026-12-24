"""Статус модели: ограничение частоты проверок и учёт настоящих обращений."""

import fakeredis
import httpx
import pytest
from gosdoc.core import llm_status
from gosdoc.core.config import Settings
from gosdoc.core.llm import LLMClient
from redis import Redis
from redis.exceptions import RedisError

S = Settings()


class Probe:
    """Подмена проверки /models."""

    answer = "ok"
    calls = 0

    def __call__(self, s: Settings, only: set[str] | None = None) -> dict[str, str]:
        assert only == {"llm"}
        self.calls += 1
        return {"llm": self.answer}


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> Probe:
    p = Probe()
    monkeypatch.setattr(llm_status, "check_dependencies", p)
    return p


def chat(handler: httpx.MockTransport) -> str:
    return LLMClient(S, transport=handler).chat([{"role": "user", "content": "x"}])


def answer(code: int) -> httpx.MockTransport:
    body = {"choices": [{"message": {"content": "ответ"}}]}
    return httpx.MockTransport(lambda _: httpx.Response(code, json=body))


def test_many_page_loads_make_one_probe(probe: Probe, llm_redis: fakeredis.FakeRedis) -> None:
    probe.answer = "ConnectError"
    assert [llm_status.is_available(S) for _ in range(50)] == [False] * 50
    assert probe.calls == 1
    assert 0 < llm_redis.ttl("llm:probed") <= llm_status.PROBE_INTERVAL_S

    probe.answer = "ok"
    llm_redis.delete("llm:probed")  # минута прошла
    assert llm_status.is_available(S)
    assert probe.calls == 2


@pytest.mark.parametrize("code", [500, 503, 401, 404])
def test_failed_chat_marks_model_down(
    probe: Probe, llm_redis: fakeredis.FakeRedis, code: int
) -> None:
    """/models отвечает, а генерация — нет: предупреждение нужно."""
    assert llm_status.is_available(S)
    with pytest.raises(httpx.HTTPStatusError):
        chat(answer(code))
    assert not llm_status.is_available(S)
    assert llm_redis.ttl("llm:probed") > llm_status.PROBE_INTERVAL_S
    assert chat(answer(200)) == "ответ"
    assert llm_status.is_available(S)
    assert probe.calls == 1


def test_chat_timeout_marks_model_down(probe: Probe) -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)

    with pytest.raises(httpx.ReadTimeout):
        chat(httpx.MockTransport(slow))
    assert not llm_status.is_available(S)


@pytest.mark.parametrize("real", [True, False])
def test_probe_does_not_override_concurrent_chat(
    monkeypatch: pytest.MonkeyPatch, real: bool
) -> None:
    """Пока шла проверка /models, завершилось настоящее обращение — верим ему."""

    def probe(s: Settings, only: set[str] | None = None) -> dict[str, str]:
        llm_status.report(ok=real)
        return {"llm": "ReadTimeout" if real else "ok"}

    monkeypatch.setattr(llm_status, "check_dependencies", probe)
    assert llm_status.is_available(S) is real


@pytest.mark.parametrize("code", [400, 429])
def test_rejected_request_is_not_outage(probe: Probe, code: int) -> None:
    with pytest.raises(httpx.HTTPStatusError):
        chat(answer(code))
    assert llm_status.is_available(S)


def test_redis_failure_does_not_break_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> Redis:
        raise RedisError("нет связи")

    monkeypatch.setattr(llm_status, "_redis", broken)
    assert chat(answer(200)) == "ответ"
