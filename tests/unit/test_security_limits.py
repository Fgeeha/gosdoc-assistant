"""Регрессии по аудиту безопасности: песочница бланков, ReDoS маски, пределы распаковки."""

import io
import time
import zipfile
import zlib

import pytest
from docx import Document
from fastapi import HTTPException
from gosdoc.core import text
from gosdoc.core.text import TextExtractionError, extract_paragraphs
from gosdoc.docs_check import api as npa_api
from gosdoc.letters.gost import LetterDoc, blank_variables, render_blank
from gosdoc.letters.service import number_ok, regex_is_safe
from gosdoc.tables import tableio
from gosdoc.tables.tableio import TableReadError, header_only_template, read_table
from jinja2.exceptions import SecurityError
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.datavalidation import DataValidation


def _docx(*paragraphs: str) -> bytes:
    d = Document()
    for p in paragraphs:
        d.add_paragraph(p)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_blank_cannot_reach_python() -> None:
    tpl = _docx("{{ org_name }}", "{{ cycler.__init__.__globals__.os.getpid() }}")
    assert blank_variables(tpl) == {"org_name"}  # проверка при загрузке по-прежнему работает
    with pytest.raises(SecurityError):
        render_blank(tpl, LetterDoc(org_name="Орг"))


def test_blank_renders_context() -> None:
    out = render_blank(_docx("{{ org_name }}"), LetterDoc(org_name="Орг"))
    assert "Орг" in [p.text for p in Document(io.BytesIO(out)).paragraphs]


@pytest.mark.parametrize(
    ("pattern", "safe"),
    [
        (r"^\d{2}-\d{2}/\d+$", True),
        (r".+", True),
        (r"^\d+(-\d+)*$", True),
        (r"^(-?\d+)*$", False),
        (r"^(-.+)*$", False),
        (r"^\d+(/\d+)*$", True),
        (r"^(\d+-)*\d+$", True),
        (r"^(\d{2}-)*\d+$", True),
        (r"^(\d+)+$", False),
        (r"^(a|aa)*$", False),
        (r"^(?:\d*)*x$", False),
    ],
)
def test_regex_is_safe(pattern: str, safe: bool) -> None:
    assert regex_is_safe(pattern) is safe


def test_default_number_mask() -> None:
    assert number_ok("01-15", {}) and number_ok("123", {"outgoing_number_pattern": ""})
    assert not number_ok("01-15/123", {})


def test_number_ok_rejects_unsafe_mask_fast() -> None:
    t = time.perf_counter()
    assert not number_ok("1" * 40 + "x", {"outgoing_number_pattern": r"^(\d+)+$"})
    assert time.perf_counter() - t < 1


def test_docx_unpacked_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    data = _docx("текст")
    monkeypatch.setattr(text, "MAX_UNPACKED", 1024)
    with pytest.raises(TextExtractionError, match="распаковки"):
        extract_paragraphs(data, "a.docx")


def _pdf_with_stream(content: bytes, filters: int) -> bytes:
    """Одностраничный PDF; поток страницы сжат filters раз (цепочка FlateDecode)."""
    stream = content
    for _ in range(filters):
        stream = zlib.compress(stream, 9)
    flt = "[" + " ".join(["/FlateDecode"] * filters) + "]"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> >>",
        f"<< /Length {len(stream)} /Filter {flt} >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


@pytest.mark.parametrize(
    ("filters", "extra"),
    [
        ("[/ASCIIHexDecode /FlateDecode]", b""),  # не-Flate фильтр первым в цепочке
        ("[/FlateDecode]", b" /Subtype /Image"),  # поток содержимого, помеченный картинкой
    ],
)
def test_pdf_limit_bypasses(monkeypatch: pytest.MonkeyPatch, filters: str, extra: bytes) -> None:
    raw = zlib.compress(b"BT (x) Tj ET\n" + b" " * 200_000, 9)
    if filters.startswith("[/ASCIIHex"):
        raw = raw.hex().encode() + b">"
    pdf = _pdf_with_stream(b"", filters=0)
    old = b"<< /Length 0 /Filter [] >>\nstream\n\nendstream"
    new = f"<< /Length {len(raw)} /Filter {filters}".encode() + extra + b" >>\nstream\n" + raw
    pdf = _pdf_rebuild(pdf.replace(old, new + b"\nendstream"))
    monkeypatch.setattr(text, "MAX_UNPACKED", 100_000)
    with pytest.raises(TextExtractionError, match="распаковки"):
        extract_paragraphs(pdf, "act.pdf")


def test_pdf_lzw_rejected() -> None:
    pdf = _pdf_with_stream(b"", filters=0)
    old = b"<< /Length 0 /Filter [] >>\nstream\n\nendstream"
    pdf = _pdf_rebuild(
        pdf.replace(old, b"<< /Length 2 /Filter /LZWDecode >>\nstream\n\x80\x00\nendstream")
    )
    with pytest.raises(TextExtractionError, match="сжатием"):
        extract_paragraphs(pdf, "act.pdf")


