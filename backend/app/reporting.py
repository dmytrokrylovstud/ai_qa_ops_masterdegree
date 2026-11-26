from xml.sax.saxutils import escape, quoteattr

from .models import TestReport

CLASS_TITLES = {
    "D1": "Збій сервера (5xx)",
    "D2": "Невідповідність схемі",
    "D3": "Хибне приймання невалідних даних",
    "D4": "Порушення бізнес-правила",
    "D5": "Порушення стану",
    "D6": "Documentation drift",
}


def to_junit(report: TestReport, suite_name: str = "ai-qa-ops") -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<testsuite name={quoteattr(suite_name)} tests="{report.total}" failures="{report.failed}" '
             f'time="{report.duration_seconds}">']
    for r in report.results:
        name = quoteattr(f"[{r.category}] {r.name}")
        lines.append(f'  <testcase classname={quoteattr(f"{r.method} {r.path}")} name={name} time="{r.latency_ms / 1000:.3f}">')
        if not r.passed:
            kind = r.defect_class or "error"
            message = quoteattr(f"{kind}: " + "; ".join(r.oracle_messages or [r.error or ""]))
            body = escape(f"{r.curl}\nexpected={r.expected_status} actual={r.actual_status}\ndoc: {r.doc_ref}\n{(r.response_snippet or '')[:300]}")
            tag = "skipped" if kind in {"blocked", "flaky", "test_issue", "review"} else "failure"
            lines.append(f"    <{tag} message={message}>{body}</{tag}>" if tag == "failure" else f"    <skipped message={message}/>")
        lines.append("  </testcase>")
    lines.append("</testsuite>")
    return "\n".join(lines)


def to_markdown(report: TestReport, title: str = "AI QA Ops") -> str:
    cov = report.coverage
    out = [f"## {title}: {report.passed}/{report.total} тестів пройдено, дефектів: {len(report.defects)}", ""]
    if cov:
        out += ["| Метрика | Значення |", "|---|---|"]
        for key, label in (("operation_coverage", "Покриття операцій, %"), ("parameter_coverage", "Покриття параметрів, %"),
                           ("status_code_coverage", "Покриття кодів відповідей, %"), ("rule_coverage", "Покриття правил, %")):
            if key in cov:
                out.append(f"| {label} | {cov[key]} |")
        out.append("")
    if report.defects:
        out += ["| ID | Клас | Ендпоінт | Фактично | Документація |", "|---|---|---|---|---|"]
        for d in report.defects:
            out.append(f"| {d.id} | {d.defect_class} {CLASS_TITLES.get(d.defect_class, '')} | `{d.endpoint}` | "
                       f"{d.actual[:120].replace('|', '/')} | {d.doc_ref[:120].replace('|', '/')} |")
    if report.ai_summary:
        out += ["", "### Аналітичний висновок", report.ai_summary]
    return "\n".join(out)
