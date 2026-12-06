"""Индексы в памяти и модель-заглушка для тестов модуля проверки документов."""

import json
import re
from collections.abc import Sequence

import httpx
from gosdoc.core.config import Settings
from gosdoc.core.llm import LLMClient
from gosdoc.docs_check.npa import SearchBackends

from rag.search import IndexedChunk


def _words(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[а-яё]{4,}", text.lower())}


class MemoryText:
    def __init__(self) -> None:
        self.chunks: dict[str, IndexedChunk] = {}

    def ensure(self) -> None: ...

    def add(self, chunks: Sequence[IndexedChunk]) -> None:
        self.chunks.update({c.id: c for c in chunks})

    def delete_edition(self, edition_id: int) -> None:
        self.chunks = {k: c for k, c in self.chunks.items() if c.edition_id != edition_id}

    def search(self, query: str, organization_id: int, k: int) -> list[str]:
        q = _words(query)
        scored = [
            (len(q & _words(c.text)), c.id)
            for c in self.chunks.values()
            if (c.organization_id or 0) in (0, organization_id)
        ]
        return [i for s, i in sorted(scored, reverse=True) if s][:k]


class MemoryVectors:
    def __init__(self, text: MemoryText) -> None:
        self.text = text

    def ensure(self, dim: int) -> None: ...
    def add(self, chunks: Sequence[IndexedChunk], vectors: Sequence[Sequence[float]]) -> None: ...
    def delete_edition(self, edition_id: int) -> None: ...

    def search(self, vector: Sequence[float], organization_id: int, k: int) -> list[str]:
        return []  # ранжирование в тестах — по тексту


def _reply(answer: dict[str, object]) -> httpx.Response:
    content = json.dumps(answer, ensure_ascii=False)
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


# Правки, которые «модель» вносит при актуализации: (было, стало, о чём замечание).
FIXES = [
    ("60 дней", "30 дней", "Срок рассмотрения"),
    ("(в ред. от 02.05.2006)", "(в ред. от 04.08.2023)", "устаревшую редакцию"),
    ("от 27.07.2007", "от 27.07.2006", "Дата акта указана неверно"),
]


def revision(user: str) -> dict[str, object]:
    """Актуализация: исправляет абзац по известным правкам со ссылкой на номер замечания."""
    text = re.search(r"«(.*)»\n\nЗамечания:", user, re.S)
    issues = re.findall(r"^\[(\d+)\] (.*)$", user, re.M)
    if text is None:
        return {}
    new, changes = text.group(1), []
    for old, fixed, topic in FIXES:
        issue = next((int(n) for n, line in issues if topic in line), None)
        if old in new and issue is not None:
            new = new.replace(old, fixed)
            changes.append({"issue": issue, "explanation": f"«{old}» заменено на «{fixed}»"})
    return {"text": new, "changes": changes}


def checking_model(
    prompts: list[str], embeddings: bool = True, systems: list[str] | None = None
) -> LLMClient:
    """Находит в нормах «ст. 12 ч. 1» и сообщает о нарушении срока с дословной цитатой;
    на абзац о согласии отвечает выдуманной цитатой (такой ответ должен быть отброшен).
    systems — системные промпты запросов актуализации."""
    systems = [] if systems is None else systems

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/embeddings"):
            assert embeddings, "эмбеддинги без векторного индекса не нужны"
            texts = json.loads(request.content)["input"]
            return httpx.Response(
                200,
                json={"data": [{"index": i, "embedding": [1.0, 0.0]} for i in range(len(texts))]},
            )
        system, user = (m["content"] for m in json.loads(request.content)["messages"])
        prompts.append(user)
        if "\n\nЗамечания:\n" in user:  # актуализация; системную часть правит администратор
            systems.append(system)
            return _reply(revision(user))
        norms = re.findall(
            r"^\[(\d+)\] .*?, (ст\. [\d.]+(?: ч\. [\d.]+)?(?: п\. \d+)?): (.*)$", user, re.M
        )
        answer: dict[str, object] = {"verdict": "ok"}
        if "60 дней" in user:
            for n, path, _text in norms:
                if path == "ст. 12 ч. 1":
                    answer = {
                        "verdict": "violation",
                        "source": int(n),
                        "quote": "рассматривается в течение 30 дней со дня его регистрации",
                        "explanation": "Срок рассмотрения указан 60 дней, закон устанавливает 30 дней",
                        "recommendation": "Замените «60 дней» на «30 дней»",
                    }
        elif "согласия" in user and norms:
            answer = {
                "verdict": "violation",
                "source": 1,
                "quote": "согласие должно быть получено в письменной форме нотариально",
                "explanation": "выдумано",
                "recommendation": "—",
            }
        return _reply(answer)

    return LLMClient(Settings(llm_model="test-model"), transport=httpx.MockTransport(handler))


def backends(prompts: list[str], systems: list[str] | None = None) -> SearchBackends:
    text = MemoryText()
    return SearchBackends(text, MemoryVectors(text), checking_model(prompts, systems=systems))
