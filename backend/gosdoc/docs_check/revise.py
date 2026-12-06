"""Актуализация ИИ: модель переписывает абзацы с замечаниями проверки.

Правка принимается, только если модель сослалась на замечание (норму из отчёта),
а большая часть слов абзаца осталась на месте. Результат — сравнение «было/стало»
по словам и DOCX в режиме исправлений Word (ADR-0013).
"""

import difflib
import io
import json
import logging
import re
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import yaml
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from gosdoc.core.llm import LLMClient, SystemPrompt, org_prompt, override
from gosdoc.docs_check.checker import MAX_CONTENT_PARAGRAPHS
from gosdoc.docs_check.docx_review import AUTHOR, all_paragraphs, open_docx

log = logging.getLogger(__name__)
REVISE_JOB = "docs_revise"
MAX_GROWTH = 2.0  # абзац длиннее или короче вдвое — модель переписала лишнее
PROMPT_KEY = "docs_revise_prompt"  # правка системного промпта в organizations.settings
PROMPT_NAME = "Актуализация ИИ"
MIN_SIMILARITY = 0.6  # доля общих слов «было» и «стало»; меньше — переписан, а не исправлен


@dataclass(frozen=True)
class Issue:
    """Замечание проверки, по которому модель правит абзац."""

    finding_id: int
    paragraph: str  # doc_fragment: первые 500 символов абзаца
    message: str
    norm: str
    quote: str
    recommendation: str


@cache
def _prompt() -> dict[str, str]:
    data: dict[str, str] = yaml.safe_load(
        (Path(__file__).parent / "revise_prompts.yaml").read_text("utf-8")
    )
    return data


def system_prompt(settings: dict[str, Any]) -> SystemPrompt:
    """Системная часть промпта с учётом правки администратора организации.

    Пользовательская часть (абзац, замечания, формат JSON) правке не подлежит:
    от неё зависят разбор ответа и правило «нет ссылки на замечание — нет правки».
    """
    p = _prompt()
    return org_prompt(p["system"], p["version"], settings.get(PROMPT_KEY))


def with_system_prompt(settings: dict[str, Any], text: str | None) -> dict[str, Any]:
    """Новые настройки организации с правкой промпта; None или стандартный текст — сброс."""
    value = override(_prompt()["system"], text)
    rest = {k: v for k, v in settings.items() if k != PROMPT_KEY}
    return rest if value is None else {**rest, PROMPT_KEY: value}


def _tokens(text: str) -> list[str]:
    return re.findall(r"\S+|\s+", text)


def diff_words(old: str, new: str) -> list[dict[str, str]]:
    """Сравнение по словам: [{"op": equal|delete|insert, "text": ...}]."""
    a, b = _tokens(old), _tokens(new)
    ops: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.append({"op": "equal", "text": "".join(a[i1:i2])})
            continue
        if i1 < i2:
            ops.append({"op": "delete", "text": "".join(a[i1:i2])})
        if j1 < j2:
            ops.append({"op": "insert", "text": "".join(b[j1:j2])})
    return ops


def _changes(raw: Any, issues: Sequence[Issue]) -> list[dict[str, Any]]:
    changes = []
    for c in raw if isinstance(raw, list) else []:
        try:
            n = int(c["issue"])
        except (KeyError, ValueError, TypeError):
            continue
        if not 1 <= n <= len(issues):
            continue
        issue = issues[n - 1]
        changes.append(
            {
                "finding_id": issue.finding_id,
                "explanation": str(c.get("explanation", "")).strip() or issue.recommendation,
                "norm": issue.norm,
                "quote": issue.quote,
            }
        )
    return changes


def _plausible(old: str, new: str) -> bool:
    """Исправление, а не новый абзац: длина и большая часть слов сохранены."""
    if not new or new == old:
        return False
    if not len(old) / MAX_GROWTH <= len(new) <= len(old) * MAX_GROWTH:
        return False
    similarity = difflib.SequenceMatcher(None, old.split(), new.split(), autojunk=False).ratio()
    return similarity >= MIN_SIMILARITY


def revise_paragraph(
    llm: LLMClient, text: str, issues: Sequence[Issue], system: SystemPrompt
) -> dict[str, Any] | None:
    """Предложение модели по абзацу или None, если правка не обоснована."""
    listing = "\n".join(
        f"[{n}] {i.message}. Норма: {i.norm or '—'}. "
        f"Цитата: «{i.quote[:800] or '—'}». Рекомендация: {i.recommendation or '—'}"
        for n, i in enumerate(issues, 1)
    )
    answer = llm.chat(
        [
            {"role": "system", "content": system.text},
            {"role": "user", "content": _prompt()["user"].format(paragraph=text, issues=listing)},
        ]
    )
    raw = json.loads(answer[answer.find("{") : answer.rfind("}") + 1] or "{}")
    if not isinstance(raw, dict):
        return None
    old = " ".join(text.split())
    new = " ".join(str(raw.get("text", "")).split())
    if not _plausible(old, new):
        return None
    changes = _changes(raw.get("changes"), issues)
    if not changes:
        return None  # нет ссылки на замечание — нет обоснования правки
    return {"original": old, "revised": new, "diff": diff_words(old, new), "changes": changes}


