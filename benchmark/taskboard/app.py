import re
import sys
from datetime import date
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from benchlib import bug_enabled, error, instrument, read_json, trigger  # noqa: E402

STATUSES = ["todo", "in_progress", "done"]
app = FastAPI(title="TaskBoard", openapi_url=None, docs_url=None, redoc_url=None)
instrument(app)
db: dict = {}


def reset() -> None:
    db.clear()
    db.update(projects={}, tasks={}, deleted_tasks=set(), seq=0)


reset()
app.state.reset = reset


def next_id() -> int:
    db["seq"] += 1
    return db["seq"]


def as_int(raw):
    try:
        return int(raw), None
    except (TypeError, ValueError):
        return None, error(400, f"'{raw}' is not an integer")


@app.post("/projects")
async def create_project(request: Request):
    body, err = await read_json(request)
    if err:
        return err
    if not isinstance(body, dict) or not isinstance(body.get("name"), str) or not isinstance(body.get("key"), str):
        return error(400, "name and key are required strings")
    if not body["name"].strip():
        return error(400, "name must not be empty")
    pattern = r"^[A-Z]{2,}$" if bug_enabled("T1") else r"^[A-Z]{2,5}$"
    if not re.match(pattern, body["key"]):
        return error(400, "key must be 2-5 uppercase letters")
    if len(body["key"]) > 5:
        trigger(request, "T1")
    if any(p["name"] == body["name"] for p in db["projects"].values()):
        return error(409, "project name already exists")
    pid = next_id()
    db["projects"][pid] = {"id": pid, "name": body["name"], "key": body["key"]}
    return JSONResponse(db["projects"][pid], status_code=201)


def _project(raw):
    pid, err = as_int(raw)
    if err:
        return None, err
    project = db["projects"].get(pid)
    return (project, None) if project else (None, error(404, "Project not found"))


@app.get("/projects/{projectId}")
async def get_project(projectId: str):
    project, err = _project(projectId)
    return err or project


@app.delete("/projects/{projectId}")
async def delete_project(projectId: str):
    project, err = _project(projectId)
    if err:
        return err
    if any(t["project_id"] == project["id"] and t["id"] not in db["deleted_tasks"] for t in db["tasks"].values()):
        return error(409, "project has tasks")
    del db["projects"][project["id"]]
    return Response(status_code=204)


@app.post("/projects/{projectId}/tasks")
async def create_task(projectId: str, request: Request):
    project, err = _project(projectId)
    if err:
        return err
    body, err = await read_json(request)
    if err:
        return err
    if not isinstance(body, dict) or not isinstance(body.get("title"), str) or "priority" not in body:
        return error(400, "title and priority are required")
    raw_priority = body["priority"]
    if isinstance(raw_priority, str) and bug_enabled("T2"):
        trigger(request, "T2")
        raw_priority = int(raw_priority)  # ValueError -> 500
    if not isinstance(raw_priority, int) or isinstance(raw_priority, bool):
        return error(400, "priority must be an integer")
    if not 1 <= raw_priority <= 5:
        return error(422, "priority must be between 1 and 5")
    status = body.get("status", "todo")
    if status not in STATUSES:
        return error(400, "unknown status")
    if status == "done":
        if bug_enabled("T4"):
            trigger(request, "T4")
        else:
            return error(422, "a task cannot be created as done")
    due = body.get("due_date")
    if due is not None:
        try:
            due_date = date.fromisoformat(due)
        except (TypeError, ValueError):
            return error(400, "due_date must be YYYY-MM-DD")
        if due_date < date.today():
            return error(422, "due_date cannot be in the past")
    tid = next_id()
    task = {"id": tid, "project_id": project["id"], "title": body["title"], "priority": raw_priority,
            "status": status, "due_date": due}
    db["tasks"][tid] = task
    return JSONResponse(task, status_code=201)


@app.get("/projects/{projectId}/tasks")
async def list_tasks(projectId: str, request: Request):
    project, err = _project(projectId)
    if err:
        return err
    status = request.query_params.get("status")
    tasks = [t for t in db["tasks"].values() if t["project_id"] == project["id"] and t["id"] not in db["deleted_tasks"]]
    if status is not None:
        order = {s: i for i, s in enumerate(STATUSES)}
        if status not in order:
            if bug_enabled("T3"):
                trigger(request, "T3")
                order[status]  # KeyError -> 500
            return error(400, "unknown status")
        tasks = [t for t in tasks if t["status"] == status]
    return {"items": tasks, "total": len(tasks)}


def _task(raw, request=None):
    tid, err = as_int(raw)
    if err:
        return None, err
    task = db["tasks"].get(tid)
    if task is None:
        return None, error(404, "Task not found")
    if tid in db["deleted_tasks"]:
        if request is not None:
            trigger(request, "T6")
    return task, None


@app.get("/tasks/{taskId}")
async def get_task(taskId: str, request: Request):
    task, err = _task(taskId, request)
    return err or task


@app.patch("/tasks/{taskId}")
async def update_task(taskId: str, request: Request):
    task, err = _task(taskId)
    if err:
        return err
    body, err = await read_json(request)
    if err:
        return err
    if not isinstance(body, dict):
        return error(400, "Body must be a JSON object")
    if "title" in body and (not isinstance(body["title"], str) or not body["title"].strip()):
        return error(400, "title must be a non-empty string")
    if "priority" in body:
        p = body["priority"]
        if not isinstance(p, int) or isinstance(p, bool):
            return error(400, "priority must be an integer")
        if not 1 <= p <= 5:
            return error(422, "priority must be between 1 and 5")
    if "status" in body:
        if body["status"] not in STATUSES:
            return error(400, "unknown status")
        if task["status"] == "done" and body["status"] != "done":
            if bug_enabled("T5"):
                trigger(request, "T5")
            else:
                return error(409, "done tasks cannot be reopened")
    for key in ("title", "priority", "status"):
        if key in body:
            task[key] = body[key]
    return task


@app.delete("/tasks/{taskId}")
async def delete_task(taskId: str):
    task, err = _task(taskId)
    if err:
        return err
    if bug_enabled("T6"):
        db["deleted_tasks"].add(task["id"])
    else:
        del db["tasks"][task["id"]]
    return Response(status_code=204)


@app.get("/projects/{projectId}/stats")
async def project_stats(projectId: str, request: Request):
    project, err = _project(projectId)
    if err:
        return err
    tasks = [t for t in db["tasks"].values() if t["project_id"] == project["id"] and t["id"] not in db["deleted_tasks"]]
    done = sum(1 for t in tasks if t["status"] == "done")
    stats = {"total": len(tasks), "done": done, "open": len(tasks) - done}
    if bug_enabled("T7"):
        trigger(request, "T7")
        stats["open"] = str(stats["open"])
    return stats
