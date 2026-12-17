"""Модуль РЦК без базы: формы, проверка фактов, источники, чек-лист, DOCX."""

import io
import json
from datetime import date

import httpx
import pytest
from docx import Document
from gosdoc.core.config import Settings
from gosdoc.core.llm import LLMClient
from gosdoc.rck.checks import Line, resolve_fields, review, unconfirmed_facts
from gosdoc.rck.models import RckDocument, RckProject
from gosdoc.rck.registry import Form, forms
from gosdoc.rck.render import gaps, recommendations, render_document
from gosdoc.rck.service import Material, check_items, confirmed_sources, draft
from pydantic import ValidationError

KNOWN = "Иванов Иван Иванович, директор; начало 17.12.2026; выработка 1 200 шт., брак 12,5 %"


def project() -> RckProject:
    return RckProject(
        name="Оптимизация сборки",
        enterprise="ООО «Завод»",
        flow="Сборка узла А",
        data={
            "started_on": "2026-12-01",
            "head_position": "Директор",
            "head_name": "И.И. Иванов",
            "pm_position": "Руководитель проекта",
            "pm_name": "П.П. Петров",
            "team": ["Иванов И.И., директор"],
        },
    )


def document(**kw: object) -> RckDocument:
    return RckDocument(
        **{"type": "start_act", "number": "1", "date": date(2026, 12, 17), "fields": {}, **kw}
    )


def model(answer: object) -> LLMClient:
    content = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    body = {"choices": [{"message": {"content": content}}]}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    return LLMClient(Settings(), transport=transport)


def test_six_forms_are_valid_and_marked_unverified() -> None:
    assert set(forms()) == {
        "start_act",
        "order_responsible",
        "order_infocenter",
        "protocol_flow",
        "protocol_meeting",
        "protocol_walk",
    }
    # Методики не получены: ссылаться на их пункты формы пока не могут.
    assert all(f.source is None for f in forms().values())
    assert all(i.source is None for f in forms().values() for i in f.checklist)


def test_form_with_unknown_layout_key_is_rejected() -> None:
    raw = forms()["start_act"].model_dump(by_alias=True)
    with pytest.raises(ValidationError, match="layout"):
        Form.model_validate({**raw, "layout": [*raw["layout"], "нет такого"]})


@pytest.mark.parametrize(
    ("text", "fragments"),
    [
        ("Назначить Иванова И.И. с 17 декабря 2026 г., выработка 1200 шт., брак 12.5 %", []),
        ("Внедрить 5С на 1-й линии в 2026 году", []),
        ("Действовать согласно МР-99-2020", ["МР-99-2020"]),
        ("Рост 10-15 % за 2027-2028 годы", ["10", "15", "2027", "2028"]),
        ("Экономия 15млн, срок 2027-03-01", ["01.03.2027", "15"]),
        ("Документ проводит РЦК. Провести разметку узла А. Обучить группу", []),
        ("Назначить Иванова И.И. Провести обучение", []),
        ("Поручить Иванову Ивану Ивановичу", []),
        ("Назначить Иванова А.С.", ["Иванова А.С."]),
        ("Брак 012,5 %, начало 17.12.2026", []),  # ведущий ноль не меняет число
        ("Срок до 01.02.2027", ["01.02.2027"]),
        ("Рост на 15 %", ["15"]),
        ("Ответственный П.П. Сидоров", ["Ответственный П.П. Сидоров"]),
        ("Поручить Кузнецову Петру Ильичу", ["Кузнецову Петру Ильичу"]),
        ("Срок [уточнить: до 01.02.2027]", []),
    ],
)
def test_invented_facts_are_flagged(text: str, fragments: list[str]) -> None:
    assert [f["fragment"] for f in unconfirmed_facts([text], KNOWN)] == fragments


