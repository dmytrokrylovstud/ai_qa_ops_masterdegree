from __future__ import annotations

import argparse
import html
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "backend"
PY = str(BACKEND / ".venv" / "bin" / "python")
RESULTS = ROOT / "results"
sys.path.insert(0, str(BACKEND))

APIS = {
    "shoplite": {
        "dir": "shoplite", "port": 8101, "spec": {1: "openapi_v1.yaml", 2: "openapi_v2.yaml"},
        "docs": {1: "docs_v1", 2: "docs_v2"}, "manual": "test_shoplite_manual.py",
        "bugs": {"B1": "D1", "B2": "D1", "B3": "D3", "B4": "D5", "B5": "D4", "B6": "D3", "B7": "D2",
                 "B8": "D4", "B9": "D5", "B10": "D4", "B11": "D6", "B12": "D2"},
    },
    "taskboard": {
        "dir": "taskboard", "port": 8102, "spec": {1: "openapi_minimal.yaml"}, "docs": {1: "docs"},
        "postman": "taskboard.postman_collection.json", "manual": "test_taskboard_manual.py",
        "bugs": {"T1": "D4", "T2": "D1", "T3": "D1", "T4": "D4", "T5": "D4", "T6": "D5", "T7": "D2"},
    },
}

GROUPS = {"D1": "crash", "D2": "schema", "D3": "accept", "D4": "accept", "D5": "state", "D6": "drift"}

SCHEMATHESIS_CHECKS = {
    "Server error": "D1",
    "Response violates schema": "D2",
    "Undocumented Content-Type": "D2",
    "Missing Content-Type header": "D2",
    "Malformed media type": "D2",
    "API accepted schema-violating request": "D3",
    "API accepted request with missing required header": "D3",
    "Unsupported methods": "D3",
    "API rejected schema-compliant request": "D6",
    "Undocumented HTTP status code": "D6",
    "Resource is not available after creation": "D5",
    "Use after free": "D5",
    "Missing header not rejected": "D3",
}


# Сервіс під тестуванням
class Service:
    def __init__(self, api: str, version: int = 1, bugs: str = "all"):
        self.cfg = APIS[api]
        self.api = api
        self.tmp = Path(tempfile.mkdtemp(prefix=f"bench-{api}-"))
        self.log_path = self.tmp / "requests.jsonl"
        self.cov_path = self.tmp / ".coverage"
        env = {**os.environ, "BENCH_LOG": str(self.log_path), "SEEDED_BUGS": bugs, "API_VERSION": str(version)}
        cmd = [PY, "-m", "coverage", "run", f"--data-file={self.cov_path}", "--include=*/app.py",
               "-m", "uvicorn", "app:app", "--port", str(self.cfg["port"]), "--log-level", "warning"]
        self.proc = subprocess.Popen(cmd, cwd=ROOT / self.cfg["dir"], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.base_url = f"http://127.0.0.1:{self.cfg['port']}"
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.cfg["port"]), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("service did not start")

    def stop(self) -> float:
        self.proc.send_signal(signal.SIGINT)
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        out = self.tmp / "cov.json"
        subprocess.run([PY, "-m", "coverage", "json", f"--data-file={self.cov_path}", "-o", str(out)],
                       cwd=ROOT / self.cfg["dir"], capture_output=True)
        try:
            data = json.loads(out.read_text())
            return round(data["totals"]["percent_covered"], 1)
        except (OSError, KeyError, json.JSONDecodeError):
            return float("nan")

    def log(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text().splitlines()
                if line.strip() and '"/__reset"' not in line]


