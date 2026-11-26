import hashlib
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from .doc_extractor import Section, endpoint_fields, extract_rules_llm, extract_rules_regex, link_endpoints, split_sections
from .llm import UsageMeter
from .models import DocumentInput, Endpoint, Rule, SpecSummary
from .openapi_parser import load_raw_spec, parse_spec, SpecParseError
from .postman_parser import parse_postman


def _description_sections(endpoints: list[Endpoint]) -> list[tuple[Section, list[Endpoint]]]:
    out = []
    for ep in endpoints:
        parts = [ep.description] + [p.get("description", "") for p in ep.parameters]
        props = (ep.request_body_schema or {}).get("properties") or {}
        parts += [f"{name}: {prop.get('description')}" for name, prop in props.items() if isinstance(prop, dict) and prop.get("description")]
        text = "\n".join(p for p in parts if p)
        if len(text) > 30:
            out.append((Section(ep.provenance or ep.operation_id, ep.summary, text, 1), [ep]))
    return out


_BOUNDS = {"range": ("min", "max"), "length": ("min_length", "max_length")}


# правило з тексту, що суперечить схемі, не застосовується, а фіксується як конфлікт
def merge_rule(ep: Endpoint, rule: Rule, conflicts: list[str]) -> None:
    for existing in ep.rules:
        if existing.id == rule.id:
            return
        if existing.target != rule.target or existing.type != rule.type or existing.origin != "schema":
            continue
        if rule.type in _BOUNDS:
            clash = [b for b in _BOUNDS[rule.type]
                     if existing.constraint.get(b) is not None and rule.constraint.get(b) is not None
                     and float(existing.constraint[b]) != float(rule.constraint[b])]
            if clash:
                conflicts.append(f"{ep.method} {ep.path}: {rule.target} — схема {existing.constraint}, "
                                 f"текст ({rule.source}) {rule.constraint}")
                return
            if all(rule.constraint.get(b) is None or existing.constraint.get(b) is not None for b in _BOUNDS[rule.type]):
                return
        elif rule.type in {"enum", "format"}:
            if existing.constraint != rule.constraint:
                conflicts.append(f"{ep.method} {ep.path}: {rule.target} — схема {existing.constraint}, "
                                 f"текст ({rule.source}) {rule.constraint}")
            return
    ep.rules.append(rule)


# cache: хеш фрагмента документації -> вже витягнуті правила, щоб не надсилати незмінене в LLM
def build_ir(
    spec_text: Optional[str] = None,
    spec_url: Optional[str] = None,
    postman_text: Optional[str] = None,
    documents: Optional[list[DocumentInput]] = None,
    use_llm: bool = True,
    meter: Optional[UsageMeter] = None,
    spec_name: str = "openapi.yaml",
    cache: Optional[dict[str, list]] = None,
) -> SpecSummary:
    started = time.perf_counter()
    meter = meter or UsageMeter()
    documents = documents or []

    if spec_text or spec_url:
        summary = parse_spec(load_raw_spec(spec_text, spec_url), source_name=spec_name)
    elif postman_text:
        summary = SpecSummary(spec_id=str(uuid.uuid4()), title="API (Postman)", version="unknown", base_url="",
                              endpoint_count=0, endpoints=[], sources=[])
    else:
        raise SpecParseError("Потрібно надати OpenAPI-специфікацію або Postman-колекцію")

    if postman_text:
        known = {ep.key: ep for ep in summary.endpoints}
        for pm in parse_postman(postman_text):
            if pm.key in known:
                known[pm.key].examples.extend(pm.examples)
                known[pm.key].security = known[pm.key].security or pm.security
            else:
                summary.endpoints.append(pm)
        summary.sources.append("collection.postman.json")

    conflicts: list[str] = []
    jobs: list[tuple[Section, list[Endpoint]]] = []
    for doc in documents:
        summary.sources.append(doc.name)
        for section in split_sections(doc.name, doc.text):
            linked = link_endpoints(section, summary.endpoints)
            if linked:
                jobs.append((section, linked))
    if use_llm:
        jobs.extend(_description_sections(summary.endpoints))

    by_op = {ep.operation_id: ep for ep in summary.endpoints}
    if use_llm:
        cache = cache if cache is not None else {}

        def run(job: tuple[Section, list[Endpoint]]) -> list:
            section, eps = job
            key = hashlib.sha1((section.text + "|" + "|".join(f"{e.key}:{sorted(endpoint_fields(e))}" for e in eps)).encode()).hexdigest()
            if key in cache:
                return [(op, Rule(**r) if isinstance(r, dict) else r) for op, r in cache[key]]
            try:
                pairs = extract_rules_llm(section, eps, meter)
            except Exception as exc:  # noqa: BLE001
                meter.errors.append(f"{section.ref}: {str(exc)[:200]}")
                return []
            cache[key] = [(op, r.model_dump()) for op, r in pairs]
            return pairs

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(run, jobs))
    else:
        results = [extract_rules_regex(section, eps) for section, eps in jobs]
    for pairs in results:
        for op_id, rule in pairs:
            merge_rule(by_op[op_id], rule, conflicts)

    summary.endpoint_count = len(summary.endpoints)
    summary.rule_count = sum(len(e.rules) for e in summary.endpoints)
    summary.conflicts = conflicts
    summary.llm_usage = meter.snapshot()
    summary.analysis_seconds = round(time.perf_counter() - started, 2)
    return summary
