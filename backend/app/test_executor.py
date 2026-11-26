import json
import re
import secrets
import shlex
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlencode, urlparse

import httpx

from .config import get_settings
from .models import Defect, Endpoint, RunConfig, TestCase, TestReport, TestResult, TestStep
from .oracle import classify, compare_fields
from .test_design import OMIT

_PATH_PARAM_RE = re.compile(r"{(\w+)}")
_VAR_RE = re.compile(r"\{\{(\$?\w+)\}\}")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}


class UnreachableBaseUrl(Exception):
    pass


def _friendly_connection_error(exc: httpx.HTTPError, base_url: str) -> str:
    host = urlparse(base_url).hostname or base_url
    message = str(exc)
    if isinstance(exc, httpx.ConnectTimeout):
        return f"Перевищено час очікування з'єднання з «{host}». Перевірте, чи API доступне та чи вказано правильний base URL."
    if isinstance(exc, httpx.ReadTimeout):
        return f"Сервер «{host}» не відповів вчасно (перевищено час очікування відповіді)."
    if isinstance(exc, httpx.ConnectError):
        hint = ""
        if host in _LOCAL_HOSTS:
            hint = (" Якщо API запущене на вашій машині, а бекенд працює в Docker-контейнері, "
                    "використайте адресу http://host.docker.internal:ПОРТ замість localhost.")
        if "Name or service not known" in message or "nodename nor servname" in message:
            return f"Не вдалося знайти хост «{host}» — перевірте правильність написання base URL.{hint}"
        return f"Не вдалося з'єднатися з «{host}».{hint}"
    return message


_LONG_RE = re.compile(r"\{\{\$long:(\d+)\}\}")


def _substitute(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        value = _LONG_RE.sub(lambda m: "x" * min(int(m.group(1)), 100_000), value)
        whole = _VAR_RE.fullmatch(value)
        if whole and whole.group(1) in variables:
            return variables[whole.group(1)]  # зберігаємо початковий тип (напр. цілий id)
        return _VAR_RE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), value)
    if isinstance(value, dict):
        return {k: _substitute(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, variables) for v in value]
    return value


def _fill_path(path: str, path_params: dict) -> str:
    return _PATH_PARAM_RE.sub(lambda m: str(path_params.get(m.group(1), m.group(0))), path)


def _json(response: Optional[httpx.Response]) -> Any:
    if response is None:
        return None
    try:
        return response.json()
    except (json.JSONDecodeError, ValueError):
        return None


def to_curl(method: str, url: str, headers: dict, body: Any) -> str:
    parts = ["curl", "-X", method, shlex.quote(url)]
    for k, v in headers.items():
        parts += ["-H", shlex.quote(f"{k}: {v}")]
    if body is not None:
        parts += ["-H", "'Content-Type: application/json'", "-d", shlex.quote(json.dumps(body, ensure_ascii=False))]
    return " ".join(parts)