def revise_document(
    llm: LLMClient,
    paragraphs: Sequence[str],
    issues: Sequence[Issue],
    system: SystemPrompt | None = None,
) -> dict[str, Any]:
    """system — системный промпт, выбранный при запуске; по умолчанию стандартный."""
    system = system or system_prompt({})
    index = {p[:500]: i for i, p in reversed(list(enumerate(paragraphs)))}
    by_paragraph: dict[int, list[Issue]] = {}
    unmatched = 0  # абзац замечания не найден в тексте (документ распознан иначе)
    for issue in issues:
        if issue.paragraph in index:
            by_paragraph.setdefault(index[issue.paragraph], []).append(issue)
        else:
            unmatched += 1
    selected = sorted(by_paragraph)[:MAX_CONTENT_PARAGRAPHS]
    items, dropped = [], 0
    for i in selected:
        try:
            item = revise_paragraph(llm, paragraphs[i], by_paragraph[i], system)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.warning("Модель не ответила по абзацу %d: %s", i, type(e).__name__)
            item = None
        if item is None:
            dropped += 1
            continue
        items.append({"paragraph": i, **item})
    return {
        "items": items,
        "paragraphs_total": len(by_paragraph),
        "dropped": dropped,
        "skipped": len(by_paragraph) - len(selected),  # сверх лимита абзацев
        "unmatched": unmatched,
        "prompt_version": system.version,
        "model_name": llm.s.llm_model,
    }


# --- DOCX в режиме исправлений -----------------------------------------------------


def _run(text: str, rpr: Any, deleted: bool = False) -> Any:
    r = OxmlElement("w:r")
    if rpr is not None:
        r.append(deepcopy(rpr))
    t = OxmlElement("w:delText" if deleted else "w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    return r


def _plain_format(p: Paragraph) -> tuple[bool, Any]:
    """Абзац из одних фрагментов текста с одинаковым оформлением, без табуляций и двойных
    пробелов. Только такой абзац можно пересобрать по словам без потерь: «Отклонить все»
    в Word вернёт его в точности. Возвращает (можно ли, оформление фрагментов)."""
    rprs: set[str] = set()
    for child in p._p:
        if child.tag in (qn("w:pPr"), qn("w:proofErr")):
            continue
        if child.tag != qn("w:r") or any(c.tag not in (qn("w:rPr"), qn("w:t")) for c in child):
            return False, None
        rpr = child.find(qn("w:rPr"))
        rprs.add(str(rpr.xml) if rpr is not None else "")
    if len(rprs) > 1 or p.text != " ".join(p.text.split()):
        return False, None
    first = p._p.find(qn("w:r"))
    rpr = first.find(qn("w:rPr")) if first is not None else None
    return True, rpr


def _apply(p: Paragraph, diff: Sequence[dict[str, str]], next_id: int, when: str) -> int:
    _, rpr = _plain_format(p)
    rpr = deepcopy(rpr) if rpr is not None else None
    for child in list(p._p):
        if child.tag != qn("w:pPr"):
            p._p.remove(child)
    p._p.append(_run("", rpr))  # якорь примечания, даже если абзац заменён целиком
    for op in diff:
        if op["op"] == "equal":
            p._p.append(_run(op["text"], rpr))
            continue
        mark = OxmlElement("w:del" if op["op"] == "delete" else "w:ins")
        mark.set(qn("w:id"), str(next_id))
        mark.set(qn("w:author"), AUTHOR)
        mark.set(qn("w:date"), when)
        mark.append(_run(op["text"], rpr, deleted=op["op"] == "delete"))
        p._p.append(mark)
        next_id += 1
    return next_id


def tracked_docx(
    original: bytes, filename: str, paragraphs: Sequence[str], items: Sequence[dict[str, Any]]
) -> bytes:
    """Исходный документ с правками модели исправлениями Word. Абзац со ссылками,
    рисунками, полями или смешанным оформлением не пересобирается: предлагаемая
    редакция пишется в примечании к нему."""
    doc = open_docx(original, filename, paragraphs)
    targets = {" ".join(p.text.split()): p for p in reversed(all_paragraphs(doc))}
    when = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    next_id = 90000  # не пересекается с номерами примечаний
    for item in items:
        target = targets.get(item["original"])
        if target is None:
            continue
        why = "\n".join(f"{c['explanation']} ({c['norm']})" for c in item["changes"])
        if _plain_format(target)[0]:
            next_id = _apply(target, item["diff"], next_id, when)
        else:
            why = f"Предлагаемая редакция: {item['revised']}\n{why}"
        runs = target.runs or [target.add_run("")]
        doc.add_comment(runs, text=f"Актуализация ИИ: {why}", author=AUTHOR, initials="ГД")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
