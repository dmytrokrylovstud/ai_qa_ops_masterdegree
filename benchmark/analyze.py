import json
import statistics as st
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.stats import mannwhitneyu

ROOT = Path(__file__).resolve().parent
RES = ROOT / "results"
FIG = ROOT / "figures"
PRICES = {"gpt-4.1-mini": (0.40, 1.60), "gpt-4o-mini": (0.15, 0.60), "gpt-5.4-mini": (0.75, 4.50)}  # $ за 1 млн токенів
plt.rcParams.update({"font.family": "Times New Roman", "font.size": 11})


def load():
    runs = [json.loads(p.read_text()) for p in sorted(RES.glob("*.json")) if not p.name.startswith("adaptive")]
    adaptive = [json.loads(p.read_text()) for p in sorted(RES.glob("adaptive_*.json"))]
    return runs, adaptive


def cost(run):
    llm = run.get("llm") or {}
    price = PRICES.get(run.get("model") or "", (0, 0))
    return (llm.get("prompt_tokens", 0) * price[0] + llm.get("completion_tokens", 0) * price[1]) / 1e6


def a12(x, y):
    more = sum(1 for a in x for b in y if a > b)
    eq = sum(1 for a in x for b in y if a == b)
    return (more + 0.5 * eq) / (len(x) * len(y))


def magnitude(a):
    d = abs(a - 0.5)
    return "велика" if d >= 0.21 else "середня" if d >= 0.14 else "мала" if d >= 0.06 else "незначна"


def med(values):
    values = [v for v in values if v is not None]
    return round(st.median(values), 1) if values else None


def summary(runs):
    groups = defaultdict(list)
    for r in runs:
        groups[(r["api"], r["scenario"], r["tool"], r.get("model") or "-")].append(r)
    rows = []
    for (api, scen, tool, model), rs in sorted(groups.items()):
        ddr = [r["ddr"] for r in rs]
        rows.append({
            "api": api, "scenario": scen, "tool": tool, "model": model, "n": len(rs),
            "ddr_median": med(ddr), "ddr_min": min(ddr), "ddr_max": max(ddr), "ddr_mean": round(st.mean(ddr), 1),
            "detected_union": sorted({b for r in rs for b in r["detected"]}, key=lambda b: int(b[1:])),
            "reports": med([r["reports"] for r in rs]), "fp": med([r["fp_reports"] for r in rs]),
            "precision": med([r["precision"] for r in rs]),
            "ops": med([r["coverage"]["operation_coverage"] for r in rs]),
            "params": med([r["coverage"]["parameter_coverage"] for r in rs]),
            "status": med([r["coverage"]["status_code_coverage"] for r in rs]),
            "status_class": med([r["coverage"]["status_class_coverage"] for r in rs]),
            "line": med([r["line_coverage"] for r in rs]),
            "time": med([r.get("total_s") for r in rs]),
            "requests": med([r["server_requests"] for r in rs]),
            "tests": med([r.get("tests") for r in rs]),
            "tokens": med([(r.get("llm") or {}).get("total_tokens") for r in rs]),
            "cost": round(st.median([cost(r) for r in rs]), 4),
            "rule_cov": med([r.get("rule_coverage") for r in rs]),
        })
    return rows


def per_defect(runs):
    rate = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for r in runs:
        key = f"{r['tool']}|{r['scenario']}|{r.get('model') or '-'}"
        bugs = ["B" + str(i) for i in range(1, 13)] if r["api"] == "shoplite" else ["T" + str(i) for i in range(1, 8)]
        for b in bugs:
            rate[(r["api"], b)][key][1] += 1
            rate[(r["api"], b)][key][0] += int(b in r["detected"])
    return {f"{api}:{b}": {k: f"{v[0]}/{v[1]}" for k, v in d.items()} for (api, b), d in sorted(rate.items())}


def stats(runs):
    out = []
    by = defaultdict(list)
    for r in runs:
        by[(r["api"], r["scenario"], r["tool"], r.get("model") or "-")].append(r)
    main = "aiqa-hybrid"
    for api in ("shoplite", "taskboard"):
        base = by.get((api, "openapi", main, "gpt-4.1-mini"), [])
        for other in (("schemathesis", "-"), ("aiqa-llm_only", "gpt-4.1-mini"), ("aiqa-deterministic", "-"), ("manual", "-")):
            comp = by.get((api, "openapi", other[0], other[1]), [])
            if not base or not comp:
                continue
            for metric, get in (("DDR", lambda r: r["ddr"]), ("line", lambda r: r["line_coverage"]),
                                ("status", lambda r: r["coverage"]["status_code_coverage"])):
                x, y = [get(r) for r in base], [get(r) for r in comp]
                try:
                    p = mannwhitneyu(x, y, alternative="two-sided").pvalue if len(set(x + y)) > 1 else 1.0
                except ValueError:
                    p = 1.0
                a = a12(x, y)
                out.append({"api": api, "vs": other[0], "metric": metric, "n": f"{len(x)}/{len(y)}",
                            "median_aiqa": med(x), "median_other": med(y), "p": round(p, 4), "A12": round(a, 2),
                            "effect": magnitude(a)})
    return out


