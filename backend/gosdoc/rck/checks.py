"""Проверки документа РЦК кодом: пробелы, неподтверждённые факты, вид документа как текст.

Модель здесь не участвует: результат считается заново при каждом открытии документа.
"""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from gosdoc.docs_check.npa_refs import _DATE, parse_date
from gosdoc.rck.models import RckDocument, RckProject
from gosdoc.rck.registry import NOTES, Form

PLACEHOLDER = re.compile(r"\[уточнить[^\]]*\]?", re.IGNORECASE)
_DATES = re.compile(_DATE)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
# «МР-43-2026»: номер в составе обозначения — не показатель проекта.
_CODE = re.compile(r"(?<![\w\-])[А-ЯЁA-Z]{2,}(?:-\d+)+")
# Число целиком: «1 200», «12,5», «10-15», «15млн». «5С» и «1-й» числами проекта не считаются.
_NUMBER = re.compile(
    r"(?<![\w.,])(?<![^\W\d]-)(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?"
    r"(?![\dА-ЯЁA-Z])(?!-(?:й|я|е|ю|м|х|го|му|ми|ый|ая|ое)\b)"
)
_WORD = r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?"
# Фамилия бывает до инициалов и после: «Иванова И.И. Провести», «Директор П.П. Сидоров».
# Какое из двух слов фамилия, по тексту не понять — сверяются оба.
_NAMES = (
    re.compile(
        rf"(?:(?P<a>{_WORD})\s+)?(?<![А-ЯЁа-яё])(?P<i>[А-ЯЁ])\.\s?(?P<o>[А-ЯЁ])\."
        rf"(?=(?:\s?(?P<b>{_WORD}))?)"
    ),
    re.compile(
        rf"(?:(?P<a>{_WORD})\s+)?(?P<i>[А-ЯЁ])[а-яё]+\s+(?P<o>[А-ЯЁ])[а-яё]+(?:ич|вн|чн)[а-яё]*"
        rf"(?=(?:\s(?P<b>{_WORD}))?)"
    ),
)

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

Value = str | list[str]


def plain(text: str) -> str:
    """Без управляющих символов: их не принимают ни JSONB, ни DOCX."""
    return _CONTROL.sub("", text).strip()


def is_empty(value: Any) -> bool:
    if isinstance(value, list):
        return not any(str(v).strip() for v in value)
    return not str(value or "").strip()


def project_value(project: RckProject, key: str) -> Any:
    return getattr(project, key) if key in ("enterprise", "flow") else project.data.get(key)


def resolve_fields(form: Form, project: RckProject, fields: dict[str, Any]) -> dict[str, Value]:
    """Значения полей: введённые в документе, иначе из карточки проекта; пустых в ответе нет."""
    out: dict[str, Value] = {}
    for f in form.fields:
        value = fields.get(f.key)
        if is_empty(value) and f.source_key:
            value = project_value(project, f.source_key)
        if is_empty(value):
            continue
        if f.type == "list":
            items = value if isinstance(value, list) else str(value).splitlines()
            out[f.key] = [str(v).strip() for v in items if str(v).strip()]
        else:
            out[f.key] = str(value).strip()
    return out


@dataclass(frozen=True)
class Line:
    """Строка документа; kind определяет оформление в DOCX."""

    kind: Literal["heading", "title", "requisite", "label", "field", "text", "item"]
    text: str


def human(value: str, kind: str) -> str:
    """Даты хранятся в ISO, в документе — «17.12.2026»."""
    if kind != "date":
        return value
    try:
        return f"{date.fromisoformat(value):%d.%m.%Y}"
    except ValueError:
        return value


