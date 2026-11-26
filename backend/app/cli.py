import argparse
import json
import os
import sys
import time
from pathlib import Path

from .ir_builder import build_ir
from .llm import UsageMeter
from .models import DocumentInput, RunConfig, SpecSummary, TestPlan
from .planner import generate_test_plan
from .pytest_exporter import export_pytest
from .regeneration import regenerate
from .reporting import to_junit, to_markdown
from .test_executor import run_test_plan


def _documents(paths: list[str]) -> list[DocumentInput]:
    docs = []
    for p in paths:
        path = Path(p)
        files = sorted(path.rglob("*.md")) if path.is_dir() else [path]
        docs += [DocumentInput(name=str(f), text=f.read_text(encoding="utf-8")) for f in files]
    return docs


def _load_state(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def analyze_and_plan(args, meter: UsageMeter) -> tuple[SpecSummary, TestPlan, dict]:
    state = _load_state(Path(args.state)) if args.state else {}
    cache = state.get("rule_cache", {})
    spec = build_ir(
        spec_text=Path(args.spec).read_text(encoding="utf-8") if args.spec else None,
        postman_text=Path(args.postman).read_text(encoding="utf-8") if args.postman else None,
        documents=_documents(args.docs or []),
        use_llm=not args.no_llm, meter=meter, cache=cache, spec_name=Path(args.spec).name if args.spec else "openapi.yaml",
    )
    mode = "deterministic" if args.no_llm else args.mode
    info: dict = {"rule_cache": cache}
    if state.get("spec") and state.get("plan") and not args.full:
        old_spec = SpecSummary(**state["spec"])
        old_plan = TestPlan(**state["plan"])
        plan, report, diff = regenerate(old_spec, spec, old_plan, meter=meter, mode=mode)
        info["regeneration"] = report.__dict__
        print(f"[ai-qa-ops] змін у специфікації: {len(diff.changes)}; зачеплено тестів: {report.affected}/{report.total_tests}; "
              f"K_save={report.k_save}", file=sys.stderr)
    else:
        plan = generate_test_plan(spec, mode=mode, meter=meter)
        print(f"[ai-qa-ops] повна генерація: {len(plan.test_cases)} тестів", file=sys.stderr)
    return spec, plan, info


def cmd_run(args) -> int:
    meter = UsageMeter()
    started = time.perf_counter()
    spec, plan, info = analyze_and_plan(args, meter)
    headers = dict(h.split(":", 1) for h in args.header or [])
    headers = {k.strip(): v.strip() for k, v in headers.items()}
    if os.environ.get("API_TOKEN"):
        headers.setdefault("Authorization", f"Bearer {os.environ['API_TOKEN']}")
    report = run_test_plan(spec.spec_id, plan.test_cases, RunConfig(base_url=args.base_url, default_headers=headers,
                                                                     with_ai_summary=args.ai_summary), spec.endpoints, meter)
    if args.junit:
        Path(args.junit).write_text(to_junit(report), encoding="utf-8")
    summary = to_markdown(report)
    if args.summary:
        Path(args.summary).write_text(summary, encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(summary + "\n")
    if args.json:
        Path(args.json).write_text(json.dumps({"report": report.model_dump(), "plan": plan.model_dump(), "spec": spec.model_dump(),
                                               "llm_usage": meter.snapshot(), **info}, ensure_ascii=False, indent=1, default=str))
    if args.state:
        Path(args.state).parent.mkdir(parents=True, exist_ok=True)
        Path(args.state).write_text(json.dumps({"spec": spec.model_dump(), "plan": plan.model_dump(),
                                                "rule_cache": info["rule_cache"]}, ensure_ascii=False, default=str))
    fail_on = {c.strip() for c in args.fail_on.split(",") if c.strip()}
    blocking = [d for d in report.defects if d.defect_class in fail_on]
    print(f"[ai-qa-ops] {report.passed}/{report.total} пройдено, дефектів: {len(report.defects)} "
          f"(блокуючих: {len(blocking)}), LLM: {meter.snapshot()}, час: {time.perf_counter() - started:.1f} c", file=sys.stderr)
    return 1 if blocking else 0


def cmd_export(args) -> int:
    meter = UsageMeter()
    _, plan, _ = analyze_and_plan(args, meter)
    Path(args.out).write_text(export_pytest(plan, args.base_url), encoding="utf-8")
    print(f"[ai-qa-ops] записано {args.out}", file=sys.stderr)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ai-qa-ops")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "export-pytest"):
        p = sub.add_parser(name)
        p.add_argument("--spec", help="OpenAPI/Swagger файл (JSON/YAML)")
        p.add_argument("--postman", help="Postman-колекція")
        p.add_argument("--docs", nargs="*", help="Markdown-файли або каталоги")
        p.add_argument("--base-url", required=name == "run", default="http://localhost:8000")
        p.add_argument("--mode", default="hybrid", choices=["hybrid", "deterministic", "llm_only"])
        p.add_argument("--no-llm", action="store_true", help="лише детермінований аналіз і генерація")
        p.add_argument("--state", help="файл стану між запусками для адаптивної регенерації")
        p.add_argument("--full", action="store_true", help="ігнорувати стан і згенерувати все заново")
        if name == "run":
            p.add_argument("--header", action="append", help="'Name: value' — заголовок для всіх запитів")
            p.add_argument("--junit")
            p.add_argument("--summary")
            p.add_argument("--json")
            p.add_argument("--fail-on", default="D1,D2,D3,D4,D5")
            p.add_argument("--ai-summary", action="store_true")
        else:
            p.add_argument("--out", default="test_generated_api.py")
    args = parser.parse_args(argv)
    if not args.spec and not args.postman:
        parser.error("потрібно вказати --spec або --postman")
    return cmd_run(args) if args.command == "run" else cmd_export(args)


if __name__ == "__main__":
    sys.exit(main())
