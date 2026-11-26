import pytest

from conftest import BENCH
from app import rule_expr
from app.dependency_graph import build_graph, setup_chain
from app.doc_extractor import is_grounded, split_sections
from app.ir_builder import build_ir, merge_rule
from app.models import DocumentInput, Rule, TestCase
from app.oracle import classify
from app.planner import generate_test_plan
from app.regeneration import regenerate
from app.spec_diff import diff_specs
from app.values import from_pattern


def shop(version=1, llm=False):
    return build_ir(spec_text=(BENCH / "shoplite" / f"openapi_v{version}.yaml").read_text(),
                    documents=[DocumentInput(name="shoplite.md", text=(BENCH / "shoplite" / f"docs_v{version}" / "shoplite.md").read_text())],
                    use_llm=llm)


def test_rule_expression_is_safe_and_correct():
    assert rule_expr.evaluate("not body.promo or body.total >= 50", body={"promo": "X", "total": 60})
    assert not rule_expr.evaluate("not body.promo or body.total >= 50", body={"promo": "X", "total": 10})
    assert rule_expr.evaluate("not body.promo or body.total >= 50", body={})
    with pytest.raises(rule_expr.RuleExpressionError):
        rule_expr.validate("__import__('os').system('ls')")
    assert rule_expr.referenced_fields("len(body.name) > 2 and query.limit < 5") == ["body.name", "query.limit"]


@pytest.mark.parametrize("pattern,value", [("^[A-Z]{2,5}$", "AAA"), ("^\\d{4}-\\d{2}-\\d{2}$", "1111-11-11"), ("^(a|b)$", None)])
def test_pattern_generator(pattern, value):
    assert from_pattern(pattern) == value


def test_openapi_constraints_become_rules():
    spec = shop()
    create = next(e for e in spec.endpoints if e.operation_id == "createProduct")
    kinds = {(r.type, r.target) for r in create.rules}
    assert ("range", "body.price") in kinds and ("length", "body.name") in kinds and ("required", "body.name") in kinds
    assert create.produces == ["Product.id"]


def test_regex_extraction_finds_text_only_rules():
    spec = shop()
    add_item = next(e for e in spec.endpoints if e.operation_id == "addCartItem")
    text_rules = [r for r in add_item.rules if r.origin == "regex"]
    assert any(r.constraint.get("max") == 10 for r in text_rules)


def test_text_rule_refining_schema_is_kept_and_conflict_is_reported():
    spec = shop()
    ep = next(e for e in spec.endpoints if e.operation_id == "createProduct")
    conflicts: list[str] = []
    merge_rule(ep, Rule(id="x1", type="range", target="body.price", constraint={"min": 5, "max": None}, origin="llm"), conflicts)
    assert conflicts and "body.price" in conflicts[0]
    merge_rule(ep, Rule(id="x2", type="range", target="body.price", constraint={"min": None, "max": 9999}, origin="llm"), conflicts)
    assert any(r.id == "x2" for r in ep.rules)


def test_grounding_check():
    assert is_grounded("must be between 1 and 10", "The quantity must be between 1 and 10.")
    assert not is_grounded("must be below 1000", "The quantity must be between 1 and 10.")


def test_markdown_sections_keep_line_numbers():
    sections = split_sections("d.md", "# A\ntext\n\n## B\nmore")
    assert [(s.heading, s.line) for s in sections] == [("A", 1), ("B", 4)]


def test_dependency_graph_builds_setup_chain():
    spec = shop()
    graph = build_graph(spec.endpoints)
    steps, bindings = setup_chain(graph, "addCartItem")
    ops = [s.operation_id for s in steps]
    assert ops.index("createUser") < ops.index("createCart")
    assert "createProduct" in ops
    assert bindings["path.cartId"] == "{{cart_id}}" and bindings["body.product_id"] == "{{product_id}}"


def test_deterministic_plan_contains_bva_and_state_tests():
    plan = generate_test_plan(shop(), mode="deterministic")
    names = [t.name for t in plan.test_cases]
    assert any("body.price = -0.01" in n for n in names)
    assert any("update → read" in n for n in names)
    assert any(t.category == "not_found" for t in plan.test_cases)
    assert plan.test_cases[0].priority >= plan.test_cases[-1].priority


def test_oracle_classes():
    neg = TestCase(id="1", name="n", category="boundary", operation_id="createProduct", method="POST", path="/products",
                   expected_status=[400], negative=True)
    assert classify(neg, None, 201, {}, [], {})[1] == "D3"
    assert classify(neg, None, 500, {}, [], {})[1] == "D1"
    pos = neg.model_copy(update={"negative": False, "expected_status": [200]})
    assert classify(pos, None, 200, {}, ["name: lost"], {})[1] == "D5"
    exploratory = neg.model_copy(update={"origin": "llm"})
    assert classify(exploratory, None, 201, {}, [], {})[1] == "review"


def test_semantic_diff_and_partial_regeneration():
    s1, s2 = shop(1), shop(2)
    diff = diff_specs(s1, s2)
    kinds = {(c.kind, c.element) for c in diff.changes}
    assert ("renamed", "body") in kinds and ("added", "endpoint") in kinds and ("removed", "endpoint") in kinds
    plan = generate_test_plan(s1, mode="deterministic")
    new_plan, report, _ = regenerate(s1, s2, plan, mode="deterministic")
    assert report.archived >= 1 and report.new >= 1 and report.patched > 0
    product_tests = [t for t in new_plan.test_cases if t.operation_id == "createProduct" and not t.archived]
    assert all("stock" not in (t.body or {}) for t in product_tests if isinstance(t.body, dict))
    user_tests = [t for t in new_plan.test_cases if t.operation_id == "createUser" and t.category == "happy_path"]
    assert user_tests and all("country" in t.body for t in user_tests)
