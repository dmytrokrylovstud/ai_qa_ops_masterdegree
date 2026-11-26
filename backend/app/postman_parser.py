import json
import re
from typing import Any, Optional

from .models import Endpoint
from .openapi_parser import SpecParseError, _produces

_VAR_SEGMENT = re.compile(r"^(?::(\w+)|\{\{(\w+)\}\})$")


def _infer_schema(value: Any, with_examples: bool = False) -> dict[str, Any]:
    ex = {"example": value} if with_examples else {}
    if isinstance(value, bool):
        return {"type": "boolean", **ex}
    if isinstance(value, int):
        return {"type": "integer", **ex}
    if isinstance(value, float):
        return {"type": "number", **ex}
    if isinstance(value, str):
        return {"type": "string", **ex}
    if isinstance(value, list):
        return {"type": "array", "items": _infer_schema(value[0]) if value else {}}
    if isinstance(value, dict):
        return {"type": "object", "properties": {k: _infer_schema(v, with_examples) for k, v in value.items()}}
    return {}


def _walk(items: list[dict[str, Any]], folder: str = ""):
    for item in items:
        if "item" in item:
            yield from _walk(item["item"], f"{folder}/{item.get('name', '')}")
        elif "request" in item:
            yield folder, item


def _path_of(url: Any) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    if isinstance(url, str):
        raw = re.sub(r"^\{\{\w+\}\}", "", url.split("?")[0])
        segments = [s for s in re.sub(r"^https?://[^/]+", "", raw).split("/") if s]
        query = {}
    else:
        segments = [s for s in url.get("path", []) if s]
        query = {q["key"]: q.get("value") for q in url.get("query", []) if not q.get("disabled")}
    params, out = [], []
    for seg in segments:
        m = _VAR_SEGMENT.match(seg)
        if m:
            name = m.group(1) or m.group(2)
            out.append("{" + name + "}")
            params.append({"name": name, "in": "path", "required": True, "schema": {"type": "string"}})
        else:
            out.append(seg)
    for key, value in query.items():
        params.append({"name": key, "in": "query", "required": False, "schema": _infer_schema(_coerce(value)), "example": value})
    return "/" + "/".join(out), params, query


def _coerce(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value
    return value


def parse_postman(text: str, source_name: str = "collection.postman.json") -> list[Endpoint]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SpecParseError(f"Postman-колекція не є валідним JSON: {exc}") from exc
    endpoints: dict[str, Endpoint] = {}
    for folder, item in _walk(data.get("item", [])):
        req = item["request"]
        if isinstance(req, str):
            continue
        method = req.get("method", "GET").upper()
        path, params, query = _path_of(req.get("url", ""))
        body: Optional[Any] = None
        raw_body = (req.get("body") or {}).get("raw")
        if raw_body:
            body = _coerce(raw_body)
        headers = {h["key"]: h.get("value", "") for h in req.get("header", []) if not h.get("disabled")}
        responses: dict[str, Any] = {}
        for saved in item.get("response", []) or []:
            code = str(saved.get("code", "200"))
            example = _coerce(saved.get("body") or "")
            responses[code] = {"description": saved.get("name", ""),
                               "content": {"application/json": {"schema": _infer_schema(example)}} if isinstance(example, (dict, list)) else {}}
        key = f"{method} {path}"
        example = {"body": body, "query": query, "headers": headers, "name": item.get("name", "")}
        if key in endpoints:
            endpoints[key].examples.append(example)
            continue
        endpoints[key] = Endpoint(
            operation_id=re.sub(r"\W+", "_", item.get("name") or key).strip("_"),
            method=method,
            path=path,
            summary=item.get("name", ""),
            description=(req.get("description") or "") if isinstance(req.get("description"), str) else "",
            parameters=params,
            request_body_schema=_infer_schema(body, with_examples=True) if isinstance(body, dict) else None,
            responses=responses,
            produces=_produces(method, path, responses),
            examples=[example],
            security=any(h.lower() in {"authorization", "x-api-key"} for h in headers) or bool(req.get("auth")),
            provenance=f"{source_name}#{folder}/{item.get('name', '')}",
            origin="postman",
        )
    return list(endpoints.values())
