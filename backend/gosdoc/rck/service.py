"""Подготовка текста документа и проверка по чек-листу (воркер).

Модель вызывается вне транзакций: сначала читаем исходные данные, потом отдельной
транзакцией сохраняем результат.
"""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx
from dramatiq.middleware import Interrupt
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from gosdoc.core.audit import audit
from gosdoc.core.config import Settings
from gosdoc.core.db import Job
from gosdoc.core.jobs import fail_job, start_job
from gosdoc.core.llm import LLMClient
from gosdoc.docs_check.checker import CHARS_PER_TOKEN, current_chunks, quote_in, within_budget
from gosdoc.docs_check.npa import PgTextIndex, act_label
from gosdoc.docs_check.npa_refs import MATERIAL_KINDS
from gosdoc.rck.checks import Line, compose, digest, evidence
from gosdoc.rck.models import RckDocument, RckDocumentVersion, RckProject
from gosdoc.rck.registry import CYCLE, NOTES, Form, forms, prompts
from gosdoc.rck.values import (
    Value,
    as_lines,
    as_rows,
    flat,
    human,
    is_empty,
    plain,
    resolve_fields,
)

log = logging.getLogger(__name__)
DRAFT_JOB = "rck_draft"
CHECK_JOB = "rck_check"
TOP_K = {"methodical": 4, "commission_report": 3}
MAX_PARAGRAPHS = 50
RESULTS = ("yes", "no", "unclear")


class RckError(RuntimeError):
    """Сообщение безопасно показывать пользователю."""


@dataclass(frozen=True)
class Material:
    """Фрагмент методики или заключения комиссии, переданный модели."""

    kind: str
    norm: str  # «МР-43-2026 «…», п. 4.2» — ссылку формирует код
    text: str


# --- Материалы --------------------------------------------------------------------


