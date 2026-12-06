"""Актуализация ИИ: сравнение по словам, отбор правок модели, DOCX с исправлениями."""

import io
import json

import httpx
from docx import Document
from docx.oxml.ns import qn
from gosdoc.core.config import Settings
from gosdoc.core.llm import LLMClient
from gosdoc.docs_check.revise import Issue, diff_words, revise_document, tracked_docx

TEXT = "Обращение рассматривается в течение 60 дней со дня его регистрации."
ISSUE = Issue(7, TEXT, "Срок рассмотрения указан неверно", "ст. 12 ч. 1", "в течение 30 дней", "")


def model(answer: dict[str, object]) -> LLMClient:
    def handler(request: httpx.Request) -> httpx.Response:
        content = json.dumps(answer, ensure_ascii=False)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return LLMClient(Settings(llm_model="m"), transport=httpx.MockTransport(handler))


def test_diff_words_marks_only_changed_words() -> None:
    ops = diff_words(TEXT, TEXT.replace("60", "30"))
    assert [o for o in ops if o["op"] != "equal"] == [
        {"op": "delete", "text": "60"},
        {"op": "insert", "text": "30"},
    ]
    assert "".join(o["text"] for o in ops if o["op"] != "delete") == TEXT.replace("60", "30")


def test_revision_accepted_only_with_reference_to_issue() -> None:
    fixed = {"text": TEXT.replace("60", "30"), "changes": [{"issue": 1, "explanation": "срок"}]}
    (item,) = revise_document(model(fixed), ["Шапка", TEXT], [ISSUE])["items"]
    assert item["paragraph"] == 1 and item["revised"].endswith("30 дней со дня его регистрации.")
    assert item["changes"] == [
        {
            "finding_id": 7,
            "explanation": "срок",
            "norm": "ст. 12 ч. 1",
            "quote": "в течение 30 дней",
        }
    ]
    for bad in (
        {"text": TEXT.replace("60", "30"), "changes": []},  # без обоснования
        {"text": TEXT.replace("60", "30"), "changes": [{"issue": 5}]},  # нет такого замечания
        {"text": TEXT * 3, "changes": [{"issue": 1}]},  # абзац втрое длиннее
        # Та же длина, другие слова: переписано, а не исправлено.
        {
            "text": "Заявление гражданина изучается комиссией за шесть недель с даты подачи.",
            "changes": [{"issue": 1}],
        },
        {"text": TEXT, "changes": [{"issue": 1}]},  # без изменений
    ):
        result = revise_document(model(bad), [TEXT], [ISSUE])
        assert result["items"] == [] and result["dropped"] == 1, bad


def item(new: str) -> dict[str, object]:
    return {
        "original": TEXT,
        "revised": new,
        "diff": diff_words(TEXT, new),
        "changes": [{"explanation": "срок", "norm": "ст. 12 ч. 1"}],
    }


def source(*paragraphs: str, bold_word: bool = False) -> bytes:
    src = Document()
    src.add_paragraph("ПОРЯДОК")
    for text in paragraphs:
        p = src.add_paragraph(text)
        if bold_word:
            p.add_run("").bold = True  # другое оформление фрагмента
    buf = io.BytesIO()
    src.save(buf)
    return buf.getvalue()


def rejected(doc_bytes: bytes) -> str:
    """Текст после «Отклонить все» в Word: без вставок, удалённое возвращено."""
    doc = Document(io.BytesIO(doc_bytes))
    p = doc.paragraphs[1]._p
    for ins in p.findall(".//" + qn("w:ins")):
        p.remove(ins)
    return "".join(t.text or "" for t in p.iter(qn("w:t"), qn("w:delText")))


def test_tracked_docx_has_insertions_and_deletions() -> None:
    data = tracked_docx(source(TEXT), "п.docx", [], [item(TEXT.replace("60", "30"))])
    doc = Document(io.BytesIO(data))
    xml = doc.paragraphs[1]._p.xml
    assert "<w:del " in xml and '<w:delText xml:space="preserve">60</w:delText>' in xml
    assert "<w:ins " in xml and ">30</w:t>" in xml
    assert doc.paragraphs[0].text == "ПОРЯДОК"
    assert [c.text for c in doc.comments] == ["Актуализация ИИ: срок (ст. 12 ч. 1)"]
    assert rejected(data) == TEXT  # отклонение правок возвращает исходный абзац


def test_whole_paragraph_replacement_keeps_comment() -> None:
    new = "Письменное обращение рассматривается в течение 30 дней со дня регистрации."
    data = tracked_docx(source(TEXT), "п.docx", [], [item(new)])
    doc = Document(io.BytesIO(data))
    assert len(doc.comments) == 1 and rejected(data) == TEXT


def test_mixed_format_paragraph_gets_proposal_in_comment_only() -> None:
    original = source(TEXT, bold_word=True)
    data = tracked_docx(original, "п.docx", [], [item(TEXT.replace("60", "30"))])
    doc = Document(io.BytesIO(data))
    xml = doc.paragraphs[1]._p.xml
    assert "<w:ins " not in xml and "<w:del " not in xml and doc.paragraphs[1].text == TEXT
    (comment,) = doc.comments
    assert comment.text.startswith("Актуализация ИИ: Предлагаемая редакция: Обращение")
