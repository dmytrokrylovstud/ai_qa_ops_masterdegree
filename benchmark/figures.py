import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "figures"
sys.path.insert(0, str(ROOT.parent / "backend"))
plt.rcParams.update({"font.family": "Times New Roman", "font.size": 11})

INK, BLUE, GREEN, ORANGE, GREY = "#1f2937", "#dbeafe", "#dcfce7", "#ffedd5", "#f3f4f6"


def box(ax, x, y, w, h, text, color=BLUE, bold=False, size=11, edge=INK, style="round,pad=0.02,rounding_size=0.06"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=style, fc=color, ec=edge, lw=1.1))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=size, weight="bold" if bold else "normal", wrap=True)


def arrow(ax, p, q, dashed=False, color=INK, text="", rad=0.0, size=9.5):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=13, lw=1.1, color=color,
                                 linestyle=(0, (4, 3)) if dashed else "-", connectionstyle=f"arc3,rad={rad}"))
    if text:
        ax.text((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, text, fontsize=size, ha="center", va="center",
                bbox=dict(fc="white", ec="none", pad=1))


def architecture():
    fig, ax = plt.subplots(figsize=(10, 7.4))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 7.4)
    ax.axis("off")
    src = [("OpenAPI / Swagger\n(D_F)", 1.0), ("Postman-колекції\n(D_S)", 2.95), ("Markdown, README,\ndescription (D_N)", 4.9)]
    for t, x in src:
        box(ax, x, 6.45, 1.75, 0.75, t, GREY, size=10)
        arrow(ax, (x + 0.87, 6.45), (3.8, 5.95))
    stages = [
        ("Documentation Parser", "детермінований розбір схеми, злиття джерел, IR <E, S, R, Σ>", 5.1),
        ("Test Case Generator", "граф залежностей, EP/BVA, негативи з правил, пріоритет Pr(t)", 3.9),
        ("Test Executor", "setup-ланцюжки, передача ідентифікаторів, повторна перевірка", 2.7),
        ("Analyzer", "багаторівневий оракул, класи дефектів D1–D6, метрики покриття", 1.5),
        ("Reporter", "дефект-репорти з посиланням на документацію; JUnit, Markdown, pytest", 0.3),
    ]
    for name, desc, y in stages:
        box(ax, 1.2, y, 5.2, 0.85, "", BLUE)
        ax.text(3.8, y + 0.56, name, ha="center", va="center", weight="bold", fontsize=11.5)
        ax.text(3.8, y + 0.24, desc, ha="center", va="center", fontsize=9.3)
    for (_, _, y1), (_, _, y2) in zip(stages, stages[1:]):
        arrow(ax, (3.8, y1), (3.8, y2 + 0.85))
    box(ax, 7.7, 3.3, 2.1, 1.5, "LLM\n(API або локальна\nOpenAI-сумісна)", ORANGE, bold=True)
    for y_to, label, y_lab in ((5.5, "екстракція правил", 5.25), (4.3, "бізнес-негативи", 4.45), (1.95, "аналітичний висновок", 2.55)):
        ax.add_patch(FancyArrowPatch((7.7, 4.05), (6.4, y_to), arrowstyle="-|>", mutation_scale=13, lw=1.1,
                                     color="#c2410c", linestyle=(0, (4, 3))))
        ax.text(7.05, y_lab, label, fontsize=9, color="#c2410c", ha="center", bbox=dict(fc="white", ec="none", pad=0.5))
    box(ax, 7.7, 0.3, 2.1, 1.2, "MongoDB\nIR-версії, тести,\nзапуски, кеш", GREEN)
    arrow(ax, (6.4, 0.75), (7.7, 0.85))
    ax.add_patch(FancyArrowPatch((1.2, 0.72), (1.2, 5.52), arrowstyle="-|>", mutation_scale=13, lw=1.3, color="#4338ca",
                                 connectionstyle="arc3,rad=-0.35"))
    ax.text(0.02, 3.1, "семантичний\ndiff версій →\nчасткова\nрегенерація", fontsize=9.3, color="#4338ca", ha="left",
            bbox=dict(fc="white", ec="none", pad=0.5))
    fig.savefig(OUT / "fig2_1_architecture.png", dpi=200, bbox_inches="tight")


def components():
    fig, ax = plt.subplots(figsize=(10, 6))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6)
    ax.axis("off")
    box(ax, 0.2, 4.6, 2.4, 1.0, "Дашборд\nVue 3 + Vite", GREY, bold=True)
    box(ax, 0.2, 3.0, 2.4, 1.0, "CLI (app.cli)\nGitHub Actions", GREY, bold=True)
    box(ax, 3.2, 2.3, 3.6, 3.4, "", "#eef2ff")
    ax.text(5.0, 5.45, "Backend: FastAPI (Python)", ha="center", weight="bold")
    mods = ["openapi_parser · postman_parser", "doc_extractor · ir_builder", "dependency_graph · test_design",
            "ai_test_generator · planner", "test_executor · oracle · metrics", "spec_diff · regeneration · reporting"]
    for i, m in enumerate(mods):
        box(ax, 3.4, 4.85 - i * 0.43, 3.2, 0.36, m, "white", size=9.5)
    arrow(ax, (2.6, 5.1), (3.2, 4.8), text="REST/JSON")
    arrow(ax, (2.6, 3.5), (3.2, 3.5), text="виклик модулів")
    box(ax, 7.4, 4.5, 2.4, 1.0, "LLM API\n(OpenAI-сумісний)", ORANGE, bold=True)
    box(ax, 7.4, 2.9, 2.4, 1.0, "MongoDB", GREEN, bold=True)
    box(ax, 7.4, 1.3, 2.4, 1.0, "API, що тестується\n(SUT)", BLUE, bold=True)
    arrow(ax, (6.8, 5.0), (7.4, 5.0), text="HTTPS")
    arrow(ax, (6.8, 3.4), (7.4, 3.4), text="pymongo")
    arrow(ax, (6.8, 2.5), (7.4, 1.8), text="httpx")
    box(ax, 3.2, 0.4, 3.6, 1.2, "Експорт: JUnit XML, Markdown,\nмодуль pytest + requests", "white")
    arrow(ax, (5.0, 2.3), (5.0, 1.6))
    fig.savefig(OUT / "fig3_1_components.png", dpi=200, bbox_inches="tight")