class Executor:
    def __init__(self, base_url: str, default_headers: dict[str, str], endpoints: list[Endpoint], timeout: float):
        self.base_url = base_url.rstrip("/")
        self.default_headers = default_headers
        self.endpoints = {e.operation_id: e for e in endpoints}
        self.rule_origins = {r.id: r.origin for e in endpoints for r in e.rules}
        self.client = httpx.Client(base_url=self.base_url, timeout=timeout)
        self.log: list[dict[str, Any]] = []  # усі запити зберігаються для метрик покриття
        self.current_case = ""

    def close(self) -> None:
        self.client.close()

    def _send(self, op_id: str, method: str, path: str, path_params: dict, query: dict, headers: dict, body: Any,
              variables: dict) -> tuple[Optional[httpx.Response], str, dict, Any, Optional[str], float]:
        path_params = _substitute(path_params, variables)
        query = _substitute(query, variables)
        body = _substitute(body, variables)
        merged = {**self.default_headers, **_substitute(headers, variables)}
        merged = {k: str(v) for k, v in merged.items() if v != OMIT}
        url_path = _fill_path(path, path_params)
        start = time.perf_counter()
        response, error = None, None
        try:
            if isinstance(body, str):
                response = self.client.request(method, url_path, params=query or None, headers={**merged, "Content-Type": "application/json"}, content=body)
            else:
                response = self.client.request(method, url_path, params=query or None, headers=merged or None,
                                               json=body if body is not None else None)
        except httpx.HTTPError as exc:
            error = _friendly_connection_error(exc, self.base_url)
        latency = (time.perf_counter() - start) * 1000
        self.log.append({"operation_id": op_id, "method": method, "path": path,
                         "params": sorted(list(query.keys()) + list(path_params.keys())),
                         "body_fields": sorted(body.keys()) if isinstance(body, dict) else [],
                         "query": query, "body": body if isinstance(body, dict) else None,
                         "status": response.status_code if response is not None else None,
                         "test_case_id": self.current_case,
                         "request_id": response.headers.get("x-request-id") if response is not None else None})
        url = self.base_url + url_path + (("?" + urlencode(query)) if query else "")
        return response, url, merged, body, error, latency

    def _step(self, step: TestStep, variables: dict) -> tuple[bool, Optional[httpx.Response], str]:
        self.last_step_body = step.body
        response, _, _, _, error, _ = self._send(step.operation_id, step.method, step.path, step.path_params,
                                                 step.query_params, step.headers, step.body, variables)
        if response is None:
            return False, None, error or "немає відповіді"
        if 400 <= response.status_code < 500 and step.fallback_body is not None:
            self.last_step_body = step.fallback_body
            response, _, _, _, error, _ = self._send(step.operation_id, step.method, step.path, step.path_params,
                                                     step.query_params, step.headers, step.fallback_body, variables)
            if response is None:
                return False, None, error or "немає відповіді"
        if not 200 <= response.status_code < 300:
            return False, response, f"крок {step.method} {step.path} повернув {response.status_code}"
        data = _json(response)
        for var, field in step.extract.items():
            if isinstance(data, dict) and field in data:
                variables[var] = data[field]
            else:
                return False, response, f"крок {step.method} {step.path}: у відповіді немає поля «{field}»"
        return True, response, ""

    def run_case(self, case: TestCase) -> TestResult:
        self.current_case = case.id
        variables: dict[str, Any] = {"$uniq": secrets.token_hex(4)}
        setup_bodies: list[Any] = []
        for step in case.setup:
            ok, resp, err = self._step(step, variables)
            if not ok:
                return TestResult(test_case_id=case.id, name=case.name, category=case.category, method=case.method,
                                  path=case.path, request_url="", expected_status=case.expected_status, passed=False,
                                  latency_ms=0, error=f"Setup не виконано: {err}", defect_class="blocked",
                                  doc_ref=case.doc_ref)
            setup_bodies.append(_substitute(self.last_step_body, variables))

        response, url, headers, body, error, latency = self._send(
            case.operation_id, case.method, case.path, case.path_params, case.query_params, case.headers, case.body, variables)
        payload = _json(response)
        state_problems: list[str] = []
        if response is not None and 200 <= response.status_code < 300:
            check = case.state_check.get("type")
            if check == "equals_created" and setup_bodies:
                state_problems = compare_fields(setup_bodies[-1], payload)
            for step in case.followup:
                f_resp, _, _, _, _, _ = self._send(step.operation_id, step.method, step.path, step.path_params,
                                                   step.query_params, step.headers, step.body, variables)
                if f_resp is None:
                    continue
                if check == "gone" and f_resp.status_code not in (step.expected_status or [404]):
                    state_problems.append(f"після видалення {step.method} {_fill_path(step.path, _substitute(step.path_params, variables))} повертає {f_resp.status_code}")
                if check == "equals_sent":
                    state_problems += compare_fields(body, _json(f_resp))
        status = response.status_code if response is not None else None
        ep = self.endpoints.get(case.operation_id)
        passed, defect_class, messages = classify(case, ep, status, payload, state_problems, self.rule_origins)
        if error:
            passed, defect_class, messages = False, None, [error]
        return TestResult(
            test_case_id=case.id, name=case.name, category=case.category, method=case.method, path=case.path,
            request_url=url, request_body=body, expected_status=case.expected_status, actual_status=status,
            passed=passed, latency_ms=round(latency, 2), error=error,
            response_snippet=(response.text[:500] if response is not None else None),
            defect_class=defect_class, oracle_messages=messages,
            doc_ref=case.doc_ref if case.rule_ids or defect_class in {"D3", "D4"} else
            (f"{ep.provenance}/responses/{status}" if ep and ep.provenance and status else case.doc_ref),
            curl=to_curl(case.method, url, headers, body),
        )


