"""API модуля РЦК: проекты, документы, самопроверка, утверждение, бланки форм."""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from gosdoc.api.deps import audit_request, require_roles
from gosdoc.api.files import can_view, readable_file
from gosdoc.core.db import Job, Organization, StoredFile, User, get_db
from gosdoc.core.jobs import fail_job
from gosdoc.core.queue import Enqueue, enqueue_after_commit, get_enqueue
from gosdoc.core.repository import OrgRepository
from gosdoc.core.storage import FileStorage, get_storage
from gosdoc.docs_check.models import NpaAct, NpaEdition
from gosdoc.docs_check.npa import visible_acts
from gosdoc.docs_check.npa_refs import MATERIAL_KINDS
from gosdoc.letters.gost import blank_variables
from gosdoc.letters.service import DOCX_MIME
from gosdoc.rck import render, service
from gosdoc.rck.checks import Review, digest, review
from gosdoc.rck.models import RckDocument, RckDocumentVersion, RckProject
from gosdoc.rck.registry import CYCLE, NOTES, Form, forms
from gosdoc.rck.schemas import (
    ApproveIn,
    DocumentCreate,
    DocumentDetail,
    DocumentRow,
    DocumentUpdate,
    JobState,
    ProjectDetail,
    ProjectIn,
    ProjectOut,
    TemplateIn,
    TemplateOut,
    VersionOut,
)
from gosdoc.rck.tidy import tidy, tidy_field
from gosdoc.rck.values import input_error, resolve_fields

log = logging.getLogger(__name__)
# Больше лимита времени задачи в workers/actors.py: дольше живёт только потерянная.
JOB_LOST_AFTER = timedelta(hours=2)
router = APIRouter(prefix="/api/rck", tags=["rck"])
member = require_roles("rck_pm", "manager")
project_manager = require_roles("rck_pm")
sys_admin = require_roles("sys_admin")

# --- Вспомогательное ------------------------------------------------------------


def _project(db: Session, user: User, project_id: int) -> RckProject:
    project = OrgRepository(RckProject, db, user.organization_id).get(project_id)
    # Чужой проект и несуществующий неразличимы для пользователя.
    if project is None or not can_view(db, user, project.created_by):
        raise HTTPException(404, "Проект не найден")
    return project


def _can_edit(user: User, project: RckProject) -> bool:
    return project.created_by == user.id and "rck_pm" in user.roles


def _own_project(db: Session, user: User, project_id: int) -> RckProject:
    project = _project(db, user, project_id)
    if not _can_edit(user, project):
        raise HTTPException(403, "Проект изменяет только его руководитель")
    return project


def _document(db: Session, user: User, document_id: int) -> tuple[RckDocument, RckProject]:
    doc = OrgRepository(RckDocument, db, user.organization_id).get(document_id)
    if doc is None:
        raise HTTPException(404, "Документ не найден")
    return doc, _project(db, user, doc.project_id)


def _lock_draft(db: Session, doc: RckDocument) -> None:
    """Правка, подготовка и утверждение одного документа не идут параллельно."""
    db.execute(select(RckDocument.id).where(RckDocument.id == doc.id).with_for_update())
    db.refresh(doc)
    if doc.status == "approved":
        raise HTTPException(409, "Документ утверждён, изменения запрещены")


def _editable(db: Session, user: User, document_id: int) -> tuple[RckDocument, RckProject]:
    doc, project = _document(db, user, document_id)
    if not _can_edit(user, project):
        raise HTTPException(403, "Документ изменяет только руководитель проекта")
    _lock_draft(db, doc)
    return doc, project


def _names(db: Session, organization_id: int, ids: set[int | None]) -> dict[int, str]:
    known = {i for i in ids if i is not None}
    if not known:
        return {}
    users = OrgRepository(User, db, organization_id).list(User.id.in_(known), limit=len(known))
    return {u.id: u.full_name for u in users}


