import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Optional

from . import rule_expr
from .config import get_settings
from .llm import UsageMeter, complete_json
from .models import Endpoint, Rule
from .openapi_parser import resource_name

RULE_TYPES = ["range", "length", "enum", "format", "pattern", "required", "unique", "dependency", "business", "state"]

_ENDPOINT_MENTION = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+`?(/[\w/{}:.\-]*)`?", re.I)


@dataclass
class Section:
    doc: str
    heading: str
    text: str
    line: int

    @property
    def ref(self) -> str:
        return f"{self.doc}#L{self.line}"


def split_sections(doc_name: str, text: str) -> list[Section]:
    sections: list[Section] = []
    heading, buf, start = "", [], 1
    for idx, line in enumerate(text.splitlines(), start=1):
        if re.match(r"^#{1,6}\s", line):
            if "".join(buf).strip():
                sections.append(Section(doc_name, heading, "\n".join(buf).strip(), start))
            heading, buf, start = line.lstrip("#").strip(), [line], idx
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append(Section(doc_name, heading, "\n".join(buf).strip(), start))
    return sections


def _norm_path(path: str) -> list[str]:
    return ["{}" if s.startswith("{") or s.startswith(":") else s.lower() for s in path.strip("/").split("/") if s]


def link_endpoints(section: Section, endpoints: list[Endpoint]) -> list[Endpoint]:
    mentions = _ENDPOINT_MENTION.findall(section.text)
    if mentions:
        found = []
        for method, path in mentions:
            path = path.rstrip(".,;:")
            for ep in endpoints:
                if ep.method == method.upper() and _norm_path(ep.path) == _norm_path(path) and ep not in found:
                    found.append(ep)
        if found:
            return found
    words = set(re.findall(r"[a-z]+", (section.heading + " " + section.text[:400]).lower()))
    by_resource = []
    for ep in endpoints:
        res = resource_name(ep.path).lower()
        if res in words or res + "s" in words or (res.endswith("y") and res[:-1] + "ies" in words):
            by_resource.append(ep)
    return by_resource


def endpoint_fields(ep: Endpoint) -> dict[str, str]:
    fields: dict[str, str] = {}
    for p in ep.parameters:
        fields[f"{p.get('in', 'query')}.{p.get('name')}"] = (p.get("schema") or {}).get("type", "string")
    schema = ep.request_body_schema or {}
    for name, prop in (schema.get("properties") or {}).items():
        fields[f"body.{name}"] = (prop or {}).get("type", "string") if isinstance(prop, dict) else "string"
        for sub, subprop in ((prop or {}).get("properties") or {}).items() if isinstance(prop, dict) else []:
            fields[f"body.{name}.{sub}"] = (subprop or {}).get("type", "string")
    return fields


# Екстракція правил через LLM

_NULLABLE_NUM = {"type": ["number", "null"]}
_NULLABLE_INT = {"type": ["integer", "null"]}

EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "analysis": {"type": "string", "description": "Step-by-step reasoning before emitting rules."},
        "rules": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "operation_id": {"type": "string"},
                    "type": {"type": "string", "enum": RULE_TYPES},
                    "target": {"type": "string"},
                    "min": _NULLABLE_NUM,
                    "max": _NULLABLE_NUM,
                    "min_length": _NULLABLE_INT,
                    "max_length": _NULLABLE_INT,
                    "enum_values": {"type": ["array", "null"], "items": {"type": "string"}},
                    "format": {"type": ["string", "null"]},
                    "pattern": {"type": ["string", "null"], "description": "regular expression for pattern rules"},
                    "example": {"type": ["string", "null"], "description": "a valid example value quoted in the text"},
                    "state_kind": {"type": ["string", "null"], "enum": ["non_empty", "empty", "exists", "other", None]},
                    "condition": {"type": "string"},
                    "expected_status": {"type": "array", "items": {"type": "integer"}},
                    "description": {"type": "string"},
                    "quote": {"type": "string"},
                    "confidence": {"type": "number"},
                },
                "required": ["operation_id", "type", "target", "min", "max", "min_length", "max_length",
                             "enum_values", "format", "pattern", "example", "state_kind", "condition", "expected_status",
                             "description", "quote", "confidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["analysis", "rules"],
    "additionalProperties": False,
}

