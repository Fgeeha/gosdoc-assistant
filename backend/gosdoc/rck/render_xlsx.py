"""XLSX формы РЦК: таблицы и показатели с живыми формулами, чтобы расчёт можно было проверить."""

import io
import math
import textwrap
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from gosdoc.rck import calc
from gosdoc.rck.checks import requisite, title
from gosdoc.rck.models import RckDocument, RckProject
from gosdoc.rck.registry import RESULTS_KEY, Form, FormField
from gosdoc.rck.values import Value, as_lines, as_rows, human

FONT = "Times New Roman"
HEADER = PatternFill("solid", fgColor="D9E2F0")
COMPUTED = PatternFill("solid", fgColor="F2F2F2")
_SIDE = Side(style="thin", color="808080")
BORDER = Border(left=_SIDE, right=_SIDE, top=_SIDE, bottom=_SIDE)
LABEL_WIDTH = 44
LINE_PT = 15.5
MAX_PT = 409  # предел высоты строки в Excel


def _lines(text: str, width: float) -> int:
    return sum(max(1, math.ceil(len(part) * 1.15 / width)) for part in text.split("\n"))


class _Sheet:
    def __init__(self, ws: Worksheet, form: Form, values: dict[str, Value]) -> None:
        self.ws, self.form, self.values = ws, form, values
        self.row = 0
        self.cell: dict[str, str] = {}  # число или показатель → адрес
        self.ranges: dict[str, str] = {}  # «таблица.колонка» → диапазон
        tables = [f.columns for f in form.fields if f.type == "table"]
        self.width = max([2, *(len(t) for t in tables)])
        for n in range(1, self.width + 1):
            widest = max((t[n - 1].width for t in tables if len(t) >= n), default=1)
            size = LABEL_WIDTH if n == 1 else 8 + 8 * widest
            ws.column_dimensions[get_column_letter(n)].width = size

    def put(self, column: int, value: Any, *, bold: bool = False, box: bool = False) -> Cell:
        cell = self.ws.cell(self.row, column)
        assert isinstance(cell, Cell)  # noqa: S101 — пишем только в левую ячейку объединения
        cell.value = value
        if isinstance(value, str):
            cell.data_type = "s"  # текст пользователя, начатый с «=», — не формула
        cell.font = Font(name=FONT, size=12, bold=bold)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        if box:
            cell.border = BORDER
        return cell

    def formula(
        self, column: int, formula: str, ranges: dict[str, str], cell: dict[str, str]
    ) -> None:
        target = self.put(column, None, box=True)
        target.value = calc.to_excel(formula, cell, ranges)
        target.number_format = "0" if formula.startswith("rank") else "#,##0.00"
        target.fill = COMPUTED

    def number(self, column: int, text: str) -> Cell:
        parsed = calc.parse_number(text)
        cell = self.put(column, text if parsed is None else parsed, box=True)
        if parsed is not None:
            cell.number_format = "#,##0" if parsed == parsed.to_integral() else "#,##0.00"
        return cell

    def height(self, texts: list[tuple[str, float]]) -> None:
        """Высота строки по самому длинному тексту: Excel не подбирает её для объединённых."""
        lines = max((_lines(t, w) for t, w in texts if t), default=1)
        self.ws.row_dimensions[self.row].height = min(MAX_PT, lines * LINE_PT + 2)

    def wide(self, text: str, *, bold: bool = False, center: bool = False) -> None:
        """Строка текста на всю ширину таблицы; очень длинный абзац — несколько строк листа."""
        limit = int(self.span(1) / 1.15) * (int(MAX_PT / LINE_PT) - 3)
        if len(text) > limit:
            for part in textwrap.wrap(text, limit):
                self.wide(part, bold=bold, center=center)
            return
        self.row += 1
        cell = self.put(1, text, bold=bold)
        self.ws.merge_cells(
            start_row=self.row, start_column=1, end_row=self.row, end_column=self.width
        )
        if center:
            cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="top")
        self.height([(text, self.span(1))])

    def span(self, start: int) -> float:
        sizes = (self.ws.column_dimensions[get_column_letter(n)].width for n in self._from(start))
        return float(sum(sizes))

    def _from(self, start: int) -> range:
        return range(start, self.width + 1)

    def field(self, f: FormField) -> None:
        value = self.values.get(f.key, f"[уточнить: {f.label}]")
        if f.type == "table":
            self.table(f)
            return
        if isinstance(value, list):
            value = "\n".join(as_lines(value))
        self.row += 1
        self.put(1, f.label, box=True)
        if f.type == "number":
            self.cell[f.key] = f"$B${self.number(2, value).row}"
            self.height([(f.label, LABEL_WIDTH)])
            return
        text = human(value, f.type)
        self.put(2, text, box=True)
        for n in self._from(3):
            self.put(n, None, box=True)
        self.ws.merge_cells(
            start_row=self.row, start_column=2, end_row=self.row, end_column=self.width
        )
        self.height([(f.label, LABEL_WIDTH), (text, self.span(2))])

    def table(self, f: FormField) -> None:
        self.row += 1
        self.wide(f.label, bold=True)
        self.row += 1
        sizes = [self.ws.column_dimensions[get_column_letter(n)].width for n in self._from(1)]
        for n, c in enumerate(f.columns, 1):
            self.put(n, c.label, bold=True, box=True).fill = HEADER
        self.height([(c.label, w * 0.85) for c, w in zip(f.columns, sizes, strict=False)])
        rows = as_rows(self.values.get(f.key))
        first, last = self.row + 1, self.row + max(1, len(rows))
        letters = {c.key: get_column_letter(n) for n, c in enumerate(f.columns, 1)}
        ranges = {k: f"${x}${first}:${x}${last}" for k, x in letters.items()}
        self.ranges |= {f"{f.key}.{k}": r for k, r in ranges.items()}
        for row in rows or [{}]:
            self.row += 1
            cells = self.cell | {k: f"${x}{self.row}" for k, x in letters.items()}
            for n, c in enumerate(f.columns, 1):
                if c.formula:
                    self.formula(n, c.formula, ranges, cells)
                elif c.type == "number":
                    self.number(n, row.get(c.key, ""))
                else:
                    self.put(n, row.get(c.key, ""), box=True)
            self.height([(row.get(c.key, ""), w) for c, w in zip(f.columns, sizes, strict=False)])
        self.row += 1

    def results(self) -> None:
        self.row += 1
        self.wide("Расчётные показатели", bold=True)
        for r in self.form.results:
            self.row += 1
            self.put(1, r.label, box=True)
            self.formula(2, r.formula, self.ranges, self.cell)
            self.cell[r.key] = f"$B${self.row}"
            self.height([(r.label, LABEL_WIDTH)])


