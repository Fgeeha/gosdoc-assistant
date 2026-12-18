"""Таблицы модуля РЦК: проекты, документы проекта и версии их текста."""

import datetime as dt
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from gosdoc.core.db import Base


class RckProject(Base):
    """Проект повышения производительности на предприятии-участнике."""

    __tablename__ = "rck_projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(500))
    enterprise: Mapped[str] = mapped_column(String(500))
    flow: Mapped[str] = mapped_column(String(500), default="")  # пилотный поток
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # см. api.ProjectData
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RckDocument(Base):
    __tablename__ = "rck_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("rck_projects.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(50))  # имя файла из rck/forms
    number: Mapped[str] = mapped_column(String(100), default="")
    date: Mapped[dt.date | None] = mapped_column(Date)
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # значения полей формы
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft / approved
    is_draft: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RckDocumentVersion(Base):
    __tablename__ = "rck_document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("rck_documents.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB)  # блок формы → список абзацев
    checks: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict
    )  # ответы модели по чек-листу
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # источники, модель, промпт
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # None — черновик модели
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
