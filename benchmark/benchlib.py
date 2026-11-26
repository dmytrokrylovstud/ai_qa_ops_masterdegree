import itertools
import json
import os
import threading

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

_lock = threading.Lock()
_seq = itertools.count(1)


def bug_enabled(bug: str) -> bool:
    spec = os.environ.get("SEEDED_BUGS", "all")
    if spec == "all":
        return True
    if spec == "none":
        return False
    return bug in {b.strip() for b in spec.split(",")}


def trigger(request: Request, bug: str) -> None:
    request.state.triggered.append(bug)


async def read_json(request: Request):
    raw = await request.body()
    if not raw:
        return None, None
    try:
        return json.loads(raw), None
    except json.JSONDecodeError:
        return None, error(400, "Request body is not valid JSON")


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def instrument(app: FastAPI) -> None:
    log_path = os.environ.get("BENCH_LOG")

    @app.middleware("http")
    async def _log(request: Request, call_next):
        seq = next(_seq)
        request.state.triggered = []
        raw = await request.body()

        async def receive():
            return {"type": "http.request", "body": raw, "more_body": False}

        request._receive = receive  # тіло має залишитися доступним для ендпоінту
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001
            response = JSONResponse({"error": "Internal Server Error"}, status_code=500)
        response.headers["X-Request-Id"] = str(seq)
        if log_path:
            route = request.scope.get("route")
            try:
                body = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                body = raw.decode(errors="replace")
            entry = {
                "seq": seq,
                "method": request.method,
                "path": getattr(route, "path", request.url.path),
                "url": str(request.url.path),
                "query": dict(request.query_params),
                "params": sorted(list(request.query_params.keys()) + list(request.path_params.keys())),
                "body_fields": sorted(body.keys()) if isinstance(body, dict) else [],
                "body": body if isinstance(body, dict) else None,
                "status": response.status_code,
                "triggered": request.state.triggered,
            }
            with _lock, open(log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, default=str) + "\n")
        return response

    @app.post("/__reset")
    async def _reset() -> Response:
        reset = getattr(app.state, "reset", None)
        if reset:
            reset()
        return Response(status_code=204)
