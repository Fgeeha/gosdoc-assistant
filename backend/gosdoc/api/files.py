"""Загрузка и выгрузка файлов пользователя."""

from collections.abc import Iterable
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from gosdoc.api.deps import audit_request, current_user
from gosdoc.core.config import get_settings
from gosdoc.core.db import Job, StoredFile, User, get_db
from gosdoc.core.files import FileTooLarge, save_file
from gosdoc.core.repository import OrgRepository
from gosdoc.core.storage import FileStorage, get_storage

router = APIRouter(prefix="/api/files", tags=["files"])


class FileOut(BaseModel):
    id: int
    original_name: str
    mime: str
    size: int
    sha256: str
    created_at: datetime
    expires_at: datetime | None

    model_config = {"from_attributes": True}


def can_view(db: Session, user: User, owner_id: int | None) -> bool:
    """Своё; руководитель — также работы сотрудников своего подразделения."""
    if owner_id == user.id:
        return True
    if "manager" not in user.roles or not user.department or owner_id is None:
        return False
    owner = db.get(User, owner_id)
    return owner is not None and owner.department == user.department


def readable_file(db: Session, user: User, file_id: int) -> StoredFile:
    f = OrgRepository(StoredFile, db, user.organization_id).get(file_id)
    # Чужой файл и несуществующий неразличимы для пользователя.
    if f is None or not can_view(db, user, f.owner_id):
        raise HTTPException(404, "Файл не найден")
    return f


def job_input_names(
    db: Session, organization_id: int, jobs: Iterable[Job]
) -> dict[int, str | None]:
    """Имя исходного файла по id задачи.

    Имя запоминается в параметрах задачи при создании и переживает удаление файла
    по сроку хранения; у задач, созданных раньше, берётся из самого файла.
    """
    jobs = list(jobs)
    missing = {
        j.input_file_id
        for j in jobs
        if not j.params.get("input_name") and j.input_file_id is not None
    }
    files: dict[int, str] = {}
    if missing:
        repo = OrgRepository(StoredFile, db, organization_id)
        files = {
            f.id: f.original_name for f in repo.list(StoredFile.id.in_(missing), limit=len(missing))
        }
    return {j.id: j.params.get("input_name") or files.get(j.input_file_id or 0) for j in jobs}


@router.post("", response_model=FileOut, status_code=201)
def upload(
    file: UploadFile,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(current_user),
    storage: FileStorage = Depends(get_storage),
) -> StoredFile:
    s = get_settings()
    # Файл читается в память целиком: при лимите в десятки МБ это допустимо.
    data = file.file.read(s.storage_max_file_mb * 1024 * 1024 + 1)
    try:
        f = save_file(
            db,
            storage,
            s,
            organization_id=user.organization_id,
            owner_id=user.id,
            name=file.filename or "file",
            mime=file.content_type or "",
            data=data,
        )
    except FileTooLarge as e:
        raise HTTPException(413, str(e)) from e
    audit_request(
        db,
        request,
        user,
        "file.uploaded",
        object_type="file",
        object_id=f.id,
        details={"name": f.original_name, "size": f.size, "sha256": f.sha256},
    )
    return f


@router.get("/{file_id}", response_model=FileOut)
def meta(
    file_id: int,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(current_user),
) -> StoredFile:
    return readable_file(db, user, file_id)


@router.get("/{file_id}/content")
def download(
    file_id: int,
    request: Request,
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(current_user),
    storage: FileStorage = Depends(get_storage),
) -> Response:
    f = readable_file(db, user, file_id)
    audit_request(db, request, user, "file.downloaded", object_type="file", object_id=f.id)
    return Response(
        storage.get(f.storage_key),
        media_type=f.mime,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f.original_name)}"},
    )
