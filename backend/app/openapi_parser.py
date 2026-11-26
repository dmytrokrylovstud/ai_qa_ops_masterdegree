import hashlib
import json
import re
import uuid
from typing import Any, Optional

import httpx
import yaml

from .models import Endpoint, Rule, SpecSummary

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
_ID_FIELD_RE = re.compile(r"^(id|uuid|.*_id|.*Id)$")


class SpecParseError(Exception):
    pass


def load_raw_text(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        try:
            data = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise SpecParseError(f"Не вдалося розібрати специфікацію як JSON або YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise SpecParseError("Специфікація має бути JSON/YAML-об'єктом")
    return data


def load_raw_spec(spec_text: Optional[str], spec_url: Optional[str]) -> dict[str, Any]:
    if spec_url:
        try:
            resp = httpx.get(spec_url, timeout=15, follow_redirects=True)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SpecParseError(f"Не вдалося завантажити специфікацію за посиланням: {exc}") from exc
        return load_raw_text(resp.text)
    if spec_text:
        return load_raw_text(spec_text)
    raise SpecParseError("Потрібно вказати spec_text або spec_url")


def _resolve_ref(spec: dict[str, Any], ref: str) -> dict[str, Any]:
    parts = ref.lstrip("#/").split("/")
    node: Any = spec
    for part in parts:
        part = part.replace("~1", "/").replace("~0", "~")
        node = node.get(part, {}) if isinstance(node, dict) else {}
    return node if isinstance(node, dict) else {}


def _deref(spec: dict[str, Any], node: Any, _depth: int = 0) -> Any:
    if _depth > 12:
        return node
    if isinstance(node, list):
        return [_deref(spec, v, _depth + 1) for v in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        return _deref(spec, _resolve_ref(spec, node["$ref"]), _depth + 1)
    return {k: _deref(spec, v, _depth + 1) for k, v in node.items()}


# мінімальна конвертація Swagger 2.0 -> OpenAPI 3
def swagger2_to_openapi3(raw: dict[str, Any]) -> dict[str, Any]:
    text = json.dumps(raw).replace("#/definitions/", "#/components/schemas/")
    raw = json.loads(text)
    scheme = (raw.get("schemes") or ["https"])[0]
    out: dict[str, Any] = {
        "openapi": "3.0.0",
        "info": raw.get("info", {}),
        "servers": [{"url": f"{scheme}://{raw.get('host', '')}{raw.get('basePath', '')}"}] if raw.get("host") else [],
        "components": {"schemas": raw.get("definitions", {})},
        "paths": {},
    }
    for path, item in raw.get("paths", {}).items():
        new_item: dict[str, Any] = {}
        for method, op in item.items():
            if method not in HTTP_METHODS or not isinstance(op, dict):
                new_item[method] = op
                continue
            op = dict(op)
            params, body = [], None
            for p in op.get("parameters", []):
                if p.get("in") == "body":
                    body = {"content": {"application/json": {"schema": p.get("schema", {})}}, "required": p.get("required", False)}
                elif p.get("in") == "formData":
                    continue
                else:
                    schema = {k: p[k] for k in ("type", "format", "enum", "minimum", "maximum", "minLength", "maxLength", "pattern", "items") if k in p}
                    params.append({"name": p["name"], "in": p["in"], "required": p.get("required", False), "schema": schema, "description": p.get("description", "")})
            op["parameters"] = params
            if body:
                op["requestBody"] = body
            responses = {}
            for code, resp in op.get("responses", {}).items():
                resp = dict(resp)
                if "schema" in resp:
                    resp["content"] = {"application/json": {"schema": resp.pop("schema")}}
                responses[code] = resp
            op["responses"] = responses
            new_item[method] = op
        out["paths"][path] = new_item
    return out


def _rule_id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]


def schema_rules(schema: Optional[dict[str, Any]], target_prefix: str, source: str, depth: int = 0) -> list[Rule]:
    rules: list[Rule] = []
    if not isinstance(schema, dict) or depth > 2:
        return rules

    def add(rtype: str, target: str, constraint: dict, desc: str) -> None:
        rules.append(Rule(id=_rule_id(rtype, target, json.dumps(constraint, sort_keys=True)), type=rtype, target=target,
                          constraint=constraint, description=desc, source=source, origin="schema"))

    if schema.get("type") == "object" or "properties" in schema:
        for name in schema.get("required", []) or []:
            add("required", f"{target_prefix}.{name}", {"required": True}, f"{name} є обов'язковим")
        for name, prop in (schema.get("properties") or {}).items():
            rules.extend(_leaf_rules(prop, f"{target_prefix}.{name}", source, add))
            if isinstance(prop, dict) and (prop.get("type") == "object" or "properties" in prop):
                rules.extend(schema_rules(prop, f"{target_prefix}.{name}", source, depth + 1))
    return rules


def _leaf_rules(prop: Any, target: str, source: str, add) -> list[Rule]:
    if not isinstance(prop, dict):
        return []
    if "minimum" in prop or "maximum" in prop:
        c = {k: prop[k] for k in ("minimum", "maximum") if k in prop}
        add("range", target, {"min": c.get("minimum"), "max": c.get("maximum"), "type": prop.get("type", "number")}, f"діапазон {c}")
    if "minLength" in prop or "maxLength" in prop:
        add("length", target, {"min_length": prop.get("minLength"), "max_length": prop.get("maxLength")}, "обмеження довжини")
    if "enum" in prop:
        add("enum", target, {"enum": prop["enum"]}, f"допустимі значення {prop['enum']}")
    if "format" in prop and prop["format"] in {"email", "date", "date-time", "uuid", "uri"}:
        add("format", target, {"format": prop["format"]}, f"формат {prop['format']}")
    if "pattern" in prop:
        add("pattern", target, {"pattern": prop["pattern"]}, f"шаблон {prop['pattern']}")
    return []


def _response_schema(responses: dict[str, Any]) -> Optional[dict[str, Any]]:
    for code in sorted(responses):
        if str(code).startswith("2"):
            content = (responses[code] or {}).get("content", {})
            media = content.get("application/json") or next(iter(content.values()), {})
            if media.get("schema"):
                return media["schema"]
    return None


# '/stores/{storeId}/orders/{id}' -> 'Order'
def resource_name(path: str) -> str:
    literals = [s for s in path.strip("/").split("/") if s and not s.startswith("{")]
    if not literals:
        return "Root"
    name = re.sub(r"[^A-Za-z0-9]", "", literals[-1].title())
    if name.endswith("ies"):
        name = name[:-3] + "y"
    elif name.endswith("s") and not name.endswith("ss"):
        name = name[:-1]
    return name or "Root"


def _produces(method: str, path: str, responses: dict[str, Any]) -> list[str]:
    schema = _response_schema(responses)
    if not schema:
        return []
    if schema.get("type") == "array":
        schema = schema.get("items") or {}
    props = schema.get("properties") or {}
    res = resource_name(path)
    return [f"{res}.{name}" for name in props if _ID_FIELD_RE.match(name)]


def parse_spec(raw: dict[str, Any], source_name: str = "openapi.yaml") -> SpecSummary:
    if str(raw.get("swagger", "")).startswith("2"):
        raw = swagger2_to_openapi3(raw)
    info = raw.get("info", {})
    servers = raw.get("servers") or [{"url": ""}]
    base_url = servers[0].get("url", "")
    global_security = bool(raw.get("security"))

    endpoints: list[Endpoint] = []
    for path, path_item in (raw.get("paths") or {}).items():
        if not isinstance(path_item, dict):
            continue
        shared_params = path_item.get("parameters", [])
        for method, operation in path_item.items():
            if method.lower() not in HTTP_METHODS or not isinstance(operation, dict):
                continue
            pointer = f"{source_name}#/paths/{path.replace('~', '~0').replace('/', '~1')}/{method.lower()}"
            operation = _deref(raw, operation)
            params = [_deref(raw, p) for p in shared_params] + list(operation.get("parameters", []))

            request_body_schema = None
            request_body = operation.get("requestBody")
            if request_body:
                content = request_body.get("content", {})
                json_content = content.get("application/json") or next(iter(content.values()), {})
                request_body_schema = json_content.get("schema")

            rules: list[Rule] = []
            for p in params:
                target = f"{p.get('in', 'query')}.{p.get('name')}"
                if p.get("required") and p.get("in") != "path":
                    rules.append(Rule(id=_rule_id("required", target), type="required", target=target,
                                      constraint={"required": True}, description=f"{p.get('name')} є обов'язковим",
                                      source=f"{pointer}/parameters", origin="schema"))
                holder = {"properties": {p.get("name"): p.get("schema") or {}}}
                rules.extend(r.model_copy(update={"target": target}) for r in schema_rules(holder, p.get("in", "query"), f"{pointer}/parameters"))
            rules.extend(schema_rules(request_body_schema, "body", f"{pointer}/requestBody"))
            # прибираємо дублікати за id
            rules = list({r.id: r for r in rules}.values())

            operation_id = operation.get("operationId") or f"{method}_{path}".replace("/", "_").replace("{", "").replace("}", "").strip("_")
            responses = operation.get("responses", {})
            endpoints.append(
                Endpoint(
                    operation_id=operation_id,
                    method=method.upper(),
                    path=path,
                    summary=operation.get("summary", ""),
                    description=operation.get("description", ""),
                    parameters=params,
                    request_body_schema=request_body_schema,
                    responses=responses,
                    rules=rules,
                    produces=_produces(method, path, responses),
                    security=bool(operation.get("security", global_security if "security" not in operation else [])),
                    provenance=pointer,
                    origin="openapi",
                )
            )

    return SpecSummary(
        spec_id=str(uuid.uuid4()),
        title=info.get("title", "Untitled API"),
        version=info.get("version", "unknown"),
        base_url=base_url,
        endpoint_count=len(endpoints),
        endpoints=endpoints,
        rule_count=sum(len(e.rules) for e in endpoints),
        sources=[source_name],
    )
