"""Слайды PPTX: заголовок, тезисы, таблицы. Всё — обычные фигуры, их можно править в редакторе."""

import io
import math
import textwrap
from collections.abc import Sequence
from itertools import zip_longest

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.shapes.autoshape import Shape
from pptx.slide import Slide
from pptx.util import Inches, Pt

FONT = "Arial"
NAVY, GREY, WHITE, BLACK = (
    RGBColor(0x1F, 0x3A, 0x5F),
    RGBColor(0x59, 0x59, 0x59),
    RGBColor(0xFF, 0xFF, 0xFF),
    RGBColor(0x22, 0x22, 0x22),
)
PALE, RED, GREEN = (
    RGBColor(0xEA, 0xEF, 0xF6),
    RGBColor(0xC0, 0x39, 0x2B),
    RGBColor(0x2E, 0x7D, 0x4F),
)
WIDTH, HEIGHT, MARGIN = 13.333, 7.5, 0.6
TOP, BOTTOM = 1.45, 6.85  # рабочая область слайда
BODY = WIDTH - 2 * MARGIN


def _per_line(width: float, size: float) -> int:
    return max(1, int(width * 72 / (size * 0.56)))


def _parts(text: str, limit: int) -> list[str]:
    return textwrap.wrap(text, limit) if len(text) > limit else [text]


def lines_in(text: str, width: float, size: float) -> int:
    """Оценка числа строк: средняя ширина буквы — 0,56 кегля."""
    per_line = _per_line(width, size)
    return sum(max(1, math.ceil(len(part) / per_line)) for part in text.split("\n"))


def fit(text: str, width: float, lines: int, size: float, least: float = 7) -> float:
    """Наибольший кегль, при котором слова не рвутся, а текст занимает не больше lines строк."""
    word = max((len(w) for w in text.split()), default=1)
    while size > least and (lines_in(text, width, size) > lines or word * size * 0.62 / 72 > width):
        size -= 0.5
    return size


