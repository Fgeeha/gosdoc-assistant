"""DOCX документа РЦК и заключения к нему.

Документ — чистый текст на бланке формы (DOCX-шаблон docxtpl от администратора) или во
встроенном оформлении. Заключение — отдельный файл по разделу «Формат ответа» ТЗ.
"""

import io
from typing import Any

from docx.document import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm

from gosdoc.letters.gost import (
    add_text,
    fill_cell,
    new_document,
    no_borders,
    render_template,
)
from gosdoc.rck.checks import Review, Value, compose, human
from gosdoc.rck.models import RckDocument, RckDocumentVersion, RckProject
from gosdoc.rck.registry import Form

NOT_VERIFIED = "Форма не сверена с методическими рекомендациями ФЦК."
RESULT_NAMES = {
    "yes": "выполнено",
    "no": "не выполнено",
    "unclear": "не определено",
    "unconfirmed": "не подтверждено",
}
MARKS = {True: "выполнено", False: "не выполнено", None: "не определено"}


def _bytes(d: DocxDocument) -> bytes:
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def template_vars(form: Form) -> set[str]:
    """Переменные, доступные в бланке формы."""
    own = {f.key for f in form.fields} | {b.key for b in form.blocks}
    return own | {"project_name", "number", "date", "title"}


def render_document(
    form: Form,
    project: RckProject,
    doc: RckDocument,
    values: dict[str, Value],
    body: dict[str, Any],
    template: bytes | None = None,
) -> bytes:
    if template is not None:
        context: dict[str, object] = {}
        for f in form.fields:
            value = values.get(f.key, f"[уточнить: {f.label}]")
            # Списочное поле в шаблоне всегда перебирают циклом.
            as_list = [value] if f.type == "list" and isinstance(value, str) else value
            context[f.key] = as_list if isinstance(as_list, list) else human(as_list, f.type)
        context |= {b.key: body.get(b.key, []) for b in form.blocks}
        context |= {
            "project_name": project.name,
            "number": doc.number or "_____",
            "date": f"{doc.date:%d.%m.%Y}" if doc.date else "__________",
            "title": form.title,
        }
        return render_template(template, context)

    d = new_document()
    center, left, justify = (
        WD_ALIGN_PARAGRAPH.CENTER,
        WD_ALIGN_PARAGRAPH.LEFT,
        WD_ALIGN_PARAGRAPH.JUSTIFY,
    )
    for line in compose(form, doc, values, body):
        if line.kind == "heading":
            add_text(d, line.text, align=center, bold=True)
        elif line.kind == "title":
            add_text(d, line.text, align=center, bold=True, space_after=12)
        elif line.kind == "requisite":
            add_text(d, line.text, align=left, space_after=12)
        elif line.kind == "label":
            add_text(d, line.text, align=left, bold=True).paragraph_format.keep_with_next = True
        elif line.kind == "field":
            add_text(d, line.text, align=left, space_after=6)
        else:
            add_text(d, line.text, align=justify, indent=True)
    for signer in form.signers:
        add_text(d, "")
        table = d.add_table(rows=1, cols=2)
        no_borders(table)
        position, name = table.rows[0].cells
        position.width, name.width = Cm(10), Cm(8)
        fill_cell(position, [str(values.get(signer.position, "[уточнить: должность]"))], 14)
        fill_cell(
            name,
            [str(values.get(signer.name, "[уточнить: подпись]"))],
            14,
            align=WD_ALIGN_PARAGRAPH.RIGHT,
        )
    return _bytes(d)


def recommendations(form: Form, review: Review, checks: dict[str, Any]) -> list[str]:
    """Что сделать по каждому пробелу: формулирует код, комментарии модели — как есть."""
    out = [f"Заполните: {label}" for label in review.missing]
    out += [f"Замените пометку {p} сведениями" for p in dict.fromkeys(review.placeholders)]
    out += [
        f"Проверьте по первичным документам: {f['kind']} «{f['fragment']}»" for f in review.facts
    ]
    out += [
        f"Исправьте: {r['text'].lower()}"
        for r in review.rules
        if r["ok"] is False and r["id"] == "dates"
    ]
    texts = {i.id: i.text for i in form.checklist}
    out += [
        f"{texts.get(i['id'], i['id'])}: {i['comment'] or 'проверьте вручную'}"
        for i in checks.get("items", [])
        if i["result"] != "yes"
    ]
    if unchecked(form, checks):
        out.append("Проверьте документ по чек-листу: не все пункты проверены")
    return out