# Атрибуція звітів до внесених дефектів
def attribute(api: str, reports: list[dict], server_log: list[dict]) -> dict:
    bugs = APIS[api]["bugs"]
    by_seq = {str(e["seq"]): e.get("triggered", []) for e in server_log}
    detected: dict[str, str] = {}
    tp = fp = consequence = 0
    for rep in reports:
        triggered = {b for s in rep["seqs"] for b in by_seq.get(str(s), [])}
        compatible = {b for b in triggered if rep["class"] is None or GROUPS.get(bugs[b]) == GROUPS.get(rep["class"])}
        rep["triggered"] = sorted(triggered)
        rep["credited"] = sorted(compatible)
        if compatible:
            tp += 1
            rep["verdict"] = "TP"
            for b in compatible:
                detected.setdefault(b, rep["key"])
        elif triggered:
            consequence += 1
            rep["verdict"] = "consequence"
        else:
            fp += 1
            rep["verdict"] = "FP"
    return {
        "detected": sorted(detected, key=lambda b: int(b[1:])),
        "ddr": round(100 * len(detected) / len(bugs), 1),
        "reports": len(reports), "tp_reports": tp, "fp_reports": fp, "consequence_reports": consequence,
        "precision": round(100 * tp / (tp + fp), 1) if tp + fp else 100.0,
        "report_details": [{k: (sorted(v) if isinstance(v, set) else v) for k, v in r.items()} for r in reports],
    }


def log_coverage(api: str, server_log: list[dict]) -> dict:
    from app.ir_builder import build_ir
    from app.metrics import coverage_from_log
    cfg = APIS[api]
    spec = build_ir(spec_text=(ROOT / cfg["dir"] / cfg["spec"][1]).read_text(), use_llm=False)
    return coverage_from_log(spec.endpoints, server_log)


# Інструменти
def run_aiqa(api: str, mode: str, scenario: str, version: int = 1, base_url: str = "") -> dict:
    from app.ir_builder import build_ir
    from app.llm import UsageMeter
    from app.models import DocumentInput, RunConfig
    from app.planner import generate_test_plan
    from app.test_executor import run_test_plan

    cfg = APIS[api]
    folder = ROOT / cfg["dir"]
    docs_dir = folder / cfg["docs"][version]
    docs = [DocumentInput(name=f.name, text=f.read_text()) for f in sorted(docs_dir.glob("*.md"))]
    meter = UsageMeter()
    t0 = time.perf_counter()
    if scenario == "postman":
        spec = build_ir(postman_text=(folder / cfg["postman"]).read_text(), documents=docs,
                        use_llm=mode != "deterministic", meter=meter)
    else:
        spec = build_ir(spec_text=(folder / cfg["spec"][version]).read_text(), documents=docs,
                        use_llm=mode not in {"deterministic", "llm_only"}, meter=meter, spec_name=cfg["spec"][version])
    t1 = time.perf_counter()
    plan = generate_test_plan(spec, mode=mode, meter=meter)
    t2 = time.perf_counter()
    exec_log: list[dict] = []
    report = run_test_plan(spec.spec_id, plan.test_cases, RunConfig(base_url=base_url, with_ai_summary=False),
                           spec.endpoints, meter=meter, request_log=exec_log)
    t3 = time.perf_counter()
    ids_by_test: dict[str, set] = {}
    for e in exec_log:
        if e.get("request_id"):
            ids_by_test.setdefault(e["test_case_id"], set()).add(e["request_id"])
    reports = [{"key": f"{d.defect_class} {d.endpoint}: {d.title[:60]}", "class": d.defect_class,
                "seqs": set().union(*[ids_by_test.get(t, set()) for t in d.test_case_ids])} for d in report.defects]
    outcome_counts: dict[str, int] = {}
    for r in report.results:
        key = "passed" if r.passed else (r.defect_class or "error")
        outcome_counts[key] = outcome_counts.get(key, 0) + 1
    return {
        "reports": reports, "tests": len(plan.test_cases), "requests": len(exec_log),
        "analysis_s": round(t1 - t0, 2), "generation_s": round(t2 - t1, 2), "execution_s": round(t3 - t2, 2),
        "total_s": round(t3 - t0, 2), "llm": meter.snapshot(), "llm_errors": meter.errors[:5],
        "rules": {"total": spec.rule_count, "text": sum(1 for e in spec.endpoints for r in e.rules if r.origin != "schema")},
        "rule_coverage": report.coverage.get("rule_coverage"), "outcomes": outcome_counts,
        "test_categories": _count([t.category for t in plan.test_cases]),
        "test_origins": _count([t.origin for t in plan.test_cases]),
    }