class Deck:
    def __init__(self, footer: str) -> None:
        self.file = Presentation()
        self.file.slide_width, self.file.slide_height = Inches(WIDTH), Inches(HEIGHT)
        self.footer = footer

    def data(self) -> bytes:
        buf = io.BytesIO()
        self.file.save(buf)
        return buf.getvalue()

    def blank(self) -> Slide:
        return self.file.slides.add_slide(self.file.slide_layouts[5])  # только заголовок

    def slide(self, heading: str) -> Slide:
        s = self.blank()
        # Заголовок — в заполнителе: по нему строится структура презентации.
        place = s.shapes.title
        assert place is not None  # noqa: S101 — макет «только заголовок»
        place.left, place.top = Inches(MARGIN), Inches(0.35)
        place.width, place.height = Inches(BODY), Inches(0.85)
        size = 28 if lines_in(heading, BODY, 28) == 1 else 22
        self._fill(place, [heading], size, NAVY, bold=True, align=PP_ALIGN.LEFT)
        rule = s.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Inches(MARGIN), Inches(1.24), Inches(BODY), Inches(0.03)
        )
        rule.fill.solid()
        rule.fill.fore_color.rgb = NAVY
        rule.line.fill.background()
        number = len(self.file.slides)
        self.text(s, self.footer, MARGIN, 7.0, BODY - 1, 0.3, 10, GREY)
        self.text(
            s, str(number), WIDTH - MARGIN - 0.8, 7.0, 0.8, 0.3, 10, GREY, align=PP_ALIGN.RIGHT
        )
        return s

    def cover(self, heading: str, title: str, lines: Sequence[str]) -> None:
        s = self.blank()
        s.background.fill.solid()
        s.background.fill.fore_color.rgb = NAVY
        place = s.shapes.title
        assert place is not None  # noqa: S101
        place.left, place.top = Inches(0.9), Inches(2.1)
        place.width, place.height = Inches(11.5), Inches(1.7)
        size = 40 if lines_in(title, 11.5, 40) <= 2 else 30
        self._fill(place, [title], size, WHITE, bold=True, align=PP_ALIGN.LEFT)
        self.text(s, heading, 0.9, 1.4, 11.5, 0.5, 18, WHITE)
        self.text(s, "\n".join(lines), 0.9, 4.2, 11.5, 2.4, 18, WHITE)

    def text(
        self,
        s: Slide,
        text: str,
        left: float,
        top: float,
        width: float,
        height: float,
        size: float,
        color: RGBColor = BLACK,
        *,
        bold: bool = False,
        align: PP_ALIGN = PP_ALIGN.LEFT,
    ) -> None:
        box = s.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
        self._fill(box, text.split("\n"), size, color, bold=bold, align=align)

    def shape(
        self,
        s: Slide,
        kind: MSO_SHAPE,
        box: tuple[float, float, float, float],
        text: str = "",
        size: float = 10,
        *,
        fill: RGBColor = WHITE,
        line: RGBColor = NAVY,
        color: RGBColor = BLACK,
        bold: bool = False,
        thick: float = 1,
    ) -> Shape:
        left, top, width, height = box
        shape = s.shapes.add_shape(kind, Inches(left), Inches(top), Inches(width), Inches(height))
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
        shape.line.color.rgb, shape.line.width = line, Pt(thick)
        shape.shadow.inherit = False
        self._fill(shape, text.split("\n"), size, color, bold=bold, align=PP_ALIGN.CENTER)
        frame = shape.text_frame
        frame.margin_left = frame.margin_right = Inches(0.04)
        frame.margin_top = frame.margin_bottom = Inches(0.02)
        shape.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        return shape

    def bullets(self, heading: str, items: Sequence[str], *, numbered: bool = False) -> None:
        """Тезисы; если не помещаются — продолжение на следующем слайде."""
        size, room = 20, (BOTTOM - TOP) * 72
        pages: list[list[str]] = [[]]
        used = 0.0
        marked = [f"{n}. {item}" if numbered else f"•  {item}" for n, item in enumerate(items, 1)]
        # Абзац длиннее слайда продолжается на следующем.
        limit = _per_line(BODY, size) * (int(room / (size * 1.2)) - 1)
        for text in (part for item in marked for part in _parts(item, limit)):
            need = lines_in(text, BODY, size) * size * 1.2 + 10
            if pages[-1] and used + need > room:
                pages.append([])
                used = 0
            pages[-1].append(text)
            used += need
        for n, page in enumerate(pages):
            s = self.slide(heading + (" (продолжение)" if n else ""))
            box = s.shapes.add_textbox(
                Inches(MARGIN), Inches(TOP), Inches(BODY), Inches(BOTTOM - TOP)
            )
            self._fill(box, page, size, BLACK, space=10)

    def table(
        self, heading: str, header: Sequence[str], widths: Sequence[float], rows: list[list[str]]
    ) -> None:
        """Таблица; длинная делится на слайды с повтором шапки."""
        sizes = [BODY * w / sum(widths) for w in widths]
        size = 18.0 if len(header) <= 5 else 16.0

        def height(cells: Sequence[str]) -> float:
            lines = max(lines_in(t, w - 0.2, size) for t, w in zip(cells, sizes, strict=True))
            return lines * size * 1.2 / 72 + 0.2

        # Короткая таблица — крупнее, длинная — мельче, дальше делится на слайды.
        while size > 12 and height(header) + sum(map(height, rows)) > BOTTOM - TOP:
            size -= 2
        top = height(header)
        # Ячейка выше слайда продолжается в следующей строке таблицы.
        fits = int((BOTTOM - TOP - top - 0.2) * 72 / (size * 1.2)) - 1
        limits = [_per_line(w - 0.2, size) * fits for w in sizes]
        rows = [
            [part or "" for part in parts]
            for row in rows
            for parts in zip_longest(*(_parts(t, n) for t, n in zip(row, limits, strict=True)))
        ]
        pages: list[list[list[str]]] = [[]]
        used = top
        for row in rows:
            if pages[-1] and used + height(row) > BOTTOM - TOP:
                pages.append([])
                used = top
            pages[-1].append(row)
            used += height(row)
        for n, page in enumerate(pages):
            s = self.slide(heading + (" (продолжение)" if n else ""))
            frame = s.shapes.add_table(
                len(page) + 1, len(header), Inches(MARGIN), Inches(TOP), Inches(BODY), Inches(0.5)
            )
            table = frame.table
            for c, w in enumerate(sizes):
                table.columns[c].width = Inches(w)
            for r, cells in enumerate([list(header), *page]):
                table.rows[r].height = Inches(height(cells))
                for c, text in enumerate(cells):
                    cell = table.cell(r, c)
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = NAVY if r == 0 else (PALE if r % 2 else WHITE)
                    cell.margin_top = cell.margin_bottom = Inches(0.08)
                    self._fill(cell, [text], size, WHITE if r == 0 else BLACK, bold=r == 0)

    @staticmethod
    def _fill(
        holder: object,
        texts: Sequence[str],
        size: float,
        color: RGBColor,
        *,
        bold: bool = False,
        align: PP_ALIGN = PP_ALIGN.LEFT,
        space: float = 0,
    ) -> None:
        frame = holder.text_frame  # type: ignore[attr-defined]
        frame.word_wrap = True
        for n, text in enumerate(texts):
            p = frame.paragraphs[0] if n == 0 else frame.add_paragraph()
            p.alignment, p.space_after = align, Pt(space)
            run = p.add_run()
            run.text = text
            run.font.name, run.font.size, run.font.bold = FONT, Pt(size), bold
            run.font.color.rgb = color