def render_xlsx(
    form: Form,
    project: RckProject,
    doc: RckDocument,
    values: dict[str, Value],
    body: dict[str, Any],
) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert isinstance(ws, Worksheet)  # noqa: S101 — новая книга всегда с листом
    ws.title = "Форма"
    sheet = _Sheet(ws, form, values)
    sheet.wide(form.heading, bold=True, center=True)
    sheet.wide(title(form, values), bold=True, center=True)
    sheet.wide(f"Проект: {project.name}")
    sheet.wide(requisite(form, doc))
    fields = {f.key: f for f in form.fields}
    blocks = {b.key: b for b in form.blocks}
    for key in form.layout:
        if key == RESULTS_KEY:
            sheet.results()
        elif key in fields:
            sheet.field(fields[key])
        else:
            sheet.row += 1
            sheet.wide(blocks[key].label, bold=True)
            for n, text in enumerate(body.get(key, []), 1):
                sheet.wide(f"{n}. {text}" if blocks[key].numbered else text)
    for signer in form.signers:
        sheet.row += 1
        position = str(values.get(signer.position, "[уточнить: должность]"))
        name = str(values.get(signer.name, "[уточнить: подпись]"))
        sheet.wide(f"{position}  ____________________  {name}")
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", 9  # A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True  # type: ignore[union-attr]
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
