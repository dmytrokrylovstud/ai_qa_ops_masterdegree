import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .models import Endpoint, TestStep
from .openapi_parser import resource_name
from .values import valid_request


@dataclass
class Edge:
    producer: str
    consumer: str
    slot: str  # "path.orderId" або "body.product_id"
    source_field: str  # поле відповіді продюсера, напр. "id"
    kind: str
    weight: float


@dataclass
class DependencyGraph:
    endpoints: dict[str, Endpoint]
    edges: list[Edge] = field(default_factory=list)

    def producers_for(self, consumer: str, slot: str) -> list[Edge]:
        return sorted((e for e in self.edges if e.consumer == consumer and e.slot == slot), key=lambda e: -e.weight)

    def ancestors(self, op_id: str) -> set[str]:
        seen, stack = set(), [op_id]
        while stack:
            cur = stack.pop()
            for e in self.edges:
                if e.consumer == cur and e.producer not in seen and e.producer != op_id:
                    seen.add(e.producer)
                    stack.append(e.producer)
        return seen

    def dependents_count(self, op_id: str) -> int:
        return len({e.consumer for e in self.edges if e.producer == op_id})

    def penalize(self, producer: str, consumer: str, factor: float = 0.5) -> None:
        for e in self.edges:
            if e.producer == producer and e.consumer == consumer:
                e.weight *= factor

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [{"id": op, "label": f"{ep.method} {ep.path}"} for op, ep in self.endpoints.items()],
            "edges": [e.__dict__ for e in self.edges],
        }


def _id_slots(ep: Endpoint) -> list[str]:
    slots = [f"path.{p['name']}" for p in ep.parameters if p.get("in") == "path"]
    props = (ep.request_body_schema or {}).get("properties") or {}
    slots += [f"body.{n}" for n in props if re.match(r"^\w+(_id|Id)$", n)]
    return slots


def _response_id_field(ep: Endpoint) -> str:
    for p in ep.produces:
        return p.split(".", 1)[1]
    return "id"


def build_graph(endpoints: list[Endpoint]) -> DependencyGraph:
    graph = DependencyGraph({ep.operation_id: ep for ep in endpoints})
    creators = [ep for ep in endpoints if ep.method == "POST" and not ep.path.rstrip("/").endswith("}")]
    by_id = graph.endpoints

    # явні зв'язки: OpenAPI links
    for ep in endpoints:
        for resp in ep.responses.values():
            for link in ((resp or {}).get("links") or {}).values():
                target = link.get("operationId")
                for param, expr in (link.get("parameters") or {}).items():
                    m = re.match(r"\$response\.body#/(\w+)", str(expr))
                    if target in by_id and m:
                        graph.edges.append(Edge(ep.operation_id, target, f"path.{param}", m.group(1), "explicit", 1.0))

    for ep in endpoints:
        segments = ep.path.strip("/").split("/")
        for slot in _id_slots(ep):
            if any(e.consumer == ep.operation_id and e.slot == slot for e in graph.edges):
                continue
            loc, name = slot.split(".", 1)
            if loc == "path":
                idx = next((i for i, s in enumerate(segments) if s == "{" + name + "}"), None)
                if idx is None:
                    continue
                collection = "/" + "/".join(segments[:idx])
                nested = [c for c in creators if c.path.rstrip("/") == collection and c.operation_id != ep.operation_id]
                for c in nested:
                    graph.edges.append(Edge(c.operation_id, ep.operation_id, slot, _response_id_field(c), "structural", 0.9))
                if not nested:
                    # плаский шлях елемента, ресурс створюється деінде: зіставляємо за назвою ресурсу
                    res = re.sub(r"(_id|Id|ID)$", "", name).lower()
                    if res in {"id", ""}:
                        res = resource_name(collection).lower()
                    for c in creators:
                        if resource_name(c.path).lower() == res and c.operation_id != ep.operation_id:
                            graph.edges.append(Edge(c.operation_id, ep.operation_id, slot, _response_id_field(c), "structural", 0.8))
            else:
                res = re.sub(r"(_id|Id)$", "", name).replace("_", "").lower()
                for c in creators:
                    if resource_name(c.path).lower() == res and c.operation_id != ep.operation_id:
                        graph.edges.append(Edge(c.operation_id, ep.operation_id, slot, _response_id_field(c), "structural", 0.7))

    # семантичні зв'язки: правила стану з тексту документації
    for ep in endpoints:
        for rule in ep.rules:
            if rule.type != "state" or not rule.target:
                continue
            res = re.sub(r"(_id|Id)$", "", rule.target.split(".")[-1]).replace("_", "").lower()
            for c in creators:
                if resource_name(c.path).lower() == res and not any(
                    e.consumer == ep.operation_id and e.producer == c.operation_id for e in graph.edges
                ):
                    graph.edges.append(Edge(c.operation_id, ep.operation_id, rule.target, _response_id_field(c), "semantic", 0.5))
    return graph



