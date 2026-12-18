"""Правка введённого человеком: заглавные буквы в ФИО, предприятии и начале фразы.

Только регистр букв и точки в инициалах. Слова и опечатки не меняются: это решает человек.
"""

import re
from collections.abc import Callable
from typing import Any

from gosdoc.rck.registry import FormField

_L = "А-ЯЁа-яё"
_INITIALS = re.compile(rf"(?<![{_L}])([{_L}])\.\s?([{_L}])(?:\.|(?![{_L}.]))")
_WORD = re.compile(rf"[{_L}]+")
_PARTICLES = {"оглы", "кызы", "угли", "фон", "де", "ван", "дер"}
# Строка «ФИО, должность» без запятой: по этим словам видно, что имя закончилось.
_NOT_NAME = re.compile(
    r"(?:за|по|на|от|до|для|и|в|с|из)$|началь|директор|руковод|мастер|главн|инженер|замест|зам$|"
    r"технолог|специалист|бригадир|оператор|менеджер|экономист|председат|представ|сотруд|отдел|"
    r"цех|служб|групп|бухгалт|юрист|рабоч|слесар|член|секретар|консультант|эксперт|куратор",
    re.IGNORECASE,
)
_NAME_START = re.compile(
    rf"(?:[{_L}]\.\s?(?:[{_L}]\.\s?)?)?[{_L}]{{2,}}(?:-[{_L}]+)*"
    rf"(?:\s+[{_L}]\.(?:\s?[{_L}](?:\.|(?![{_L}])))?"
    rf"|\s+[{_L}]+\s+[{_L}]+(?:вич|вна|чна|оглы|кызы)(?![{_L}]))?",
    re.IGNORECASE,
)
# Фамилия с инициалами внутри фразы («обучить смену, иванов и.и.»); «и т.д.» сюда не подходит.
_SURNAME = re.compile(
    rf"(?<![{_L}-])([{_L}]{{2,}}(?:ов|ев|ёв|ин|ын|ский|цкий|ская|цкая|ко|ук|юк|ян|ич)(?:а|у|ой|ым)?)"
    rf"\s+(?!т\.\s?[дпекр]\.|п\.\s?п\.\s?\d)([{_L}])\.\s?([{_L}])\."
)
_LEGAL = re.compile(
    rf"(?<![{_L}])(?:ооо|оао|зао|пао|ао|ип|фгуп|гуп|муп|нпо|нпп|нпф)(?![{_L}])", re.IGNORECASE
)
_QUOTED = re.compile(r"((?:^|[\s(])[«„\"])([а-яё])")


def sentence(text: str) -> str:
    """Первая буква заглавная; «кВт» и подобное не трогаем."""
    first = re.match(r"[а-яё]+(?![А-ЯЁ])", text)
    text = text[0].upper() + text[1:] if first else text
    return _SURNAME.sub(lambda m: f"{_name(m[1])} {m[2].upper()}.{m[3].upper()}.", text)


def _name(word: str) -> str:
    return word[0].upper() + word[1:] if word not in _PARTICLES else word


def person(text: str) -> str:
    """«иванов и.и» → «Иванов И.И.»."""
    if text.isupper() and any(len(w) > 4 for w in _WORD.findall(text)):
        text = text.lower()  # набрано с Caps Lock
    text = _INITIALS.sub(lambda m: f"{m[1].upper()}.{m[2].upper()}.", text)
    return _WORD.sub(lambda m: _name(m[0]), text)


def people(text: str) -> str:
    """«иванов иван, начальник цеха» → «Иванов Иван, начальник цеха»: меняется только имя."""
    if _LEGAL.search(text):
        return enterprise(text)
    head, comma, tail = text.partition(",")
    words = [w for w in _WORD.findall(head) if len(w) > 1]
    if len(words) <= 3 and not re.search(r"\d", head) and not any(map(_NOT_NAME.match, words)):
        head = person(head)
    elif start := _NAME_START.match(head):
        head = person(start[0]) + head[start.end() :]
    return sentence(head + comma + tail)


def enterprise(text: str) -> str:
    """«ооо "завод"» → «ООО "Завод"»."""
    text = _LEGAL.sub(lambda m: m[0].upper(), sentence(text))
    return _QUOTED.sub(lambda m: m[1] + m[2].upper(), text)


FORMATS: dict[str, Callable[[str], str]] = {
    "raw": str,
    "text": sentence,
    "person": person,
    "people": people,
    "enterprise": enterprise,
}


def tidy(value: Any, kind: str = "text") -> Any:
    if isinstance(value, list):
        return [FORMATS[kind](v.strip()) for v in value]
    return FORMATS[kind](value.strip())


def tidy_field(f: FormField, value: Any) -> Any:
    """Введённое значение поля; пустые строки и вычисляемые колонки таблицы не сохраняются."""
    if f.type == "table":
        formats = {c.key: c.format for c in f.columns if not c.formula and c.type != "blank"}
        rows = [{k: tidy(v, formats[k]) for k, v in r.items() if k in formats} for r in value]
        return [r for r in rows if any(r.values())]
    return tidy(value, f.format) if f.type in ("text", "list") else value.strip()
