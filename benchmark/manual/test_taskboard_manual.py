import uuid


def make_project(api):
    r = api.post("/projects", json={"name": "Project " + uuid.uuid4().hex[:8], "key": "CORE"})
    assert r.status_code == 201, r.text
    return r.json()


def make_task(api, project, **extra):
    r = api.post(f"/projects/{project['id']}/tasks", json={"title": "Write docs", "priority": 2, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_create_project(api):
    p = make_project(api)
    assert p["key"] == "CORE"


def test_create_project_lowercase_key(api):
    r = api.post("/projects", json={"name": "P " + uuid.uuid4().hex, "key": "core"})
    assert r.status_code == 400


def test_create_project_duplicate_name(api):
    p = make_project(api)
    assert api.post("/projects", json={"name": p["name"], "key": "DUP"}).status_code == 409


def test_get_project(api):
    p = make_project(api)
    assert api.get(f"/projects/{p['id']}").json()["name"] == p["name"]


def test_delete_project_with_tasks(api):
    p = make_project(api)
    make_task(api, p)
    assert api.delete(f"/projects/{p['id']}").status_code == 409


def test_create_task(api):
    t = make_task(api, make_project(api))
    assert t["status"] == "todo"


def test_create_task_priority_out_of_range(api):
    p = make_project(api)
    assert api.post(f"/projects/{p['id']}/tasks", json={"title": "x", "priority": 9}).status_code == 422


def test_create_task_due_date_in_past(api):
    p = make_project(api)
    r = api.post(f"/projects/{p['id']}/tasks", json={"title": "x", "priority": 1, "due_date": "2020-01-01"})
    assert r.status_code == 422


def test_list_tasks_by_status(api):
    p = make_project(api)
    make_task(api, p)
    r = api.get(f"/projects/{p['id']}/tasks", params={"status": "todo"})
    assert r.status_code == 200 and r.json()["total"] == 1


def test_get_task(api):
    t = make_task(api, make_project(api))
    assert api.get(f"/tasks/{t['id']}").status_code == 200


def test_update_task_status(api):
    t = make_task(api, make_project(api))
    r = api.patch(f"/tasks/{t['id']}", json={"status": "in_progress"})
    assert r.status_code == 200 and r.json()["status"] == "in_progress"


def test_reopen_done_task(api):
    t = make_task(api, make_project(api))
    api.patch(f"/tasks/{t['id']}", json={"status": "done"})
    assert api.patch(f"/tasks/{t['id']}", json={"status": "todo"}).status_code == 409


def test_delete_task(api):
    t = make_task(api, make_project(api))
    assert api.delete(f"/tasks/{t['id']}").status_code == 204


def test_project_stats(api):
    p = make_project(api)
    make_task(api, p)
    r = api.get(f"/projects/{p['id']}/stats")
    assert r.status_code == 200 and r.json()["total"] == 1
