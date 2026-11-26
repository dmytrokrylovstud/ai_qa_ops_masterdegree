import copy
import re
from typing import Any, Optional

from . import rule_expr
from .models import Endpoint, Rule

UNIQ = "{{$uniq}}"


# будує рядок, що відповідає простому регулярному виразу
def from_pattern(pattern: str) -> Optional[str]:
    body = pattern.strip("^$")
    out, i = [], 0
    classes = {"d": "1", "w": "a", "s": " "}
    try:
        while i < len(body):
            ch = body[i]
            if ch == "[":
                end = body.index("]", i)
                cls = body[i + 1:end]
                atom = cls[0] if cls[0] != "^" else "x"
                if len(cls) >= 3 and cls[1] == "-":
                    atom = cls[0]
                i = end + 1
            elif ch == "\\":
                atom = classes.get(body[i + 1], body[i + 1])
                i += 2
            elif ch == "(" or ch == ")" or ch == "|":
                return None
            else:
                atom = "a" if ch == "." else ch
                i += 1
            count = 1
            if i < len(body) and body[i] in "?*+{":
                if body[i] == "{":
                    end = body.index("}", i)
                    parts = body[i + 1:end].split(",")
                    lo = int(parts[0] or 0)
                    if len(parts) == 1:
                        count = lo
                    else:
                        hi = int(parts[1]) if parts[1] else None
                        count = max(lo, 1) + 1 if hi is None else min(max(lo, 1) + 1, hi)
                    i = end + 1
                else:
                    count = {"?": 1, "*": 2, "+": 2}[body[i]]
                    i += 1
            out.append(atom * count)
    except (ValueError, IndexError):
        return None
    value = "".join(out)
    return value if re.fullmatch(pattern.strip("^$"), value) else None


def _rules_for(rules: list[Rule], target: str) -> list[Rule]:
    return [r for r in rules if r.target == target]


