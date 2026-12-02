"""Извлечение текста из документов: DOCX, ODT, PDF (с OCR для сканов), HTML, TXT.

Абзацы возвращаются списком: проверка документов привязывает замечания к ним.
OCR (Tesseract, rus) есть только в образе воркера: в API для сканов — ошибка.
"""

import io
import re
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path, PurePath
from typing import Any, ClassVar

import pdfplumber
from docx import Document

FORMATS = (".docx", ".odt", ".pdf", ".html", ".htm", ".txt")
OCR_DPI = 300
# Пределы после распаковки: лимит загрузки (50 МБ) считает только сжатые байты,
# а документ в несколько КБ разворачивается в сотни МБ в общем процессе.
MAX_UNPACKED = 64 * 1024 * 1024
MAX_PDF_PAGES = 1000
OCR_MAX_PAGES = 300
OCR_MAX_PIXELS = 40_000_000  # примерно A3 при 300 dpi


class TextExtractionError(ValueError):
    pass


_TOO_BIG = "Документ слишком большой после распаковки"


def _check_zip(data: bytes) -> None:
    """DOCX/ODT — ZIP: суммарный объявленный размер частей не больше MAX_UNPACKED.

    zipfile не отдаёт больше объявленного file_size, так что проверки хватает.
    """
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise TextExtractionError(_TOO_BIG)


def _decoded_size(stream: Any, budget: int) -> int:
    """Размер потока после всей цепочки фильтров; больше budget — ошибка, без полной распаковки."""
    from pdfminer import pdftypes as t
    from pdfminer.ascii85 import ascii85decode, asciihexdecode

    images = (
        t.LITERALS_DCT_DECODE
        + t.LITERALS_JPX_DECODE
        + t.LITERALS_CCITTFAX_DECODE
        + t.LITERALS_JBIG2_DECODE
    )
    buf = stream.get_rawdata() or b""
    for f, _ in stream.get_filters():
        if f in t.LITERALS_FLATE_DECODE:
            try:
                buf = zlib.decompressobj().decompress(buf, budget + 1)
            except zlib.error:
                break  # битый поток pdfminer отвергнет или пропустит сам
        elif f in t.LITERALS_ASCIIHEX_DECODE:
            buf = asciihexdecode(buf)  # результат короче входа
        elif f in t.LITERALS_ASCII85_DECODE:
            buf = ascii85decode(buf)
        elif f in images:
            break  # картинки pdfminer при извлечении текста не распаковывает
        else:  # LZW, RunLength и прочие раздувают поток без предела
            raise TextExtractionError("PDF с неподдерживаемым сжатием потоков")
        if len(buf) > budget:
            raise TextExtractionError(_TOO_BIG)
    return len(buf)


def _in_object_stream(xref: Any, objid: int) -> bool | None:
    try:
        return xref.get_pos(objid)[0] is not None
    except (KeyError, TypeError):
        return None


def _check_pdf_streams(data: bytes) -> None:
    """Распаковывает потоки PDF с общим бюджетом MAX_UNPACKED до разбора pdfminer.

    pdfminer декодирует поток целиком, в том числе цепочку [/FlateDecode /FlateDecode];
    здесь та же распаковка, но с остановкой на превышении. Картинки не считаются (их
    ограничивает OCR), кроме потоков, которые страницы используют как содержимое:
    /Subtype /Image на таком потоке ничего не меняет для pdfminer.
    """
    from pdfminer.pdfdocument import PDFDocument
    from pdfminer.pdfpage import PDFPage
    from pdfminer.pdfparser import PDFParser
    from pdfminer.pdftypes import PDFStream
    from pdfminer.psparser import LIT

    doc = PDFDocument(PDFParser(io.BytesIO(data)))
    budget = MAX_UNPACKED
    images: list[PDFStream] = []
    # Потоки бывают только прямыми объектами; объекты внутри ObjStm не трогаем,
    # иначе pdfminer распакует сам ObjStm до проверки.
    direct = {
        objid
        for xref in doc.xrefs
        for objid in xref.get_objids()
        if _in_object_stream(xref, objid) is False
    }
    for objid in sorted(direct):
        try:
            obj = doc.getobj(objid)
        except Exception:  # noqa: S112 — битый объект разберёт (или отвергнет) сам парсер
            continue
        if not isinstance(obj, PDFStream):
            continue
        if obj.get("Subtype") is LIT("Image"):
            images.append(obj)
            continue
        budget -= _decoded_size(obj, budget)
    contents = {
        s.objid
        for page in PDFPage.create_pages(doc)
        for s in page.contents
        if isinstance(s, PDFStream)
    }
    for obj in images:
        if obj.objid in contents:
            budget -= _decoded_size(obj, budget)


