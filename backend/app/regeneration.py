import copy
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .dependency_graph import build_graph, setup_chain
from .llm import UsageMeter
from .models import SpecSummary, TestCase, TestPlan
from .planner import dedupe, design_endpoint, prioritize
from .spec_diff import SpecDiff, affected_tests, diff_specs
from .test_design import Designer


@dataclass
class RegenerationReport:
    changes: dict[str, Any] = field(default_factory=dict)
    total_tests: int = 0
    affected: int = 0
    kept: int = 0
    patched: int = 0
    archived: int = 0
    regenerated: int = 0
    new: int = 0
    k_save: float = 0.0
    seconds: float = 0.0
    llm_usage: dict[str, int] = field(default_factory=dict)


def _rename_in(obj: Any, old: str, new: str) -> Any:
    if isinstance(obj, dict):
        return {(new if k == old else k): _rename_in(v, old, new) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_rename_in(v, old, new) for v in obj]
    return obj


def _patch_rename(test: TestCase, change) -> TestCase:
    t = test.model_copy(deep=True)
    if change.element == "endpoint":
        old_path, new_path = change.old_key.split(" ", 1)[1], change.key.split(" ", 1)[1]
        if t.path == old_path:
            t.path = new_path
        for s in t.setup + t.followup:
            if s.path == old_path:
                s.path = new_path
        t.trace = sorted({x.replace(change.old_key, change.key) for x in t.trace})
        return t
    old_field = change.old_key.split("#")[1].split(".", 1)[1]
    new_field = change.key.split("#")[1].split(".", 1)[1]
    loc = change.key.split("#")[1].split(".", 1)[0]
    endpoint_path = change.endpoint.split(" ", 1)[1]
    targets = ([t] if t.path == endpoint_path else []) + [s for s in t.setup + t.followup if s.path == endpoint_path]
    for obj in targets:
        if loc == "body":
            obj.body = _rename_in(obj.body, old_field, new_field)
        elif loc == "query":
            obj.query_params = _rename_in(obj.query_params, old_field, new_field)
        elif loc == "path":
            obj.path_params = _rename_in(obj.path_params, old_field, new_field)
            obj.path = obj.path.replace("{" + old_field + "}", "{" + new_field + "}")
    t.trace = sorted({x.replace(change.old_key, change.key) for x in t.trace})
    t.name = t.name.replace(old_field, new_field)
    return t


def _calls_of(t: TestCase, endpoint: str) -> list:
    method, path = endpoint.split(" ", 1)
    own = [t] if t.method == method and t.path == path else []
    return own + [s for s in t.setup + t.followup if s.method == method and s.path == path]


# елемент видалено з API, тому більше не надсилаємо його
def _patch_removed(test: TestCase, change) -> TestCase:
    loc, name = change.key.split("#")[1].split(".", 1) if "." in change.key.split("#")[1] else ("", "")
    t = test.model_copy(deep=True)
    for obj in _calls_of(t, change.endpoint):
        if loc == "body" and isinstance(obj.body, dict):
            obj.body.pop(name, None)
        elif loc == "query":
            obj.query_params.pop(name, None)
    t.trace = sorted(set(t.trace) - {change.key})
    return t


# нове обов'язкове поле: додаємо валідне значення в наявні тести
def _patch_required(test: TestCase, change, ep) -> TestCase:
    if ep is None:
        return test
    loc, name = change.key.split("#")[1].split(".", 1)
    t = test.model_copy(deep=True)
    if t.category == "missing_field" and name in t.name and f"{t.method} {t.path}" == change.endpoint:
        return t
    from .values import value_for
    # запит тесту та setup-кроки, що викликають змінену операцію
    for obj in _calls_of(t, change.endpoint):
        if loc == "body":
            schema = ((ep.request_body_schema or {}).get("properties") or {}).get(name)
            if isinstance(obj.body, dict) and name not in obj.body:
                obj.body[name] = value_for(schema, f"body.{name}", ep.rules, name)
            if getattr(obj, "fallback_body", None) is not None and isinstance(obj.fallback_body, dict):
                obj.fallback_body.setdefault(name, value_for(schema, f"body.{name}", ep.rules, name))
        elif loc == "query":
            param = next((p for p in ep.parameters if p.get("name") == name), {})
            obj.query_params.setdefault(name, value_for(param.get("schema"), f"query.{name}", ep.rules, name))
    t.trace = sorted(set(t.trace) | {change.key})
    return t