def value_for(schema: Optional[dict[str, Any]], target: str, rules: list[Rule], name: str = "") -> Any:
    schema = schema or {}
    constraint: dict[str, Any] = {}
    for key in ("minimum", "maximum", "minLength", "maxLength"):
        if key in schema:
            constraint[key] = schema[key]
    enum = schema.get("enum")
    fmt = schema.get("format")
    unique = False
    pattern = schema.get("pattern")
    example = schema.get("example")
    for r in _rules_for(rules, target):
        c = r.constraint
        if r.type == "range":
            if c.get("min") is not None:
                constraint["minimum"] = max(constraint.get("minimum", c["min"]), c["min"])
            if c.get("max") is not None:
                constraint["maximum"] = min(constraint.get("maximum", c["max"]), c["max"])
        elif r.type == "length":
            if c.get("min_length") is not None:
                constraint["minLength"] = c["min_length"]
            if c.get("max_length") is not None:
                constraint["maxLength"] = c["max_length"]
        elif r.type == "enum" and c.get("enum"):
            enum = c["enum"]
        elif r.type == "format":
            fmt = c.get("format") or fmt
        elif r.type == "unique":
            unique = True
        elif r.type == "pattern":
            pattern = c.get("pattern") or pattern
        if c.get("example") not in (None, "") and example is None:
            example = c["example"]

    if example is not None and not unique and not enum:
        if schema.get("type") == "integer" and isinstance(example, str) and example.lstrip("-").isdigit():
            return int(example)
        return example
    if enum:
        return enum[0]
    if "default" in schema and not unique:
        return schema["default"]

    stype = schema.get("type") or ("object" if "properties" in schema else "string")
    if isinstance(stype, list):
        stype = next((t for t in stype if t != "null"), "string")
    if stype == "integer":
        lo, hi = constraint.get("minimum"), constraint.get("maximum")
        if lo is not None and hi is not None:
            return int((lo + hi) // 2)
        if lo is not None:
            return int(lo) + 1
        if hi is not None:
            return min(int(hi), 1)
        return 1
    if stype == "number":
        lo, hi = constraint.get("minimum"), constraint.get("maximum")
        if lo is not None and hi is not None:
            return round((lo + hi) / 2, 2)
        if lo is not None:
            return float(lo) + 10.5
        return 10.5
    if stype == "boolean":
        return True
    if stype == "array":
        item = value_for(schema.get("items"), target + "[]", rules)
        return [item] if schema.get("minItems", 1) else []
    if stype == "object":
        return build_object(schema, target, rules)
    if pattern:
        generated = from_pattern(pattern)
        if generated is not None:
            return generated
    if fmt == "email":
        return f"qa.{UNIQ}@example.com"
    if fmt == "date":
        return "2030-01-15"
    if fmt == "date-time":
        return "2030-01-15T10:00:00Z"
    if fmt == "uuid":
        return "3fa85f64-5717-4562-b3fc-2c963f66afa6"
    if fmt in {"uri", "url"}:
        return "https://example.com/resource"
    base = re.sub(r"\W", "", name or target.split(".")[-1]) or "value"
    min_len, max_len = constraint.get("minLength"), constraint.get("maxLength")
    if unique:
        # виконавець замінює {{$uniq}} на 8-символьний токен
        value = f"{base}_{UNIQ}" if max_len is None or len(base) + 9 <= max_len else UNIQ
    else:
        value = f"test_{base}"
        if max_len is not None and len(value) > max_len:
            value = "a" * max(min_len or 1, min(max_len, 5))
    if min_len is not None and len(value) < min_len:
        value = value + "a" * (min_len - len(value))
    return value


def build_object(schema: dict[str, Any], prefix: str, rules: list[Rule], include_optional: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {}
    required = set(schema.get("required") or [])
    required |= {r.target.split(".")[-1] for r in rules if r.type == "required" and r.target.startswith(prefix + ".") and r.target.count(".") == prefix.count(".") + 1}
    for name, prop in (schema.get("properties") or {}).items():
        if not isinstance(prop, dict) or prop.get("readOnly"):
            continue
        target = f"{prefix}.{name}"
        if prop.get("x-from-docs") and name not in required and not any(
                r.target == target and (r.type in {"enum", "range", "length", "pattern"} or r.constraint.get("example"))
                for r in rules):
            continue  # поле відоме лише з тексту, валідне значення невідоме
        if name in required or include_optional or "example" in prop:
            out[name] = value_for(prop, target, rules, name)
    return out


# прибирає необов'язкові поля, через які бізнес-умова стає хибною
def _satisfy_conditions(body: Any, query: dict, path: dict, rules: list[Rule]) -> Any:
    if not isinstance(body, dict):
        return body
    for r in rules:
        if not r.condition:
            continue
        try:
            if rule_expr.evaluate(r.condition, body, query, path):
                continue
            for ref in rule_expr.referenced_fields(r.condition):
                root, _, field = ref.partition(".")
                if root == "body" and field in body:
                    trial = {k: v for k, v in body.items() if k != field}
                    if rule_expr.evaluate(r.condition, trial, query, path):
                        body = trial
                        break
        except rule_expr.RuleExpressionError:
            continue
    return body


def valid_request(ep: Endpoint, path_bindings: Optional[dict[str, Any]] = None, minimal: bool = False) -> dict[str, Any]:
    path_bindings = path_bindings or {}
    example = next((e for e in ep.examples if e.get("body") is not None or e.get("query")), None)
    path_params, query = {}, {}
    for p in ep.parameters:
        loc, name = p.get("in"), p.get("name")
        if loc == "path":
            path_params[name] = path_bindings.get(name, value_for(p.get("schema"), f"path.{name}", ep.rules, name))
        elif loc == "query" and (p.get("required") or any(r.target == f"query.{name}" and r.type == "required" for r in ep.rules)):
            query[name] = p.get("example", value_for(p.get("schema"), f"query.{name}", ep.rules, name))
    body = None
    if ep.request_body_schema:
        body = build_object(ep.request_body_schema, "body", ep.rules, include_optional=not minimal) if (ep.request_body_schema.get("properties")) else value_for(ep.request_body_schema, "body", ep.rules)
        if example and isinstance(example.get("body"), dict) and isinstance(body, dict) and not minimal:
            for k, v in example["body"].items():
                if k in body and not (isinstance(body[k], str) and UNIQ in body[k]):
                    body[k] = v
    elif example and example.get("body") is not None:
        body = copy.deepcopy(example["body"])
    body = _satisfy_conditions(body, query, path_params, ep.rules)
    return {"path_params": path_params, "query_params": query, "headers": {}, "body": body}


def wrong_type_value(schema: Optional[dict[str, Any]]) -> Any:
    stype = (schema or {}).get("type", "string")
    if isinstance(stype, list):
        stype = next((t for t in stype if t != "null"), "string")
    return {"integer": "not-a-number", "number": "not-a-number", "boolean": "not-a-bool",
            "array": "not-an-array", "object": "not-an-object"}.get(stype, 12345)
