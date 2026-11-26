import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from .models import Endpoint, SpecSummary, TestCase

_IGNORED = {"description", "summary", "example", "examples", "x-internal"}


def canonical(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: canonical(v) for k, v in sorted(node.items()) if k not in _IGNORED}
    if isinstance(node, list):
        return [canonical(v) for v in node]
    return node


def h(node: Any) -> str:
    return hashlib.sha1(json.dumps(canonical(node), sort_keys=True, default=str).encode()).hexdigest()[:12]


def elements(ep: Endpoint) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for p in ep.parameters:
        key = f"{ep.key}#{p.get('in')}.{p.get('name')}"
        out[key] = {"kind": "param", "schema": p.get("schema") or {}, "required": bool(p.get("required")),
                    "hash": h({"s": p.get("schema"), "r": p.get("required")})}
    body = ep.request_body_schema or {}
    required = set(body.get("required") or [])
    for name, prop in (body.get("properties") or {}).items():
        key = f"{ep.key}#body.{name}"
        out[key] = {"kind": "body", "schema": prop, "required": name in required, "hash": h({"s": prop, "r": name in required})}
    for code, resp in (ep.responses or {}).items():
        out[f"{ep.key}#resp:{code}"] = {"kind": "response", "schema": resp, "required": False, "hash": h(resp)}
    for r in ep.rules:
        if r.origin == "schema":
            continue  # вже представлено схемою цільового поля
        out[f"{ep.key}#rule:{r.id}"] = {"kind": "rule", "schema": r.model_dump(include={"type", "target", "constraint", "condition"}),
                                        "required": False, "hash": r.id, "rule": r}
    return out


@dataclass
class Change:
    kind: str  # added | removed | modified | renamed
    element: str  # endpoint | param | body | response | rule
    key: str
    endpoint: str
    old_key: str = ""
    breaking: bool = False
    detail: str = ""


@dataclass
class SpecDiff:
    changes: list[Change] = field(default_factory=list)

    @property
    def changed_keys(self) -> set[str]:
        keys = set()
        for c in self.changes:
            keys.add(c.key)
            if c.old_key:
                keys.add(c.old_key)
        return keys

    @property
    def changed_endpoints(self) -> set[str]:
        return {c.endpoint for c in self.changes}

    def to_dict(self) -> dict[str, Any]:
        return {"changes": [asdict(c) for c in self.changes],
                "breaking": sum(1 for c in self.changes if c.breaking),
                "total": len(self.changes)}


def _narrowed(old: dict, new: dict) -> bool:
    o, n = old.get("schema") or {}, new.get("schema") or {}
    if not isinstance(o, dict) or not isinstance(n, dict):
        return True
    if o.get("type") != n.get("type"):
        return True
    if new["required"] and not old["required"]:
        return True
    for k in ("minimum", "minLength", "minItems"):
        if n.get(k) is not None and (o.get(k) is None or n[k] > o[k]):
            return True
    for k in ("maximum", "maxLength", "maxItems"):
        if n.get(k) is not None and (o.get(k) is None or n[k] < o[k]):
            return True
    if o.get("enum") and n.get("enum") and not set(o["enum"]) <= set(n["enum"]):
        return True
    return False