def dependency_graph():
    from app.dependency_graph import build_graph
    from app.ir_builder import build_ir
    from app.models import DocumentInput
    spec = build_ir(spec_text=(ROOT / "shoplite" / "openapi_v1.yaml").read_text(),
                    documents=[DocumentInput(name="shoplite.md", text=(ROOT / "shoplite" / "docs_v1" / "shoplite.md").read_text())],
                    use_llm=False)
    g = build_graph(spec.endpoints)
    pos = {
        "createUser": (1, 5), "createProduct": (1, 2.2), "createCart": (3.6, 5), "getUser": (3.6, 6.3),
        "getProduct": (3.6, 1.1), "updateProduct": (3.6, 0.1), "deleteProduct": (3.6, 2.2), "listProducts": (1, 0.6),
        "addCartItem": (6.2, 3.7), "getCart": (6.2, 6.3), "deleteCart": (6.2, 5.2), "createOrder": (8.6, 3.7),
        "getOrder": (8.6, 2.0), "listOrders": (8.6, 0.4),
    }
    fig, ax = plt.subplots(figsize=(10.5, 6.6))
    ax.set_xlim(-0.3, 10)
    ax.set_ylim(-0.6, 7)
    ax.axis("off")
    for op, (x, y) in pos.items():
        ep = g.endpoints[op]
        box(ax, x - 0.75, y - 0.3, 1.5, 0.6, f"{ep.method}\n{ep.path}", GREEN if ep.method == "POST" else BLUE, size=7.6)
    for e in g.edges:
        a, b = pos[e.producer], pos[e.consumer]
        ax.add_patch(FancyArrowPatch((a[0] + 0.75, a[1]), (b[0] - 0.75, b[1]), arrowstyle="-|>", mutation_scale=12, lw=1.1,
                                     color="#4338ca" if e.weight >= 0.9 else "#6b7280", zorder=3,
                                     linestyle="-" if e.weight >= 0.9 else (0, (4, 3))))
        ax.text(a[0] + 0.75 + (b[0] - a[0] - 1.5) * 0.55, a[1] + (b[1] - a[1]) * 0.55 + 0.1, e.slot, fontsize=7.5,
                color="#374151", ha="center", bbox=dict(fc="white", ec="none", pad=0.3), zorder=4)
    ax.text(-0.2, 6.75, "суцільні — структурні залежності (вкладеність шляху, w = 0,9); пунктирні — за іменем поля (w = 0,7)",
            fontsize=9)
    fig.savefig(OUT / "fig3_2_dependency_graph.png", dpi=200, bbox_inches="tight")


def extraction_flow():
    fig, ax = plt.subplots(figsize=(10, 4.6))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 4.6)
    ax.axis("off")
    steps = [("Розбиття\nMarkdown на розділи\n(з номерами рядків)", GREY), ("Прив'язка розділу\nдо ендпоінтів\n(METHOD /path, ресурс)", GREY),
             ("Перевірка кешу\nза хешем фрагмента", GREEN), ("Промпт: роль,\nнастанови, few-shot,\nCoT, JSON Schema", ORANGE),
             ("LLM\n(strict structured\noutput)", ORANGE)]
    for i, (t, c) in enumerate(steps):
        box(ax, 0.1 + i * 2.0, 2.9, 1.8, 1.4, t, c, size=9.5)
        if i:
            arrow(ax, (0.1 + i * 2.0 - 0.2, 3.6), (0.1 + i * 2.0, 3.6))
    checks = [("Заземлення: цитата\nє у тексті розділу", GREY), ("Ціль існує в ендпоінті;\nумова проходить\nбезпечний парсер", GREY),
              ("Умова поза запитом →\nstate-правило", GREY), ("Поріг\nвпевненості\nconfidence ≥ 0,6", GREY),
              ("Злиття з пріоритетом\nсхема > Postman > текст;\nконфлікти → drift", BLUE)]
    for i, (t, c) in enumerate(checks):
        box(ax, 8.1 - i * 2.0, 0.4, 1.8, 1.5, t, c, size=8.8)
        if i:
            arrow(ax, (8.1 - (i - 1) * 2.0, 1.15), (8.1 - i * 2.0 + 1.8, 1.15))
    arrow(ax, (9.0, 2.9), (9.0, 1.9), text="JSON")
    arrow(ax, (5.0, 2.9), (1.0, 1.9), dashed=True, text="кеш-хіт: без виклику LLM", rad=0.15)
    fig.savefig(OUT / "fig3_3_extraction.png", dpi=200, bbox_inches="tight")


if __name__ == "__main__":
    architecture()
    components()
    dependency_graph()
    extraction_flow()
    print("ok")
