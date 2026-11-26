import copy
import re
import uuid
from typing import Any, Optional

from . import rule_expr
from .dependency_graph import DependencyGraph, setup_chain
from .models import Endpoint, Rule, TestCase, TestStep
from .values import UNIQ, valid_request, value_for, wrong_type_value

OMIT = "__omit__"  # значення заголовка, що означає «прибрати заголовок за замовчуванням»


def success_codes(ep: Endpoint) -> list[int]:
    codes = [int(c) for c in ep.responses if str(c).isdigit() and str(c).startswith("2")]
    return codes or ([201, 200] if ep.method == "POST" else [204, 200] if ep.method == "DELETE" else [200])


def validation_codes(ep: Endpoint, rule: Optional[Rule] = None) -> list[int]:
    documented = [int(c) for c in ep.responses if str(c) in {"400", "422"}]
    codes = set(documented or [400, 422])
    if rule is not None and rule.origin != "schema":
        codes |= set(rule.expected_status)
    return sorted(codes)


def _get_target(req: dict[str, Any], target: str) -> tuple[Optional[dict], Optional[str]]:
    root, _, rest = target.partition(".")
    container = {"body": req.get("body"), "query": req["query_params"], "path": req["path_params"], "header": req["headers"]}.get(root)
    if not isinstance(container, dict) or not rest:
        return None, None
    parts = rest.split(".")
    for part in parts[:-1]:
        container = container.get(part)
        if not isinstance(container, dict):
            return None, None
    return container, parts[-1]


def _with_value(req: dict[str, Any], target: str, value: Any, remove: bool = False) -> Optional[dict[str, Any]]:
    new = copy.deepcopy(req)
    if target.startswith("query.") or target.startswith("header."):
        key = "query_params" if target.startswith("query.") else "headers"
        if remove:
            new[key].pop(target.split(".", 1)[1], None)
        else:
            new[key][target.split(".", 1)[1]] = value
        return new
    if target.startswith("body.") and not isinstance(new.get("body"), dict):
        return None
    container, key = _get_target(new, target)
    if container is None:
        return None
    if remove:
        container.pop(key, None)
    else:
        container[key] = value
    return new


def _schema_of(ep: Endpoint, target: str) -> dict[str, Any]:
    root, _, rest = target.partition(".")
    if root == "body":
        node: Any = ep.request_body_schema or {}
        for part in rest.split("."):
            node = (node.get("properties") or {}).get(part, {}) if isinstance(node, dict) else {}
        return node if isinstance(node, dict) else {}
    for p in ep.parameters:
        if p.get("in") == root and p.get("name") == rest:
            return p.get("schema") or {}
    return {}


# '^[A-Z]{2,5}$' -> ('A', 2, 5)
def _pattern_bounds(pattern: str) -> Optional[tuple[str, int, int]]:
    m = re.fullmatch(r"\^?\[([^\]]+)\]\{(\d+),(\d+)\}\$?", pattern)
    if not m:
        return None
    return m.group(1)[0], int(m.group(2)), int(m.group(3))


# тіло з іншими значеннями, щоб втрачене оновлення було помітно
def _modified_body(body: dict, ep: Endpoint) -> dict:
    props = (ep.request_body_schema or {}).get("properties") or {}
    out = {}
    for key, value in body.items():
        schema = props.get(key) or {}
        identifier_like = isinstance(value, str) and re.fullmatch(r"[a-z_]{1,20}", value) is not None
        constrained = schema.get("enum") or schema.get("pattern") or schema.get("format") or any(
            r.target == f"body.{key}" and r.type in {"enum", "pattern", "format"} for r in ep.rules)
        if isinstance(value, bool) or constrained or identifier_like or (isinstance(value, str) and value.startswith("{{")):
            out[key] = value
        elif isinstance(value, str):
            limit = schema.get("maxLength")
            new = value + "_upd"
            out[key] = new[-limit:] if limit and len(new) > limit else new
        elif isinstance(value, (int, float)):
            upper = schema.get("maximum")
            out[key] = value + 1 if upper is None or value + 1 <= upper else value - 1
        else:
            out[key] = value
    return out


