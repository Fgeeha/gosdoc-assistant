"""Описания форм документов РЦК: по одному файлу forms/<вид>.yaml.

`source: null` — форма ещё не сверена с методическими рекомендациями ФЦК; это видно
в интерфейсе и в заключении к документу.
"""

from functools import cache
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from gosdoc.rck import calc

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
RESULTS_KEY = "results"
CYCLE = "cycle"  # номер цикла улучшений: данные берутся только из документа того же цикла


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)


class Column(_Frozen):
    """Колонка таблицы; formula — значение считает код (см. calc)."""

    key: str
    label: str
    type: Literal["text", "number", "blank"] = "text"  # blank — место для подписи от руки
    format: Literal["raw", "text", "person", "people"] = "raw"  # см. tidy
    required: bool = True
    formula: str | None = None
    width: int = 1  # относительная ширина в документе


class FormField(_Frozen):
    key: str
    label: str
    type: Literal["text", "date", "list", "number", "choice", "table"] = "text"
    format: Literal["raw", "text", "person", "people", "enterprise"] = "text"  # см. tidy
    required: bool = False
    # Ключ карточки проекта или «форма.поле» — взять из другого документа проекта.
    source_key: str | None = Field(default=None, alias="from")
    options: list[str] = []  # для choice
    columns: list[Column] = []  # для table
    rows: list[dict[str, str]] = []  # строки, с которых начинается новый документ


class Result(_Frozen):
    """Показатель, который считает код по таблицам и числовым полям."""

    key: str
    label: str
    formula: str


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
    output: Literal["docx", "xlsx", "pptx", "map"] = "docx"  # map — карта потока в PPTX
    numbered: bool = True  # у документа есть регистрационный номер
    heading: str
    title: str
    fields: list[FormField]
    results: list[Result] = []
    layout: list[str]  # порядок полей, блоков и расчётных показателей (results) в документе
    blocks: list[Block] = []
    signers: list[Signer] = []
    checklist: list[CheckItem]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        fields, blocks = [f.key for f in self.fields], [b.key for b in self.blocks]
        keys = fields + blocks + [r.key for r in self.results]
        if len(set(keys)) != len(keys) or {NOTES, RESULTS_KEY} & set(keys):
            raise ValueError("ключи полей и блоков должны быть уникальны")
        if unknown := set(self.layout) - set(keys) - {RESULTS_KEY}:
            raise ValueError(f"layout: неизвестные ключи {sorted(unknown)}")
        if lost := set(blocks) - set(self.layout):
            raise ValueError(f"блоки не выводятся в документ: {sorted(lost)}")
        if unknown := {k for s in self.signers for k in (s.position, s.name)} - set(fields):
            raise ValueError(f"signers: неизвестные поля {sorted(unknown)}")
        own = {f.source_key for f in self.fields if f.source_key and "." not in f.source_key}
        if unknown := own - set(PROJECT_KEYS):
            raise ValueError(f"from: нет в карточке проекта {sorted(unknown)}")
        if self.output == "pptx" and RESULTS_KEY in self.layout:
            raise ValueError("презентация не выводит results: покажите показатели таблицей")
        self._check_formulas()
        if self.output == "xlsx":
            self._check_order()
        return self

    def _check_formulas(self) -> None:
        """Формула видит только обязательные числа и то, что посчитано до неё."""
        known = {f.key for f in self.fields if f.type == "number" and f.required}
        for table in (f for f in self.fields if f.type == "table"):
            row = {c.key for c in table.columns if c.type == "number" and c.required}
            row -= {c.key for c in table.columns if c.formula}
            for column in (c for c in table.columns if c.formula):
                if calc.calls(column.formula or "") & set(calc.TOTALS):
                    raise ValueError(
                        f"{table.key}.{column.key}: итог по таблице — только в results"
                    )
                if lost := calc.names(column.formula or "") - known - row:
                    raise ValueError(f"{table.key}.{column.key}: нет данных {sorted(lost)}")
                row.add(column.key)
            known |= {f"{table.key}.{key}" for key in row}
        for result in self.results:
            if "rank" in calc.calls(result.formula):
                raise ValueError(f"{result.key}: rank — только в колонке таблицы")
            if lost := calc.names(result.formula) - known:
                raise ValueError(f"{result.key}: нет данных {sorted(lost)}")
            known.add(result.key)

    def _check_order(self) -> None:
        """В XLSX формула ссылается на ячейки, поэтому её данные выводятся раньше неё."""
        place = {key: n for n, key in enumerate(self.layout)}
        fields = {f.key for f in self.fields}

        def check(names: set[str], at: int, where: str) -> None:
            used = {name.split(".")[0] for name in names} & fields  # «таблица.колонка» → таблица
            if late := sorted(k for k in used if place.get(k, len(self.layout)) >= at):
                raise ValueError(f"{where}: в layout поля {late} должны стоять раньше")

        for table in (f for f in self.fields if f.type == "table"):
            for column in (c for c in table.columns if c.formula):
                check(calc.names(column.formula or ""), place.get(table.key, 0), table.key)
        for result in self.results:
            check(calc.names(result.formula), place.get(RESULTS_KEY, 0), result.key)

    def skeleton(self) -> dict[str, list[str]]:
        return {b.key: list(b.skeleton) for b in self.blocks}

    def value_keys(self) -> set[str]:
        return {f.key for f in self.fields} | {r.key for r in self.results}

    def extension(self) -> str:
        return "pptx" if self.output == "map" else self.output


@cache
def forms() -> dict[str, Form]:
    """Вид документа → описание формы."""
    folder = Path(__file__).parent / "forms"
    found = {
        p.stem: Form.model_validate(yaml.safe_load(p.read_text("utf-8")))
        for p in folder.glob("*.yaml")
    }
    known = {f"{t}.{key}" for t, form in found.items() for key in form.value_keys()}
    for name, form in found.items():
        links = {f.source_key for f in form.fields if f.source_key and "." in f.source_key}
        if lost := links - known:
            raise ValueError(f"{name}: from ссылается на неизвестные поля {sorted(lost)}")
    return dict(sorted(found.items(), key=lambda item: item[1].order))


@cache
def prompts() -> dict[str, dict[str, Any]]:
    data: dict[str, dict[str, Any]] = yaml.safe_load(
        (Path(__file__).parent / "prompts.yaml").read_text("utf-8")
    )
    return data