EXTRACTION_SYSTEM = """You are a senior QA analyst. You read informal API documentation and extract \
testable rules for the given API operations.

Guidelines:
1. Identify the parameter or body field a sentence talks about, using the field names listed for the operation \
(targets look like body.<field>, query.<name>, path.<name>, header.<name>).
2. Extract only rules that are explicitly stated. Interpret the text in the LEAST restrictive way; never invent \
limits that are not written. If the text states no rule, return an empty list.
3. Rule types: range (numeric min/max), length (string length), enum (allowed values), format (email, date, uri, uuid), \
pattern, required, unique (value must be unique among existing resources), dependency (one field requires another), \
business (any other condition on the request), state (precondition on server state, e.g. resource must exist first).
4. If a rule depends on SERVER-SIDE state that is not part of the request (an existing resource, stock level, \
cart contents or total, previous actions), use type `state`: set `target` to the request field the rule restricts or \
the field that identifies the resource, leave `condition` empty and explain the precondition in `description`. \
Set `state_kind`: non_empty (the resource must already contain child items, e.g. a cart with items), empty (it must \
have no children, e.g. a project without tasks), exists (it must exist), other.
For pattern rules put a regular expression into `pattern`; whenever the text gives a valid example value, copy it \
into `example`. Dates relative to now can use the name `today` (ISO date string) in conditions, e.g. \
"not body.due_date or body.due_date >= today".
5. For dependency/business rules over request fields only, write `condition`: a Python boolean expression over `body`, `query`, `path` that is \
TRUE for a VALID request, e.g. "not body.promo_code or body.total >= 50". Use only attribute access, comparisons, \
and/or/not, arithmetic and len(). Leave `condition` empty for other types.
6. `expected_status` — status codes the documentation says the API returns when the rule is violated \
(default [400, 422]; uniqueness conflicts usually [409]).
7. `quote` MUST be copied verbatim from the documentation text. `confidence` is your probability (0..1) that the rule \
is correct. `description` is a short Ukrainian sentence.
Before emitting rules, think step by step in `analysis`: list the fields mentioned, the claim made about each, and \
whether it is a hard rule or just an illustration."""

FEW_SHOT = [
    (
        "Operations:\n- createUser: POST /users fields: body.email(string), body.age(integer), body.nickname(string)\n\n"
        "Documentation:\n### Users\nEvery user needs a valid email. Users must be at least 18 years old; we do not "
        "store people older than 120. The nickname is shown in the UI, for example `neo`.",
        {
            "analysis": "Fields: email, age, nickname. 'valid email' -> format email. 'at least 18' and 'older than 120' -> "
                        "range 18..120 on body.age. Nickname example 'neo' is an illustration, not a rule.",
            "rules": [
                {"operation_id": "createUser", "type": "format", "target": "body.email", "min": None, "max": None,
                 "min_length": None, "max_length": None, "enum_values": None, "format": "email", "pattern": None, "example": None, "state_kind": None, "condition": "",
                 "expected_status": [400, 422], "description": "email має бути валідною адресою",
                 "quote": "Every user needs a valid email", "confidence": 0.9},
                {"operation_id": "createUser", "type": "range", "target": "body.age", "min": 18, "max": 120,
                 "min_length": None, "max_length": None, "enum_values": None, "format": None, "pattern": None, "example": None, "state_kind": None, "condition": "",
                 "expected_status": [400, 422], "description": "вік від 18 до 120",
                 "quote": "Users must be at least 18 years old; we do not store people older than 120", "confidence": 0.85},
            ],
        },
    ),
    (
        "Operations:\n- createPayment: POST /payments fields: body.method(string), body.card_number(string), body.amount(number)\n\n"
        "Documentation:\n## Payments\nWhen `method` is `card`, `card_number` is mandatory. Amount is in UAH.",
        {
            "analysis": "Fields: method, card_number, amount. Conditional requirement: method == 'card' implies card_number present "
                        "-> dependency with condition. 'Amount is in UAH' is a unit, not a constraint.",
            "rules": [
                {"operation_id": "createPayment", "type": "dependency", "target": "body.card_number", "min": None, "max": None,
                 "min_length": None, "max_length": None, "enum_values": None, "format": None, "pattern": None, "example": None, "state_kind": None,
                 "condition": "body.method != 'card' or body.card_number", "expected_status": [400, 422],
                 "description": "card_number обов'язковий для оплати карткою",
                 "quote": "When `method` is `card`, `card_number` is mandatory", "confidence": 0.9},
            ],
        },
    ),
    (
        "Operations:\n- createRefund: POST /refunds fields: body.order_id(integer), body.reason(string)\n\n"
        "Documentation:\n## Refunds\nA refund can only be requested for a delivered order; otherwise the API answers 409.",
        {
            "analysis": "Field order_id identifies the order. The rule depends on the server-side order status (delivered), "
                        "which is not a request field -> state rule on body.order_id, no condition, expected 409.",
            "rules": [
                {"operation_id": "createRefund", "type": "state", "target": "body.order_id", "min": None, "max": None,
                 "min_length": None, "max_length": None, "enum_values": None, "format": None, "pattern": None, "example": None, "state_kind": "other", "condition": "",
                 "expected_status": [409], "description": "повернення можливе лише для доставленого замовлення",
                 "quote": "A refund can only be requested for a delivered order", "confidence": 0.85},
            ],
        },
    ),
    (
        "Operations:\n- listItems: GET /items fields: query.page(integer)\n\nDocumentation:\n## Items\nItems are sorted by date.",
        {"analysis": "Only sorting behaviour is described; there is no request constraint.", "rules": []},
    ),
]


