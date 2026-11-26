import json
import re
import uuid
from typing import Optional

from .dependency_graph import DependencyGraph, setup_chain
from .llm import UsageMeter, complete_json, complete_text
from .models import Endpoint, TestCase, TestResult

CATEGORIES = ["happy_path", "missing_field", "invalid_type", "boundary", "enum", "format", "auth", "not_found",
              "extra_field", "business_rule", "state"]

TEST_CASE_SCHEMA = {
    "type": "object",
    "properties": {
        "analysis": {"type": "string"},
        "test_cases": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "negative": {"type": "boolean"},
                    "rule_id": {"type": "string", "description": "id of the IR rule this test checks, or ''"},
                    "setup_overrides": {"type": "string", "description": "JSON object {operation_id: {body field: value}} changing setup steps, '{}' if none"},
                    "path_params": {"type": "string", "description": "JSON-encoded object, '{}' if none"},
                    "query_params": {"type": "string", "description": "JSON-encoded object, '{}' if none"},
                    "headers": {"type": "string", "description": "JSON-encoded object, '{}' if none"},
                    "body": {"type": "string", "description": "JSON-encoded body or 'null'"},
                    "expected_status": {"type": "array", "items": {"type": "integer"}},
                    "rationale": {"type": "string"},
                },
                "required": ["name", "category", "negative", "rule_id", "setup_overrides", "path_params", "query_params", "headers", "body",
                             "expected_status", "rationale"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["analysis", "test_cases"],
    "additionalProperties": False,
}

HYBRID_SYSTEM = """You are an expert API test engineer working inside a test platform. Deterministic \
generators have ALREADY produced boundary-value, equivalence-class, missing-field and wrong-type tests \
(listed below). Your job is to add only what they cannot do:

1. business_rule: for every rule with a `condition` or a business meaning that is NOT yet covered, build a \
request that is valid in every respect except that it violates exactly this one rule (single-fault principle). \
Set rule_id to the rule id and expected_status to the codes from the rule.
2. happy_path: at most one request with realistic, domain-meaningful values that satisfies ALL rules.
3. At most 2 additional edge cases a senior tester would try (e.g. unicode, very long strings, zero amounts, \
duplicate items) with a justified expectation.

Think step by step in `analysis` first: list the rules, mark which ones are already covered, decide the minimal \
violation for each uncovered rule, and only then write the tests.

For `state` rules (preconditions on server data such as stock or cart total) use `setup_overrides` to change the \
bodies of the setup steps shown below so that the precondition is violated, keeping every setup request itself valid. \
Compute the resulting state explicitly in `analysis` (e.g. "total = price 5 x quantity 1 = 5 < 50"). Format: \
'{"createProduct": {"price": 5}, "addCartItem": {"quantity": 1}}'; use null to skip a step that only fills the \
resource, e.g. '{"addCartItem": null}' for an empty cart. A state test whose overrides do not change the state is invalid.

Rules for values:
- Use the variables given in "available variables" (e.g. "{{product_id}}") for ids of resources created by setup \
steps; never invent ids for existing resources. Variables are always JSON strings: {"cart_id": "{{cart_id}}"}. "{{$uniq}}" inserts a unique token (use it for unique fields).
- path_params, query_params, headers and body must be JSON-encoded strings ("{}" for empty, "null" for no body).
- Any URL value must use https://.
- Never write strings longer than 60 characters: for long-string tests use the placeholder "{{$long:N}}" \
(expanded to N characters at run time), e.g. {"title": "{{$long:300}}"}.
- Write "name" and "rationale" in Ukrainian; keep category values, keys and field names exactly as documented."""

LEGACY_SYSTEM = """You are an expert API test engineer. Given the documentation for a single \
API operation (extracted from an OpenAPI spec), design a compact but meaningful set of test \
cases (3 to 6) that verify the endpoint behaves as documented.

Cover a mix of: happy_path, missing_field, invalid_type, boundary, auth (only if the operation looks secured), \
not_found (only if the path has an id-like parameter). Fill in realistic sample values. expected_status must list \
the HTTP status codes that would indicate correct behavior. path_params, query_params, headers and body must each \
be a JSON-encoded string. Put a short reasoning into `analysis`, write "name"/"rationale" in Ukrainian, set \
negative=true for tests expecting an error and rule_id to ''."""


# LLM повертає параметри і тіло як JSON-рядки (strict-режим не дозволяє довільних ключів)
def _parse_json_field(value):
    if value is None:
        return None
    parsed = value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            # модель іноді не бере змінні в лапки: {"cart_id": {{cart_id}}}
            repaired = re.sub(r'(?<!")(\{\{\$?\w+\}\})(?!")', r'"\1"', value)
            try:
                parsed = json.loads(repaired)
            except json.JSONDecodeError:
                return None
    return parsed


# чи порушує запит указане правило; None, якщо статично це не визначити
def _violates(rule, body, query: dict, path: dict) -> Optional[bool]:
    root, _, rest = rule.target.partition(".")
    container = {"body": body if isinstance(body, dict) else {}, "query": query, "path": path}.get(root, {})
    present = isinstance(container, dict) and rest in container
    value = container.get(rest) if present else None
    c = rule.constraint
    if rule.type == "required":
        return not present
    if rule.type in {"state", "unique"}:
        return None
    if rule.condition:
        from . import rule_expr
        try:
            return not rule_expr.evaluate(rule.condition, body, query, path)
        except rule_expr.RuleExpressionError:
            return None
    if not present:
        return False
    if rule.type == "range":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return True
        return (c.get("min") is not None and value < c["min"]) or (c.get("max") is not None and value > c["max"])
    if rule.type == "length":
        if not isinstance(value, str):
            return True
        return (c.get("min_length") is not None and len(value) < c["min_length"]) or (
            c.get("max_length") is not None and len(value) > c["max_length"])
    if rule.type == "enum":
        return value not in (c.get("enum") or [])
    return None


# застосовує перевизначення до копій setup-кроків; null видаляє крок
def _apply_overrides(setup: list, overrides, graph: DependencyGraph) -> tuple[list, bool]:
    steps = [s.model_copy(deep=True) for s in setup]
    if not isinstance(overrides, dict):
        return steps, False
    changed = False
    out = []
    for step in steps:
        if step.operation_id in overrides and overrides[step.operation_id] is None and not step.extract:
            changed = True
            continue
        patch = overrides.get(step.operation_id)
        ep = graph.endpoints.get(step.operation_id)
        known = set(((ep.request_body_schema or {}).get("properties") or {}).keys()) if ep else set()
        if isinstance(patch, dict) and isinstance(step.body, dict):
            for key, value in patch.items():
                if key in known and step.body.get(key) != value:
                    step.body[key] = value
                    step.fallback_body = None
                    changed = True
        out.append(step)
    return out, changed


def _endpoint_ir(ep: Endpoint) -> dict:
    return {
        "operation_id": ep.operation_id,
        "method": ep.method,
        "path": ep.path,
        "summary": ep.summary,
        "description": ep.description[:1500],
        "parameters": ep.parameters,
        "request_body_schema": ep.request_body_schema,
        "responses": {code: (r or {}).get("description", "") for code, r in ep.responses.items()},
        "rules": [
            {"id": r.id, "type": r.type, "target": r.target, "constraint": r.constraint, "condition": r.condition,
             "expected_status": r.expected_status, "quote": r.quote, "source": r.source}
            for r in ep.rules
        ],
        "examples": ep.examples[:2],
    }


def generate_llm_cases(ep: Endpoint, graph: DependencyGraph, existing: list[TestCase], meter: UsageMeter,
                       legacy: bool = False, only_rules: Optional[set[str]] = None) -> list[TestCase]:
    setup, bindings = ([], {}) if legacy else setup_chain(graph, ep.operation_id)
    if legacy:
        user = ("Operation documentation (JSON):\n"
                f"{json.dumps(ep.model_dump(include={'operation_id', 'method', 'path', 'summary', 'description', 'parameters', 'request_body_schema', 'responses'}), ensure_ascii=False, indent=1)}\n\n"
                "Generate the test cases now.")
        system = LEGACY_SYSTEM
    else:
        ir = _endpoint_ir(ep)
        if only_rules is not None:
            ir["rules"] = [r for r in ir["rules"] if r["id"] in only_rules]
        covered = sorted({f"{t.category}: {t.name}" for t in existing if t.operation_id == ep.operation_id})
        covered_rules = {rid for t in existing for rid in t.rule_ids}
        must = [r for r in ep.rules if r.id not in covered_rules and r.origin != "schema"
                and (only_rules is None or r.id in only_rules)]
        user = (f"Endpoint IR:\n{json.dumps(ir, ensure_ascii=False, indent=1)}\n\n"
                f"Available variables (filled by setup steps): {json.dumps(bindings)}\n\n"
                f"Setup steps executed before each test (operation_id, request): "
                f"{json.dumps([{'operation_id': s.operation_id, 'request': f'{s.method} {s.path}', 'body': s.body} for s in setup], ensure_ascii=False)}\n\n"
                f"Already generated tests:\n" + "\n".join(f"- {c}" for c in covered[:60]) +
                ("\n\nRules NOT covered yet — write exactly one negative test for EACH of them (rule_id is mandatory):\n"
                 + "\n".join(f"- {r.id} ({r.type}, {r.target}): {r.description or r.quote}" for r in must) if must else "") +
                "\n\nGenerate the additional test cases now.")
        system = HYBRID_SYSTEM

    payload = complete_json(system, [{"role": "user", "content": user}], TEST_CASE_SCHEMA, "test_case_batch",
                            meter=meter, temperature=0.3)
    rules = {r.id: r for r in ep.rules}
    cases: list[TestCase] = []
    for raw in payload.get("test_cases", []):
        rule = rules.get(raw.get("rule_id") or "")
        if rule is not None and raw.get("negative"):
            violated = _violates(rule, _parse_json_field(raw.get("body")), _parse_json_field(raw.get("query_params")) or {},
                                 _parse_json_field(raw.get("path_params")) or {})
            if violated is False:
                rule = None  # тест не порушує правило, тому вважаємо його дослідницьким
        path_params = _parse_json_field(raw.get("path_params")) or {}
        if not isinstance(path_params, dict):
            path_params = {}
        if not legacy:
            for slot, ref in bindings.items():
                loc, name = slot.split(".", 1)
                if loc == "path" and name not in path_params:
                    path_params[name] = ref  # модель не вказала id, беремо створений ресурс
        case_setup, state_changed = _apply_overrides(setup, _parse_json_field(raw.get("setup_overrides")), graph)
        if rule is not None and rule.type == "state" and raw.get("negative") and not state_changed:
            rule = None  # передумову стану не порушити без зміни самого стану
        trace = [ep.key] + [graph.endpoints[s.operation_id].key for s in setup]
        if rule:
            trace.append(f"{ep.key}#rule:{rule.id}")
            trace.append(f"{ep.key}#{rule.target}")
        body = _parse_json_field(raw.get("body"))
        if isinstance(body, dict):
            trace += [f"{ep.key}#body.{k}" for k in body]
        targets = [f"{ep.key}#rule:{rule.id}", f"{ep.key}#{rule.target}"] if rule else []
        cases.append(TestCase(
            id=str(uuid.uuid4()),
            name=raw["name"],
            targets=targets,
            category=raw["category"],
            operation_id=ep.operation_id,
            method=ep.method,
            path=ep.path,
            path_params=path_params,
            query_params=_parse_json_field(raw.get("query_params")) or {},
            headers=_parse_json_field(raw.get("headers")) or {},
            body=body,
            expected_status=raw.get("expected_status") or [],
            rationale=raw.get("rationale", ""),
            negative=bool(raw.get("negative")),
            setup=case_setup,
            origin="llm_legacy" if legacy else "llm",
            rule_ids=[rule.id] if rule else [],
            doc_ref=f"{rule.source} «{rule.quote}»" if rule and rule.quote else ep.provenance,
            trace=sorted(set(trace)),
        ))
    return cases


def summarize_results(results: list[TestResult], meter: Optional[UsageMeter] = None) -> str:
    failed = [r for r in results if not r.passed]
    if not failed:
        return "Усі згенеровані тест-кейси пройшли успішно. Відхилень від документованої поведінки не виявлено."
    digest = [
        {"name": r.name, "category": r.category, "method": r.method, "path": r.path, "class": r.defect_class,
         "expected_status": r.expected_status, "actual_status": r.actual_status, "oracle": r.oracle_messages[:3],
         "doc_ref": r.doc_ref, "response_snippet": (r.response_snippet or "")[:200]}
        for r in failed[:40]
    ]
    return complete_text(
        "You are an API QA analyst. Given failed automated API test results with defect classes "
        "(D1 server error, D2 schema mismatch, D3 false acceptance, D4 business rule, D5 state, D6 documentation drift), "
        "write a concise summary (max 150 words) for a developer: what likely broke, grouped by pattern, "
        "and what to check first. Be specific about endpoints/status codes. Write the summary in Ukrainian.",
        json.dumps(digest, ensure_ascii=False, indent=1), meter=meter)