def diff_specs(old: SpecSummary, new: SpecSummary) -> SpecDiff:
    result = SpecDiff()
    old_eps = {e.key: e for e in old.endpoints}
    new_eps = {e.key: e for e in new.endpoints}

    # перейменування ендпоінту: той самий метод і майже однакові хеші елементів
    removed = [k for k in old_eps if k not in new_eps]
    added = [k for k in new_eps if k not in old_eps]
    renamed: dict[str, str] = {}
    for rk in removed:
        o = old_eps[rk]
        o_hashes = {v["hash"] for v in elements(o).values()}
        for ak in added:
            n = new_eps[ak]
            if n.method != o.method or ak in renamed.values():
                continue
            n_hashes = {v["hash"] for v in elements(n).values()}
            union = o_hashes | n_hashes
            if union and len(o_hashes & n_hashes) / len(union) >= 0.8:
                renamed[rk] = ak
                result.changes.append(Change("renamed", "endpoint", ak, ak, old_key=rk, breaking=True,
                                             detail=f"{rk} → {ak}"))
                break
    for rk in removed:
        if rk not in renamed:
            result.changes.append(Change("removed", "endpoint", rk, rk, breaking=True))
    for ak in added:
        if ak not in renamed.values():
            result.changes.append(Change("added", "endpoint", ak, ak))

    pairs = [(k, k) for k in old_eps if k in new_eps] + list(renamed.items())
    for ok, nk in pairs:
        oe = {k.replace(ok, nk, 1): v for k, v in elements(old_eps[ok]).items()}
        ne = elements(new_eps[nk])
        gone = [k for k in oe if k not in ne]
        fresh = [k for k in ne if k not in oe]
        # перейменування полів: той самий тип і однаковий хеш схеми
        for g in list(gone):
            match = next((f for f in fresh if oe[g]["kind"] == ne[f]["kind"] and oe[g]["kind"] in {"param", "body"}
                          and oe[g]["hash"] == ne[f]["hash"]), None)
            if match:
                result.changes.append(Change("renamed", oe[g]["kind"], match, nk, old_key=g.replace(nk, ok, 1),
                                             breaking=True, detail=f"{g.split('#')[1]} → {match.split('#')[1]}"))
                gone.remove(g)
                fresh.remove(match)
        # зміна правила: той самий тип і ціль, інше обмеження чи умова
        for g in list(gone):
            if oe[g]["kind"] != "rule":
                continue
            og = oe[g]["schema"]
            match = next((f for f in fresh if ne[f]["kind"] == "rule" and ne[f]["schema"]["target"] == og["target"]
                          and ne[f]["schema"]["type"] == og["type"]), None)
            if match:
                result.changes.append(Change("modified", "rule", match, nk, old_key=g.replace(nk, ok, 1), breaking=True,
                                             detail=f"{og['target']}: {og['constraint'] or og['condition']} → "
                                                    f"{ne[match]['schema']['constraint'] or ne[match]['schema']['condition']}"))
                gone.remove(g)
                fresh.remove(match)
        for g in gone:
            result.changes.append(Change("removed", oe[g]["kind"], g.replace(nk, ok, 1), nk, breaking=oe[g]["kind"] != "rule"))
        for f in fresh:
            breaking = ne[f]["kind"] in {"param", "body"} and ne[f]["required"]
            result.changes.append(Change("added", ne[f]["kind"], f, nk, breaking=breaking,
                                         detail="обов'язкове" if breaking else ""))
        for k in set(oe) & set(ne):
            if oe[k]["hash"] != ne[k]["hash"]:
                result.changes.append(Change("modified", oe[k]["kind"], k, nk,
                                             breaking=_narrowed(oe[k], ne[k]) if oe[k]["kind"] != "response" else True))
    return result


# Aff(Δ): тести, чий слід перетинає змінені елементи; схему відповіді оракул читає під час запуску
def affected_tests(diff: SpecDiff, tests: list[TestCase]) -> dict[str, list[Change]]:
    out: dict[str, list[Change]] = {}
    for t in tests:
        trace = set(t.trace)
        own = f"{t.method} {t.path}"
        hits = []
        for c in diff.changes:
            if c.element == "response":
                continue
            keys = {c.key, c.old_key} - {""}
            ep_key = (c.old_key or c.key).split("#")[0]
            if keys & trace:
                hits.append(c)
            elif c.kind == "added" and c.breaking and c.endpoint == own:
                hits.append(c)  # нове обов'язкове поле робить наявні запити невалідними
            elif c.element in {"body", "param", "rule"} and (c.kind != "added" or c.breaking) \
                    and ep_key in trace and ep_key != own:
                hits.append(c)  # зміна в операції-предку (setup)
        if hits:
            out[t.id] = hits
    return out
