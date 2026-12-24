"""Статус модели: ограничение частоты проверок и учёт настоящих обращений."""

import json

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
    """Подмена проверочного запроса к модели."""

    error: str | None = None
    calls = 0

    def __call__(self, s: Settings) -> str | None:
        self.calls += 1
        return self.error


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> Probe:
    p = Probe()
    monkeypatch.setattr(llm_status, "probe", p)
    return p


def chat(handler: httpx.MockTransport) -> str:
    return LLMClient(S, transport=handler).chat([{"role": "user", "content": "x"}])


def answer(code: int) -> httpx.MockTransport:
    body = {"choices": [{"message": {"content": "ответ"}}]}
    return httpx.MockTransport(lambda _: httpx.Response(code, json=body))


def test_many_page_loads_make_one_probe(probe: Probe, llm_redis: fakeredis.FakeRedis) -> None:
    probe.error = "ConnectError"
    assert [llm_status.is_available(S) for _ in range(50)] == [False] * 50
    assert probe.calls == 1
    assert 0 < llm_redis.ttl("llm:probed") <= llm_status.PROBE_INTERVAL_S

    probe.error = None
    llm_redis.delete("llm:probed")  # минута прошла
    assert llm_status.is_available(S)
    assert probe.calls == 2


@pytest.mark.parametrize("code", [500, 503, 401, 404])
def test_failed_chat_marks_model_down(probe: Probe, code: int) -> None:
    assert llm_status.is_available(S)
    with pytest.raises(httpx.HTTPStatusError):
        chat(answer(code))
    assert not llm_status.is_available(S)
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
    """Пока шла проверка, завершилось настоящее обращение — верим ему."""

    def probe(s: Settings) -> str | None:
        llm_status.report(ok=real)
        return "ReadTimeout" if real else None

    monkeypatch.setattr(llm_status, "probe", probe)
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


NO_BACKENDS = "No deployments available for selected model, Try again in 5 seconds."


@pytest.mark.parametrize(
    ("code", "body", "ok"),
    [
        (200, {"choices": [{"message": {"content": None}}]}, True),
        (200, {"error": "нет модели"}, False),
        (500, {"error": {"message": "OpenAIException - Connection error."}}, False),
        (400, {"error": {"message": "Invalid model name"}}, False),
        (429, {"error": {"message": NO_BACKENDS}}, False),
        (429, {"error": {"message": "Rate limit"}}, True),
        (400, {"error": {"message": "Unsupported parameter: max_tokens"}}, True),
    ],
)
def test_probe_asks_model_itself(code: int, body: dict[str, object], ok: bool) -> None:
    """Прокси жив и знает модель, но статус определяет ответ на генерацию."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert json.loads(request.content)["max_tokens"] == 1
        return httpx.Response(code, json=body)

    assert (llm_status.probe(S, httpx.MockTransport(handler)) is None) is ok


def test_chat_without_backends_is_outage(probe: Probe) -> None:
    error = httpx.MockTransport(lambda _: httpx.Response(429, text=NO_BACKENDS))
    with pytest.raises(httpx.HTTPStatusError):
        chat(error)
    assert llm_status.is_available(S) is False


def test_no_probe_while_model_is_busy(probe: Probe, llm_redis: fakeredis.FakeRedis) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert llm_status.is_available(S) is None
        return httpx.Response(200, json={"choices": [{"message": {"content": "ответ"}}]})

    chat(httpx.MockTransport(handler))
    assert probe.calls == 0
    assert not llm_redis.exists("llm:busy")
    assert llm_status.is_available(S) is True


def test_bad_config_is_outage_and_key_is_not_logged() -> None:
    assert llm_status.probe(Settings(ca_bundle="/нет/ca.pem"))
    error = llm_status.probe(Settings(llm_api_key="SECRET\n"))
    assert error and "SECRET" not in error