def _content_project(
    db: Session,
    project: RckProject,
    doc: RckDocument,
    version: RckDocumentVersion | None,
    docs: Sequence[RckDocument] | None = None,
) -> RckProject:
    """Сведения для содержания документа: у утверждённого — снимок на момент утверждения."""
    return _snapshot(doc, version) or service.with_earlier(db, project, doc, docs)[0]


def _snapshot(doc: RckDocument, version: RckDocumentVersion | None) -> RckProject | None:
    if doc.status == "approved" and version and "project" in version.meta:
        return RckProject(**version.meta["project"])
    return None


def _checks(project: RckProject, doc: RckDocument, version: RckDocumentVersion) -> dict[str, Any]:
    """Ответы по чек-листу, если с тех пор не менялись текст, поля и карточка."""
    actual = digest(forms()[doc.type], project, doc, version.body)
    return version.checks if version.checks.get("digest") == actual else {}


def _job_state(job: Job) -> JobState:
    lost = datetime.now(UTC) - job.created_at > JOB_LOST_AFTER
    if job.status in ("queued", "running") and lost:
        return JobState(kind=job.kind, status="failed", error="Задача прервана, запустите ещё раз")
    return JobState(kind=job.kind, status=job.status, error=job.error)


def _review(project: RckProject, doc: RckDocument, version: RckDocumentVersion | None) -> Review:
    form = forms()[doc.type]
    body = version.body if version else {}
    return review(form, project, doc, body, version.meta.get("sources", []) if version else ())


def _loaded_materials(db: Session, organization_id: int) -> set[str]:
    """Виды материалов ФЦК, у которых есть проиндексированный текст."""
    stmt = (
        select(NpaAct.kind)
        .join(NpaEdition, NpaEdition.act_id == NpaAct.id)
        .where(
            NpaAct.kind.in_(MATERIAL_KINDS),
            NpaEdition.status == "indexed",
            visible_acts(organization_id),
        )
        .distinct()
    )
    return set(db.scalars(stmt))


def _project_out(user: User, project: RckProject, owners: dict[int, str]) -> ProjectOut:
    return ProjectOut(
        id=project.id,
        name=project.name,
        enterprise=project.enterprise,
        flow=project.flow,
        data=project.data,
        owner_name=owners.get(project.created_by or 0),
        can_edit=_can_edit(user, project),
        created_at=project.created_at,
    )


def _project_detail(db: Session, user: User, project: RckProject) -> ProjectDetail:
    rows = []
    docs = OrgRepository(RckDocument, db, user.organization_id).list(
        RckDocument.project_id == project.id, limit=1000
    )
    for doc in docs:
        form = forms()[doc.type]
        version = service.last_version(db, doc.id)
        r = _review(_content_project(db, project, doc, version, docs), doc, version)
        rows.append(
            DocumentRow(
                id=doc.id,
                type=doc.type,
                name=form.name,
                stage=form.stage,
                number=doc.number,
                date=doc.date,
                status=doc.status,
                version=version.version if version else None,
                cycle=doc.fields.get(CYCLE) or None,
                gaps=len(r.missing) + len(r.placeholders) + len(r.facts),
            )
        )
    owners = _names(db, user.organization_id, {project.created_by})
    return ProjectDetail(**_project_out(user, project, owners).model_dump(), documents=rows)