def _count(items: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return out


def _parse_curl(line: str) -> dict | None:
    try:
        args = shlex.split(line.strip())
    except ValueError:
        return None
    if not args or args[0] != "curl":
        return None
    method, data, url = "GET", None, None
    i = 1
    while i < len(args):
        if args[i] == "-X":
            method = args[i + 1]
            i += 2
        elif args[i] in ("-d", "--data", "--data-raw"):
            data = args[i + 1]
            i += 2
        elif args[i] == "-H":
            i += 2
        elif args[i].startswith("http"):
            url = args[i]
            i += 1
        else:
            i += 1
    if not url:
        return None
    parsed = urlparse(url)
    try:
        body = json.loads(data) if data else None
    except json.JSONDecodeError:
        body = data
    return {"method": method, "path": parsed.path, "query": dict(parse_qsl(parsed.query, keep_blank_values=True)), "body": body}


def _match(req: dict, server_log: list[dict]) -> set:
    out = set()
    for e in server_log:
        if e["method"] != req["method"] or e["url"] != req["path"] or e["query"] != req["query"]:
            continue
        if isinstance(req["body"], dict) and e.get("body") != req["body"]:
            continue
        out.add(e["seq"])
    return out


def run_schemathesis(api: str, seed: int, base_url: str, report_dir: Path) -> tuple[dict, callable]:
    cfg = APIS[api]
    cmd = [str(BACKEND / ".venv" / "bin" / "schemathesis"), "run", str(ROOT / cfg["dir"] / cfg["spec"][1]),
           "--url", base_url, "--checks", "all", "--max-examples", "50", "--seed", str(seed),
           "--continue-on-failure", "--report", "junit", "--report-dir", str(report_dir), "--no-color", "--workers", "1"]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    elapsed = time.perf_counter() - t0
    summary = re.search(r"(\d+) generated, .*?(\d+) unique failures", proc.stdout)

    def build_reports(server_log: list[dict]) -> list[dict]:
        reports: dict[str, dict] = {}
        for xml in report_dir.glob("junit*.xml"):
            raw = xml.read_text()
            # атрибути читаємо з сирого тексту: XML-парсер нормалізує переноси в curl-рядках
            for case in re.finditer(r'<testcase name="([^"]*)"[^>]*?(?:/>|>(.*?)</testcase>)', raw, re.S):
                op = html.unescape(case.group(1))
                for message in re.findall(r'<failure type="failure" message="([^"]*)"', case.group(2) or "", re.S):
                    text = html.unescape(message)
                    for block in re.split(r"\n?\d+\. Test Case ID: \w+", text):
                        checks = [c for c in SCHEMATHESIS_CHECKS if f"- {c}" in block]
                        unknown = re.findall(r"^- ([A-Z][^\n]+)$", block, re.M)
                        checks += [u.strip() for u in unknown if u.strip() not in SCHEMATHESIS_CHECKS and len(u) < 60]
                        seqs = set()
                        for line in block.splitlines():
                            if line.strip().startswith("curl "):
                                req = _parse_curl(line)
                                if req:
                                    seqs |= _match(req, server_log)
                        for check in set(checks):
                            key = f"{op}: {check}"
                            rep = reports.setdefault(key, {"key": key, "class": SCHEMATHESIS_CHECKS.get(check, "other"), "seqs": set()})
                            rep["seqs"] |= seqs
        return list(reports.values())

    info = {"total_s": round(elapsed, 2), "generated_cases": int(summary.group(1)) if summary else None,
            "unique_failures_reported": int(summary.group(2)) if summary else None, "exit_code": proc.returncode}
    return info, build_reports


def run_manual(api: str, base_url: str, out: Path) -> dict:
    cfg = APIS[api]
    env = {**os.environ, "API_BASE_URL": base_url, "MANUAL_RESULTS": str(out)}
    t0 = time.perf_counter()
    subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", cfg["manual"]], cwd=ROOT / "manual",
                   env=env, capture_output=True, text=True)
    lines = [json.loads(l) for l in out.read_text().splitlines()] if out.exists() else []
    return {"total_s": round(time.perf_counter() - t0, 2), "tests": len(lines),
            "failed": [l for l in lines if not l["passed"]]}


