"""Чтение таблиц (XLSX, XLS, CSV, ODS) и запись результата и отчёта в XLSX."""

import csv
import io
import zipfile
from copy import copy
from decimal import Decimal
from pathlib import PurePath
from typing import IO, Literal

import pandas as pd
from defusedxml.ElementTree import iterparse
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import Cell, MergedCell
from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from gosdoc.tables.transforms import FIRST_DATA_ROW, TransferResult

FORMATS = (".xlsx", ".xls", ".csv", ".ods")
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_ENGINES: dict[str, Literal["openpyxl", "xlrd", "odf"]] = {
    ".xlsx": "openpyxl",
    ".xls": "xlrd",
    ".ods": "odf",
}


class TableReadError(ValueError):
    pass


# Пределы после распаковки: файл в сотни байт (повторы строк и колонок ODS,
# сжатый XLSX) иначе разворачивается в миллионы ячеек в общем процессе API.
MAX_ROWS, MAX_COLS = 100_000, 1000  # строки данных (без заголовка) и колонки
MAX_CELLS = 2_000_000
MAX_UNPACKED = 64 * 1024 * 1024
_TOO_BIG = "Таблица слишком велика"
_ODF_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_ODF_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"


def _check_ods_repeats(content: IO[bytes]) -> None:
    """Считает строки, колонки и ячейки ODS с учётом number-*-repeated до разбора в pandas.

    Пустые хвосты (LibreOffice пишет «пустые строки до конца листа») не считаются:
    pandas их тоже отбрасывает.
    """
    rows = cells = 0
    for _, el in iterparse(content, events=("end",)):
        if el.tag != f"{_ODF_TABLE}table-row":
            continue
        cols = width = 0
        for cell in el:
            cols += int(cell.get(f"{_ODF_TABLE}number-columns-repeated", 1))
            if len(cell) or cell.get(f"{_ODF_OFFICE}value-type"):
                width = cols
        if width:
            repeated = int(el.get(f"{_ODF_TABLE}number-rows-repeated", 1))
            rows += repeated
            cells += repeated * width
        # rows включает строку заголовка.
        if rows > MAX_ROWS + 1 or width > MAX_COLS or cells > MAX_CELLS:
            raise TableReadError(_TOO_BIG)
        el.clear()


def _check_archive(data: bytes, ext: str) -> None:
    if ext not in (".xlsx", ".ods"):
        return
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return  # повреждённый файл отвергнет сам pandas
    with z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise TableReadError(_TOO_BIG)
        if ext == ".ods" and "content.xml" in z.namelist():
            with z.open("content.xml") as content:
                try:
                    _check_ods_repeats(content)
                except TableReadError:
                    raise
                except (ValueError, SyntaxError) as e:  # битый атрибут или XML (ParseError)
                    raise TableReadError(f"Не удалось прочитать таблицу: {e}") from e


def _ext(filename: str) -> str:
    ext = PurePath(filename).suffix.lower()
    if ext not in FORMATS:
        raise TableReadError(
            f"Формат {ext or 'без расширения'} не поддерживается: {', '.join(FORMATS)}"
        )
    return ext


def _read_csv(data: bytes, nrows: int | None) -> pd.DataFrame:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1251")  # выгрузки из 1С и старого Excel
    try:
        sep = csv.Sniffer().sniff(text[:4096], delimiters=";,\t").delimiter
    except csv.Error:
        sep = ";"
    return pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False, nrows=nrows)


def read_table(data: bytes, filename: str, nrows: int | None = None) -> pd.DataFrame:
    """Все значения — строки; индекс — номер строки в файле (заголовок — строка 1).

    Полностью пустые строки данными не считаются и пропускаются.
    """
    ext = _ext(filename)
    _check_archive(data, ext)
    limit = MAX_ROWS + 1 if nrows is None else nrows
    try:
        if ext == ".csv":
            df = _read_csv(data, limit)
        else:
            df = pd.read_excel(
                io.BytesIO(data),
                engine=_ENGINES[ext],
                dtype=str,
                keep_default_na=False,
                nrows=limit,
            )
    except (ValueError, OSError, KeyError) as e:
        raise TableReadError(f"Не удалось прочитать таблицу: {e}") from e
    if len(df) > MAX_ROWS or len(df.columns) > MAX_COLS or df.size > MAX_CELLS:
        raise TableReadError(_TOO_BIG)
    df.columns = [str(c).strip() for c in df.columns]
    if any(c.startswith("Unnamed:") or not c for c in df.columns):
        raise TableReadError("В первой строке таблицы должны быть заголовки всех колонок")
    df = df.fillna("").astype(str)
    df.index = df.index + FIRST_DATA_ROW
    return df[df.apply(lambda r: any(v.strip() for v in r), axis=1)] if len(df) else df