def _detail(db: Session, user: User, doc: RckDocument, project: RckProject) -> DocumentDetail:
    form = forms()[doc.type]
    versions = list(
        db.scalars(
            select(RckDocumentVersion)
            .where(RckDocumentVersion.document_id == doc.id)
            .order_by(RckDocumentVersion.version)
        )
    )
    last = versions[-1] if versions else None
    authors = _names(db, user.organization_id, {v.author_id for v in versions})
    earlier, inherited = service.with_earlier(db, project, doc)
    content = _snapshot(doc, last) or earlier
    r = _review(content, doc, last)
    checks = _checks(content, doc, last) if last else {}
    job = db.scalar(
        select(Job)
        .where(
            Job.organization_id == user.organization_id,
            Job.kind.in_((service.DRAFT_JOB, service.CHECK_JOB)),
            Job.params["document_id"].as_integer() == doc.id,
        )
        .order_by(Job.id.desc())
        .limit(1)
    )
    loaded = _loaded_materials(db, user.organization_id)
    return DocumentDetail(
        id=doc.id,
        project_id=project.id,
        project_name=project.name,
        type=doc.type,
        name=form.name,
        verified=form.source is not None,
        number=doc.number,
        date=doc.date,
        fields=doc.fields,
        values=resolve_fields(form, content, doc.fields),
        inherited=inherited if doc.status == "draft" else {},
        status=doc.status,
        can_edit=_can_edit(user, project) and doc.status == "draft",
        can_approve="manager" in user.roles and doc.status == "draft",
        body=last.body if last else form.skeleton(),
        versions=[
            VersionOut(
                version=v.version,
                author_name=authors.get(v.author_id or 0),
                body=v.body,
                checks=checks if v is last else {},
                meta=v.meta,
                created_at=v.created_at,
            )
            for v in versions
        ],
        review={
            "missing": r.missing,
            "placeholders": r.placeholders,
            "facts": r.facts,
            "rules": r.rules,
            "recommendations": render.recommendations(form, r, checks),
        },
        materials={k: k in loaded for k in MATERIAL_KINDS},
        job=_job_state(job) if job else None,
        digest=digest(form, content, doc, last.body if last else {}),
    )


# --- Виды документов и проекты ----------------------------------------------------


@router.get("/doc-types")
def doc_types(_: User = Depends(member)) -> list[dict[str, Any]]:
    return [{"id": k, **f.model_dump()} for k, f in forms().items()]


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(
    db: Session = Depends(get_db, scope="function"), user: User = Depends(member)
) -> list[ProjectOut]:
    projects = OrgRepository(RckProject, db, user.organization_id).list(
        order_by=RckProject.id.desc(), limit=1000
    )
    visible = [p for p in projects if can_view(db, user, p.created_by)]
    owners = _names(db, user.organization_id, {p.created_by for p in visible})
    return [_project_out(user, p, owners) for p in visible]


@router.post("/projects", response_model=ProjectDetail, status_code=201)
def create_project(
    body: ProjectIn,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(project_manager),
) -> ProjectDetail:
    project = OrgRepository(RckProject, db, user.organization_id).add(
        RckProject(**body.model_dump(mode="json"), created_by=user.id)
    )
    audit_request(
        db, request, user, "rck.project_created", object_type="rck_project", object_id=project.id
    )
    return _project_detail(db, user, project)


@router.get("/projects/{project_id}", response_model=ProjectDetail)
def get_project(
    project_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
) -> ProjectDetail:
    return _project_detail(db, user, _project(db, user, project_id))


@router.put("/projects/{project_id}", response_model=ProjectDetail)
def update_project(
    project_id: int,
    body: ProjectIn,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
) -> ProjectDetail:
    project = _own_project(db, user, project_id)
    for key, value in body.model_dump(mode="json").items():
        setattr(project, key, value)
    db.flush()
    audit_request(
        db, request, user, "rck.project_saved", object_type="rck_project", object_id=project.id
    )
    return _project_detail(db, user, project)


# --- Документы --------------------------------------------------------------------


@router.post("/projects/{project_id}/documents", response_model=DocumentDetail, status_code=201)
def create_document(
    project_id: int,
    body: DocumentCreate,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
) -> DocumentDetail:
    project = _own_project(db, user, project_id)
    doc = OrgRepository(RckDocument, db, user.organization_id).add(
        RckDocument(
            project_id=project.id,
            type=body.type,
            number="",
            fields={f.key: f.rows for f in forms()[body.type].fields if f.rows},
            status="draft",
            is_draft=True,
            created_by=user.id,
        )
    )
    audit_request(
        db,
        request,
        user,
        "rck.document_created",
        object_type="rck_document",
        object_id=doc.id,
        details={"type": doc.type, "project_id": project.id},
    )
    return _detail(db, user, doc, project)


