import ast
from datetime import date
from typing import Any, Optional

_ALLOWED_NODES = (
    ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
    ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.Is, ast.IsNot, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
    ast.Attribute, ast.Name, ast.Load, ast.Constant, ast.List, ast.Tuple, ast.Call,
    ast.IfExp,
)
_ROOTS = {"body", "query", "path"}


class RuleExpressionError(ValueError):
    pass


# значення відсутнього поля: хибне, будь-яке порівняння з ним дає False
class _Missing:

    def __bool__(self) -> bool:
        return False

    def __eq__(self, other: Any) -> bool:
        return isinstance(other, _Missing) or other is None

    def __hash__(self) -> int:
        return 0

    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()


# дозволено лише body/query/path, літерали, порівняння, арифметику й len(); решта відхиляється
def validate(expr: str) -> ast.Expression:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise RuleExpressionError(f"syntax error: {exc}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise RuleExpressionError(f"forbidden construct: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id not in _ROOTS | {"len", "None", "True", "False", "today"}:
            raise RuleExpressionError(f"unknown name: {node.id}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id == "len"):
            raise RuleExpressionError("only len() calls are allowed")
    return tree


def referenced_fields(expr: str) -> list[str]:
    out = []
    for node in ast.walk(validate(expr)):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in _ROOTS:
            out.append(f"{node.value.id}.{node.attr}")
    return sorted(set(out))


def _eval(node: ast.AST, env: dict[str, dict]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e, env) for e in node.elts]
    if isinstance(node, ast.Name):
        if node.id == "today":
            return date.today().isoformat()
        return env.get(node.id, {}) if node.id in _ROOTS else {"None": None, "True": True, "False": False}.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _eval(node.value, env)
        return base.get(node.attr, MISSING) if isinstance(base, dict) else MISSING
    if isinstance(node, ast.BoolOp):
        values = (_eval(v, env) for v in node.values)
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.UnaryOp):
        value = _eval(node.operand, env)
        return (not value) if isinstance(node.op, ast.Not) else -value
    if isinstance(node, ast.IfExp):
        return _eval(node.body, env) if _eval(node.test, env) else _eval(node.orelse, env)
    if isinstance(node, ast.Call):
        arg = _eval(node.args[0], env)
        return 0 if arg is MISSING else len(arg)
    if isinstance(node, ast.BinOp):
        left, right = _eval(node.left, env), _eval(node.right, env)
        if left is MISSING or right is MISSING:
            return MISSING
        ops = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
               ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: a % b}
        return ops[type(node.op)](left, right)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval(comparator, env)
            if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) and (left is MISSING or right is MISSING):
                return False
            try:
                ok = {
                    ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b,
                    ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
                    ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
                    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
                    ast.Is: lambda a, b: a is b, ast.IsNot: lambda a, b: a is not b,
                }[type(op)](left, right)
            except TypeError:
                return False
            if not ok:
                return False
            left = right
        return True
    raise RuleExpressionError(f"unsupported node {type(node).__name__}")


def evaluate(expr: str, body: Any = None, query: Optional[dict] = None, path: Optional[dict] = None) -> bool:
    tree = validate(expr)
    env = {"body": body if isinstance(body, dict) else {}, "query": query or {}, "path": path or {}}
    return bool(_eval(tree, env))
