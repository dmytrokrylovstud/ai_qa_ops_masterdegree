from typing import Any, Optional
from pydantic import BaseModel, Field, field_validator


# якщо схему не вказано, додаємо https://
def _ensure_scheme(url: Optional[str]) -> Optional[str]:
    if not url:
        return url
    url = url.strip()
    if url and "://" not in url:
        url = f"https://{url}"
    return url


class DocumentInput(BaseModel):

    name: str = "docs.md"
    text: str


# потрібне хоча б одне з полів spec_text / spec_url / postman_text
class SpecUploadRequest(BaseModel):

    spec_text: Optional[str] = None
    spec_url: Optional[str] = None
    postman_text: Optional[str] = None
    documents: list[DocumentInput] = Field(default_factory=list)
    use_llm_extraction: bool = True
    project: str = "default"  # версії одного проєкту порівнюються між собою

    @field_validator("spec_url")
    @classmethod
    def _normalize_spec_url(cls, value: Optional[str]) -> Optional[str]:
        return _ensure_scheme(value)


class Rule(BaseModel):

    id: str
    type: str  # range | length | enum | format | pattern | required | unique | dependency | business | state
    target: str = ""  # напр. "body.quantity", "query.limit", "path.id"
    constraint: dict[str, Any] = Field(default_factory=dict)
    condition: str = ""
    expected_status: list[int] = Field(default_factory=lambda: [400, 409, 422])
    description: str = ""
    quote: str = ""  # дослівна цитата з джерела
    confidence: float = 1.0
    source: str = ""  # походження: "openapi.yaml#/paths/..." або "docs/orders.md#L14"
    origin: str = "schema"  # schema | llm | regex | postman


class Endpoint(BaseModel):
    operation_id: str
    method: str
    path: str
    summary: str = ""
    description: str = ""
    parameters: list[dict[str, Any]] = Field(default_factory=list)
    request_body_schema: Optional[dict[str, Any]] = None
    responses: dict[str, Any] = Field(default_factory=dict)
    # розширення проміжного представлення (IR)
    rules: list[Rule] = Field(default_factory=list)
    produces: list[str] = Field(default_factory=list)
    examples: list[dict[str, Any]] = Field(default_factory=list)  # приклади запитів з Postman
    security: bool = False
    provenance: str = ""
    origin: str = "openapi"  # openapi | postman

    @property
    def key(self) -> str:
        return f"{self.method} {self.path}"


class SpecSummary(BaseModel):
    spec_id: str
    title: str
    version: str
    base_url: str
    endpoint_count: int
    endpoints: list[Endpoint]
    rule_count: int = 0
    sources: list[str] = Field(default_factory=list)
    llm_usage: dict[str, int] = Field(default_factory=dict)
    conflicts: list[str] = Field(default_factory=list)  # розбіжності тексту і схеми (кандидати на дрейф документації)
    analysis_seconds: float = 0.0


# змінні у значеннях мають вигляд "{{name}}"; extract зберігає поля відповіді у змінні
class TestStep(BaseModel):

    operation_id: str
    method: str
    path: str
    path_params: dict[str, Any] = Field(default_factory=dict)
    query_params: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body: Optional[Any] = None
    extract: dict[str, str] = Field(default_factory=dict)
    expected_status: list[int] = Field(default_factory=list)
    fallback_body: Optional[Any] = None  # мінімальне тіло (лише обов'язкові поля) для повтору після 4xx


class TestCase(BaseModel):
    id: str
    name: str
    category: str  # happy_path, missing_field, invalid_type, boundary, enum, auth, not_found, business_rule, state, ...
    operation_id: str
    method: str
    path: str
    path_params: dict[str, Any] = Field(default_factory=dict)
    query_params: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body: Optional[Any] = None
    expected_status: list[int] = Field(default_factory=list)
    rationale: str = ""
    negative: bool = False
    setup: list[TestStep] = Field(default_factory=list)
    followup: list[TestStep] = Field(default_factory=list)
    state_check: dict[str, Any] = Field(default_factory=dict)  # {"type": "equals_sent"|"gone"|"duplicate", ...}
    origin: str = "deterministic"  # deterministic | llm
    rule_ids: list[str] = Field(default_factory=list)
    doc_ref: str = ""
    trace: list[str] = Field(default_factory=list)  # елементи IR, від яких залежить тест
    targets: list[str] = Field(default_factory=list)  # елементи IR, які тест перевіряє
    priority: float = 0.0
    archived: bool = False


class TestPlan(BaseModel):
    spec_id: str
    generated_at: str
    test_cases: list[TestCase]
    mode: str = "hybrid"
    generation_seconds: float = 0.0
    llm_usage: dict[str, int] = Field(default_factory=dict)
    graph: dict[str, Any] = Field(default_factory=dict)


class RunConfig(BaseModel):
    base_url: str
    default_headers: dict[str, str] = Field(default_factory=dict)
    test_case_ids: Optional[list[str]] = None  # None = запустити всі
    with_ai_summary: bool = True
    recheck_failures: bool = True

    @field_validator("base_url")
    @classmethod
    def _normalize_base_url(cls, value: str) -> str:
        return _ensure_scheme(value) or value


class TestResult(BaseModel):
    test_case_id: str
    name: str
    category: str
    method: str
    path: str
    request_url: str
    request_body: Optional[Any] = None
    expected_status: list[int]
    actual_status: Optional[int] = None
    passed: bool
    latency_ms: float
    error: Optional[str] = None
    response_snippet: Optional[str] = None
    ai_notes: Optional[str] = None
    # результат оракула
    defect_class: Optional[str] = None  # D1..D6 або "flaky"
    oracle_messages: list[str] = Field(default_factory=list)
    doc_ref: str = ""
    curl: str = ""


class Defect(BaseModel):
    id: str
    defect_class: str
    endpoint: str
    title: str
    expected: str
    actual: str
    doc_ref: str = ""
    reproduce: str = ""
    test_case_ids: list[str] = Field(default_factory=list)


class TestReport(BaseModel):
    spec_id: str
    run_at: str
    base_url: str
    total: int
    passed: int
    failed: int
    results: list[TestResult]
    ai_summary: str = ""
    defects: list[Defect] = Field(default_factory=list)
    coverage: dict[str, Any] = Field(default_factory=dict)
    duration_seconds: float = 0.0
    request_count: int = 0