def adaptive_summary(adaptive):
    rows = defaultdict(list)
    for a in adaptive:
        rows[a["mode"]].append(a)
    out = {}
    for mode, rs in rows.items():
        def m(path):
            vals = []
            for r in rs:
                v = r
                for k in path:
                    v = v.get(k) if isinstance(v, dict) else None
                vals.append(v)
            return med([x for x in vals if isinstance(x, (int, float))])
        out[mode] = {
            "n": len(rs),
            "v1_tests": m(["v1", "tests"]),
            "changes": m(["partial", "changes", "total"]), "breaking": m(["partial", "changes", "breaking"]),
            "partial_time": m(["partial", "total_s"]), "full_time": m(["full", "total_s"]),
            "partial_tokens": m(["partial", "llm", "total_tokens"]), "full_tokens": m(["full", "llm", "total_tokens"]),
            "partial_calls": m(["partial", "llm", "calls"]), "full_calls": m(["full", "llm", "calls"]),
            "full_tests": m(["full", "tests"]),
            **{f"partial_{k}": m(["partial", "report", k]) for k in ("total_tests", "affected", "kept", "patched", "archived", "regenerated", "new", "k_save")},
        }
        for cond in ("none", "partial", "full"):
            for bugs in ("bugs_none", "bugs_all"):
                key = f"{cond}_{bugs}"
                out[mode][key] = {
                    "tests": m([cond, bugs, "tests"]), "passed": m([cond, bugs, "passed"]),
                    "false_failures": m([cond, bugs, "false_failures"]), "blocked": m([cond, bugs, "blocked"]),
                    "ddr": m([cond, bugs, "ddr"]), "fp": m([cond, bugs, "fp_reports"]),
                    "ops": m([cond, bugs, "coverage", "operation_coverage"]),
                    "params": m([cond, bugs, "coverage", "parameter_coverage"]),
                    "new_op": sum(1 for r in rs if r.get(cond, {}).get(bugs, {}).get("new_ops_covered")),
                    "country": sum(1 for r in rs if r.get(cond, {}).get(bugs, {}).get("country_sent")),
                }
    return out


LABELS = {"aiqa-hybrid": "AI QA Ops (гібрид)", "aiqa-deterministic": "AI QA Ops (без LLM)",
          "aiqa-llm_only": "Лише LLM", "schemathesis": "Schemathesis", "manual": "Ручний набір"}


