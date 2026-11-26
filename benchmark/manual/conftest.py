import json
import os

import pytest
import requests

BASE = os.environ.get("API_BASE_URL", "http://127.0.0.1:8101").rstrip("/")
_ids: list[str] = []
_orig = requests.Session.request


def _recording(self, method, url, *args, **kwargs):
    if url.startswith("/"):
        url = BASE + url
    resp = _orig(self, method, url, *args, **kwargs)
    if "X-Request-Id" in resp.headers:
        _ids.append(resp.headers["X-Request-Id"])
    return resp


requests.Session.request = _recording


@pytest.fixture
def api():
    return requests.Session()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when == "setup":
        _ids.clear()
    if report.when == "call":
        out = os.environ.get("MANUAL_RESULTS")
        if out:
            with open(out, "a") as fh:
                fh.write(json.dumps({"test": item.name, "passed": report.passed, "request_ids": list(_ids)}) + "\n")
