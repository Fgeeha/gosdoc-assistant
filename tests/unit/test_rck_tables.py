"""Таблицы и расчёты форм РЦК, файлы XLSX и PPTX."""

import io
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from docx import Document
from gosdoc.rck import calc
from gosdoc.rck.checks import compose, review
from gosdoc.rck.models import RckDocument, RckProject
from gosdoc.rck.registry import Form, FormField, forms
from gosdoc.rck.render import render_document
from gosdoc.rck.service import _facts
from gosdoc.rck.tidy import tidy_field
from gosdoc.rck.values import input_error, resolve_fields
from openpyxl import load_workbook
from pptx import Presentation
from pydantic import ValidationError

STEP = {"people": "1", "setup": "5", "stock": "20", "wait": "30"}
VSM: dict[str, Any] = {
    "demand": "240",
    "fund": "440",
    "supplier": "ООО «Металл»",
    "customer": "АО «Сборка»",
    "steps": [
        {**STEP, "area": "Заготовка", "name": "Резка", "ct": "45"},
        {**STEP, "area": "Заготовка", "name": "Гибка", "ct": "75"},
        {**STEP, "area": "Сборка", "name": "Сборка", "ct": "120", "note": "Дольше такта"},
    ],
}


def project() -> RckProject:
    data = {"head_position": "Директор", "head_name": "И.И. Иванов", "pm_name": "П.П. Петров"}
    data["pm_position"] = "Руководитель проекта"
    return RckProject(name="Проект", enterprise="ООО «Завод»", flow="Сборка", data=data)


def example(form: Form) -> dict[str, Any]:
    """Заполнить все поля формы: число — «2», таблица — две строки."""

    def value(f: FormField) -> Any:
        if f.type == "table":
            cells = {c.key: "2" if c.type == "number" else "Текст" for c in f.columns}
            return [cells, cells]
        return {"number": "2", "date": "2026-12-01", "list": ["Пункт"], "choice": "1"}.get(
            f.type, "Текст"
        )

    return {f.key: value(f) for f in form.fields}


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("(a - b) / b * 100", Decimal(50)),
        ("a / zero", None),  # деление на ноль
        ("a + lost", None),  # данных нет
        ("sum(t.x) - min(t.x)", Decimal(5)),
        ("sum(t.gap)", None),  # неполная сумма — не итог
        ("positive(a) - positive(b)", Decimal(1)),
        ("positive(zero)", None),
        ("sum(t.empty)", None),
    ],
)
def test_formula(formula: str, expected: Decimal | None) -> None:
    known = {"a": Decimal(3), "b": Decimal(2), "zero": Decimal(0), "lost": None}
    columns = {
        "t.x": [Decimal(5), Decimal(1)],
        "t.gap": [Decimal(5), None],
        "t.empty": [None],
    }
    assert calc.evaluate(formula, known, columns) == expected


@pytest.mark.parametrize(
    "formula", ["__import__('os')", "a.b", "a ** 9", "sum(a)", "a if b else 1"]
)
def test_formula_is_arithmetic_only(formula: str) -> None:
    with pytest.raises(ValueError):
        calc.names(formula)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("1 200,5", "1\u00a0200,5"), ("-3", "-3"), ("2,445", "2,45"), ("-0,001", "0")],
)
def test_numbers(text: str, expected: str) -> None:
    number = calc.parse_number(text)
    assert number is not None and calc.show_number(number) == expected
    assert calc.parse_number("1e999") is None and calc.parse_number("nan") is None
    big = {"a": Decimal("999999999999")}
    assert calc.evaluate("a * a * a", big, {}) is None


def test_formula_without_data_is_rejected() -> None:
    form = forms()["reserves"].model_dump(by_alias=True)
    form["results"][0]["formula"] = "fund / unknown"
    with pytest.raises(ValidationError, match="нет данных"):
        Form.model_validate(form)


def _moved(form: str, change: Any) -> dict[str, Any]:
    data = forms()[form].model_dump(by_alias=True)
    change(data)
    return data


@pytest.mark.parametrize(
    ("form", "change", "error"),
    [
        (
            "reserves",
            lambda d: d["layout"].insert(0, d["layout"].pop(d["layout"].index("results"))),
            "раньше",
        ),
        ("reserves", lambda d: d["layout"].remove("fund"), "раньше"),
        (
            "reserves",
            lambda d: d["fields"][-1]["columns"][-1].update(formula="sum(steps.ct)"),
            "только в results",
        ),
        ("reserves", lambda d: d["results"][0].update(formula="rank(fund)"), "только в колонке"),
        ("kickoff_deck", lambda d: d["layout"].append("results"), "не выводит results"),
    ],
)
def test_form_that_cannot_render_is_rejected(form: str, change: Any, error: str) -> None:
    """Ошибка в описании формы видна при загрузке, а не ответом 500 при скачивании."""
    with pytest.raises(ValidationError, match=error):
        Form.model_validate(_moved(form, change))


def test_matrix_ranks_flows() -> None:
    weights = dict.fromkeys(("w_share", "w_demand", "w_potential", "w_spread", "w_ready"), "20")
    rows = [
        {"name": n, **dict.fromkeys(("share", "demand", "potential", "spread", "ready"), v)}
        for n, v in (("А", "3"), ("Б", "5"))
    ]
    values = resolve_fields(forms()["flow_matrix"], project(), {**weights, "flows": rows})
    assert [(r["score"], r["place"]) for r in values["flows"]] == [("3", "2"), ("5", "1")]  # type: ignore[index]
    assert values["weights"] == "100"