# Команди
def single(args) -> dict:
    if args.model:
        os.environ["OPENAI_MODEL"] = args.model
    svc = Service(args.api, version=1, bugs="all")
    tool_info: dict = {}
    reports: list[dict] = []
    try:
        if args.tool == "aiqa":
            tool_info = run_aiqa(args.api, args.mode, args.scenario, base_url=svc.base_url)
            reports = tool_info.pop("reports")
        elif args.tool == "schemathesis":
            report_dir = svc.tmp / "st"
            tool_info, build = run_schemathesis(args.api, args.run, svc.base_url, report_dir)
            time.sleep(0.3)
            reports = None  # будується після завершення логу
        elif args.tool == "manual":
            tool_info = run_manual(args.api, svc.base_url, svc.tmp / "manual.jsonl")
            reports = [{"key": f["test"], "class": None, "seqs": set(f["request_ids"])} for f in tool_info.pop("failed")]
    finally:
        line_cov = svc.stop()
    server_log = svc.log()
    if args.tool == "schemathesis":
        reports = build(server_log)
    result = {
        "tool": args.tool if args.tool != "aiqa" else f"aiqa-{args.mode}",
        "api": args.api, "scenario": args.scenario, "run": args.run, "model": args.model if args.tool == "aiqa" else None,
        **tool_info, **attribute(args.api, reports, server_log),
        "coverage": log_coverage(args.api, server_log), "line_coverage": line_cov, "server_requests": len(server_log),
    }
    RESULTS.mkdir(exist_ok=True)
    name = f"{result['tool']}_{args.api}_{args.scenario}_{(args.model or 'na').replace('.', '')}_r{args.run}.json"
    (RESULTS / name).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    print(f"{name}: DDR={result['ddr']}% detected={result['detected']} FP={result['fp_reports']} "
          f"ops={result['coverage']['operation_coverage']} line={line_cov} t={result.get('total_s')}")
    return result