def compose(
    form: Form, doc: RckDocument, values: dict[str, Value], body: dict[str, Any]
) -> list[Line]:
    """Содержание документа без подписей: общее для DOCX, проверки моделью и заключения."""
    when = f"{doc.date:%d.%m.%Y}" if doc.date else "__________"
    lines = [
        Line("heading", form.heading),
        Line("title", form.title),
        Line("requisite", f"{when} № {doc.number or '_____'}"),
    ]
    fields = {f.key: f for f in form.fields}
    blocks = {b.key: b for b in form.blocks}
    for key in form.layout:
        if (f := fields.get(key)) is not None:
            value = values.get(key, f"[уточнить: {f.label}]")
            if isinstance(value, list):
                lines.append(Line("label", f"{f.label}:"))
                lines += [Line("item", f"{n}. {v}") for n, v in enumerate(value, 1)]
            else:
                lines.append(Line("field", f"{f.label}: {human(value, f.type)}"))
            continue
        block = blocks[key]
        if block.label:
            lines.append(Line("label", f"{block.label}:"))
        for n, text in enumerate(body.get(key, []), 1):
            lines.append(Line("item", f"{n}. {text}") if block.numbered else Line("text", text))
    return lines


def digest(form: Form, project: RckProject, doc: RckDocument, body: dict[str, Any]) -> str:
    """Отпечаток содержания: номер версии не меняется при правке полей и карточки проекта."""
    values = resolve_fields(form, project, doc.fields)
    content = [project.name, doc.number, str(doc.date), values, body]
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def evidence(lines: list[Line]) -> str:
    """Текст, которым можно подтвердить пункт чек-листа: без пометок и незаполненных разделов."""
    out: list[str] = []
    label = ""
    for line in lines:
        if line.kind == "label":
            label = line.text
        elif line.kind in ("field", "text", "item"):
            if line.kind == "field" and PLACEHOLDER.search(line.text):
                continue
            text = PLACEHOLDER.sub(" ", line.text)
            if not re.search(r"[^\W\d]", text):  # осталась только нумерация
                continue
            out += [label, text] if label else [text]
            label = ""
    return "\n".join(out)


# --- Факты ------------------------------------------------------------------------


@dataclass(frozen=True)
class _Person:
    surnames: tuple[str, ...]  # слово до инициалов и слово после них
    initials: str
    text: str


@dataclass(frozen=True)
class _Facts:
    """Нормализованное значение → как записано в тексте."""

    dates: dict[str, str]
    codes: dict[str, str]
    numbers: dict[str, str]
    people: list[_Person]


def _number(text: str) -> str:
    # «08:30» и «8:30» — одно время.
    return re.sub(r"[ \u00a0]", "", text).replace(",", ".").lstrip("0") or "0"


def _split_facts(text: str) -> _Facts:
    dates: dict[str, str] = {}
    codes: dict[str, str] = {}

    def take_date(m: re.Match[str]) -> str:
        parsed = parse_date(m.group(0))
        dates[parsed.isoformat() if parsed else m.group(0)] = m.group(0).strip()
        return " | "

    def take_code(m: re.Match[str]) -> str:
        codes[m.group(0)] = m.group(0)
        return " | "

    # Даты карточки хранятся в ISO — приводим к виду, который узнаёт разбор дат.
    rest = _CODE.sub(take_code, _DATES.sub(take_date, _ISO.sub(r"\3.\2.\1", text)))
    people = []
    for pattern in _NAMES:
        for m in pattern.finditer(rest):
            surnames = tuple(w.lower().replace("ё", "е") for w in (m["a"], m["b"]) if w)
            if surnames:
                shown = m.group(0) + (f" {m['b']}" if m["b"] else "")
                people.append(_Person(surnames, m["i"] + m["o"], shown))
    numbers = {_number(m.group(0)): m.group(0) for m in _NUMBER.finditer(rest)}
    return _Facts(dates, codes, numbers, people)


def _same_surname(a: str, b: str) -> bool:
    """«Иванову» и «Иванов»: совпадение без падежного окончания."""
    return a.startswith(b[: max(3, len(b) - 3)]) and b.startswith(a[: max(3, len(a) - 3)])


def _known_person(person: _Person, known: list[_Person]) -> bool:
    return any(
        person.initials == k.initials and _same_surname(a, b)
        for k in known
        for a in person.surnames
        for b in k.surnames
    )