# перейменування патчимо без LLM, решту перепроєктовуємо лише для змінених елементів
def regenerate(old_spec: SpecSummary, new_spec: SpecSummary, plan: TestPlan,
               meter: Optional[UsageMeter] = None, mode: str = "hybrid") -> tuple[TestPlan, RegenerationReport, SpecDiff]:
    started = time.perf_counter()
    meter = meter or UsageMeter()
    diff = diff_specs(old_spec, new_spec)
    graph = build_graph(new_spec.endpoints)
    eps = {e.key: e for e in new_spec.endpoints}
    active = [t for t in plan.test_cases if not t.archived]
    affected = affected_tests(diff, active)
    report = RegenerationReport(changes=diff.to_dict(), total_tests=len(active), affected=len(affected))

    kept: list[TestCase] = []
    archived: list[TestCase] = []
    regen_targets: dict[str, set[str]] = {}  # ключ ендпоінту -> елементи для (пере)проєктування
    regen_rules: dict[str, set[str]] = {}
    resetup: set[str] = set()  # тести, чий setup-ланцюжок треба перебудувати

    for t in active:
        hits = affected.get(t.id)
        if not hits:
            kept.append(t)
            continue
        own = f"{t.method} {t.path}"
        targets = set(t.targets) | {f"{own}#rule:{r}" for r in t.rule_ids}
        current = t
        drop = False
        for c in hits:
            if c.kind == "renamed":
                current = _patch_rename(current, c)
            elif c.kind == "added" and c.breaking:
                current = _patch_required(current, c, eps.get(c.endpoint))
            elif c.kind == "removed" and c.element == "endpoint" and c.key == own:
                drop = True
                archived.append(t.model_copy(update={"archived": True}))
                break
            elif c.kind == "removed" and c.element in {"param", "body", "rule"}:
                if c.endpoint == own and c.key in targets:
                    drop = True  # перевірюваного елемента більше немає
                    archived.append(t.model_copy(update={"archived": True}))
                    break
                current = _patch_removed(current, c)
            elif c.endpoint != own:
                if c.element in {"param", "body"} and c.kind == "modified":
                    resetup.add(t.id)  # у предка змінився тип чи обмеження, тому перебудовуємо ланцюжок
            elif c.key in targets or c.old_key in targets:
                drop = True
                regen_targets.setdefault(c.endpoint, set()).add(c.key)
                if c.element == "rule":
                    regen_rules.setdefault(c.endpoint, set()).add(c.key.split("rule:")[1])
            # інакше тест лише надсилає змінений елемент з валідним значенням
        if drop:
            continue
        if current is not t:
            report.patched += 1
        kept.append(current)

    # перебудова setup-ланцюжків за новим IR
    for idx, t in enumerate(kept):
        if t.id not in resetup or f"{t.method} {t.path}" not in eps:
            continue
        steps, _ = setup_chain(graph, eps[f"{t.method} {t.path}"].operation_id)
        own_steps = [s for s in t.setup if s.method == t.method and s.path == t.path]
        was_patched = t is not next(o for o in active if o.id == t.id)
        kept[idx] = t.model_copy(update={"setup": steps + own_steps})
        if not was_patched:
            report.patched += 1

    # нові елементи наявних ендпоінтів і змінені елементи
    for c in diff.changes:
        if c.kind == "added" and c.element in {"param", "body", "rule", "response"} and c.endpoint in eps:
            regen_targets.setdefault(c.endpoint, set()).add(c.key)
            if c.element == "rule":
                regen_rules.setdefault(c.endpoint, set()).add(c.key.split("rule:")[1])

    produced: list[TestCase] = []
    designer = Designer(graph)
    for key, element_keys in regen_targets.items():
        ep = eps.get(key)
        if ep is None:
            continue
        fresh = designer.design(ep)
        rule_ids = regen_rules.get(key, set())
        kept_names = {t.name for t in kept if f"{t.method} {t.path}" == key}
        wanted = [c for c in fresh if ((set(c.targets) & element_keys) or (set(c.rule_ids) & rule_ids))
                  and not (c.category == "happy_path" and c.name in kept_names)]
        produced += wanted
        llm_rules = {r.id for r in ep.rules if r.id in rule_ids and (r.condition or r.type in {"business", "state", "unique"})}
        if mode == "hybrid" and llm_rules:
            produced += design_endpoint(ep, graph, "hybrid", meter, only_rules=llm_rules)
    report.regenerated = len(produced)

    for c in diff.changes:
        if c.kind == "added" and c.element == "endpoint":
            new_cases = design_endpoint(eps[c.key], graph, mode, meter)
            produced += new_cases
            report.new += len(new_cases)

    final = prioritize(dedupe(kept + produced), graph, changed_ops={eps[k].operation_id for k in diff.changed_endpoints if k in eps})
    report.affected = report.patched + len(archived) + (len(active) - len(kept) - len(archived))
    report.kept = len(kept) - report.patched
    report.archived = len(archived)
    # K_save: частка старого набору, використаного без перепроєктування
    report.k_save = round(len(kept) / report.total_tests, 3) if report.total_tests else 1.0
    report.seconds = round(time.perf_counter() - started, 2)
    report.llm_usage = meter.snapshot()
    new_plan = TestPlan(spec_id=new_spec.spec_id, generated_at=plan.generated_at, test_cases=final + archived,
                        mode=mode, generation_seconds=report.seconds, llm_usage=report.llm_usage, graph=graph.to_dict())
    return new_plan, report, diff
