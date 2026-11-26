from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from . import storage
from .ir_builder import build_ir
from .llm import LLMUnavailable, UsageMeter
from .models import RunConfig, SpecSummary, SpecUploadRequest, TestPlan, TestReport
from .openapi_parser import SpecParseError
from .planner import generate_test_plan
from .pytest_exporter import export_pytest
from .regeneration import regenerate
from .reporting import to_junit, to_markdown
from .spec_diff import diff_specs
from .test_executor import UnreachableBaseUrl, run_test_plan

app = FastAPI(title="AI QA Ops — Intelligent API Test Platform", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _spec_or_404(spec_id: str) -> SpecSummary:
    spec = storage.get_spec(spec_id)
    if spec is None:
        raise HTTPException(status_code=404, detail="Специфікацію не знайдено")
    return spec


def _plan_or_404(spec_id: str) -> TestPlan:
    plan = storage.get_plan(spec_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Для цієї специфікації ще не згенеровано тест-план")
    return plan


@app.post("/api/specs")
def upload_spec(payload: SpecUploadRequest) -> dict:
    cache = storage.rule_cache(payload.project)
    try:
        summary = build_ir(payload.spec_text, payload.spec_url, payload.postman_text, payload.documents,
                           use_llm=payload.use_llm_extraction, cache=cache)
    except SpecParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LLMUnavailable as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    storage.save_rule_cache(payload.project, cache)
    version_no = storage.save_spec(summary, payload.project)
    return {**summary.model_dump(), "project": payload.project, "version_no": version_no}


@app.get("/api/specs/{spec_id}", response_model=SpecSummary)
def get_spec(spec_id: str) -> SpecSummary:
    return _spec_or_404(spec_id)


@app.get("/api/projects/{project}/versions")
def project_versions(project: str) -> list[dict]:
    return storage.list_versions(project)


@app.post("/api/specs/{spec_id}/generate-tests", response_model=TestPlan)
def generate_tests(spec_id: str, endpoint_ids: Optional[list[str]] = None,
                   mode: str = Query("hybrid", pattern="^(hybrid|deterministic|llm_only)$")) -> TestPlan:
    spec = _spec_or_404(spec_id)
    meta = storage.spec_meta(spec_id)
    project_specs = [v["spec_id"] for v in storage.list_versions(meta.get("project", "default"))]
    try:
        plan = generate_test_plan(spec, endpoint_ids, mode=mode, history=storage.failure_history(project_specs))
    except (RuntimeError, LLMUnavailable) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    storage.save_plan(plan)
    return plan


@app.get("/api/specs/{spec_id}/tests", response_model=TestPlan)
def get_tests(spec_id: str) -> TestPlan:
    return _plan_or_404(spec_id)


@app.get("/api/specs/{spec_id}/graph")
def get_graph(spec_id: str) -> dict:
    return _plan_or_404(spec_id).graph


@app.post("/api/specs/{spec_id}/run", response_model=TestReport)
def run_tests(spec_id: str, config: RunConfig) -> TestReport:
    spec = _spec_or_404(spec_id)
    plan = _plan_or_404(spec_id)
    try:
        report = run_test_plan(spec_id, plan.test_cases, config, spec.endpoints, meter=UsageMeter())
    except httpx.InvalidURL as exc:
        raise HTTPException(status_code=400, detail=f"Некоректний base URL: {exc}") from exc
    except UnreachableBaseUrl as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    storage.save_run(report)
    return report


@app.get("/api/specs/{spec_id}/runs")
def list_runs(spec_id: str) -> list[dict]:
    return storage.runs_for([spec_id])


@app.get("/api/specs/{spec_id}/runs/latest/{fmt}", response_class=PlainTextResponse)
def latest_run_export(spec_id: str, fmt: str) -> str:
    runs = storage.runs_for([spec_id], limit=1)
    if not runs:
        raise HTTPException(status_code=404, detail="Запусків ще не було")
    report = storage.get_run(spec_id, runs[0]["run_at"])
    if fmt == "junit":
        return to_junit(report)
    if fmt == "markdown":
        return to_markdown(report)
    raise HTTPException(status_code=400, detail="Формат: junit | markdown")


@app.get("/api/specs/{spec_id}/diff")
def get_diff(spec_id: str) -> dict:
    new = _spec_or_404(spec_id)
    old = storage.previous_spec(spec_id)
    if old is None:
        raise HTTPException(status_code=404, detail="Попередньої версії цього проєкту немає")
    return diff_specs(old, new).to_dict()


@app.post("/api/specs/{spec_id}/regenerate")
def regenerate_tests(spec_id: str, mode: str = Query("hybrid", pattern="^(hybrid|deterministic)$")) -> dict:
    new = _spec_or_404(spec_id)
    old = storage.previous_spec(spec_id)
    if old is None:
        raise HTTPException(status_code=404, detail="Попередньої версії цього проєкту немає")
    old_plan = _plan_or_404(old.spec_id)
    plan, report, _ = regenerate(old, new, old_plan, mode=mode)
    storage.save_plan(plan)
    return {"plan": plan.model_dump(), "report": report.__dict__}


@app.get("/api/specs/{spec_id}/export/pytest", response_class=PlainTextResponse)
def export_tests(spec_id: str, base_url: str = "") -> str:
    spec = _spec_or_404(spec_id)
    return export_pytest(_plan_or_404(spec_id), base_url or spec.base_url)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