def read_columns(data: bytes, filename: str) -> list[str]:
    return list(read_table(data, filename, nrows=0).columns)


def _cell_value(value: str, numeric: bool) -> str | float:
    if numeric and value:
        return float(Decimal(value))
    return value


def write_result(result: TransferResult, template: bytes, template_name: str) -> bytes:
    """Данные пишутся в шаблон XLSX под заголовок с сохранением оформления;
    для шаблонов других форматов создаётся новый XLSX с теми же заголовками."""
    columns = list(result.data.columns)
    styles: dict[int, dict[str, object]] = {}
    if _ext(template_name) == ".xlsx":
        wb = load_workbook(io.BytesIO(template))
        ws = _sheet(wb)
        header = {str(c.value).strip(): c.column for c in ws[1] if c.value is not None}
        # Оформление первой строки данных шаблона переносится на все строки.
        styles = {col: _style(ws.cell(FIRST_DATA_ROW, col)) for col in header.values()}
        if ws.max_row >= FIRST_DATA_ROW:  # примеры строк в шаблоне заменяются данными
            ws.delete_rows(FIRST_DATA_ROW, ws.max_row)
    else:
        wb = Workbook()
        ws = _sheet(wb)
        ws.append(columns)
        header = {c: i for i, c in enumerate(columns, start=1)}
    for offset, record in enumerate(result.data.itertuples(index=False)):
        for name, value in zip(columns, record, strict=True):
            cell = ws.cell(FIRST_DATA_ROW + offset, header[name])
            cell.value = _cell_value(str(value), name in result.numeric_columns)
            for attr, value in styles.get(header[name], {}).items():
                setattr(cell, attr, copy(value))
    return _save(wb)


def write_report(result: TransferResult, source_columns: list[str]) -> bytes:
    """Сводка и все не перенесённые строки с причиной и исходными значениями."""
    wb = Workbook()
    summary = _sheet(wb)
    summary.title = "Сводка"
    labels = {
        "rows_in": "Строк в источнике",
        "rows_out": "Перенесено",
        "rows_filtered": "Отфильтровано правилами",
        "rows_rejected": "Отклонено с ошибками",
        "rows_written": "Строк в результате (после группировки)",
    }
    for key, value in result.summary().items():
        summary.append([labels[key], value])
    summary.append([])
    summary.append(["Перенесено + отфильтровано + отклонено = строк в источнике"])
    summary.column_dimensions["A"].width = 45

    errors = wb.create_sheet("Не перенесено")
    errors.append(["Строка источника", "Статус", "Причина", *source_columns])
    for cell in errors[1]:
        cell.font = Font(bold=True)
    for issue in result.issues:
        errors.append(
            [
                issue.row,
                issue.status,
                issue.reason,
                *(issue.values.get(c, "") for c in source_columns),
            ]
        )
    errors.column_dimensions["C"].width = 60
    return _save(wb)


def _style(cell: Cell | MergedCell) -> dict[str, object]:
    if isinstance(cell, MergedCell) or not cell.has_style:
        return {}
    attrs = ("font", "border", "fill", "number_format", "alignment", "protection")
    return {a: getattr(cell, a) for a in attrs}


def header_only_template(data: bytes, filename: str) -> bytes:
    """Копия шаблона только с заголовком: так сохранённый маппинг не хранит ПДн."""
    wb = Workbook()
    ws = _sheet(wb)
    if _ext(filename) != ".xlsx":
        ws.append(read_columns(data, filename))
        return _save(wb)
    # Книга собирается заново: из оригинала берутся только значения заголовка и
    # оформление. Удаление строк оставляло ПДн в других листах, списках проверки,
    # колонтитулах, свойствах документа и именованных диапазонах.
    _check_archive(data, ".xlsx")
    src = _sheet(load_workbook(io.BytesIO(data)))
    for cell in src[1]:
        if isinstance(cell, MergedCell) or cell.value is None:
            continue
        new = ws.cell(1, cell.column, str(cell.value))
        for attr, value in _style(cell).items():
            setattr(new, attr, copy(value))
    for key, dim in src.column_dimensions.items():
        ws.column_dimensions[key].width = dim.width
    return _save(wb)


def _sheet(wb: Workbook) -> Worksheet:
    ws = wb.active
    if not isinstance(ws, Worksheet):
        raise TableReadError("Первый лист книги — не таблица")
    return ws


def _save(wb: Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
