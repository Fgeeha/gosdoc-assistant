"""Расчёты форм РЦК: одна формула из YAML считается здесь и попадает в XLSX.

Формула — арифметика над ключами колонок, числовых полей и показателей: `(before - after) * n`.
Функции: sum(таблица.колонка), min(таблица.колонка), rank(колонка) — место по убыванию,
positive(ключ) — значение, если оно больше нуля. Если в колонке есть пустая ячейка, итога нет:
неполная сумма выглядела бы готовым числом.
"""

import ast
import operator
import re
from collections.abc import Callable, Mapping
from decimal import ROUND_HALF_UP, Decimal, DecimalException

LIMIT = Decimal(10) ** 24  # больше не помещается в точность Decimal
_NUMBER = re.compile(r"-?\d{1,12}(?:[.,]\d{1,6})?")
_OPS: dict[type[ast.operator], tuple[Callable[[Decimal, Decimal], Decimal], str]] = {
    ast.Add: (operator.add, "+"),
    ast.Sub: (operator.sub, "-"),
    ast.Mult: (operator.mul, "*"),
    ast.Div: (operator.truediv, "/"),
}
TOTALS: dict[str, Callable[[list[Decimal]], Decimal]] = {
    "sum": lambda v: sum(v, Decimal(0)),
    "min": min,
}
Columns = Mapping[str, list[Decimal | None]]  # «таблица.колонка» → значения по строкам


def parse_number(text: str) -> Decimal | None:
    """«1 200,5» → 1200.5; не число — None."""
    raw = re.sub(r"[   ]", "", text).replace("−", "-")
    return Decimal(raw.replace(",", ".")) if _NUMBER.fullmatch(raw) else None


def show_number(value: Decimal) -> str:
    """Не больше двух знаков после запятой, разряды через пробел: «1 200,5»."""
    text = f"{value.quantize(Decimal('0.01'), ROUND_HALF_UP):,f}"
    text = text.rstrip("0").rstrip(".")
    return ("0" if text == "-0" else text).replace(",", " ").replace(".", ",")


def parse(formula: str) -> ast.expr:
    """Разбор с проверкой: кроме арифметики и известных функций ничего не допускается."""
    tree = ast.parse(formula, mode="eval").body
    _names(tree)
    return tree


def _names(node: ast.expr) -> set[str]:
    match node:
        case ast.BinOp(left=left, op=op, right=right) if type(op) in _OPS:
            return _names(left) | _names(right)
        case ast.Constant(value=int() | float()):
            return set()
        case ast.Name(id=name):
            return {name}
        case ast.Call(func=ast.Name(id=fn), args=[ast.Attribute(value=ast.Name(id=t), attr=c)]) if (
            fn in TOTALS
        ):
            return {f"{t}.{c}"}
        case ast.Call(func=ast.Name(id="rank" | "positive"), args=[ast.Name(id=name)]):
            return {name}
    raise ValueError(f"недопустимая формула: {ast.unparse(node)}")


def names(formula: str) -> set[str]:
    """Ключи, от которых зависит формула; итог по таблице — как «таблица.колонка»."""
    return _names(parse(formula))


def calls(formula: str) -> set[str]:
    """Функции, которые использует формула."""
    return {
        n.func.id
        for n in ast.walk(parse(formula))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }


def evaluate(
    formula: str,
    known: Mapping[str, Decimal | None],
    columns: Columns,
    peers: Mapping[str, list[Decimal | None]] | None = None,
) -> Decimal | None:
    """Значение формулы; нет данных или деление на ноль — None. peers — колонки той же таблицы."""

    def walk(node: ast.expr) -> Decimal | None:
        match node:
            case ast.BinOp(left=left, op=op, right=right):
                a, b = walk(left), walk(right)
                return None if a is None or b is None else _OPS[type(op)][0](a, b)
            case ast.Constant(value=value):
                return Decimal(str(value))
            case ast.Name(id=name):
                return known.get(name)
            case ast.Call(func=ast.Name(id="rank"), args=[ast.Name(id=name)]):
                own = known.get(name)
                others = [v for v in (peers or {}).get(name, []) if v is not None]
                return None if own is None else Decimal(1 + sum(v > own for v in others))
            case ast.Call(func=ast.Name(id="positive"), args=[ast.Name(id=name)]):
                own = known.get(name)
                return own if own is not None and own > 0 else None
            case ast.Call(func=ast.Name(id=fn), args=[ast.Attribute() as a]):
                column = columns.get(ast.unparse(a), [])
                found = [v for v in column if v is not None]
                if not found or len(found) < len(column):
                    return None
                return TOTALS[fn](found)
        raise ValueError("недопустимая формула")

    try:
        result = walk(parse(formula))
        return result if result is not None and abs(result) < LIMIT else None
    except DecimalException:  # деление на ноль
        return None


def to_excel(formula: str, cell: Mapping[str, str], ranges: Mapping[str, str]) -> str:
    """Та же формула для XLSX. cell — адреса ключей, ranges — диапазоны колонок."""

    def walk(node: ast.expr) -> str:
        match node:
            case ast.BinOp(left=left, op=op, right=right):
                return f"({walk(left)}{_OPS[type(op)][1]}{walk(right)})"
            case ast.Constant(value=value):
                return str(value)
            case ast.Name(id=name):
                return cell[name]
            case ast.Call(func=ast.Name(id="rank"), args=[ast.Name(id=name)]):
                return f"RANK({cell[name]},{ranges[name]})"
            case ast.Call(func=ast.Name(id="positive"), args=[ast.Name(id=name)]):
                return f"IF({cell[name]}>0,{cell[name]},NA())"  # NA скроет IFERROR
            case ast.Call(func=ast.Name(id=fn), args=[ast.Attribute() as a]):
                cells = ranges[ast.unparse(a)]
                return f'IF(COUNT({cells})<ROWS({cells}),"",{fn.upper()}({cells}))'
        raise ValueError("недопустимая формула")

    used = sorted(cell[n] for n in names(formula) if "." not in n)
    expression = walk(parse(formula))
    if used:  # пустая ячейка для Excel — ноль, а у нас — нет данных
        expression = f'IF(COUNT({",".join(used)})<{len(used)},"",{expression})'
    return f'=IFERROR({expression},"")'