def test_stream_map_numbers_and_slides() -> None:
    form = forms()["vsm_current"]
    values = resolve_fields(form, project(), VSM)
    assert {k: values[k] for k in ("takt", "work", "lead", "wip")} == {
        "takt": "110",
        "work": "4",
        "lead": "94",
        "wip": "60",
    }
    doc = RckDocument(type="vsm_current", number="", date=date(2026, 12, 17), fields=VSM)
    body = {"summary": ["Сборка дольше такта: 120 с против 110 с."]}
    checked = review(form, project(), doc, body)
    assert not checked.blocking and checked.facts == []  # расчётный такт — известное число
    slides = Presentation(io.BytesIO(render_document(form, project(), doc, values, body))).slides
    titles = [s.shapes.title.text_frame.text for s in slides]
    assert titles[1].startswith("Укрупнённая") and titles[2].startswith("Детализированная")
    shown = "\n".join(x.text_frame.text for x in slides[1].shapes if x.has_text_frame)
    assert "Тц 120 с" in shown and "Операций 2" in shown  # заготовка: 45 + 75


def test_review_names_empty_cells() -> None:
    form = forms()["vsm_current"]
    steps = [VSM["steps"][0], {**VSM["steps"][1], "ct": ""}]
    doc = RckDocument(type="x", number="", date=date(2026, 12, 17), fields={**VSM, "steps": steps})
    missing = review(form, project(), doc, {"summary": ["Текст"]}).missing
    assert missing == ["Операции по порядку — Время цикла, с (строки 2)"]


def test_table_input() -> None:
    form = forms()["vsm_current"]
    steps = next(f for f in form.fields if f.key == "steps")
    assert "не число" in (input_error(steps, [{"ct": "много"}]) or "")
    assert "неизвестные колонки" in (input_error(steps, [{"x": "1"}]) or "")
    assert input_error(steps, "текст") == "неверный тип"
    people = forms()["attendance"].fields[4]
    rows = [{"name": "иванов иван", "position": "слесарь", "sign": "x"}, {"name": " "}]
    assert tidy_field(people, rows) == [{"name": "Иванов Иван", "position": "Слесарь"}]


@pytest.mark.parametrize("kind", list(forms()))
def test_every_form_renders(kind: str) -> None:
    form = forms()[kind]
    fields = example(form)
    doc = RckDocument(type=kind, number="1", date=date(2026, 12, 17), fields=fields)
    body = {b.key: ["Вывод по форме."] for b in form.blocks}
    values = resolve_fields(form, project(), fields)
    assert not review(form, project(), doc, body).blocking
    assert not any("[уточнить" in line.text for line in compose(form, doc, values, body))
    data = io.BytesIO(render_document(form, project(), doc, values, body))
    if form.extension() == "xlsx":
        load_workbook(data)
    elif form.extension() == "pptx":
        assert len(Presentation(data).slides) > 2
    else:
        tables = [f for f in form.fields if f.type == "table"]
        assert len(Document(data).tables) == len(tables) + len(form.signers)
    # Пустой документ тоже собирается: его скачивают, чтобы посмотреть форму.
    empty = resolve_fields(form, project(), {})
    render_document(form, project(), doc, empty, form.skeleton())


def test_long_text_stays_on_slides_and_sheet() -> None:
    form = forms()["cycle_deck"]
    fields = example(form)
    long = "Подробное описание проблемы. " * 60
    fields["actions"] = [{"problem": long, "action": "5С", "person": "Иванов И.И.", "result": "Да"}]
    doc = RckDocument(type="x", number="", date=None, fields=fields)
    body = {"summary": [long * 2], "lessons": ["Вывод"]}
    values = resolve_fields(form, project(), fields)
    deck = Presentation(io.BytesIO(render_document(form, project(), doc, values, body)))
    for slide in deck.slides:
        for shape in slide.shapes:
            if shape.has_table:
                bottom = shape.top + sum(r.height for r in shape.table.rows)
                assert bottom <= deck.slide_height
    titles = [s.shapes.title.text_frame.text for s in deck.slides]
    assert "Задачи цикла (продолжение)" in titles and "Что сделано (продолжение)" in titles

    form = forms()["project_numbers"]
    text = "\n".join(["Строка"] * 12)
    values = resolve_fields(form, project(), example(form))
    data = render_document(form, project(), doc, values, {"summary": [text, "я" * 9000]})
    ws = load_workbook(io.BytesIO(data)).active
    heights = [d.height for d in ws.row_dimensions.values() if d.height]  # type: ignore[union-attr]
    assert max(heights) <= 409 and any(180 < h < 200 for h in heights)


def test_facts_keep_results_for_long_tables() -> None:
    form = forms()["vsm_current"]
    fields = {**VSM, "steps": VSM["steps"] * 30}
    text = _facts(form, resolve_fields(form, project(), fields), 3000)
    assert "Время протекания процесса, мин (расчёт)" in text and "из 90)" in text
    assert len(text) < 3600


def test_xlsx_keeps_formulas_but_not_from_user() -> None:
    form = forms()["economic_effect"]
    fields = example(form)
    fields["savings"][0] = {**fields["savings"][0], "name": "=1+1", "before": "1 200,5"}
    doc = RckDocument(type="x", number="", date=None, fields=fields)
    body = {"summary": ["=2+2"]}
    values = resolve_fields(form, project(), fields)
    ws = load_workbook(io.BytesIO(render_document(form, project(), doc, values, body))).active
    cells = [c for row in ws.iter_rows() for c in row if c.value is not None]  # type: ignore[union-attr]
    formulas = [str(c.value) for c in cells if c.data_type == "f"]
    assert any("SUM(" in f for f in formulas) and not any(
        "1+1" in f or "2+2" in f for f in formulas
    )
    assert 1200.5 in [c.value for c in cells]