def unchecked(form: Form, checks: dict[str, Any]) -> list[str]:
    """Пункты чек-листа без ответа: после правки текста прежняя проверка не действует."""
    done = {i["id"] for i in checks.get("items", [])}
    return [i.text for i in form.checklist if i.id not in done]


def gaps(form: Form, review: Review, checks: dict[str, Any]) -> list[str]:
    out = [f"Не заполнено: {label}" for label in review.missing]
    out += [f"В тексте осталась пометка {p}" for p in dict.fromkeys(review.placeholders)]
    out += [
        f"Не подтверждено входными данными: {f['kind']} «{f['fragment']}»" for f in review.facts
    ]
    out += [f"Не проверено по чек-листу: {text}" for text in unchecked(form, checks)]
    if form.source is None:
        out.append(NOT_VERIFIED)
    return out


def render_conclusion(
    form: Form,
    project: RckProject,
    doc: RckDocument,
    version: RckDocumentVersion,
    values: dict[str, Value],
    review: Review,
    checks: dict[str, Any],
    loaded: set[str],
    organization: str,
) -> bytes:
    """Заключение по формату ответа ТЗ. loaded — виды материалов, загруженных в базу."""
    d = new_document()

    def section(label: str, lines: list[str]) -> None:
        add_text(d, label, 12, bold=True).paragraph_format.keep_with_next = True
        for text in lines:
            add_text(d, text, 12, align=WD_ALIGN_PARAGRAPH.JUSTIFY)
        add_text(d, "", 12)

    def materials(kind: str, not_loaded: str) -> list[str]:
        found = [s for s in version.meta.get("sources", []) if s["kind"] == kind]
        if found:
            return [f"{s['norm']}: «{s['quote']}»" for s in found]
        if kind not in loaded:
            return [not_loaded]
        return ["Подтверждённых цитатой ссылок нет, сверьте документ вручную."]

    title = "ЗАКЛЮЧЕНИЕ К ДОКУМЕНТУ" + (" (ЧЕРНОВИК)" if doc.is_draft else "")
    add_text(d, title, 14, align=WD_ALIGN_PARAGRAPH.CENTER, bold=True)
    add_text(
        d,
        "Подготовлено автоматически, требует проверки сотрудником.",
        12,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_after=12,
    )
    section("Наименование ведомства / организации", [f"{organization} / {project.enterprise}"])
    section("Наименование проекта", [project.name])
    section("Наименование пилотного потока", [project.flow or "не указано"])
    section("Наименование подготавливаемого документа", [f"{form.name}, версия {version.version}"])
    section("Содержание документа", [x.text for x in compose(form, doc, values, version.body)])
    method = [f"Форма: {form.source}"] if form.source else [NOT_VERIFIED]
    method += materials("methodical", "Методические рекомендации ФЦК не загружены.")
    if origin := version.meta.get("sources_version"):
        method.append(f"Источники подобраны для версии {origin}; позже текст правил сотрудник.")
    section("Соответствие методическим рекомендациям ФЦК (ключевые пункты)", method)
    section(
        "Информация об учёте рекомендаций сертификационных комиссий РЦК",
        materials("commission_report", "Заключения сертификационных комиссий не загружены."),
    )
    results = {i["id"]: i for i in checks.get("items", [])}
    checklist = [f"{r['text']}: {MARKS[r['ok']]}" for r in review.rules]
    for item in form.checklist:
        answer = results.get(item.id)
        mark = RESULT_NAMES[answer["result"]] if answer else "не проверялось"
        checklist.append(f"{item.text}: {mark}")
    section("Самопроверка по чек-листу", checklist)
    section("Риски и пробелы", gaps(form, review, checks) or ["Не выявлены."])
    section("Рекомендации по устранению", recommendations(form, review, checks) or ["Нет."])
    return _bytes(d)
