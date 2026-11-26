import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional

from .ai_test_generator import generate_llm_cases
from .dependency_graph import DependencyGraph, build_graph
from .llm import UsageMeter
from .models import Endpoint, SpecSummary, TestCase, TestPlan
from .test_design import Designer

WEIGHTS = (0.4, 0.2, 0.25, 0.15)
_CRITICAL_WORDS = re.compile(r"auth|login|token|pay|order|checkout|admin|user|account|delete", re.I)


def criticality(ep: Endpoint) -> float:
    base = {"DELETE": 0.8, "POST": 0.7, "PUT": 0.6, "PATCH": 0.6}.get(ep.method, 0.3)
    if _CRITICAL_WORDS.search(ep.path) or ep.security:
        base += 0.2
    return min(base, 1.0)


def signature(case: TestCase) -> str:
    key = {"op": case.operation_id, "neg": case.negative, "p": case.path_params, "q": case.query_params,
           "b": case.body, "h": case.headers, "s": case.state_check}
    return hashlib.sha1(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()


def dedupe(cases: list[TestCase]) -> list[TestCase]:
    seen, out = set(), []
    for c in cases:
        sig = signature(c)
        if sig not in seen:
            seen.add(sig)
            out.append(c)
    return out


# пріоритет тесту: Pr(t) = w1*C + w2*I + w3*Δ + w4*H
def prioritize(cases: list[TestCase], graph: DependencyGraph, changed_ops: Optional[set[str]] = None,
               history: Optional[dict[str, float]] = None) -> list[TestCase]:
    changed_ops = changed_ops or set()
    history = history or {}
    max_dep = max([graph.dependents_count(op) for op in graph.endpoints] + [1])
    for c in cases:
        ep = graph.endpoints.get(c.operation_id)
        if ep is None:
            continue
        c.priority = round(
            WEIGHTS[0] * criticality(ep)
            + WEIGHTS[1] * graph.dependents_count(ep.operation_id) / max_dep
            + WEIGHTS[2] * (1.0 if ep.operation_id in changed_ops else 0.0)
            + WEIGHTS[3] * history.get(c.name, 0.0),
            3,
        )
    return sorted(cases, key=lambda c: -c.priority)


def design_endpoint(ep: Endpoint, graph: DependencyGraph, mode: str, meter: UsageMeter,
                    only_rules: Optional[set[str]] = None) -> list[TestCase]:
    cases: list[TestCase] = []
    if mode in {"hybrid", "deterministic"}:
        cases = Designer(graph).design(ep)
        if only_rules is not None:
            cases = [c for c in cases if set(c.rule_ids) & only_rules]
    try:
        if mode == "hybrid":
            needs_llm = only_rules is None or any(r.id in only_rules and (r.condition or r.type in {"business", "state", "unique"}) for r in ep.rules)
            if needs_llm:
                cases += generate_llm_cases(ep, graph, cases, meter, only_rules=only_rules)
        elif mode == "llm_only":
            cases = generate_llm_cases(ep, graph, [], meter, legacy=True)
    except Exception as exc:  # noqa: BLE001
        meter.errors.append(f"{ep.key}: {str(exc)[:200]}")
    return cases


def generate_test_plan(spec: SpecSummary, endpoint_ids: Optional[list[str]] = None, mode: str = "hybrid",
                       meter: Optional[UsageMeter] = None, history: Optional[dict[str, float]] = None) -> TestPlan:
    started = time.perf_counter()
    meter = meter or UsageMeter()
    graph = build_graph(spec.endpoints)
    endpoints = [e for e in spec.endpoints if not endpoint_ids or e.operation_id in endpoint_ids]
    with ThreadPoolExecutor(max_workers=6) as pool:
        batches = list(pool.map(lambda ep: design_endpoint(ep, graph, mode, meter), endpoints))
    cases = prioritize(dedupe([c for batch in batches for c in batch]), graph, history=history)
    return TestPlan(
        spec_id=spec.spec_id,
        generated_at=datetime.now(timezone.utc).isoformat(),
        test_cases=cases,
        mode=mode,
        generation_seconds=round(time.perf_counter() - started, 2),
        llm_usage=meter.snapshot(),
        graph=graph.to_dict(),
    )