class _HtmlText(HTMLParser):
    _BLOCK: ClassVar[set[str]] = {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "section",
        "article",
    }
    _SKIP: ClassVar[set[str]] = {"script", "style", "head"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self.skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self.skip:
            self.skip -= 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1251")


def _docx(data: bytes) -> list[str]:
    doc = Document(io.BytesIO(data))
    cells = [c.text for t in doc.tables for row in t.rows for c in row.cells]
    return [p.text for p in doc.paragraphs] + cells


def _odt(data: bytes) -> list[str]:
    from odf import teletype
    from odf import text as odf_text
    from odf.opendocument import load

    doc = load(io.BytesIO(data))
    return [teletype.extractText(p) for p in doc.getElementsByType(odf_text.P)]


def _ocr(data: bytes) -> list[str]:
    if shutil.which("tesseract") is None:
        raise TextExtractionError(
            "PDF без текстового слоя (скан): распознавание доступно в фоновой проверке"
        )
    import pypdfium2 as pdfium

    lines: list[str] = []
    pdf = pdfium.PdfDocument(data)
    if len(pdf) > OCR_MAX_PAGES:
        raise TextExtractionError(f"Скан длиннее {OCR_MAX_PAGES} страниц")
    scale = OCR_DPI / 72
    with tempfile.TemporaryDirectory() as tmp:
        for i, page in enumerate(pdf):
            w, h = page.get_size()
            if w * scale * h * scale > OCR_MAX_PIXELS:  # размер страницы задаёт загрузивший
                raise TextExtractionError("Слишком большой размер страницы скана")
            image = page.render(scale=scale).to_pil()
            path = Path(tmp) / f"p{i}.png"
            image.save(path)
            out = subprocess.run(  # noqa: S603
                ["tesseract", str(path), "stdout", "-l", "rus"],  # noqa: S607
                check=True,
                capture_output=True,
                timeout=300,
            )
            # Tesseract разделяет абзацы пустой строкой; строки внутри абзаца склеиваются,
            # иначе ссылка «части 1 статьи 12 … № 59-ФЗ» рвётся по переносу строки.
            text = out.stdout.decode("utf-8", "replace")
            lines += [
                re.sub(r"-\n(?=[а-яё])", "", block).replace("\n", " ")
                for block in re.split(r"\n\s*\n", text)
            ]
    return lines


def _pdf(data: bytes, ocr: bool) -> list[str]:
    _check_pdf_streams(data)
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if len(pdf.pages) > MAX_PDF_PAGES:
            raise TextExtractionError(f"В документе больше {MAX_PDF_PAGES} страниц")
        lines = [line for page in pdf.pages for line in (page.extract_text() or "").splitlines()]
    if any(line.strip() for line in lines):
        return lines
    if not ocr:
        raise TextExtractionError(
            "В PDF нет текстового слоя (скан) — загрузите DOCX или PDF с текстом"
        )
    return _ocr(data)


def extract_paragraphs(data: bytes, filename: str, ocr: bool = False) -> list[str]:
    """Абзацы документа (пустые убраны). ocr=True — распознавать сканы PDF."""
    ext = PurePath(filename).suffix.lower()
    try:
        if ext == ".docx":
            _check_zip(data)
            raw = _docx(data)
        elif ext == ".odt":
            _check_zip(data)
            raw = _odt(data)
        elif ext == ".pdf":
            raw = _pdf(data, ocr)
        elif ext in (".html", ".htm"):
            parser = _HtmlText()
            parser.feed(_decode(data))
            raw = "".join(parser.parts).split("\n")
        elif ext == ".txt":
            raw = _decode(data).splitlines()
        else:
            raise TextExtractionError(
                f"Формат {ext or 'без расширения'} не поддерживается: {', '.join(FORMATS)}"
            )
    except TextExtractionError:
        raise
    except Exception as e:  # повреждённый файл любого формата
        raise TextExtractionError(f"Не удалось прочитать документ: {type(e).__name__}") from e
    return [re.sub(r"\s+", " ", p).strip() for p in raw if p and p.strip()]


def extract_text(data: bytes, filename: str, ocr: bool = False) -> str:
    return "\n".join(extract_paragraphs(data, filename, ocr))