def charts(rows):
    tools = ["aiqa-hybrid", "aiqa-deterministic", "aiqa-llm_only", "schemathesis", "manual"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True)
    for ax, api, title in zip(axes, ("shoplite", "taskboard"), ("ShopLite (12 дефектів)", "TaskBoard (7 дефектів)")):
        vals, errs_lo, errs_hi, names = [], [], [], []
        for t in tools:
            row = next((r for r in rows if r["api"] == api and r["scenario"] == "openapi" and r["tool"] == t
                        and r["model"] in ("gpt-4.1-mini", "-")), None)
            if row is None:
                continue
            vals.append(row["ddr_median"])
            errs_lo.append(row["ddr_median"] - row["ddr_min"])
            errs_hi.append(row["ddr_max"] - row["ddr_median"])
            names.append(LABELS[t])
        bars = ax.bar(range(len(vals)), vals, yerr=[errs_lo, errs_hi], capsize=4,
                      color=["#4338ca", "#818cf8", "#f59e0b", "#10b981", "#9ca3af"][:len(vals)])
        for b, v, hi in zip(bars, vals, errs_hi):
            ax.text(b.get_x() + b.get_width() / 2, v + hi + 2, f"{v:.0f}", ha="center", fontsize=10)
        ax.set_xticks(range(len(vals)))
        ax.set_xticklabels(names, rotation=20, ha="right")
        ax.set_title(title)
        ax.set_ylim(0, 112)
        ax.grid(axis="y", alpha=0.3)
    axes[0].set_ylabel("Виявлені дефекти (DDR), % — медіана, min–max")
    fig.tight_layout()
    fig.savefig(FIG / "fig4_1_ddr.png", dpi=200)

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True)
    metrics = [("line", "Покриття рядків коду"), ("status", "Покриття кодів відповідей"), ("params", "Покриття параметрів")]
    for ax, api, title in zip(axes, ("shoplite", "taskboard"), ("ShopLite", "TaskBoard")):
        present = [t for t in tools if any(r["api"] == api and r["tool"] == t and r["scenario"] == "openapi" for r in rows)]
        width = 0.8 / len(present)
        for i, t in enumerate(present):
            row = next(r for r in rows if r["api"] == api and r["scenario"] == "openapi" and r["tool"] == t
                       and r["model"] in ("gpt-4.1-mini", "-"))
            ax.bar([j + i * width for j in range(len(metrics))], [row[m] for m, _ in metrics], width,
                   label=LABELS[t], color=["#4338ca", "#818cf8", "#f59e0b", "#10b981", "#9ca3af"][tools.index(t)])
        ax.set_xticks([j + width * (len(present) - 1) / 2 for j in range(len(metrics))])
        ax.set_xticklabels([m[1] for m in metrics], fontsize=10)
        ax.set_title(title)
        ax.set_ylim(0, 105)
        ax.grid(axis="y", alpha=0.3)
    axes[0].set_ylabel("%, медіана")
    handles, labels = axes[1].get_legend_handles_labels()
    fig.legend(handles, labels, fontsize=10, loc="lower center", ncol=5, frameon=False)
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    fig.savefig(FIG / "fig4_2_coverage.png", dpi=200)


def adaptive_chart(ad):
    if "hybrid" not in ad:
        return
    h = ad["hybrid"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    axes[0].bar(["Часткова\nрегенерація", "Повна\nгенерація"], [h["partial_tokens"] or 0, h["full_tokens"] or 0],
                color=["#4338ca", "#9ca3af"])
    axes[0].set_title("Токени LLM на оновлення тест-сьюту")
    for i, v in enumerate([h["partial_tokens"] or 0, h["full_tokens"] or 0]):
        axes[0].text(i, v * 1.02, f"{v:,.0f}".replace(",", " "), ha="center")
    conds = ["none", "partial", "full"]
    names = ["Без оновлення", "Часткова", "Повна"]
    ff = [h[f"{c}_bugs_none"]["false_failures"] or 0 for c in conds]
    ddr = [h[f"{c}_bugs_all"]["ddr"] or 0 for c in conds]
    x = range(3)
    axes[1].bar([i - 0.2 for i in x], ff, 0.4, label="Непройдені тести на коректному API v2", color="#f59e0b")
    ax2 = axes[1].twinx()
    ax2.bar([i + 0.2 for i in x], ddr, 0.4, label="DDR на API v2 з дефектами, %", color="#4338ca")
    axes[1].set_xticks(list(x))
    axes[1].set_xticklabels(names)
    axes[1].set_ylabel("кількість тестів")
    ax2.set_ylabel("DDR, %")
    ax2.set_ylim(0, 110)
    h1, l1 = axes[1].get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    axes[1].legend(h1 + h2, l1 + l2, fontsize=9, loc="upper right")
    axes[1].set_title("Якість тест-сьюту після зміни API")
    fig.tight_layout()
    fig.savefig(FIG / "fig4_3_adaptive.png", dpi=200)


def main():
    runs, adaptive = load()
    rows = summary(runs)
    result = {"summary": rows, "per_defect": per_defect(runs), "stats": stats(runs), "adaptive": adaptive_summary(adaptive),
              "llm_errors": sum(1 for r in runs if r.get("llm_errors"))}
    (ROOT / "results_summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    charts(rows)
    adaptive_chart(result["adaptive"])
    for r in rows:
        print(f"{r['api']:9} {r['scenario']:7} {r['tool']:18} {r['model']:13} n={r['n']} DDR={r['ddr_median']} "
              f"[{r['ddr_min']}-{r['ddr_max']}] FP={r['fp']} prec={r['precision']} ops={r['ops']} par={r['params']} "
              f"st={r['status']} line={r['line']} t={r['time']} req={r['requests']} tests={r['tests']} tok={r['tokens']} ${r['cost']}")
    for s in result["stats"]:
        print(s)
    print(json.dumps(result["adaptive"], ensure_ascii=False)[:3000])


if __name__ == "__main__":
    main()
