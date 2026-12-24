"""Клиент OpenAI-совместимого API (Inference / Sherpa / mock), ADR-0008."""

import hashlib
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from gosdoc.core import llm_status
from gosdoc.core.config import Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SystemPrompt:
    """Системная часть промпта с учётом правки администратора организации."""

    text: str
    version: str
    custom: bool


def org_prompt(default: str, version: str, custom: str | None) -> SystemPrompt:
    """Стандартный промпт или правка организации; у правки версия `<версия>+org-<хэш>`."""
    if not custom:
        return SystemPrompt(default, version, custom=False)
    sha = hashlib.sha256(custom.encode()).hexdigest()[:8]
    return SystemPrompt(custom, f"{version}+org-{sha}", custom=True)


def override(default: str, text: str | None) -> str | None:
    """Новое значение правки: None (сброс), если текста нет или он совпадает со стандартным."""
    if text is None or text.strip() == default.strip():
        return None
    return text


class LLMClient:
    def __init__(self, s: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self.s = s
        verify: Any = s.ca_bundle or True
        self.chat_http = httpx.Client(
            base_url=s.llm_base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {s.llm_api_key}"},
            timeout=s.llm_timeout_s,
            verify=verify,
            transport=transport,
        )
        self.emb_http = httpx.Client(
            base_url=(s.embeddings_base_url or s.llm_base_url).rstrip("/") + "/",
            headers={"Authorization": f"Bearer {s.embeddings_api_key or s.llm_api_key}"},
            timeout=s.llm_timeout_s,
            verify=verify,
            transport=transport,
        )

    def chat(self, messages: list[dict[str, str]], **params: Any) -> str:
        """Возвращает текст первого варианта ответа."""
        body = {
            "model": self.s.llm_model,
            "messages": messages,
            "temperature": 0,
            **self.s.llm_extra_body,
            **params,
        }
        try:
            with llm_status.busy(self.s.llm_timeout_s):
                r = self.chat_http.post("chat/completions", json=body)
            r.raise_for_status()
        except httpx.HTTPError as e:
            if llm_status.is_outage(e):
                code = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else ""
                log.warning("Модель недоступна: %s %s", type(e).__name__, code)
                llm_status.report(ok=False)
            raise
        choice = r.json()["choices"][0]
        llm_status.report(ok=True)
        if choice.get("finish_reason") == "length":
            # Частая причина — рассуждающая модель исчерпала контекст до ответа (LLM_EXTRA_BODY).
            log.warning("Ответ модели обрезан: исчерпан контекст")
        return choice["message"]["content"] or ""

    def embed(self, texts: list[str]) -> list[list[float]]:
        r = self.emb_http.post(
            "embeddings", json={"model": self.s.embeddings_model, "input": texts}
        )
        r.raise_for_status()
        data = sorted(r.json()["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in data]

    def close(self) -> None:
        self.chat_http.close()
        self.emb_http.close()
