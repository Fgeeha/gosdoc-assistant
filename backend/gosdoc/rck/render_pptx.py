"""Презентации РЦК и карты потока создания ценности."""

import math
from decimal import Decimal
from itertools import groupby, pairwise
from typing import Any

from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

from gosdoc.rck import calc
from gosdoc.rck.checks import requisite, title
from gosdoc.rck.models import RckDocument, RckProject
from gosdoc.rck.registry import RESULTS_KEY, Form, FormField
from gosdoc.rck.slides import (
    BLACK,
    GREEN,
    GREY,
    MARGIN,
    NAVY,
    PALE,
    RED,
    WHITE,
    WIDTH,
    Deck,
    fit,
)
from gosdoc.rck.values import Rows, Value, as_lines, as_rows, human

PER_SLIDE = 7  # операций на одном слайде карты


def render_deck(
    form: Form,
    project: RckProject,
    doc: RckDocument,
    values: dict[str, Value],
    body: dict[str, Any],
) -> bytes:
    """Титул и по слайду на каждый элемент layout."""
    name = title(form, values)
    deck = _deck(form, project, doc, values, name)
    fields = {f.key: f for f in form.fields}
    blocks = {b.key: b for b in form.blocks}
    for key in form.layout:
        if key in fields:
            _field(deck, fields[key], values)
        else:
            deck.bullets(blocks[key].label, body.get(key, []), numbered=blocks[key].numbered)
    return deck.data()


def _deck(
    form: Form, project: RckProject, doc: RckDocument, values: dict[str, Value], name: str
) -> Deck:
    deck = Deck(f"{values.get('enterprise', project.enterprise)} · {name}")
    flow = str(values.get("flow", "[уточнить: пилотный поток]"))
    lines = [project.name, str(values.get("enterprise", project.enterprise)), f"Поток: {flow}"]
    if "pm_name" in values:
        lines.append(f"{values.get('pm_position', 'Руководитель проекта')}: {values['pm_name']}")
    deck.cover(form.heading, name, [*lines, requisite(form, doc)])
    return deck


def _field(deck: Deck, f: FormField, values: dict[str, Value]) -> None:
    value = values.get(f.key, f"[уточнить: {f.label}]")
    if f.type == "table" and (rows := as_rows(value)):
        cells = [[r.get(c.key, "") or "—" for c in f.columns] for r in rows]
        deck.table(f.label, [c.label for c in f.columns], [c.width for c in f.columns], cells)
    elif isinstance(value, list):
        deck.bullets(f.label, as_lines(value))
    elif f.type == "number":
        s = deck.slide(f.label)
        number = calc.parse_number(value)
        text = value if number is None else calc.show_number(number)
        deck.text(s, text, MARGIN, 2.6, WIDTH - 2 * MARGIN, 1.5, 66, NAVY, bold=True)
    else:
        deck.bullets(f.label, [human(value, f.type)])


# --- Карта потока -----------------------------------------------------------------


def render_map(
    form: Form,
    project: RckProject,
    doc: RckDocument,
    values: dict[str, Value],
    body: dict[str, Any],
) -> bytes:
    """Укрупнённая карта по участкам, детализированная по операциям, показатели и выводы."""
    name = title(form, values)
    deck = _deck(form, project, doc, values, name[0].upper() + name[1:])
    steps = as_rows(values.get("steps"))
    areas = _by_area(steps)
    if len(areas) < len(steps):
        _map(deck, f"Укрупнённая карта: {name}", areas, values, target=False, takt=None)
    takt = calc.parse_number(str(values.get("takt", "")))
    target = form.output == "map" and any(f.key == "lead_now" for f in form.fields)
    _map(deck, f"Детализированная карта: {name}", steps, values, target=target, takt=takt)
    for key in form.layout:
        if key == RESULTS_KEY:
            rows = [[r.label, str(values.get(r.key, "—"))] for r in form.results]
            deck.table("Показатели потока", ["Показатель", "Значение"], [3, 1], rows)
    for b in form.blocks:
        deck.bullets(b.label, body.get(b.key, []), numbered=b.numbered)
    return deck.data()


def _by_area(steps: Rows) -> Rows:
    """Соседние операции одного участка — одной строкой."""
    out: Rows = []
    for area, group in groupby(steps, key=lambda r: r.get("area", "")):
        rows = list(group)
        total = {
            key: calc.show_number(sum((_number(r, key) for r in rows), Decimal(0)))
            for key in ("people", "ct", "setup", "stock", "wait")
        }
        out.append({"name": area or "Без участка", "count": str(len(rows)), **total})
    return out


def _number(row: dict[str, str], key: str) -> Decimal:
    return calc.parse_number(row.get(key, "")) or Decimal(0)


def _map(
    deck: Deck,
    heading: str,
    steps: Rows,
    values: dict[str, Value],
    *,
    target: bool,
    takt: Decimal | None,
) -> None:
    count = max(1, math.ceil(len(steps) / PER_SLIDE))
    per = math.ceil(len(steps) / count) or 1  # поровну, без слайда с одной операцией
    pages = [steps[i * per : (i + 1) * per] for i in range(count)]
    for n, page in enumerate(pages, 1):
        part = f" ({n} из {len(pages)})" if len(pages) > 1 else ""
        s = deck.slide(heading + part)
        _ends(deck, s, values, first=n == 1, last=n == len(pages))
        slot = min(2.6, (WIDTH - 2 * MARGIN) / max(1, len(page)))
        left = (WIDTH - slot * len(page)) / 2
        for i, row in enumerate(page):
            _step(deck, s, row, left + i * slot, slot, target=target, takt=takt)
        _totals(deck, s, values, legend=takt is not None)