class Designer:
    def __init__(self, graph: DependencyGraph):
        self.graph = graph

    def _case(self, ep: Endpoint, name: str, category: str, req: dict[str, Any], expected: list[int],
              setup: list[TestStep], rationale: str, negative: bool, rule: Optional[Rule] = None,
              trace_fields: Optional[list[str]] = None, **extra: Any) -> TestCase:
        # усі елементи, від яких залежить запит: поле під тестом і всі надіслані поля
        sent = [f"body.{k}" for k in req["body"]] if isinstance(req.get("body"), dict) else []
        sent += [f"query.{k}" for k in req["query_params"]] + [f"path.{k}" for k in req["path_params"]]
        trace = [ep.key] + [f"{ep.key}#{t}" for t in list(trace_fields or []) + sent]
        trace += [self.graph.endpoints[s.operation_id].key for s in setup if s.operation_id in self.graph.endpoints]
        targets = [f"{ep.key}#{t}" for t in (trace_fields or [])] if category != "happy_path" else []
        if rule is not None:
            trace.append(f"{ep.key}#rule:{rule.id}")
            targets.append(f"{ep.key}#rule:{rule.id}")
        return TestCase(
            id=str(uuid.uuid4()), name=name, category=category, operation_id=ep.operation_id, method=ep.method,
            path=ep.path, path_params=req["path_params"], query_params=req["query_params"], headers=req["headers"],
            body=req["body"], expected_status=expected, rationale=rationale, negative=negative,
            setup=copy.deepcopy(setup), origin="deterministic", rule_ids=[rule.id] if rule else [],
            doc_ref=(f"{rule.source} «{rule.quote}»" if rule and rule.quote else (rule.source if rule else ep.provenance)),
            trace=sorted(set(trace)), targets=sorted(set(targets)), **extra,
        )

    def design(self, ep: Endpoint) -> list[TestCase]:
        setup, bindings = setup_chain(self.graph, ep.operation_id)
        base = valid_request(ep, {k.split(".", 1)[1]: v for k, v in bindings.items() if k.startswith("path.")})
        if isinstance(base["body"], dict):
            for slot, ref in bindings.items():
                if slot.startswith("body."):
                    base["body"][slot.split(".", 1)[1]] = ref
        used_fields = [f"body.{k}" for k in (base["body"] or {})] if isinstance(base["body"], dict) else []
        used_fields += [f"query.{k}" for k in base["query_params"]] + [f"path.{k}" for k in base["path_params"]]

        cases = [self._case(ep, f"{ep.method} {ep.path}: валідний запит (happy path)", "happy_path", base,
                            success_codes(ep), setup, "Усі обов'язкові поля валідні згідно зі схемою та правилами документації.",
                            False, trace_fields=used_fields)]
        cases += self._rule_cases(ep, base, setup)
        cases += self._type_cases(ep, base, setup)
        cases += self._resource_cases(ep, base, setup, bindings)
        return cases

    # Класи еквівалентності та граничні значення за правилами
    def _rule_cases(self, ep: Endpoint, base: dict, setup: list[TestStep]) -> list[TestCase]:
        out: list[TestCase] = []
        ok = success_codes(ep)
        for rule in ep.rules:
            t = rule.target
            c = rule.constraint
            schema = _schema_of(ep, t)
            if rule.type == "range":
                integer = (c.get("type") or schema.get("type")) == "integer"
                step = 1 if integer else 0.01
                for bound, label in ((c.get("min"), "min"), (c.get("max"), "max")):
                    if bound is None:
                        continue
                    bound = int(bound) if integer else bound
                    outside = bound - step if label == "min" else bound + step
                    outside = round(outside, 2) if not integer else outside
                    for value, negative in ((bound, False), (outside, True)):
                        req = _with_value(base, t, value)
                        if req is None or (not negative and t.startswith("path.")):
                            continue
                        out.append(self._case(
                            ep, f"{t} = {value} ({'поза межею' if negative else 'на межі'} {label})", "boundary", req,
                            validation_codes(ep, rule) if negative else ok, setup,
                            f"BVA для діапазону [{c.get('min')}; {c.get('max')}].", negative, rule, [t]))
            elif rule.type == "length":
                pattern_rule = next((r for r in ep.rules if r.target == t and r.type == "pattern"), None)
                bounds = _pattern_bounds(pattern_rule.constraint.get("pattern", "")) if pattern_rule else None
                char = bounds[0] if bounds else (schema.get("pattern") and "A") or "x"
                for bound, label in ((c.get("min_length"), "min"), (c.get("max_length"), "max")):
                    if bound is None:
                        continue
                    outside = bound - 1 if label == "min" else bound + 1
                    if outside < 0 or (label == "min" and bound == 0):
                        continue
                    for length, negative in ((bound, False), (outside, True)):
                        if length == 0 and not negative:
                            continue
                        req = _with_value(base, t, char * length)
                        if req is None:
                            continue
                        out.append(self._case(
                            ep, f"{t}: довжина {length} ({'поза межею' if negative else 'на межі'} {label})", "boundary", req,
                            validation_codes(ep, rule) if negative else ok, setup,
                            f"BVA для довжини рядка [{c.get('min_length')}; {c.get('max_length')}].", negative, rule, [t]))
            elif rule.type == "enum":
                req = _with_value(base, t, "__invalid_enum__" if schema.get("type", "string") == "string" else -999)
                if req:
                    out.append(self._case(ep, f"{t}: значення поза enum", "enum", req, validation_codes(ep, rule), setup,
                                          f"Клас недопустимих значень для {c.get('enum')}.", True, rule, [t]))
            elif rule.type == "pattern" and _pattern_bounds(c.get("pattern", "")):
                atom, lo, hi = _pattern_bounds(c["pattern"])
                for length in (lo - 1, hi + 1):
                    if length < 1 and lo <= 1:
                        continue
                    req = _with_value(base, t, atom * max(length, 0))
                    if req:
                        out.append(self._case(ep, f"{t}: {length} символ(ів) — поза межами шаблону {c['pattern']}", "boundary",
                                              req, validation_codes(ep, rule), setup,
                                              f"BVA за квантифікатором шаблону {{{lo},{hi}}}.", True, rule, [t]))
                req = _with_value(base, t, "!!!")
                if req:
                    out.append(self._case(ep, f"{t}: не відповідає шаблону", "format", req, validation_codes(ep, rule), setup,
                                          f"Порушення шаблону {c['pattern']}.", True, rule, [t]))
            elif rule.type in {"format", "pattern"}:
                bad = {"email": "not-an-email", "date": "31-31-2020", "date-time": "yesterday", "uuid": "123", "uri": "::not a uri"}.get(c.get("format"), "!!!")
                req = _with_value(base, t, bad)
                if req:
                    out.append(self._case(ep, f"{t}: некоректний формат", "format", req, validation_codes(ep, rule), setup,
                                          f"Порушення формату {c.get('format') or c.get('pattern')}.", True, rule, [t]))
            elif rule.type == "required":
                if t.startswith("path."):
                    continue
                req = _with_value(base, t, None, remove=True)
                if req:
                    out.append(self._case(ep, f"{t}: обов'язкове поле відсутнє", "missing_field", req,
                                          validation_codes(ep, rule), setup, "Пропуск обов'язкового поля.", True, rule, [t]))
            elif rule.type == "unique":
                first = TestStep(operation_id=ep.operation_id, method=ep.method, path=ep.path, path_params=base["path_params"],
                                 query_params=base["query_params"], body=copy.deepcopy(base["body"]), expected_status=ok)
                out.append(self._case(ep, f"{t}: повторне створення з тим самим значенням", "business_rule", copy.deepcopy(base),
                                      sorted(set(rule.expected_status) or {409}), setup + [first],
                                      "Правило унікальності з документації: другий запит з тим самим значенням має бути відхилений.",
                                      True, rule, [t], state_check={"type": "duplicate"}))
            elif rule.condition:
                req = self._violate(base, rule)
                if req is not None:
                    out.append(self._case(ep, f"Порушення правила: {rule.description or rule.condition}", "business_rule", req,
                                          validation_codes(ep, rule), setup,
                                          f"Мінімальне порушення умови `{rule.condition}`.", True, rule,
                                          [f for f in rule_expr.referenced_fields(rule.condition)]))
        return out

    # шукає одиночні й подвійні мутації запиту, за яких умова стає хибною
    def _violate(self, base: dict, rule: Rule) -> Optional[dict]:
        refs = rule_expr.referenced_fields(rule.condition)
        candidates: dict[str, list[Any]] = {}
        for ref in refs:
            container, key = _get_target(base, ref)
            current = container.get(key) if container else None
            vals: list[Any] = []
            if isinstance(current, bool):
                vals = [not current]
            elif isinstance(current, (int, float)):
                vals = [0, 1, current - 1, current + 1000, -1]
            elif isinstance(current, str):
                vals = ["", "card", "PROMO10", "x" * 300]
            else:
                vals = ["PROMO10", 1, True, "card"]
            candidates[ref] = vals + [None]

        def env(req: dict) -> bool:
            return rule_expr.evaluate(rule.condition, req.get("body"), req["query_params"], req["path_params"])

        try:
            if not env(base):
                return None
            for ref, vals in candidates.items():
                for v in vals:
                    req = _with_value(base, ref, v, remove=v is None)
                    if req is not None and not env(req):
                        return req
            for i, (r1, v1s) in enumerate(candidates.items()):
                for r2, v2s in list(candidates.items())[i + 1:]:
                    for v1 in v1s:
                        for v2 in v2s:
                            req = _with_value(base, r1, v1, remove=v1 is None)
                            req = req and _with_value(req, r2, v2, remove=v2 is None)
                            if req is not None and not env(req):
                                return req
        except rule_expr.RuleExpressionError:
            return None
        return None

    # Невідповідність типу
    def _type_cases(self, ep: Endpoint, base: dict, setup: list[TestStep]) -> list[TestCase]:
        out = []
        body = base.get("body")
        props = (ep.request_body_schema or {}).get("properties") or {}
        if isinstance(body, dict):
            for name in body:
                if name in props and not str(body[name]).startswith("{{"):
                    req = _with_value(base, f"body.{name}", wrong_type_value(props[name]))
                    out.append(self._case(ep, f"body.{name}: невірний тип", "invalid_type", req, validation_codes(ep), setup,
                                          f"Значення типу, відмінного від {props[name].get('type')}.", True,
                                          trace_fields=[f"body.{name}"]))
        for p in ep.parameters:
            if p.get("in") == "query" and (p.get("schema") or {}).get("type") in {"integer", "number", "boolean"}:
                req = _with_value(base, f"query.{p['name']}", wrong_type_value(p.get("schema")))
                out.append(self._case(ep, f"query.{p['name']}: невірний тип", "invalid_type", req, validation_codes(ep), setup,
                                      "Нечислове значення для числового параметра.", True, trace_fields=[f"query.{p['name']}"]))
        if ep.request_body_schema and ep.method in {"POST", "PUT", "PATCH"}:
            req = copy.deepcopy(base)
            req["body"] = "not a json object"
            out.append(self._case(ep, "Тіло запиту не є JSON-об'єктом", "invalid_type", req, validation_codes(ep), setup,
                                  "Клас недопустимих тіл запиту.", True))
        return out

    # Сценарії рівня ресурсу та стану
    def _resource_cases(self, ep: Endpoint, base: dict, setup: list[TestStep], bindings: dict[str, str]) -> list[TestCase]:
        out = []
        path_params = [p for p in ep.parameters if p.get("in") == "path"]
        if path_params:
            req = copy.deepcopy(base)
            last = path_params[-1]
            fmt = (last.get("schema") or {}).get("format")
            req["path_params"][last["name"]] = "00000000-0000-0000-0000-000000000000" if fmt == "uuid" else 999999999
            out.append(self._case(ep, f"{ep.method} {ep.path}: неіснуючий ресурс", "not_found", req, [404], setup,
                                  "Посилання на ідентифікатор, якого не існує.", True, trace_fields=[f"path.{last['name']}"]))
        if ep.security:
            req = copy.deepcopy(base)
            req["headers"] = {"Authorization": OMIT, "X-API-Key": OMIT}
            out.append(self._case(ep, f"{ep.method} {ep.path}: без автентифікації", "auth", req, [401, 403], setup,
                                  "Захищена операція без облікових даних.", True))

        item_bound = bool(path_params) and any(s.startswith("path.") for s in bindings)
        if not item_bound:
            return out
        item_path = ep.path
        reader = next((e for e in self.graph.endpoints.values() if e.method == "GET" and e.path == item_path), None)
        if reader is None:
            return out
        read_step = TestStep(operation_id=reader.operation_id, method="GET", path=reader.path,
                             path_params=copy.deepcopy(base["path_params"]))
        if ep.method in {"PUT", "PATCH"} and isinstance(base.get("body"), dict):
            changed = copy.deepcopy(base)
            changed["body"] = _modified_body(base["body"], ep)
            out.append(self._case(ep, f"{ep.method} {ep.path}: зміни зберігаються (update → read)", "state", changed,
                                  success_codes(ep), setup, "Після оновлення ресурсу GET має повертати надіслані значення.",
                                  False, trace_fields=[f"body.{k}" for k in base["body"]],
                                  followup=[read_step], state_check={"type": "equals_sent"}))
        if ep.method == "DELETE":
            gone = read_step.model_copy(update={"expected_status": [404, 410]})
            out.append(self._case(ep, f"DELETE {ep.path}: ресурс недоступний після видалення", "state", copy.deepcopy(base),
                                  success_codes(ep), setup, "Після видалення GET має повертати 404.", False,
                                  followup=[gone], state_check={"type": "gone"}))
        if ep.method == "GET" and setup and isinstance(setup[-1].body, dict):
            out.append(self._case(ep, f"GET {ep.path}: створений ресурс читається коректно (create → read)", "state",
                                  copy.deepcopy(base), success_codes(ep), setup,
                                  "Значення, надіслані при створенні, мають повертатися при читанні.", False,
                                  state_check={"type": "equals_created"}))
        return out
