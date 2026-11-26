from datetime import datetime, timezone
from typing import Any, Optional

from .config import get_settings
from .models import SpecSummary, TestPlan, TestReport

_db = None


def db():
    global _db
    if _db is None:
        settings = get_settings()
        if settings.mongodb_uri:
            from pymongo import MongoClient
            _db = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=3000)[settings.mongodb_db]
        else:
            import mongomock
            _db = mongomock.MongoClient()[settings.mongodb_db]
        _db.specs.create_index("spec_id", unique=True)
        _db.specs.create_index([("project", 1), ("version_no", -1)])
        _db.plans.create_index("spec_id")
        _db.runs.create_index([("spec_id", 1), ("run_at", -1)])
    return _db


def save_spec(spec: SpecSummary, project: str) -> int:
    previous = db().specs.find_one({"project": project}, sort=[("version_no", -1)])
    version_no = (previous or {}).get("version_no", 0) + 1
    db().specs.insert_one({"spec_id": spec.spec_id, "project": project, "version_no": version_no,
                           "created_at": datetime.now(timezone.utc).isoformat(), "title": spec.title,
                           "version": spec.version, "ir_json": spec.model_dump_json()})
    return version_no


def get_spec(spec_id: str) -> Optional[SpecSummary]:
    doc = db().specs.find_one({"spec_id": spec_id})
    return SpecSummary.model_validate_json(doc["ir_json"]) if doc else None


def spec_meta(spec_id: str) -> dict[str, Any]:
    doc = db().specs.find_one({"spec_id": spec_id}, {"ir_json": 0, "_id": 0})
    return doc or {}


def previous_spec(spec_id: str) -> Optional[SpecSummary]:
    meta = spec_meta(spec_id)
    if not meta:
        return None
    doc = db().specs.find_one({"project": meta["project"], "version_no": meta["version_no"] - 1})
    return SpecSummary.model_validate_json(doc["ir_json"]) if doc else None


def list_versions(project: str) -> list[dict[str, Any]]:
    return list(db().specs.find({"project": project}, {"ir_json": 0, "_id": 0}).sort("version_no", 1))


def save_plan(plan: TestPlan) -> None:
    db().plans.replace_one({"spec_id": plan.spec_id}, {"spec_id": plan.spec_id, "plan_json": plan.model_dump_json()}, upsert=True)


def get_plan(spec_id: str) -> Optional[TestPlan]:
    doc = db().plans.find_one({"spec_id": spec_id})
    return TestPlan.model_validate_json(doc["plan_json"]) if doc else None


def save_run(report: TestReport) -> None:
    summary = report.model_dump(exclude={"results", "defects"})
    db().runs.insert_one({**summary, "defect_count": len(report.defects),
                          "outcomes": [{"name": r.name, "passed": r.passed} for r in report.results],
                          "report_json": report.model_dump_json()})


def runs_for(spec_ids: list[str], limit: int = 20) -> list[dict[str, Any]]:
    cursor = db().runs.find({"spec_id": {"$in": spec_ids}}, {"_id": 0, "report_json": 0, "outcomes": 0}).sort("run_at", -1).limit(limit)
    return list(cursor)


# H(t): частка минулих запусків, у яких тест упав
def failure_history(spec_ids: list[str]) -> dict[str, float]:
    counts: dict[str, list[int]] = {}
    for run in db().runs.find({"spec_id": {"$in": spec_ids}}, {"outcomes": 1}):
        for r in run.get("outcomes", []):
            c = counts.setdefault(r["name"], [0, 0])
            c[0] += int(not r["passed"])
            c[1] += 1
    return {name: fails / total for name, (fails, total) in counts.items() if total}


def get_run(spec_id: str, run_at: str) -> Optional[TestReport]:
    doc = db().runs.find_one({"spec_id": spec_id, "run_at": run_at})
    return TestReport.model_validate_json(doc["report_json"]) if doc else None


def rule_cache(project: str) -> dict[str, list]:
    doc = db().rule_cache.find_one({"project": project})
    return dict((doc or {}).get("entries", {}))


def save_rule_cache(project: str, entries: dict[str, list]) -> None:
    db().rule_cache.replace_one({"project": project}, {"project": project, "entries": entries}, upsert=True)