def _ends(deck: Deck, s: Any, values: dict[str, Value], *, first: bool, last: bool) -> None:
    """Поставщик, заказчик и поток заказов между ними."""
    top, width, height = 1.42, 2.5, 0.85
    if first:
        text = f"Поставщик\n{values.get('supplier', '—')}"
        deck.shape(s, MSO_SHAPE.RECTANGLE, (MARGIN, top, width, height), text, 11, fill=PALE)
    if last:
        text = (
            f"Заказчик: {values.get('customer', '—')}\n"
            f"{values.get('demand', '—')} шт./сутки, такт {values.get('takt', '—')} с"
        )
        box = (WIDTH - MARGIN - 3.3, top, 3.3, height)
        deck.shape(s, MSO_SHAPE.RECTANGLE, box, text, 11, fill=PALE)
    if first and last:
        arrow = s.shapes.add_connector(
            MSO_CONNECTOR.STRAIGHT,
            Inches(WIDTH - MARGIN - 3.4),
            Inches(top + height / 2),
            Inches(MARGIN + width + 0.1),
            Inches(top + height / 2),
        )
        _arrow(arrow, dashed=True)
        deck.text(s, "заказы", WIDTH / 2 - 0.9, top + 0.1, 1.2, 0.3, 10, GREY)


def _step(
    deck: Deck,
    s: Any,
    row: dict[str, str],
    x: float,
    slot: float,
    *,
    target: bool,
    takt: Decimal | None,
) -> None:
    """Запас, операция с данными, пометка и ступень линии времени."""
    stock_w = min(0.5, slot * 0.28)
    box_x, box_w = x + stock_w + 0.12, slot - stock_w - 0.2
    slow = takt is not None and _number(row, "ct") > takt
    if note := row.get("note", ""):
        color = GREEN if target else RED
        deck.shape(
            s,
            MSO_SHAPE.ROUNDED_RECTANGLE,
            (x + 0.04, 2.42, slot - 0.08, 0.78),
            note,
            fit(note, slot - 0.3, 4, 10),
            line=color,
            color=color,
        )
    deck.shape(
        s,
        MSO_SHAPE.ISOSCELES_TRIANGLE,
        (x + 0.04, 3.5, stock_w, 0.45),
        fill=PALE,
        line=GREY,
    )
    deck.text(s, f"{row.get('stock') or '—'}\nшт.", x - 0.08, 3.95, stock_w + 0.28, 0.45, 9)
    name = row.get("name", "")
    deck.shape(
        s,
        MSO_SHAPE.RECTANGLE,
        (box_x, 3.35, box_w, 0.8),
        name,
        fit(name, box_w - 0.1, 3, 12),
        fill=NAVY,
        color=WHITE,
        bold=True,
    )
    data = [f"Тц {row.get('ct') or '—'} с", f"Опер. {row.get('people') or '—'}"]
    data.append(f"Пер. {row.get('setup') or '—'} мин")
    if "count" in row:
        data.append(f"Операций {row['count']}")
    deck.shape(
        s,
        MSO_SHAPE.RECTANGLE,
        (box_x, 4.15, box_w, 0.2 * len(data) + 0.15),
        "\n".join(data),
        10,
        line=RED if slow else NAVY,
        color=RED if slow else BLACK,
        thick=2.25 if slow else 1,
    )
    # Линия времени: ожидание — верхняя ступень, обработка — нижняя.
    high, low = 5.5, 5.85
    points = [(x, high), (box_x, high), (box_x, low), (x + slot, low), (x + slot, high)]
    for (x1, y1), (x2, y2) in pairwise(points):
        line = s.shapes.add_connector(
            MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)
        )
        line.line.color.rgb, line.line.width = BLACK, Pt(1.25)
    deck.text(s, f"{row.get('wait') or '—'} мин", x - 0.08, 5.2, stock_w + 0.7, 0.3, 9)
    deck.text(s, f"{row.get('ct') or '—'} с", box_x, 5.86, box_w, 0.3, 9)


def _totals(deck: Deck, s: Any, values: dict[str, Value], *, legend: bool) -> None:
    parts = [
        f"Время протекания: {values.get('lead', '—')} мин",
        f"обработка: {values.get('work', '—')} мин ({values.get('share', '—')} %)",
        f"запасы: {values.get('wip', '—')} шт.",
        f"операторов: {values.get('staff', '—')}",
    ]
    box = (MARGIN, 6.3, WIDTH - 2 * MARGIN, 0.45)
    deck.shape(s, MSO_SHAPE.RECTANGLE, box, "   |   ".join(parts), 12, fill=PALE, bold=True)
    note = "Тц — время цикла, Пер. — переналадка"
    note += "; красная рамка — Тц больше такта" if legend else ""
    deck.text(s, note, 6.9, 7.0, 5.2, 0.3, 9, GREY, align=PP_ALIGN.RIGHT)


def _arrow(connector: Any, *, dashed: bool) -> None:
    connector.line.color.rgb, connector.line.width = GREY, Pt(1.5)
    line = connector.line._get_or_add_ln()
    if dashed:
        line.append(line.makeelement(_a("prstDash"), {"val": "dash"}))
    line.append(line.makeelement(_a("tailEnd"), {"type": "triangle"}))


def _a(tag: str) -> str:
    return "{http://schemas.openxmlformats.org/drawingml/2006/main}" + tag