def group_defects(results: list[TestResult], cases: dict[str, TestCase]) -> list[Defect]:
    groups: dict[tuple, Defect] = {}
    for r in results:
        if r.passed or r.defect_class in (None, "flaky", "blocked", "test_issue", "review"):
            continue
        case = cases.get(r.test_case_id)
        rule_key = tuple(case.rule_ids) if case and r.defect_class in {"D3", "D4"} else ()
        msg_key = re.sub(r"\d+|'[^']*'", "#", r.oracle_messages[0] if r.oracle_messages else "")[:60] if r.defect_class in {"D2", "D6", "D5"} else ""
        key = (f"{r.method} {r.path}", r.defect_class, r.actual_status if r.defect_class != "D1" else 500, rule_key, msg_key)
        if key in groups:
            groups[key].test_case_ids.append(r.test_case_id)
            continue
        groups[key] = Defect(
            id=f"DEF-{len(groups) + 1:03d}", defect_class=r.defect_class, endpoint=f"{r.method} {r.path}",
            title=r.name, expected=f"статус {r.expected_status}" + (f"; {case.rationale}" if case else ""),
            actual=f"статус {r.actual_status}; " + "; ".join(r.oracle_messages), doc_ref=r.doc_ref,
            reproduce=r.curl, test_case_ids=[r.test_case_id],
        )
    return list(groups.values())


# позитивний тест відхилено разом із happy path: це погані тестові дані, а не дефект API
def _mark_test_issues(results: list[TestResult], cases: dict[str, TestCase]) -> None:
    happy_failed = {r.path + r.method for r in results
                    if r.category == "happy_path" and not r.passed and r.actual_status and 400 <= r.actual_status < 500}
    for r in results:
        case = cases.get(r.test_case_id)
        if case and not case.negative and r.defect_class == "D6" and r.actual_status and 400 <= r.actual_status < 500:
            if case.category in {"happy_path", "state"} or r.path + r.method in happy_failed or case.origin == "llm":
                r.defect_class = "test_issue"


def run_test_plan(spec_id: str, test_cases: list[TestCase], config: RunConfig, endpoints: list[Endpoint],
                  meter=None, request_log: Optional[list] = None) -> TestReport:
    settings = get_settings()
    started = time.perf_counter()
    selected = [c for c in test_cases if not c.archived]
    if config.test_case_ids is not None:
        wanted = set(config.test_case_ids)
        selected = [c for c in selected if c.id in wanted]

    executor = Executor(config.base_url, config.default_headers, endpoints, settings.request_timeout_seconds)
    try:
        try:
            executor.client.request("GET", "/")
        except httpx.ConnectError as exc:
            raise UnreachableBaseUrl(_friendly_connection_error(exc, config.base_url)) from exc
        except httpx.HTTPError:
            pass
        results = [executor.run_case(c) for c in selected]
        by_id = {c.id: c for c in selected}
        if config.recheck_failures:
            for i, r in enumerate(results):
                if not r.passed and r.defect_class not in (None, "blocked", "review", "test_issue"):
                    again = executor.run_case(by_id[r.test_case_id])
                    if again.passed or again.defect_class != r.defect_class:
                        results[i] = r.model_copy(update={"defect_class": "flaky", "oracle_messages": r.oracle_messages + ["не відтворилось при повторному запуску"]})
        _mark_test_issues(results, by_id)
    finally:
        executor.close()
        if request_log is not None:
            request_log.extend(executor.log)

    from .metrics import coverage_report  # локальний імпорт, щоб уникнути циклічної залежності
    passed = sum(1 for r in results if r.passed)
    ai_summary = ""
    if config.with_ai_summary:
        from .ai_test_generator import summarize_results
        try:
            ai_summary = summarize_results(results, meter)
        except Exception as exc:  # noqa: BLE001
            ai_summary = f"AI-висновок недоступний: {exc}"
    return TestReport(
        spec_id=spec_id,
        run_at=datetime.now(timezone.utc).isoformat(),
        base_url=config.base_url,
        total=len(results),
        passed=passed,
        failed=len(results) - passed,
        results=results,
        ai_summary=ai_summary,
        defects=group_defects(results, by_id),
        coverage=coverage_report(endpoints, executor.log, selected),
        duration_seconds=round(time.perf_counter() - started, 2),
        request_count=len(executor.log),
    )