# розділ 4.3: ShopLite v1 -> v2, умови none / partial / full
def adaptive(args) -> dict:
    os.environ["OPENAI_MODEL"] = args.model
    from app.ir_builder import build_ir
    from app.llm import UsageMeter
    from app.models import DocumentInput, RunConfig
    from app.planner import generate_test_plan
    from app.regeneration import regenerate
    from app.test_executor import run_test_plan

    cfg = APIS["shoplite"]
    folder = ROOT / cfg["dir"]

    def docs(v):
        return [DocumentInput(name="shoplite.md", text=(folder / cfg["docs"][v] / "shoplite.md").read_text())]

    cache: dict = {}
    m1 = UsageMeter()
    use_llm = args.mode == "hybrid"
    s1 = build_ir(spec_text=(folder / cfg["spec"][1]).read_text(), documents=docs(1), meter=m1, cache=cache,
                  spec_name=cfg["spec"][1], use_llm=use_llm)
    p1 = generate_test_plan(s1, mode=args.mode, meter=m1)

    out: dict = {"run": args.run, "model": args.model, "mode": args.mode, "v1": {"tests": len(p1.test_cases), "llm": m1.snapshot()}}
    # partial: повторний аналіз v2 з кешем v1 та адаптивна регенерація
    mp = UsageMeter()
    t0 = time.perf_counter()
    s2p = build_ir(spec_text=(folder / cfg["spec"][2]).read_text(), documents=docs(2), meter=mp, cache=dict(cache),
                   spec_name=cfg["spec"][2], use_llm=use_llm)
    t_an = time.perf_counter() - t0
    p2p, rep, diff = regenerate(s1, s2p, p1, meter=mp, mode=args.mode)
    out["partial"] = {"analysis_s": round(t_an, 2), "regeneration_s": rep.seconds, "total_s": round(time.perf_counter() - t0, 2),
                      "llm": mp.snapshot(), "report": {k: v for k, v in rep.__dict__.items() if k != "changes"},
                      "changes": diff.to_dict()}
    # full: аналіз без кешу і генерація з нуля
    mf = UsageMeter()
    t0 = time.perf_counter()
    s2f = build_ir(spec_text=(folder / cfg["spec"][2]).read_text(), documents=docs(2), meter=mf, spec_name=cfg["spec"][2],
                   use_llm=use_llm)
    p2f = generate_test_plan(s2f, mode=args.mode, meter=mf)
    out["full"] = {"total_s": round(time.perf_counter() - t0, 2), "llm": mf.snapshot(), "tests": len(p2f.test_cases)}

    conditions = {"none": (s2p, p1), "partial": (s2p, p2p), "full": (s2f, p2f)}
    for name, (spec, plan) in conditions.items():
        for bugs in ("none", "all"):
            svc = Service("shoplite", version=2, bugs=bugs)
            exec_log: list[dict] = []
            try:
                report = run_test_plan(spec.spec_id, plan.test_cases, RunConfig(base_url=svc.base_url, with_ai_summary=False,
                                                                                    recheck_failures=False),
                                       spec.endpoints, request_log=exec_log)
            finally:
                svc.stop()
            server_log = svc.log()
            ids_by_test: dict[str, set] = {}
            for e in exec_log:
                if e.get("request_id"):
                    ids_by_test.setdefault(e["test_case_id"], set()).add(e["request_id"])
            reports = [{"key": d.endpoint, "class": d.defect_class,
                        "seqs": set().union(*[ids_by_test.get(t, set()) for t in d.test_case_ids])} for d in report.defects]
            att = attribute("shoplite", reports, server_log)
            not_passed = [r for r in report.results if not r.passed]
            out.setdefault(name, {})[f"bugs_{bugs}"] = {
                "tests": report.total, "passed": report.passed,
                "false_failures": len(not_passed) if bugs == "none" else None,
                "blocked": sum(1 for r in not_passed if r.defect_class == "blocked"),
                "defect_reports": len(report.defects), "detected": att["detected"], "ddr": att["ddr"],
                "fp_reports": att["fp_reports"],
                "new_ops_covered": sorted({e["path"] for e in server_log if e["path"] in {"/orders/{orderId}/cancel"}}),
                "country_sent": any("country" in e.get("body_fields", []) for e in server_log),
                "description_sent": any("description" in e.get("body_fields", []) for e in server_log),
                "coverage": log_coverage_v2(server_log),
            }
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"adaptive_{args.mode}_{args.model.replace('.', '')}_r{args.run}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print(json.dumps({k: (v if k in {"v1"} else {kk: vv for kk, vv in v.items() if kk in {"total_s", "llm", "report"}})
                      for k, v in out.items() if isinstance(v, dict)}, ensure_ascii=False, default=str)[:1500])
    return out


def log_coverage_v2(server_log: list[dict]) -> dict:
    from app.ir_builder import build_ir
    from app.metrics import coverage_from_log
    spec = build_ir(spec_text=(ROOT / "shoplite" / "openapi_v2.yaml").read_text(), use_llm=False)
    return coverage_from_log(spec.endpoints, server_log)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("single")
    s.add_argument("--tool", choices=["aiqa", "schemathesis", "manual"], required=True)
    s.add_argument("--api", choices=list(APIS), required=True)
    s.add_argument("--mode", default="hybrid", choices=["hybrid", "deterministic", "llm_only"])
    s.add_argument("--scenario", default="openapi", choices=["openapi", "postman"])
    s.add_argument("--model", default="")
    s.add_argument("--run", type=int, default=1)
    a = sub.add_parser("adaptive")
    a.add_argument("--run", type=int, default=1)
    a.add_argument("--model", default="gpt-4.1-mini")
    a.add_argument("--mode", default="hybrid", choices=["hybrid", "deterministic"])
    args = parser.parse_args()
    single(args) if args.cmd == "single" else adaptive(args)


if __name__ == "__main__":
    main()