def unconfirmed_facts(texts: Iterable[str], known: str) -> list[dict[str, str]]:
    """Числа, даты, обозначения и фамилии текста, которых нет во входных данных.

    ponytail: числа прописью, названия организаций и фамилии без двух инициалов или отчества
    не проверяются; точнее — морфологический разбор, если появятся пропуски на реальных
    документах.
    """
    ok = _split_facts(known)
    # «в 2026 году» подтверждается датой 17.12.2026 из входных данных.
    numbers_ok = set(ok.numbers) | {d[:4] for d in ok.dates}
    found: dict[tuple[str, str], dict[str, str]] = {}
    for text in texts:
        facts = _split_facts(PLACEHOLDER.sub(" ", text))
        bad = [("дата", k, v) for k, v in facts.dates.items() if k not in ok.dates]
        bad += [("обозначение", k, v) for k, v in facts.codes.items() if k not in ok.codes]
        bad += [("число", k, v) for k, v in facts.numbers.items() if k not in numbers_ok]
        bad += [
            ("фамилия", p.text, p.text) for p in facts.people if not _known_person(p, ok.people)
        ]
        for kind, key, raw in bad:
            found.setdefault((kind, key), {"kind": kind, "fragment": raw, "context": text})
    return list(found.values())


def known_text(
    project: RckProject,
    doc: RckDocument,
    form: Form,
    values: dict[str, Value],
    sources: Iterable[dict[str, Any]],
) -> str:
    """Всё, что известно о проекте из введённых данных, и обозначения найденных методик."""
    parts: list[str] = [project.name, project.enterprise, project.flow, form.title, doc.number]
    for value in [*project.data.values(), *values.values(), doc.fields.get(NOTES)]:
        parts += [str(v) for v in value] if isinstance(value, list) else [str(value or "")]
    if doc.date:
        parts.append(doc.date.isoformat())
    # Цифры из текста методик и заключений — не сведения о проекте, поэтому цитат здесь нет.
    parts += [s["norm"] for s in sources if s["kind"] == "methodical"]
    return "\n".join(parts)


# --- Сводка -----------------------------------------------------------------------


@dataclass(frozen=True)
class Review:
    missing: list[str]  # незаполненные обязательные поля и реквизиты
    placeholders: list[str]  # пометки [уточнить …] в тексте
    facts: list[dict[str, str]]
    rules: list[dict[str, Any]]  # общие проверки кодом

    @property
    def blocking(self) -> bool:
        return bool(self.missing or self.placeholders)


def review(
    form: Form,
    project: RckProject,
    doc: RckDocument,
    body: dict[str, Any],
    sources: Iterable[dict[str, Any]] = (),
) -> Review:
    values = resolve_fields(form, project, doc.fields)
    missing = [f.label for f in form.fields if f.required and f.key not in values]
    missing += [label for label, ok in (("Номер", doc.number), ("Дата", doc.date)) if not ok]
    paragraphs = [p for b in form.blocks for p in body.get(b.key, [])]
    # Пустой блок — тоже пробел: иначе документ без текста прошёл бы утверждение.
    missing += [b.label or "Вводная часть" for b in form.blocks if is_empty(body.get(b.key))]
    entered = [
        v for value in values.values() for v in ([value] if isinstance(value, str) else value)
    ]
    placeholders = [m.group(0) for p in [*paragraphs, *entered] for m in PLACEHOLDER.finditer(p)]
    started = parse_iso(project.data.get("started_on"))
    rules: list[dict[str, Any]] = [
        {"id": "required", "text": "Обязательные поля заполнены", "ok": not missing},
        {"id": "placeholders", "text": "В тексте нет пометок «уточнить»", "ok": not placeholders},
        {
            "id": "dates",
            "text": "Дата документа не раньше начала проекта",
            "ok": None if not (doc.date and started) else doc.date >= started,
        },
    ]
    facts = unconfirmed_facts(paragraphs, known_text(project, doc, form, values, sources))
    return Review(missing, placeholders, facts, rules)


def parse_iso(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None