def _pdf_rebuild(pdf: bytes) -> bytes:
    """Пересчитывает xref после правки тела объекта."""
    body = pdf[: pdf.index(b"xref\n")]
    offsets = [body.index(f"\n{i} 0 obj".encode()) + 1 for i in range(1, 5)]
    out = body + b"xref\n0 5\n0000000000 65535 f \n"
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    return out + f"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n{len(body)}\n%%EOF".encode()


def test_pdf_flate_chain_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    content = b"BT /F1 12 Tf 10 100 Td (Federalnyi zakon) Tj ET\n" + b" " * 200_000
    pdf = _pdf_with_stream(content, filters=2)
    assert len(pdf) < 2_000
    monkeypatch.setattr(text, "MAX_UNPACKED", 100_000)
    with pytest.raises(TextExtractionError, match="распаковки"):
        extract_paragraphs(pdf, "act.pdf")
    monkeypatch.setattr(text, "MAX_UNPACKED", 1_000_000)
    assert extract_paragraphs(pdf, "act.pdf") == ["Federalnyi zakon"]


def _ods_content(rows_repeated: int, cols_repeated: int = 1, data_cols: int = 1) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
        ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
        '<office:body><office:spreadsheet><table:table table:name="S">'
        f'<table:table-row><table:table-cell table:number-columns-repeated="{cols_repeated}"'
        ' office:value-type="string"><text:p>h</text:p></table:table-cell></table:table-row>'
        f'<table:table-row table:number-rows-repeated="{rows_repeated}">'
        f'<table:table-cell table:number-columns-repeated="{data_cols}" office:value-type="string">'
        "<text:p>x</text:p></table:table-cell></table:table-row>"
        '<table:table-row table:number-rows-repeated="1048000"><table:table-cell/></table:table-row>'
        "</table:table></office:spreadsheet></office:body></office:document-content>"
    ).encode()


def _ods(rows_repeated: int, cols_repeated: int = 1, content: bytes | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        z.writestr("content.xml", content or _ods_content(rows_repeated, cols_repeated))
        z.writestr(
            "META-INF/manifest.xml",
            '<?xml version="1.0" encoding="UTF-8"?><manifest:manifest '
            'xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">'
            '<manifest:file-entry manifest:full-path="/" '
            'manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
            '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
            "</manifest:manifest>",
        )
    return buf.getvalue()


def test_ods_repeat_limits() -> None:
    assert len(read_table(_ods(3), "t.ods")) == 3  # пустой хвост на миллион строк не мешает
    with pytest.raises(TableReadError, match="велика"):
        read_table(_ods(tableio.MAX_ROWS + 1), "t.ods")
    with pytest.raises(TableReadError, match="велика"):
        read_table(_ods(1, cols_repeated=tableio.MAX_COLS + 1), "t.ods")
    # Ровно MAX_ROWS строк данных — как для CSV/XLSX — допустимо (заголовок не в счёт).
    tableio._check_ods_repeats(io.BytesIO(_ods_content(tableio.MAX_ROWS)))


def test_ods_cells_limit_and_bad_attribute() -> None:
    wide = _ods_content(3000, data_cols=1000)  # 1000 колонок × 3000 строк = 3 млн ячеек
    with pytest.raises(TableReadError, match="велика"):
        tableio._check_ods_repeats(io.BytesIO(wide))
    broken = _ods_content(3).replace(b'number-rows-repeated="3"', b'number-rows-repeated="x"')
    with pytest.raises(TableReadError, match="прочитать"):
        read_table(_ods(3, content=broken), "t.ods")


def test_header_only_template_drops_everything_but_header() -> None:
    wb = Workbook()
    ws = wb.active
    ws.append(["ФИО", "СНИЛС"])
    ws.append(["SECRET_row", "1"])
    dv = DataValidation(type="list", formula1='"SECRET_dv"')
    ws.add_data_validation(dv)
    ws.oddHeader.center.text = "SECRET_header"
    wb.properties.creator = "SECRET_creator"
    hidden = wb.create_sheet("Ref")
    hidden.append(["SECRET_sheet2"])
    hidden.sheet_state = "hidden"
    buf = io.BytesIO()
    wb.save(buf)
    out = header_only_template(buf.getvalue(), "t.xlsx")
    with zipfile.ZipFile(io.BytesIO(out)) as z:
        blob = b"".join(z.read(n) for n in z.namelist())
    assert b"SECRET" not in blob
    book = load_workbook(io.BytesIO(out))
    assert [c.value for c in book.active[1]] == ["ФИО", "СНИЛС"]
    assert len(book.worksheets) == 1


def test_npa_zip_total_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    class S:
        storage_max_file_mb = 1

    monkeypatch.setattr(npa_api, "get_settings", lambda: S())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(3):
            z.writestr(f"a{i}.docx", b"\0" * 600_000)  # каждый меньше предела, вместе — больше
    with pytest.raises(HTTPException) as e:
        npa_api._unpack("pack.zip", buf.getvalue())
    assert e.value.status_code == 413