@router.get("/documents/{document_id}", response_model=DocumentDetail)
def get_document(
    document_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
) -> DocumentDetail:
    return _detail(db, user, *_document(db, user, document_id))


def _check_input(form: Form, body: DocumentUpdate) -> None:
    fields = {f.key: f for f in form.fields}
    if unknown := set(body.fields) - set(fields) - {NOTES}:
        raise HTTPException(422, f"Неизвестные поля: {', '.join(sorted(unknown))}")
    if not isinstance(body.fields.get(NOTES, ""), str):
        raise HTTPException(422, "Исходные сведения для модели: неверный тип")
    for key, value in body.fields.items():
        if key in fields and (error := input_error(fields[key], value)):
            raise HTTPException(422, f"Поле «{fields[key].label}»: {error}")
    if body.body is not None and (extra := set(body.body) - {b.key for b in form.blocks}):
        raise HTTPException(422, f"Неизвестные блоки: {', '.join(sorted(extra))}")


@router.put("/documents/{document_id}", response_model=DocumentDetail)
def update_document(
    document_id: int,
    body: DocumentUpdate,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
) -> DocumentDetail:
    """Поля обновляются в документе; изменённый текст — новая версия."""
    doc, project = _editable(db, user, document_id)
    _check_input(forms()[doc.type], body)
    last = service.last_version(db, doc.id)
    known = {f.key: f for f in forms()[doc.type].fields}
    fields = {k: tidy_field(known[k], v) if k in known else v for k, v in body.fields.items()}
    if (doc.number, doc.date, doc.fields) != (body.number, body.date, fields):
        doc.number, doc.date, doc.fields = body.number, body.date, fields
    if body.body is not None:  # текст модели, который человек не менял, остаётся как есть
        old = last.body if last else {}
        body.body = {k: v if v == old.get(k) else tidy(v) for k, v in body.body.items()}
    if body.body is not None and (last is None or last.body != body.body):
        # Источники относятся к подготовке текста и переходят в исправленную версию.
        meta: dict[str, Any] = {"manual": service.manual_blocks(forms()[doc.type], last, body.body)}
        if last and last.meta.get("sources"):
            origin = last.meta.get("sources_version", last.version)
            meta |= {"sources": last.meta["sources"], "sources_version": origin}
        service.add_version(db, doc, dict(body.body), meta, author_id=user.id)
    db.flush()
    audit_request(
        db, request, user, "rck.document_saved", object_type="rck_document", object_id=doc.id
    )
    return _detail(db, user, doc, project)


def _queue(
    db: Session,
    request: Request,
    user: User,
    enqueue: Enqueue,
    doc: RckDocument,
    kind: str,
) -> dict[str, int]:
    job = OrgRepository(Job, db, user.organization_id).add(
        Job(
            kind=kind,
            status="queued",
            params={"document_id": doc.id},
            result={},
            created_by=user.id,
        )
    )
    audit_request(
        db,
        request,
        user,
        f"{kind.replace('_', '.', 1)}_requested",
        object_type="rck_document",
        object_id=doc.id,
    )

    def send(queue: str, actor: str, job_id: int) -> None:
        try:
            enqueue(queue, actor, job_id)
        except Exception:  # брокер недоступен: незапущенная задача заблокировала бы документ
            log.exception("Задача %s не поставлена в очередь", job_id)
            fail_job(
                sessionmaker(db.get_bind()), job_id, "Очередь задач недоступна, повторите позже"
            )

    enqueue_after_commit(db, send, "docs_check", f"process_{kind}", [job.id])
    return {"job_id": job.id}