def _operations_block(endpoints: list[Endpoint]) -> str:
    lines = []
    for ep in endpoints:
        fields = ", ".join(f"{k}({v})" for k, v in endpoint_fields(ep).items()) or "no parameters"
        lines.append(f"- {ep.operation_id}: {ep.method} {ep.path} fields: {fields}")
    return "\n".join(lines)


def _normalize(text: str) -> str:
    return re.sub(r"[\s`*_]+", " ", text).strip().lower()


def is_grounded(quote: str, section_text: str) -> bool:
    q, s = _normalize(quote), _normalize(section_text)
    if not q:
        return False
    if q in s:
        return True
    tokens = re.findall(r"\w+", q)
    present = sum(1 for t in tokens if t in s)
    return bool(tokens) and present / len(tokens) >= 0.85


_FORMAT_RE = {"date": r"\d{4}-\d{2}-\d{2}", "date-time": r"\d{4}-\d{2}-\d{2}T.+", "email": r"[^@\s]+@[^@\s]+\.\w+",
              "uuid": r"[0-9a-fA-F-]{36}", "uri": r"https?://\S+"}


# відкидає плейсхолдери на кшталт 'YYYY-MM-DD', які модель копіює з прикладів
def _example_ok(example: str, raw: dict[str, Any]) -> bool:
    if raw.get("pattern"):
        try:
            return re.fullmatch(raw["pattern"].strip("^$"), example) is not None
        except re.error:
            return False
    fmt = raw.get("format")
    if fmt in _FORMAT_RE:
        return re.fullmatch(_FORMAT_RE[fmt], example) is not None
    return True


def _to_rule(raw: dict[str, Any], section: Section, ep: Endpoint, origin: str) -> Optional[Rule]:
    rtype, target = raw["type"], raw["target"].strip()
    fields = endpoint_fields(ep)
    if ep.origin == "postman" and target.startswith("body.") and target not in fields and target.count(".") == 1:
        # схема Postman-ендпоінту неповна, тому поле з документації її доповнює
        fields[target] = {"range": "integer", "length": "string", "enum": "string", "format": "string",
                          "pattern": "string"}.get(rtype, "string")
        schema = ep.request_body_schema if isinstance(ep.request_body_schema, dict) else {"type": "object", "properties": {}}
        schema.setdefault("properties", {})[target.split(".", 1)[1]] = {"type": fields[target], "x-from-docs": True}
        ep.request_body_schema = schema
    constraint: dict[str, Any] = {}
    if rtype == "range":
        constraint = {"min": raw.get("min"), "max": raw.get("max"), "type": fields.get(target, "number")}
    elif rtype == "length":
        if raw.get("min_length") is None and raw.get("max_length") is None:
            return None
        constraint = {"min_length": raw.get("min_length"), "max_length": raw.get("max_length")}
    elif rtype == "enum":
        values = raw.get("enum_values") or []
        if fields.get(target) in {"integer", "number"}:
            values = [float(v) if "." in v else int(v) for v in values if re.fullmatch(r"-?\d+(\.\d+)?", v)]
        constraint = {"enum": values}
    elif rtype == "format":
        constraint = {"format": raw.get("format")}
    elif rtype == "pattern":
        if not raw.get("pattern"):
            return None
        try:
            re.compile(raw["pattern"])
        except re.error:
            return None
        constraint = {"pattern": raw["pattern"]}
    elif rtype == "state":
        constraint = {"state": raw.get("state_kind") or "other"}
    example = raw.get("example")
    if example not in (None, "") and rtype not in {"state"} and _example_ok(example, raw):
        constraint["example"] = example
    elif rtype == "required":
        constraint = {"required": True}
    elif rtype == "unique":
        constraint = {"unique": True}
    condition = (raw.get("condition") or "").strip()
    if condition:
        try:
            refs = rule_expr.referenced_fields(condition)
        except rule_expr.RuleExpressionError:
            return None
        if any(r not in fields for r in refs):
            # умова стосується даних поза запитом (напр. суми кошика на сервері): це правило стану
            rtype, condition = "state", ""
            if target not in fields:
                target = next((r for r in refs if r in fields), "")
    if rtype in {"dependency", "business"} and not condition:
        return None
    if rtype not in {"state", "dependency", "business"} and target not in fields:
        return None
    return Rule(
        # правила стану розпізнаємо за формулюванням
        id=hashlib.sha1(f"{ep.operation_id}|{rtype}|{target}|{json.dumps(constraint, sort_keys=True)}|{condition}"
                        f"{'|' + _normalize(raw.get('quote', '')) if rtype == 'state' else ''}".encode()).hexdigest()[:10],
        type=rtype,
        target=target,
        constraint=constraint,
        condition=condition,
        expected_status=raw.get("expected_status") or [400, 422],
        description=raw.get("description", ""),
        quote=raw.get("quote", ""),
        confidence=float(raw.get("confidence", 0.5)),
        source=section.ref,
        origin=origin,
    )