def find_materials(
    sessions: sessionmaker[Session], organization_id: int, query: str, budget: int
) -> list[Material]:
    """Фрагменты МР и заключений комиссий по теме документа, не больше budget символов."""
    out: list[Material] = []
    today = date.today()
    for kind in MATERIAL_KINDS:
        ids = PgTextIndex(sessions, [kind]).search(query, organization_id, TOP_K[kind] * 2)
        with sessions() as db:
            chunks = current_chunks(db, [int(i) for i in ids], today, [kind])[: TOP_K[kind]]
            out += [
                Material(kind, f"{act_label(a)}, {c.path}", c.text)
                for c, a in within_budget(chunks, budget // len(MATERIAL_KINDS))
            ]
    return out


# --- Ответ модели -----------------------------------------------------------------


def _ask(llm: LLMClient, prompt: dict[str, Any], **values: str) -> dict[str, Any]:
    """JSON-объект из ответа; пустой — модель не ответила или ответила не по формату."""
    try:
        answer = llm.chat(
            [
                {"role": "system", "content": prompt["system"]},
                {"role": "user", "content": prompt["user"].format(**values)},
            ]
        )
        raw = json.loads(answer[answer.find("{") : answer.rfind("}") + 1] or "{}")
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("Модель не ответила по документу РЦК: %s", type(e).__name__)
        return {}
    return raw if isinstance(raw, dict) else {}


def _clean_blocks(form: Form, raw: Any) -> tuple[dict[str, list[str]], list[str]]:
    """Только известные блоки со списком строк; чего нет — из skeleton (вторым значением)."""
    raw = raw if isinstance(raw, dict) else {}
    body, missing = {}, []
    for b in form.blocks:
        value = raw.get(b.key)
        value = [value] if isinstance(value, str) else value
        texts = (
            [plain(v) for v in value if isinstance(v, str) and plain(v)][:MAX_PARAGRAPHS]
            if isinstance(value, list)
            else []
        )
        if not texts:
            missing.append(b.key)
        body[b.key] = texts or list(b.skeleton)
    return body, missing


def confirmed_sources(raw: Any, materials: list[Material]) -> tuple[list[dict[str, str]], int]:
    """Источники с цитатой, дословно найденной в переданном фрагменте, и число отброшенных."""
    found: list[dict[str, str]] = []
    dropped = 0
    for item in raw if isinstance(raw, list) else []:
        try:
            n, quote = int(item["n"]), plain(str(item["quote"]))
            material = materials[n - 1] if n >= 1 else None
        except (KeyError, IndexError, TypeError, ValueError):
            material, quote = None, ""
        if material is None or not quote_in(quote, material.text):
            dropped += 1
            continue
        source = {"kind": material.kind, "norm": material.norm, "quote": quote}
        if source not in found:
            found.append(source)
    return found, dropped


def _facts(form: Form, values: dict[str, Value], limit: int) -> str:
    """Поля и показатели — всегда, строки таблиц — пока не исчерпан limit символов."""
    lines, tables = [], []
    for f in form.fields:
        value = values.get(f.key)
        if rows := as_rows(value):
            tables.append((f, rows))
            continue
        if value is None:
            text = "нет данных"
        elif isinstance(value, list):
            text = "; ".join(as_lines(value))
        else:
            text = human(value, f.type)
        lines.append(f"- {f.label}: {text}")
    lines += [f"- {r.label} (расчёт): {values[r.key]}" for r in form.results if r.key in values]
    left = limit - sum(map(len, lines))
    for f, rows in tables:
        share, shown = left // len(tables), []
        for n, row in enumerate(rows, 1):
            shown.append(f"  {n}. {flat(row, f.columns)}")
            share -= len(shown[-1])
            if share < 0 and n < len(rows):
                shown[-1] = f"  (показаны строки: {n - 1} из {len(rows)})"
                break
        lines += [f"- {f.label}:", *shown]
    return "\n".join(lines)


def draft(
    llm: LLMClient, form: Form, values: dict[str, Value], context: str, materials: list[Material]
) -> tuple[dict[str, list[str]], dict[str, Any]]:
    """Текст блоков от модели и сведения о том, на что она опиралась."""
    prompt = prompts()["draft"]
    listing = "\n".join(f"[{n}] {m.norm}: {m.text}" for n, m in enumerate(materials, 1))
    raw = _ask(
        llm,
        prompt,
        name=form.name,
        # Длинные таблицы не должны вытеснить из контекста задание.
        facts=_facts(form, values, llm.s.llm_max_context * CHARS_PER_TOKEN // 3),
        notes=context[: llm.s.llm_max_context * CHARS_PER_TOKEN // 4] or "—",
        materials=listing or "не загружены",
        blocks="\n".join(f"- {b.key}: {b.prompt}" for b in form.blocks),
    )
    body, missing = _clean_blocks(form, raw.get("blocks"))
    sources, dropped = confirmed_sources(raw.get("sources"), materials)
    meta: dict[str, Any] = {
        "prompt_version": prompt["version"],
        "model_name": llm.s.llm_model,
        "sources": sources,
        "sources_dropped": dropped,
    }
    if missing:
        meta["fallback"] = missing
    return body, meta


def check_items(llm: LLMClient, form: Form, lines: list[Line], limit: int) -> list[dict[str, Any]]:
    """Ответ модели по каждому пункту. «Да» без найденной в документе цитаты не засчитывается."""
    document = "\n".join(line.text for line in lines)[:limit]
    proof = evidence(lines)
    labels = [f"{f.label}:" for f in form.fields] + [f"{b.label}:" for b in form.blocks]
    prompt = prompts()["check"]
    out = []
    for item in form.checklist:
        raw = _ask(llm, prompt, item=item.text, document=document)
        result, quote = raw.get("result"), plain(str(raw.get("quote") or ""))
        comment = plain(str(raw.get("comment") or ""))
        if result not in RESULTS:
            result, quote, comment = "unclear", "", "Модель не ответила, проверьте вручную"
        elif result == "yes" and (
            # Подпись поля или раздела сама по себе ничего не подтверждает.
            not quote_in(quote, proof) or any(quote_in(quote, label) for label in labels)
        ):
            result, quote = "unconfirmed", ""
            comment = "Подтверждающая цитата в документе не найдена, проверьте вручную"
        elif result != "yes":
            quote = ""
        out.append({"id": item.id, "result": result, "quote": quote, "comment": comment})
    return out


# --- Задачи -----------------------------------------------------------------------


def _has_data(form: Form, fields: dict[str, Any]) -> bool:
    """В документ что-то ввели, кроме строк-заготовок, полей карточки и номера цикла."""
    return any(
        not is_empty(value := fields.get(f.key)) and value != f.rows
        for f in form.fields
        if f.key != CYCLE and f.key != f.source_key
    )


def with_earlier(
    db: Session, project: RckProject, doc: RckDocument, docs: Sequence[RckDocument] | None = None
) -> tuple[RckProject, dict[str, str]]:
    """Карточка, дополненная введённым в других документах, и откуда взято: ключ → документ.

    Поля карточки берутся из более ранних документов и только одноимённые: состав одного
    совещания — не рабочая группа проекта. Таблицы и показатели («форма.поле») — из последнего
    заполненного документа этого вида, когда бы он ни был создан. Все значения — из одного
    документа: потребность одной карты и время протекания другой вместе не имеют смысла.
    Циклы улучшений не смешиваются. docs — уже загруженные документы проекта.
    """
    found: dict[str, Any] = {}
    origin: dict[str, str] = {}
    linked: dict[str, tuple[str, dict[str, Any]]] = {}  # вид документа → название и значения
    wanted = {f.source_key for f in forms()[doc.type].fields if f.source_key}
    both = any(f.key == CYCLE for f in forms()[doc.type].fields)
    if docs is None:
        docs = list(db.scalars(select(RckDocument).where(RckDocument.project_id == project.id)))
    for other in sorted((d for d in docs if d.id != doc.id), key=lambda d: d.id):
        form = forms()[other.type]
        for f in form.fields:
            own = f.key == f.source_key and (doc.id is None or other.id < doc.id)
            if own and not is_empty(value := other.fields.get(f.key)):
                found[f.key], origin[f.key] = value, form.name
        if not any(w.startswith(f"{other.type}.") for w in wanted):
            continue
        if both and other.fields.get(CYCLE) != (doc.fields or {}).get(CYCLE, ""):
            continue
        if _has_data(form, other.fields):
            linked[other.type] = form.name, resolve_fields(form, project, other.fields)
    for kind, (name, values) in linked.items():
        for key, value in values.items():
            if (link := f"{kind}.{key}") in wanted:
                found[link], origin[link] = value, name
    card = {k: found.pop(k, getattr(project, k)) for k in ("enterprise", "flow")}
    return RckProject(name=project.name, data={**project.data, **found}, **card), origin


def manual_blocks(form: Form, last: RckDocumentVersion | None, body: dict[str, Any]) -> list[str]:
    """Разделы, написанные человеком: модель их не переписывает. Очищенный раздел снова за ней."""
    old = last.body if last else {b.key: list(b.skeleton) for b in form.blocks}
    before = last.meta.get("manual", []) if last else []

    def text(block: list[str] | None) -> str:  # форма делит текст на абзацы по пустой строке
        return "\n\n".join(block or [])

    return [
        b.key
        for b in form.blocks
        if body.get(b.key) and (b.key in before or text(body[b.key]) != text(old.get(b.key)))
    ]


def last_version(db: Session, document_id: int) -> RckDocumentVersion | None:
    return db.scalar(
        select(RckDocumentVersion)
        .where(RckDocumentVersion.document_id == document_id)
        .order_by(RckDocumentVersion.version.desc())
        .limit(1)
    )


def add_version(
    db: Session,
    doc: RckDocument,
    body: dict[str, Any],
    meta: dict[str, Any],
    author_id: int | None,
) -> RckDocumentVersion:
    """Следующая версия. Вызывающий держит блокировку строки документа."""
    last = db.scalar(
        select(func.max(RckDocumentVersion.version)).where(RckDocumentVersion.document_id == doc.id)
    )
    version = RckDocumentVersion(
        document_id=doc.id,
        version=(last or 0) + 1,
        body=body,
        meta=meta,
        checks={},
        author_id=author_id,
    )
    db.add(version)
    db.flush()
    return version


@dataclass(frozen=True)
class _Input:
    organization_id: int
    user_id: int | None
    doc: RckDocument
    project: RckProject
    form: Form
    version: RckDocumentVersion | None

    def stamp(self) -> tuple[Any, ...]:
        """Всё, на чём основан ответ модели: по нему видно, что исходные данные изменились."""
        body = self.version.body if self.version else {}
        content = digest(self.form, self.project, self.doc, body)
        return content, self.version and self.version.version, self.doc.fields, self.project.data


def _load(db: Session, job_id: int) -> _Input:
    job = db.get(Job, job_id)
    doc = db.get(RckDocument, job.params["document_id"]) if job else None
    project = db.get(RckProject, doc.project_id) if doc else None
    if job is None or doc is None or project is None or doc.organization_id != job.organization_id:
        raise RckError("Документ удалён")
    if doc.status == "approved":
        raise RckError("Документ уже утверждён")
    version = last_version(db, doc.id)
    project, _ = with_earlier(db, project, doc)
    return _Input(job.organization_id, job.created_by, doc, project, forms()[doc.type], version)


def _run(
    sessions: sessionmaker[Session],
    job_id: int,
    work: Callable[[_Input], Callable[[Session], dict[str, Any]]],
    action: str,
) -> None:
    """work вызывает модель вне транзакции и возвращает функцию сохранения результата."""
    if not start_job(sessions, job_id):
        return
    try:
        with sessions() as db:
            data = _load(db, job_id)
            db.expunge_all()
        save = work(data)
        with sessions.begin() as db:
            db.execute(
                select(RckDocument.id).where(RckDocument.id == data.doc.id).with_for_update()
            )
            # За время ответа модели документ могли утвердить или исправить.
            current = _load(db, job_id)
            if current.stamp() != data.stamp():
                raise RckError("Документ изменён во время работы модели, запустите ещё раз")
            result = save(db)
            job = db.get_one(Job, job_id)
            job.status, job.finished_at, job.result = "done", datetime.now(UTC), result
            audit(
                db,
                organization_id=data.organization_id,
                user_id=data.user_id,
                action=action,
                object_type="rck_document",
                object_id=current.doc.id,
                details=result,
            )
    except RckError as e:
        fail_job(sessions, job_id, str(e))
    except (Exception, Interrupt):  # Interrupt — лимит времени или остановка воркера
        log.exception("Сбой задачи РЦК %s", job_id)
        fail_job(sessions, job_id, "Внутренняя ошибка, обратитесь к администратору")


def run_draft_job(
    sessions: sessionmaker[Session], llm: LLMClient, s: Settings, job_id: int
) -> None:
    def work(data: _Input) -> Callable[[Session], dict[str, Any]]:
        old = data.version.body if data.version else {}
        manual = data.version.meta.get("manual", []) if data.version else []
        blocks = [b for b in data.form.blocks if b.key not in manual]
        if not blocks:
            raise RckError(
                "Все разделы написаны вручную. Очистите раздел, который должна подготовить модель"
            )
        form = data.form.model_copy(update={"blocks": blocks})
        values = resolve_fields(form, data.project, data.doc.fields)
        query = " ".join([form.name, form.title, *(b.label for b in form.blocks)])
        budget = s.llm_max_context * CHARS_PER_TOKEN // 2  # половина контекста — под материалы
        materials = find_materials(sessions, data.organization_id, query, budget)
        notes = "\n".join(
            f"{label}: {str(v).strip()}"
            for label, v in (
                ("Цель проекта", data.project.data.get("goals")),
                ("Исходные показатели проекта", data.project.data.get("baseline")),
                ("Сведения для этого документа", data.doc.fields.get(NOTES)),
            )
            if str(v or "").strip()
        )
        body, meta = draft(llm, form, values, notes, materials)
        failed = len(meta.get("fallback", [])) == len(form.blocks)
        if data.version is not None:
            # Заготовка не заменяет написанный текст: раздел остаётся прежним.
            kept = [k for k in meta.get("fallback", []) if old.get(k)]
            body |= {k: old[k] for k in kept}
            meta["kept"] = kept
            meta["fallback"] = [k for k in meta.get("fallback", []) if k not in kept]
        if manual:
            body |= {k: old[k] for k in manual}
            meta["manual"] = manual

        def save(db: Session) -> dict[str, Any]:
            doc = db.get_one(RckDocument, data.doc.id)
            if failed and data.version is not None:
                raise RckError("Модель не подготовила текст, документ не изменён")
            version = add_version(db, doc, body, meta, author_id=None)
            return {
                "version": version.version,
                "sources": len(meta["sources"]),
                "sources_dropped": meta["sources_dropped"],
                "fallback": meta.get("fallback", []),
                "prompt_version": meta["prompt_version"],
                "model_name": meta["model_name"],
            }

        return save

    _run(sessions, job_id, work, "rck.drafted")


def run_check_job(
    sessions: sessionmaker[Session], llm: LLMClient, s: Settings, job_id: int
) -> None:
    def work(data: _Input) -> Callable[[Session], dict[str, Any]]:
        if data.version is None:
            raise RckError("Версия документа удалена")
        version_id, version_no = data.version.id, data.version.version
        content = digest(data.form, data.project, data.doc, data.version.body)
        values = resolve_fields(data.form, data.project, data.doc.fields)
        lines = compose(data.form, data.doc, values, data.version.body)
        limit = s.llm_max_context * CHARS_PER_TOKEN // 2
        items = check_items(llm, data.form, lines, limit)
        checks = {
            "items": items,
            # Проверена не вся длина документа — об этом сообщает интерфейс.
            "truncated": len("\n".join(line.text for line in lines)) > limit,
            "digest": content,  # после правок документа ответы не действуют
            "prompt_version": prompts()["check"]["version"],
            "model_name": llm.s.llm_model,
            "checked_at": datetime.now(UTC).isoformat(),
        }

        def save(db: Session) -> dict[str, Any]:
            db.get_one(RckDocumentVersion, version_id).checks = checks
            return {
                "version": version_no,
                **{r: sum(i["result"] == r for i in items) for r in (*RESULTS, "unconfirmed")},
            }

        return save

    _run(sessions, job_id, work, "rck.checked")