@router.post("/documents/{document_id}/draft", status_code=202)
def make_draft(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
    enqueue: Enqueue = Depends(get_enqueue),
) -> dict[str, int]:
    """Текст готовит модель в воркере; результат — новая версия документа."""
    doc, _ = _editable(db, user, document_id)
    if not forms()[doc.type].blocks:
        raise HTTPException(400, "В этой форме нет текста для модели: заполните поля")
    return _queue(db, request, user, enqueue, doc, service.DRAFT_JOB)


@router.post("/documents/{document_id}/check", status_code=202)
def make_check(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
    enqueue: Enqueue = Depends(get_enqueue),
) -> dict[str, int]:
    """Проверка последней версии по чек-листу формы."""
    doc, _ = _editable(db, user, document_id)
    _written_version(db, doc)
    return _queue(db, request, user, enqueue, doc, service.CHECK_JOB)


MIME = {
    "docx": DOCX_MIME,
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def _file(name: str, data: bytes) -> Response:
    return Response(
        data,
        media_type=MIME[name.rsplit(".", 1)[-1]],
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"},
    )


def _templates(db: Session, organization_id: int) -> dict[str, int]:
    org = db.get(Organization, organization_id)
    return dict((org.settings or {}).get("rck_templates") or {}) if org else {}


def _written_version(db: Session, doc: RckDocument) -> RckDocumentVersion:
    version = service.last_version(db, doc.id)
    if version is None:
        raise HTTPException(400, "Сначала подготовьте или сохраните текст документа")
    return version


@router.get("/documents/{document_id}/file")
def document_file(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
    storage: FileStorage = Depends(get_storage),
) -> Response:
    """Файл собирается при скачивании и не хранится: срок хранения файлов проекту не мешает."""
    doc, project = _document(db, user, document_id)
    version = _written_version(db, doc)
    form = forms()[doc.type]
    project = _content_project(db, project, doc, version)
    if doc.status == "approved":
        file_id = version.meta.get("template_file_id")
    else:
        file_id = _templates(db, user.organization_id).get(doc.type)
    template = OrgRepository(StoredFile, db, user.organization_id).get(file_id) if file_id else None
    data = render.render_document(
        form,
        project,
        doc,
        resolve_fields(form, project, doc.fields),
        version.body,
        storage.get(template.storage_key) if template else None,
    )
    audit_request(
        db, request, user, "rck.file_created", object_type="rck_document", object_id=doc.id
    )
    return _file(f"{form.name} v{version.version}.{form.extension()}", data)


@router.get("/documents/{document_id}/conclusion")
def document_conclusion(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(member),
) -> Response:
    doc, project = _document(db, user, document_id)
    version = _written_version(db, doc)
    form = forms()[doc.type]
    org = db.get_one(Organization, user.organization_id)
    project = _content_project(db, project, doc, version)
    data = render.render_conclusion(
        form,
        project,
        doc,
        version,
        resolve_fields(form, project, doc.fields),
        _review(project, doc, version),
        _checks(project, doc, version),
        _loaded_materials(db, user.organization_id),
        org.name,
    )
    audit_request(
        db, request, user, "rck.conclusion_created", object_type="rck_document", object_id=doc.id
    )
    return _file(f"Заключение — {form.name} v{version.version}.docx", data)


@router.post("/documents/{document_id}/approve", response_model=DocumentDetail)
def approve(
    document_id: int,
    body: ApproveIn,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(require_roles("manager")),
) -> DocumentDetail:
    """Руководитель снимает отметку «черновик»; с пробелами документ не утверждается."""
    doc, project = _document(db, user, document_id)
    _lock_draft(db, doc)
    version = _written_version(db, doc)
    form = forms()[doc.type]
    content = _content_project(db, project, doc, version)
    if digest(form, content, doc, version.body) != body.digest:
        raise HTTPException(409, "Документ изменён после просмотра — откройте его заново")
    r = _review(content, doc, version)
    if r.blocking:
        found = [*r.missing, *dict.fromkeys(r.placeholders)]
        raise HTTPException(400, f"Перед утверждением устраните пробелы: {'; '.join(found)}")
    # Сведения и бланк фиксируются: их правка не должна менять утверждённый документ.
    snapshot = {k: getattr(content, k) for k in ("name", "enterprise", "flow", "data")}
    template_id = _templates(db, user.organization_id).get(doc.type)
    version.meta = {**version.meta, "project": snapshot, "template_file_id": template_id}
    doc.status, doc.is_draft = "approved", False
    db.flush()
    audit_request(
        db,
        request,
        user,
        "rck.approved",
        object_type="rck_document",
        object_id=doc.id,
        details={"version": version.version, "unconfirmed_facts": len(r.facts)},
    )
    return _detail(db, user, doc, project)


# --- Бланки форм ------------------------------------------------------------------


def _form(doc_type: str) -> Form:
    form = forms().get(doc_type)
    if form is None:
        raise HTTPException(404, "Неизвестный вид документа")
    return form


def _set_template(db: Session, admin: User, doc_type: str, file_id: int | None) -> None:
    # Блокировка: настройки организации сохраняются целиком (см. api.admin._org).
    org = db.get_one(Organization, admin.organization_id, with_for_update=True)
    templates = dict((org.settings or {}).get("rck_templates") or {})
    if file_id is None:
        templates.pop(doc_type, None)
    else:
        templates[doc_type] = file_id
    org.settings = {**(org.settings or {}), "rck_templates": templates}


@router.get("/templates", response_model=list[TemplateOut])
def list_templates(
    db: Session = Depends(get_db, scope="function"), admin: User = Depends(sys_admin)
) -> list[TemplateOut]:
    ids = _templates(db, admin.organization_id)
    files = OrgRepository(StoredFile, db, admin.organization_id)
    out = []
    for doc_type, form in forms().items():
        if form.output != "docx":
            continue
        f = files.get(ids[doc_type]) if doc_type in ids else None
        out.append(
            TemplateOut(
                type=doc_type,
                name=form.name,
                file_name=f.original_name if f else None,
                variables=sorted(render.template_vars(form)),
            )
        )
    return out


@router.put("/templates/{doc_type}", status_code=204)
def set_template(
    doc_type: str,
    body: TemplateIn,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(sys_admin),
    storage: FileStorage = Depends(get_storage),
) -> None:
    form = _form(doc_type)
    if form.output != "docx":
        raise HTTPException(400, "Свой бланк можно загрузить только для документа Word")
    f = readable_file(db, admin, body.file_id)
    if not f.original_name.lower().endswith(".docx"):
        raise HTTPException(400, "Бланк загружается в формате DOCX")
    try:
        variables = blank_variables(storage.get(f.storage_key))
    except Exception as e:  # повреждённый DOCX или ошибка синтаксиса шаблона
        raise HTTPException(400, f"Бланк не читается: {type(e).__name__}") from e
    if unknown := variables - render.template_vars(form):
        raise HTTPException(400, f"Неизвестные переменные бланка: {', '.join(sorted(unknown))}")
    if not variables & ({b.key for b in form.blocks} or {f.key for f in form.fields}):
        raise HTTPException(400, "В бланке нет ни одного раздела формы")
    f.contains_pdn, f.expires_at = False, None  # бланк хранится бессрочно
    _set_template(db, admin, doc_type, f.id)
    audit_request(
        db, request, admin, "rck.template_set", object_type="rck_template", object_id=doc_type
    )


@router.delete("/templates/{doc_type}", status_code=204)
def reset_template(
    doc_type: str,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    admin: User = Depends(sys_admin),
) -> None:
    _form(doc_type)
    _set_template(db, admin, doc_type, None)
    audit_request(
        db, request, admin, "rck.template_reset", object_type="rck_template", object_id=doc_type
    )