# повертає лише правила, що пройшли перевірку обґрунтованості
def extract_rules_llm(section: Section, endpoints: list[Endpoint], meter: Optional[UsageMeter] = None) -> list[tuple[str, Rule]]:
    if not endpoints:
        return []
    messages: list[dict[str, str]] = []
    for user, answer in FEW_SHOT:
        messages.append({"role": "user", "content": user})
        messages.append({"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)})
    messages.append({"role": "user", "content": f"Operations:\n{_operations_block(endpoints)}\n\nDocumentation:\n{section.text}"})
    payload = complete_json(EXTRACTION_SYSTEM, messages, EXTRACTION_SCHEMA, "rule_extraction", meter=meter, temperature=0.0)

    by_id = {ep.operation_id: ep for ep in endpoints}
    threshold = get_settings().llm_min_confidence
    out = []
    for raw in payload.get("rules", []):
        ep = by_id.get(raw.get("operation_id"))
        if ep is None or raw.get("confidence", 0) < threshold or not is_grounded(raw.get("quote", ""), section.text):
            continue
        rule = _to_rule(raw, section, ep, origin="llm")
        if rule is not None:
            out.append((ep.operation_id, rule))
    return out


# Базовий regex-екстрактор (без LLM)

_REGEX_PATTERNS = [
    ("range", re.compile(r"\bbetween\s+(-?\d+(?:\.\d+)?)\s+and\s+(-?\d+(?:\.\d+)?)", re.I)),
    ("max_length", re.compile(r"\b(?:at most|up to|no more than|maximum of)\s+(\d+)\s+characters", re.I)),
    ("min_length", re.compile(r"\b(?:at least|minimum of)\s+(\d+)\s+characters", re.I)),
    ("unique", re.compile(r"\bmust be unique", re.I)),
]


def _field_before(text: str, pos: int, names: dict[str, str]) -> Optional[str]:
    sentence_start = max(text.rfind(".", 0, pos), text.rfind("\n\n", 0, pos)) + 1
    window = text[max(sentence_start, pos - 80):pos]
    found = [names[m.group(0)] for m in re.finditer(r"\w+", window) if m.group(0) in names]
    return found[-1] if found else None


def extract_rules_regex(section: Section, endpoints: list[Endpoint]) -> list[tuple[str, Rule]]:
    out = []
    for ep in endpoints:
        fields = endpoint_fields(ep)
        if ep.method not in {"POST", "PUT", "PATCH"} and not any(k.startswith("query.") for k in fields):
            continue
        short = {k.split(".", 1)[1]: k for k in fields if "." not in k.split(".", 1)[1]}
        for kind, pattern in _REGEX_PATTERNS:
            for m in pattern.finditer(section.text):
                target = _field_before(section.text, m.start(), short)
                if not target:
                    continue
                if kind == "range":
                    rtype, constraint = "range", {"min": float(m.group(1)), "max": float(m.group(2)), "type": fields[target]}
                    if fields[target] == "integer":
                        constraint.update(min=int(constraint["min"]), max=int(constraint["max"]))
                elif kind == "max_length":
                    rtype, constraint = "length", {"min_length": None, "max_length": int(m.group(1))}
                elif kind == "min_length":
                    rtype, constraint = "length", {"min_length": int(m.group(1)), "max_length": None}
                else:
                    rtype, constraint = "unique", {"unique": True}
                rid = hashlib.sha1(f"{ep.operation_id}|{rtype}|{target}|{json.dumps(constraint, sort_keys=True)}".encode()).hexdigest()[:10]
                quote = section.text[max(0, m.start() - 60):m.end()].split(".")[-1].strip()
                out.append((ep.operation_id, Rule(id=rid, type=rtype, target=target, constraint=constraint,
                                                  expected_status=[409] if rtype == "unique" else [400, 422],
                                                  quote=quote, confidence=0.7, source=section.ref, origin="regex",
                                                  description=f"regex: {quote}")))
    return out
