from collections import defaultdict
from typing import Any, Iterable

from .models import Endpoint, TestCase


def _pct(covered: int, total: int) -> float:
    return round(100.0 * covered / total, 1) if total else 100.0


def coverage_from_log(endpoints: list[Endpoint], log: Iterable[dict[str, Any]]) -> dict[str, Any]:
    ops = {f"{e.method} {e.path}": e for e in endpoints}
    seen_ops: set[str] = set()
    seen_params: set[tuple[str, str]] = set()
    seen_values: set[tuple[str, str, str]] = set()
    seen_status: dict[str, set[int]] = defaultdict(set)
    for entry in log:
        key = f"{entry['method']} {entry['path']}"
        if key not in ops or entry.get("status") is None:
            continue
        seen_ops.add(key)
        for p in entry.get("params", []):
            seen_params.add((key, p))
        for f in entry.get("body_fields", []):
            seen_params.add((key, f"body.{f}"))
        for source in ("query", "body"):
            for name, value in (entry.get(source) or {}).items():
                if isinstance(value, (str, bool, int)) and not isinstance(value, float):
                    seen_values.add((key, name, str(value)))
        seen_status[key].add(int(entry["status"]))

    total_params, total_values, total_codes, covered_codes = 0, 0, 0, 0
    covered_params, covered_values, class_ok = 0, 0, 0
    for key, ep in ops.items():
        names = [p.get("name") for p in ep.parameters if p.get("in") in {"query", "path"}]
        props = list(((ep.request_body_schema or {}).get("properties") or {}).keys())
        total_params += len(names) + len(props)
        covered_params += sum(1 for n in names if (key, n) in seen_params)
        covered_params += sum(1 for n in props if (key, f"body.{n}") in seen_params)
        domains: list[tuple[str, list[str]]] = []
        for p in ep.parameters:
            schema = p.get("schema") or {}
            if schema.get("enum"):
                domains.append((p["name"], [str(v) for v in schema["enum"]]))
            elif schema.get("type") == "boolean":
                domains.append((p["name"], ["True", "False"]))
        for name, prop in ((ep.request_body_schema or {}).get("properties") or {}).items():
            if isinstance(prop, dict) and prop.get("enum"):
                domains.append((name, [str(v) for v in prop["enum"]]))
        for name, values in domains:
            total_values += len(values)
            covered_values += sum(1 for v in values if (key, name, v) in seen_values)
        documented = {int(c) for c in ep.responses if str(c).isdigit()}
        total_codes += len(documented)
        covered_codes += len(documented & seen_status[key])
        classes = {s // 100 for s in seen_status[key]}
        class_ok += int(2 in classes) + int(4 in classes)

    paths = {e.path for e in endpoints}
    seen_paths = {k.split(" ", 1)[1] for k in seen_ops}
    return {
        "path_coverage": _pct(len(seen_paths & paths), len(paths)),
        "operation_coverage": _pct(len(seen_ops), len(ops)),
        "parameter_coverage": _pct(covered_params, total_params),
        "parameter_value_coverage": _pct(covered_values, total_values),
        "status_code_coverage": _pct(covered_codes, total_codes),
        "status_class_coverage": _pct(class_ok, 2 * len(ops)),
        "operations_total": len(ops),
        "operations_covered": len(seen_ops),
    }


def rule_coverage(endpoints: list[Endpoint], cases: list[TestCase]) -> dict[str, Any]:
    all_rules = {r.id: r for e in endpoints for r in e.rules}
    covered = {rid for c in cases for rid in c.rule_ids if rid in all_rules}
    by_origin: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for rid, r in all_rules.items():
        by_origin[r.origin][1] += 1
        by_origin[r.origin][0] += int(rid in covered)
    return {
        "rule_coverage": _pct(len(covered), len(all_rules)),
        "rules_total": len(all_rules),
        "rules_by_origin": {k: {"covered": v[0], "total": v[1]} for k, v in by_origin.items()},
    }


def coverage_report(endpoints: list[Endpoint], log: list[dict[str, Any]], cases: list[TestCase]) -> dict[str, Any]:
    return {**coverage_from_log(endpoints, log), **rule_coverage(endpoints, cases)}


def relevance(results: list[Any], defects: list[Any]) -> float:
    if not results:
        return 0.0
    useful = {tid for d in defects for tid in d.test_case_ids[:1]}
    return round(100.0 * len(useful) / len(results), 2)
