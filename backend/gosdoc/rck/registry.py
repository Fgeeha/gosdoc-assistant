"""Описания форм документов РЦК: по одному файлу forms/<вид>.yaml.

`source: null` — форма ещё не сверена с методическими рекомендациями ФЦК; это видно
в интерфейсе и в заключении к документу.
"""

from functools import cache
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

# Поля карточки проекта, на которые может ссылаться `from`.
PROJECT_KEYS = (
    "enterprise",
    "flow",
    "started_on",
    "team",
    "head_position",
    "head_name",
    "pm_position",
    "pm_name",
)
# Есть у каждого документа: исходные сведения для модели, в сам документ не попадают.
NOTES = "notes"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)


class FormField(_Frozen):
    key: str
    label: str
    type: Literal["text", "date", "list"] = "text"
    format: Literal["text", "person", "people", "enterprise"] = "text"  # см. tidy
    required: bool = False
    source_key: str | None = Field(default=None, alias="from")


class Block(_Frozen):
    """Часть текста, которую пишет модель."""

    key: str
    label: str
    prompt: str
    numbered: bool = False
    skeleton: list[str]


class Signer(_Frozen):
    position: str
    name: str


class CheckItem(_Frozen):
    id: str
    text: str
    source: str | None = None  # пункт МР или критерий МУ


class Form(_Frozen):
    name: str
    order: int  # место в списке видов документов
    stage: str
    source: str | None
    heading: str
    title: str
    fields: list[FormField]
    layout: list[str]  # порядок полей и блоков в документе
    blocks: list[Block]
    signers: list[Signer]
    checklist: list[CheckItem]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        fields, blocks = [f.key for f in self.fields], [b.key for b in self.blocks]
        keys = fields + blocks
        if len(set(keys)) != len(keys) or NOTES in keys:
            raise ValueError("ключи полей и блоков должны быть уникальны")
        if unknown := set(self.layout) - set(keys):
            raise ValueError(f"layout: неизвестные ключи {sorted(unknown)}")
        if lost := set(blocks) - set(self.layout):
            raise ValueError(f"блоки не выводятся в документ: {sorted(lost)}")
        if unknown := {k for s in self.signers for k in (s.position, s.name)} - set(fields):
            raise ValueError(f"signers: неизвестные поля {sorted(unknown)}")
        if unknown := {f.source_key for f in self.fields if f.source_key} - set(PROJECT_KEYS):
            raise ValueError(f"from: нет в карточке проекта {sorted(unknown)}")
        return self

    def skeleton(self) -> dict[str, list[str]]:
        return {b.key: list(b.skeleton) for b in self.blocks}


@cache
def forms() -> dict[str, Form]:
    """Вид документа → описание формы."""
    folder = Path(__file__).parent / "forms"
    found = {
        p.stem: Form.model_validate(yaml.safe_load(p.read_text("utf-8")))
        for p in folder.glob("*.yaml")
    }
    return dict(sorted(found.items(), key=lambda item: item[1].order))


@cache
def prompts() -> dict[str, dict[str, Any]]:
    data: dict[str, dict[str, Any]] = yaml.safe_load(
        (Path(__file__).parent / "prompts.yaml").read_text("utf-8")
    )
    return data
