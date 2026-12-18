"""Модуль РЦК: проекты, документы, версии.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)


def _org() -> sa.Column[int]:
    return sa.Column(
        "organization_id", sa.Integer, sa.ForeignKey("organizations.id"), nullable=False, index=True
    )


def _parent(column: str, target: str) -> sa.Column[int]:
    return sa.Column(
        column, sa.Integer, sa.ForeignKey(target, ondelete="CASCADE"), nullable=False, index=True
    )


def upgrade() -> None:
    op.create_table(
        "rck_projects",
        sa.Column("id", sa.Integer, primary_key=True),
        _org(),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("enterprise", sa.String(500), nullable=False),
        sa.Column("flow", sa.String(500), nullable=False, server_default=""),
        sa.Column("data", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), index=True),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "rck_documents",
        sa.Column("id", sa.Integer, primary_key=True),
        _org(),
        _parent("project_id", "rck_projects.id"),
        sa.Column("type", sa.String(50), nullable=False),
        sa.Column("number", sa.String(100), nullable=False, server_default=""),
        sa.Column("date", sa.Date),
        sa.Column("fields", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("is_draft", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "rck_document_versions",
        sa.Column("id", sa.Integer, primary_key=True),
        _parent("document_id", "rck_documents.id"),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("body", postgresql.JSONB, nullable=False),
        sa.Column("checks", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("meta", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("author_id", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("document_id", "version"),
    )


def downgrade() -> None:
    for table in ("rck_document_versions", "rck_documents", "rck_projects"):
        op.drop_table(table)