# мінімальний ланцюжок викликів-продюсерів перед op_id і прив'язки змінних
def setup_chain(graph: DependencyGraph, op_id: str, _visiting: Optional[set] = None) -> tuple[list[TestStep], dict[str, str]]:
    _visiting = (_visiting or set()) | {op_id}
    steps: list[TestStep] = []
    bindings: dict[str, str] = {}
    ep = graph.endpoints[op_id]
    for slot in _id_slots(ep):
        edges = [e for e in graph.producers_for(op_id, slot) if e.producer not in _visiting and e.weight >= 0.3]
        if not edges:
            continue
        edge = edges[0]
        producer = graph.endpoints[edge.producer]
        variable = f"{resource_name(producer.path).lower()}_{edge.source_field}"
        if variable not in {v for s in steps for v in s.extract}:
            sub_steps, sub_bindings = setup_chain(graph, producer.operation_id, _visiting)
            for s in sub_steps:
                if not any(existing.operation_id == s.operation_id for existing in steps):
                    steps.append(s)
            req = valid_request(producer, {k.split(".", 1)[1]: v for k, v in sub_bindings.items() if k.startswith("path.")})
            body = req["body"]
            minimal = valid_request(producer, {k.split(".", 1)[1]: v for k, v in sub_bindings.items() if k.startswith("path.")}, minimal=True)["body"]
            for b in (body, minimal):
                if isinstance(b, dict):
                    for s_slot, ref in sub_bindings.items():
                        if s_slot.startswith("body."):
                            b[s_slot.split(".", 1)[1]] = ref
            steps.append(TestStep(operation_id=producer.operation_id, method=producer.method, path=producer.path,
                                  path_params=req["path_params"], query_params=req["query_params"], body=body,
                                  extract={variable: edge.source_field},
                                  fallback_body=minimal if minimal != body else None,
                                  expected_status=[int(c) for c in producer.responses if str(c).startswith("2")] or [200, 201]))
        bindings[slot] = "{{" + variable + "}}"
        if _needs_population(ep, slot):
            # передумова з тексту (напр., непорожній кошик): наповнюємо ресурс через його підколекції
            prefix = producer.path.rstrip("/") + "/{"
            for sub in graph.endpoints.values():
                if sub.method == "POST" and sub.path.startswith(prefix) and not sub.path.endswith("}") and sub.operation_id not in _visiting:
                    sub_steps, sub_bindings = setup_chain(graph, sub.operation_id, _visiting | {op_id})
                    for s in sub_steps:
                        if not any(existing.operation_id == s.operation_id for existing in steps):
                            steps.append(s)
                    param = sub.path[len(prefix):].split("}")[0]
                    sub_bindings["path." + param] = "{{" + variable + "}}"
                    req = valid_request(sub, {k.split(".", 1)[1]: v for k, v in sub_bindings.items() if k.startswith("path.")})
                    if isinstance(req["body"], dict):
                        for s_slot, ref in sub_bindings.items():
                            if s_slot.startswith("body."):
                                req["body"][s_slot.split(".", 1)[1]] = ref
                    steps.append(TestStep(operation_id=sub.operation_id, method="POST", path=sub.path,
                                          path_params=req["path_params"], query_params=req["query_params"], body=req["body"],
                                          expected_status=[201, 200]))
    return steps, bindings


def _needs_population(ep: Endpoint, slot: str) -> bool:
    return any(r.type == "state" and r.target == slot and r.constraint.get("state") == "non_empty" for r in ep.rules)
