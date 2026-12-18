"""Схемы запросов и ответов API модуля РЦК."""

import datetime as dt
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field, field_validator

from gosdoc.rck import tidy
from gosdoc.rck.registry import forms
from gosdoc.rck.values import plain

Short = Annotated[str, Field(max_length=500), AfterValidator(plain)]
Long = Annotated[str, Field(max_length=10000), AfterValidator(plain)]
Lines = Annotated[
    list[Annotated[str, Field(max_length=5000), AfterValidator(plain)]], Field(max_length=100)
]

# Введённое в карточке приводится в порядок при сохранении, как и поля документа.
Phrase = Annotated[Short, AfterValidator(tidy.sentence)]
Person = Annotated[Short, AfterValidator(tidy.person)]

Rows = Annotated[
    list[
        dict[
            Annotated[str, Field(max_length=50)],
            Annotated[str, Field(max_length=2000), AfterValidator(plain)],
        ]
    ],
    Field(max_length=100),
]


class ProjectData(BaseModel):
    """Карточка проекта: отсюда заполняются одинаковые поля всех документов."""

    inn: Short = ""
    started_on: dt.date | None = None
    head_position: Phrase = ""
    head_name: Person = ""
    pm_position: Phrase = ""
    pm_name: Person = ""
    team: Annotated[Lines, AfterValidator(lambda v: tidy.tidy(v, "people"))] = Field(
        default_factory=list
    )  # «ФИО, должность»
    goals: Annotated[Long, AfterValidator(tidy.sentence)] = ""
    baseline: Annotated[Long, AfterValidator(tidy.sentence)] = ""  # исходные показатели


class ProjectIn(BaseModel):
    name: Phrase = Field(min_length=1)
    enterprise: Annotated[Short, AfterValidator(tidy.enterprise)] = Field(min_length=1)
    flow: Phrase = ""
    data: ProjectData = Field(default_factory=ProjectData)


class ProjectOut(BaseModel):
    id: int
    name: str
    enterprise: str
    flow: str
    data: dict[str, Any]
    owner_name: str | None
    can_edit: bool
    created_at: dt.datetime


class DocumentRow(BaseModel):
    id: int
    type: str
    name: str
    stage: str
    number: str
    date: dt.date | None
    status: str
    version: int | None
    cycle: str | None  # номер цикла улучшений
    gaps: int  # незаполненные поля, пометки «уточнить» и неподтверждённые факты


class ProjectDetail(ProjectOut):
    documents: list[DocumentRow]


class DocumentCreate(BaseModel):
    type: str

    @field_validator("type")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in forms():
            raise ValueError(f"Неизвестный вид документа: {v}")
        return v


class DocumentUpdate(BaseModel):
    number: Short = Field(default="", max_length=100)
    date: dt.date | None = None
    fields: dict[str, Long | Lines | Rows] = Field(default_factory=dict)
    body: dict[str, Lines] | None = None  # None — сохранить только поля, без новой версии


class VersionOut(BaseModel):
    version: int
    author_name: str | None
    body: dict[str, Any]
    checks: dict[str, Any]
    meta: dict[str, Any]
    created_at: dt.datetime


class JobState(BaseModel):
    kind: str
    status: str
    error: str | None


class DocumentDetail(BaseModel):
    id: int
    project_id: int
    project_name: str
    type: str
    name: str
    verified: bool  # форма сверена с методическими рекомендациями
    number: str
    date: dt.date | None
    fields: dict[str, Any]  # введённые в документе
    values: dict[str, Any]  # с подстановкой из ранних документов и карточки проекта
    inherited: dict[str, str]  # поле карточки → ранний документ, из которого взято значение
    status: str
    can_edit: bool
    can_approve: bool
    body: dict[str, Any]
    versions: list[VersionOut]
    review: dict[str, Any]
    materials: dict[str, bool]  # какие материалы ФЦК загружены
    job: JobState | None
    digest: str


class TemplateOut(BaseModel):
    type: str
    name: str
    file_name: str | None
    variables: list[str]


class ApproveIn(BaseModel):
    digest: str  # отпечаток содержания, которое руководитель видел на экране


class TemplateIn(BaseModel):
    file_id: int
