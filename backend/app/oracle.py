import copy
from typing import Any, Optional

from jsonschema import Draft202012Validator

from .models import Endpoint, TestCase


def to_json_schema(schema: Any) -> Any:
    if isinstance(schema, list):
        return [to_json_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: to_json_schema(v) for k, v in schema.items() if k not in {"example", "xml", "discriminator", "externalDocs", "nullable", "readOnly", "writeOnly", "deprecated"}}
    if schema.get("nullable"):
        t = out.get("type")
        if isinstance(t, str):
            out["type"] = [t, "null"]
    return out


def response_schema(ep: Endpoint, status: int) -> tuple[Optional[dict], bool]:
    responses = ep.responses or {}
    for key in (str(status), f"{str(status)[0]}XX", f"{str(status)[0]}xx", "default"):
        if key in responses:
            content = (responses[key] or {}).get("content") or {}
            media = content.get("application/json") or next(iter(content.values()), {}) if content else {}
            return (media or {}).get("schema"), True
    return None, False


def schema_errors(schema: Optional[dict], payload: Any) -> tuple[list[str], list[str]]:
    if not schema:
        return [], []
    js = to_json_schema(copy.deepcopy(schema))
    hard = []
    for err in Draft202012Validator(js).iter_errors(payload):
        location = "/".join(str(p) for p in err.absolute_path) or "<root>"
        hard.append(f"{location}: {err.message[:160]}")
    extra: list[str] = []
    target, node = js, payload
    if js.get("type") == "array" and isinstance(payload, list) and payload:
        target, node = js.get("items") or {}, payload[0]
    if isinstance(node, dict) and isinstance(target, dict) and target.get("properties"):
        extra = [k for k in node if k not in target["properties"]]
    return hard[:5], extra


def compare_fields(sent: Any, received: Any) -> list[str]:
    if not isinstance(sent, dict) or not isinstance(received, dict):
        return []
    diffs = []
    for key, value in sent.items():
        if isinstance(value, (dict, list)) or key not in received:
            continue
        if isinstance(value, str) and value.startswith("{{"):
            continue
        got = received[key]
        if isinstance(value, (int, float)) and isinstance(got, (int, float)) and abs(value - got) < 1e-9:
            continue
        if value != got:
            diffs.append(f"{key}: надіслано {value!r}, отримано {got!r}")
    return diffs


# рівні оракула: протокол, схема, бізнес-правила, стан; класи дефектів D1-D6
def classify(case: TestCase, ep: Optional[Endpoint], status: Optional[int], payload: Any,
             state_problems: list[str], rule_origins: dict[str, str]) -> tuple[bool, Optional[str], list[str]]:
    msgs: list[str] = []
    if status is None:
        return False, None, ["немає відповіді"]
    if status >= 500:
        return False, "D1", [f"збій сервера: {status}"]
    if state_problems:
        return False, "D5", state_problems

    documented = True
    hard: list[str] = []
    extra: list[str] = []
    if ep is not None:
        schema, documented = response_schema(ep, status)
        hard, extra = schema_errors(schema, payload) if payload is not None else ([], [])

    expected_ok = not case.expected_status or status in case.expected_status
    exploratory = case.origin == "llm" and not case.rule_ids
    if case.negative and 200 <= status < 300:
        if exploratory:
            # очікування моделі, не підкріплене документованим правилом
            return False, "review", [f"очікування LLM без підтвердження документацією: {case.expected_status}, отримано {status}"]
        from_text = any(rule_origins.get(r) in {"llm", "regex"} for r in case.rule_ids) or case.category == "business_rule"
        return False, ("D4" if from_text else "D3"), [f"очікувалось відхилення {case.expected_status}, отримано {status}"]
    if expected_ok:
        if hard:
            return False, "D2", ["відповідь не відповідає схемі: " + "; ".join(hard)]
        if extra:
            return False, "D6", ["недокументовані поля відповіді: " + ", ".join(extra)]
        return True, None, msgs
    # статус відрізняється від очікуваного
    if exploratory:
        return False, "review", [f"очікування LLM без підтвердження документацією: {case.expected_status}, отримано {status}"]
    if not documented:
        return False, "D6", [f"недокументований код відповіді {status} (очікувалось {case.expected_status})"]
    if case.negative and 400 <= status < 500:
        return True, None, [f"відхилено іншим документованим кодом {status}"]
    if not case.negative and 400 <= status < 500:
        return False, "D6", [f"валідний за документацією запит відхилено: {status}"]
    return False, "D6", [f"код {status} замість {case.expected_status}"]
