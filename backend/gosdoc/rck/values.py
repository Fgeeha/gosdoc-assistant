"""Значения полей документа: ввод, карточка проекта, строки таблиц и расчётные показатели."""

import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any

from gosdoc.rck import calc
from gosdoc.rck.models import RckProject
from gosdoc.rck.registry import Column, Form, FormField

Rows = list[dict[str, str]]
Value = str | list[str] | Rows

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def plain(text: str) -> str:
    """Без управляющих символов: их не принимают ни JSONB, ни DOCX."""
    return _CONTROL.sub("", text).strip()


def is_empty(value: Any) -> bool:
    if isinstance(value, list):
        return all(is_empty(v) for v in value)
    if isinstance(value, dict):
        return all(is_empty(v) for v in value.values())
    return not str(value or "").strip()


def texts(value: Any) -> list[str]:
    """Все строки значения: текст поля, пункты списка, ячейки таблицы."""
    if isinstance(value, list):
        return [t for v in value for t in texts(v)]
    if isinstance(value, dict):
        return [t for v in value.values() for t in texts(v)]
    return [] if value is None else [str(value)]


def as_rows(value: Value | None) -> Rows:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def as_lines(value: Value | None) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def flat(row: dict[str, str], columns: Iterable[Column]) -> str:
    """Строка таблицы одной фразой: «Операция: Сборка; Время цикла, с: 40»."""
    cells = ((c.label, row.get(c.key, "")) for c in columns if c.type != "blank")
    return "; ".join(f"{label}: {text}" for label, text in cells if text)


def human(value: str, kind: str) -> str:
    """Даты хранятся в ISO, в документе — «17.12.2026»."""
    if kind != "date":
        return value
    try:
        return f"{date.fromisoformat(value):%d.%m.%Y}"
    except ValueError:
        return value


def project_value(project: RckProject, key: str) -> Any:
    return getattr(project, key) if key in ("enterprise", "flow") else project.data.get(key)


def _entered(f: FormField, value: Any) -> Value:
    if f.type == "table":
        keys = [c.key for c in f.columns if c.type != "blank" and not c.formula]
        rows = [{k: str(r.get(k) or "").strip() for k in keys} for r in as_rows(value)]
        return [r for r in rows if any(r.values())]
    if f.type == "list":
        items = value if isinstance(value, list) else str(value).splitlines()
        return [str(v).strip() for v in items if str(v).strip()]
    return str(value).strip()


def resolve_fields(form: Form, project: RckProject, fields: dict[str, Any]) -> dict[str, Value]:
    """Значения полей: введённые в документе, иначе из карточки проекта; пустых в ответе нет.

    Вычисляемые колонки и показатели добавляются сюда же, поэтому документ, проверка фактов
    и модель видят одни и те же числа.
    """
    out: dict[str, Value] = {}
    for f in form.fields:
        raw = fields.get(f.key)
        if is_empty(raw) and f.source_key:
            raw = project_value(project, f.source_key)
        if not is_empty(raw) and not is_empty(value := _entered(f, raw)):
            out[f.key] = value
    _calculate(form, out)
    return out


def _calculate(form: Form, values: dict[str, Value]) -> None:
    known: dict[str, Decimal | None] = {
        f.key: calc.parse_number(str(values[f.key]))
        for f in form.fields
        if f.type == "number" and f.key in values
    }
    columns: dict[str, list[Decimal | None]] = {}
    for f in form.fields:
        rows = as_rows(values.get(f.key))
        numeric = [c for c in f.columns if c.type == "number"]
        table = {c.key: [calc.parse_number(r.get(c.key, "")) for r in rows] for c in numeric}
        for c in (c for c in numeric if c.formula):
            table[c.key] = [
                calc.evaluate(
                    c.formula or "", known | {k: v[n] for k, v in table.items()}, {}, table
                )
                for n in range(len(rows))
            ]
            for row, number in zip(rows, table[c.key], strict=True):
                row[c.key] = "" if number is None else calc.show_number(number)
        columns |= {f"{f.key}.{key}": v for key, v in table.items()}
    for r in form.results:
        known[r.key] = number = calc.evaluate(r.formula, known, columns)
        if number is not None:
            values[r.key] = calc.show_number(number)


def missing_cells(f: FormField, rows: Rows) -> list[str]:
    """Пустые обязательные ячейки: «Операции — Время цикла (строки 1, 3)»."""
    out = []
    for c in f.columns:
        if not c.required or c.formula or c.type == "blank":
            continue
        if empty := [str(n) for n, r in enumerate(rows, 1) if not r.get(c.key)]:
            out.append(f"{f.label} — {c.label} (строки {', '.join(empty)})")
    return out


def input_error(f: FormField, value: Any) -> str | None:
    """Что не так с введённым значением; None — всё в порядке."""
    if f.type in ("list", "table"):
        item = dict if f.type == "table" else str
        if not isinstance(value, list) or not all(isinstance(v, item) for v in value):
            return "неверный тип"
        return _rows_error(f, value) if f.type == "table" else None
    if not isinstance(value, str):
        return "неверный тип"
    if f.type == "date" and value:
        try:
            date.fromisoformat(value)
        except ValueError:
            return "неверная дата"
    if f.type == "number" and value.strip() and calc.parse_number(value) is None:
        return f"«{value}» — не число или слишком большое число"
    if f.type == "choice" and value and value not in f.options:
        return "значения нет в списке"
    return None


def _rows_error(f: FormField, rows: Rows) -> str | None:
    columns = {c.key: c for c in f.columns}
    for n, row in enumerate(rows, 1):
        if unknown := set(row) - set(columns):
            return f"неизвестные колонки {', '.join(sorted(unknown))}"
        for key, text in row.items():
            c = columns[key]
            number = c.type == "number" and not c.formula and text.strip()
            if number and calc.parse_number(text) is None:
                return f"строка {n}, «{c.label}»: «{text}» — не число или слишком большое число"
    return None