def test_only_sources_with_exact_quote_are_kept() -> None:
    materials = [
        Material("methodical", "МР-43-2026, п. 4.2", "Акт подписывает руководитель предприятия.")
    ]
    raw = [
        {"n": 1, "quote": "Акт подписывает руководитель предприятия"},
        {"n": 1, "quote": "Акт подписывает министр экономического развития"},
        {"n": 7, "quote": "Акт подписывает руководитель предприятия"},
        {"n": 0, "quote": "Акт подписывает руководитель предприятия"},
        "мусор",
    ]
    sources, dropped = confirmed_sources(raw, materials)
    assert [s["norm"] for s in sources] == ["МР-43-2026, п. 4.2"]
    assert dropped == 4


def test_draft_falls_back_to_skeleton() -> None:
    form = forms()["start_act"]
    body, meta = draft(model("не JSON"), form, {}, "", [])
    assert body == form.skeleton() and meta["fallback"] == ["basis", "works"]
    body, meta = draft(model({"blocks": {"basis": "Текст.", "чужой": ["x"]}}), form, {}, "", [])
    assert body["basis"] == ["Текст."] and "чужой" not in body
    assert meta["fallback"] == ["works"]


def test_yes_without_quote_is_not_accepted() -> None:
    form = forms()["start_act"]
    text = [
        Line("label", "Основание:"),
        Line("text", "Заключено соглашение между предприятием и РЦК."),
        Line("label", "Планируемые мероприятия:"),
        Line("item", "1. [уточнить: перечень мероприятий]"),
    ]
    ok = check_items(
        model({"result": "yes", "quote": "соглашение между предприятием"}), form, text, 9000
    )
    assert {i["result"] for i in ok} == {"yes"}
    for quote in (
        "такой цитаты в тексте нет",
        "Планируемые мероприятия:",  # подпись незаполненного раздела
        "[уточнить: перечень мероприятий]",
    ):
        fake = check_items(model({"result": "yes", "quote": quote}), form, text, 9000)
        assert {i["result"] for i in fake} == {"unconfirmed"}
    assert {i["result"] for i in check_items(model("сбой"), form, text, 9000)} == {"unclear"}


def test_review_reports_gaps() -> None:
    form, p = forms()["start_act"], project()
    body = {"basis": ["Начаты мероприятия."], "works": ["Картирование потока."]}
    assert not review(form, p, document(), body).blocking
    r = review(form, p, document(number="", date=None), {"basis": ["[уточнить: основание]"]})
    assert r.missing == ["Номер", "Дата", "Планируемые мероприятия"]
    assert r.placeholders == ["[уточнить: основание]"]
    for f in forms().values():  # пустые разделы названы по-русски, а не служебным ключом
        names = review(f, p, document(type="x"), {}).missing
        assert names and not any(n.isascii() for n in names), names
    early = review(form, p, document(date=date(2026, 11, 1)), body)
    assert {x["id"]: x["ok"] for x in early.rules}["dates"] is False


def test_unchecked_items_are_reported() -> None:
    form, p = forms()["start_act"], project()
    r = review(form, p, document(), {"basis": ["Основание."], "works": ["Картирование."]})
    assert any("не все пункты проверены" in x for x in recommendations(form, r, {}))
    assert sum("Не проверено по чек-листу" in x for x in gaps(form, r, {})) == len(form.checklist)
    done = {"items": [{"id": i.id, "result": "yes", "comment": ""} for i in form.checklist]}
    assert recommendations(form, r, done) == []


def test_document_docx_contains_fields_blocks_and_signers() -> None:
    form, p, doc = forms()["start_act"], project(), document()
    body = {"basis": ["Начаты мероприятия."], "works": ["Картирование потока."]}
    data = render_document(form, p, doc, resolve_fields(form, p, doc.fields), body)
    docx = Document(io.BytesIO(data))
    text = "\n".join(x.text for x in docx.paragraphs)
    assert "17.12.2026 № 1" in text and "Дата начала мероприятий: 01.12.2026" in text
    assert "1. Картирование потока." in text
    cells = [c.text for t in docx.tables for row in t.rows for c in row.cells]
    assert cells == ["Директор", "И.И. Иванов", "Руководитель проекта", "П.П. Петров"]
