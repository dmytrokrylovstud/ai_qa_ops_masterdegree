<div align="center">

# AI QA Ops

**Documentation Analysis Methods for Automated API Testing**

[Українська](README.md) | English

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3-4FC08D?logo=vuedotjs&logoColor=white)
![MongoDB](https://img.shields.io/badge/MongoDB-7-47A248?logo=mongodb&logoColor=white)
![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

</div>

---

## Abstract

This thesis is devoted to the development of an intelligent platform using AI QA
Ops for testing REST APIs. A hybrid approach was implemented that performs
deterministic analysis of OpenAPI, Swagger, and Postman collections and combines
the extraction of business rules from unstructured text using language models
into an intermediate API representation. Positive, negative, and
context-dependent scenarios are generated along with a dependency graph between
operations. These scenarios are executed using a multi-level oracle and generate
defect reports with references to the corresponding documentation sections. A
method for partial test recovery was developed based on semantic differences
that compare versions of the software interface. The prototype was built using
technologies such as Python, FastAPI, MongoDB, Vue3, and GitHub Actions. An
experiment was conducted on two test suites, to which 19 defects were
specifically added. The experiment showed that the platform detects 92–100% of
defects, while Schemathesis detected 0–42% and the manual regression suite
detected 14–17%. Partial regeneration made it possible to maintain the quality
of full generation and reduce language model costs by 64%.

Keywords: API TESTING, REST API, OPENAPI, LARGE LANGUAGE MODEL, TEST CASE
GENERATION, PROMPT ENGINEERING, DOCUMENTATION, REGRESSION TESTING, CI/CD

## Contents

- [Problem Statement](#problem-statement)
- [Method](#method)
- [Architecture](#architecture)
- [Repository Structure](#repository-structure)
- [Installation and Running](#installation-and-running)
- [CI/CD Usage](#cicd-usage)
- [Platform REST API](#platform-rest-api)
- [Experimental Evaluation](#experimental-evaluation)
- [Reproducing the Results](#reproducing-the-results)
- [Limitations](#limitations)
- [Citation](#citation)

## Problem Statement

Maintaining regression tests for REST APIs is hindered by three factors:

1. **Incomplete formal specifications.** Many constraints, such as business
   rules and state preconditions, are described only in the documentation text.
2. **Documentation drift.** The specification and the actual behaviour of the
   service diverge over time.
3. **Maintenance cost.** After every API change the test suite has to be
   rewritten by hand or generated from scratch.

The platform addresses these issues with a unified intermediate representation
of the API, an operation dependency graph and partial regeneration of tests for
changed elements only.

## Method

The pipeline consists of six stages:

| Stage                               | Module                                              | Description                                                                                                                            |
| ----------------------------------- | --------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Documentation analysis           | `openapi_parser`, `postman_parser`, `doc_extractor` | Deterministic schema parsing and LLM extraction of rules from text with a strict JSON response schema                                  |
| 2. Intermediate representation (IR) | `ir_builder`                                        | Source fusion with priority schema > Postman > text; contradictions are recorded as drift candidates                                   |
| 3. Dependency graph                 | `dependency_graph`                                  | Explicit (OpenAPI Links), structural and semantic links between operations for stateful scenarios                                      |
| 4. Test design                      | `test_design`, `ai_test_generator`, `planner`       | Equivalence partitioning, boundary values, mutation of business conditions; the LLM adds only what cannot be derived deterministically |
| 5. Execution and oracle             | `test_executor`, `oracle`                           | Multi-level oracle: protocol, schema, business rules, state                                                                            |
| 6. Adaptive regeneration            | `spec_diff`, `regeneration`                         | Semantic diff of IR versions and redesign of affected tests only                                                                       |

Test priority is computed as

$$Pr(t) = w_1 C(e_t) + w_2 I(e_t) + w_3 \Delta(e_t) + w_4 H(t),$$

where $C$ is endpoint criticality, $I$ is the normalised number of dependent
operations in the graph, $\Delta$ indicates whether the endpoint changed in the
latest diff, and $H$ is the historical failure rate of the test.

The oracle classifies detected defects as follows:

| Class | Description                                                                 |
| ----- | --------------------------------------------------------------------------- |
| D1    | Server error (5xx)                                                          |
| D2    | Response does not match the documented schema                               |
| D3    | False acceptance: 2xx for input that violates a formal constraint           |
| D4    | Violation of a business rule described in the documentation text            |
| D5    | State inconsistency (lost update, resource available after deletion)        |
| D6    | Documentation drift (undocumented statuses or fields, valid input rejected) |

## Architecture

<p align="center">
  <img src="benchmark/figures/fig2_1_architecture.png" alt="Overall architecture of the AI QA Ops platform" width="760">
</p>

| Layer    | Technologies                                                                                 |
| -------- | -------------------------------------------------------------------------------------------- |
| Backend  | Python 3.12, FastAPI, Pydantic, httpx, jsonschema                                            |
| LLM      | OpenAI API with Structured Outputs; any OpenAI-compatible server (Ollama, vLLM) is supported |
| Storage  | MongoDB; in-process mongomock when `MONGODB_URI` is not set                                  |
| Frontend | Vue 3, Vite, Sass                                                                            |
| CI/CD    | CLI, GitHub Actions, JUnit XML, pytest export                                                |

## Repository Structure

```text
.
├── backend/
│   ├── app/                 # platform core (analysis, IR, generation, execution, regeneration)
│   ├── tests/               # unit tests of the deterministic components
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/                # web interface (Vue 3)
├── benchmark/
│   ├── shoplite/            # test bed: e-commerce API, 12 seeded defects, versions v1/v2
│   ├── taskboard/           # test bed: task tracker, 7 seeded defects, minimal specification
│   ├── manual/              # manual regression suites used for comparison
│   ├── harness.py           # individual experiment runs
│   ├── analyze.py           # result aggregation and statistical tests
│   └── figures/             # figures used in the thesis
├── .github/workflows/       # example GitHub Actions integration
└── docker-compose.yml
```

## Installation and Running

### Requirements

- Docker and Docker Compose, or Python 3.12+ and Node.js 18+
- An OpenAI API key or another OpenAI-compatible endpoint. The `deterministic`
  mode works without an LLM.

### Configuration

```bash
cp backend/.env.example backend/.env
```

| Variable             | Purpose                                                                |
| -------------------- | ---------------------------------------------------------------------- |
| `OPENAI_API_KEY`     | LLM access key                                                         |
| `OPENAI_MODEL`       | Model for rule extraction and test generation (default `gpt-4.1-mini`) |
| `OPENAI_BASE_URL`    | URL of an OpenAI-compatible server with a local model (optional)       |
| `MONGODB_URI`        | MongoDB connection string; an empty value enables mongomock            |
| `LLM_MIN_CONFIDENCE` | Confidence threshold below which LLM rules are discarded               |

### Running with Docker Compose

```bash
docker compose up --build -d
```

After startup the following are available:

- web interface: http://localhost:8081
- platform API: http://localhost:8000
- interactive API documentation: http://localhost:8000/docs

### Running locally

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000
```

```bash
cd frontend
npm install
npm run dev
```

### Unit tests

```bash
cd backend && .venv/bin/python -m pytest tests
```

## CI/CD Usage

The command-line interface provides two commands: `run` (analysis, generation or
partial regeneration, execution, reports) and `export-pytest` (export of the
suite into a standalone pytest module).

```bash
cd backend
python -m app.cli run --spec openapi.yaml --docs docs/ \
  --base-url http://localhost:8080 \
  --state .ai-qa-ops/state.json \
  --junit report.xml --summary summary.md \
  --fail-on D1,D2,D3,D4,D5
```

```bash
python -m app.cli export-pytest --spec openapi.yaml --docs docs/ \
  --out test_generated_api.py
```

The `--state` option keeps the IR, the test plan and the LLM extraction cache
between runs. As a result, only the tests affected by an API change are
regenerated on each commit. Exit codes: `0` means no defects of the classes
listed in `--fail-on`, `1` means defects were found, `2` means a configuration
error.

An example workflow that caches the state with `actions/cache` and publishes a
JUnit report is provided in
[`.github/workflows/api-tests.yml`](.github/workflows/api-tests.yml).

## Platform REST API

| Method | Path                                     | Purpose                                                 |
| ------ | ---------------------------------------- | ------------------------------------------------------- |
| `POST` | `/api/specs`                             | Upload documentation (specification, Postman, Markdown) |
| `GET`  | `/api/specs/{spec_id}`                   | Intermediate representation of the API                  |
| `GET`  | `/api/projects/{project}/versions`       | Documentation versions of a project                     |
| `POST` | `/api/specs/{spec_id}/generate-tests`    | Generate a test plan                                    |
| `GET`  | `/api/specs/{spec_id}/tests`             | Current test plan                                       |
| `GET`  | `/api/specs/{spec_id}/graph`             | Operation dependency graph                              |
| `POST` | `/api/specs/{spec_id}/run`               | Execute tests against the target API                    |
| `GET`  | `/api/specs/{spec_id}/runs`              | Run history                                             |
| `GET`  | `/api/specs/{spec_id}/runs/latest/{fmt}` | Latest run report (JUnit XML, Markdown)                 |
| `GET`  | `/api/specs/{spec_id}/diff`              | Semantic diff with the previous version                 |
| `POST` | `/api/specs/{spec_id}/regenerate`        | Adaptive regeneration of the test suite                 |
| `GET`  | `/api/specs/{spec_id}/export/pytest`     | Export the suite to pytest                              |
| `GET`  | `/api/health`                            | Service health check                                    |

## Experimental Evaluation

The evaluation used two test beds with 19 seeded defects in total:

- **ShopLite**: an e-commerce API with a complete OpenAPI specification, 12
  defects;
- **TaskBoard**: a task tracker with a minimal specification (types only); rules
  are described only in Markdown and request examples only in a Postman
  collection; 7 defects.

The compared configurations were the hybrid mode of AI QA Ops, the deterministic
mode without an LLM, LLM-only generation (`llm_only`), Schemathesis and a manual
regression suite. For non-deterministic configurations the median over 5 runs is
reported (3 runs for the deterministic mode). Comparisons use the two-sided
Mann-Whitney U test with the Vargha-Delaney $\hat{A}_{12}$ effect size.

### Defect detection and coverage (model `gpt-4.1-mini`)

| Test bed  | Configuration             |    DDR, % | False positives | Status code coverage, % | Line coverage, % | Cost per run, $ |
| --------- | ------------------------- | --------: | --------------: | ----------------------: | ---------------: | --------------: |
| ShopLite  | **AI QA Ops (hybrid)**    |  **91.7** |               0 |                    79.1 |         **89.0** |           0.025 |
| ShopLite  | AI QA Ops (deterministic) |      75.0 |               0 |                    65.1 |             82.0 |               0 |
| ShopLite  | LLM only                  |      25.0 |               0 |                    60.5 |             64.5 |           0.018 |
| ShopLite  | Schemathesis              |      41.7 |               2 |                    79.1 |             77.0 |               0 |
| ShopLite  | Manual suite              |      16.7 |               0 |                    46.5 |             73.5 |               0 |
| TaskBoard | **AI QA Ops (hybrid)**    | **100.0** |               0 |                **88.5** |         **93.9** |           0.018 |
| TaskBoard | AI QA Ops (deterministic) |       0.0 |               0 |                     3.8 |             26.5 |               0 |
| TaskBoard | LLM only                  |       0.0 |               3 |                    42.3 |             47.0 |           0.010 |
| TaskBoard | Schemathesis              |       0.0 |               6 |                    46.2 |             47.0 |               0 |
| TaskBoard | Manual suite              |      14.3 |               0 |                    46.2 |             75.1 |               0 |

DDR (Defect Detection Rate) is the share of seeded defects that were detected.
On ShopLite the advantage of the hybrid mode over Schemathesis and `llm_only` in
DDR is statistically significant ($p < 0.01$, $\hat{A}_{12} = 1.0$).

### Adaptive regeneration (ShopLite v1 → v2)

The two versions differ by 16 changes, 12 of which are breaking.

| Condition                    | DDR, % | LLM tokens | LLM calls | Time, s |
| ---------------------------- | -----: | ---------: | --------: | ------: |
| Old suite unchanged          |   33.3 |          — |         — |       — |
| Partial regeneration         |   91.7 |     14,859 |         8 |    10.2 |
| Full generation from scratch |   91.7 |     40,847 |        21 |    15.1 |

Partial regeneration reaches the same quality as full generation while using 64%
fewer tokens. The share of the suite reused without redesign is
$K_{save} = 0.9$.

## Reproducing the Results

```bash
cd benchmark
./run_all.sh                          # full experiment: about 20-30 min, 1.5-2M tokens
../backend/.venv/bin/python analyze.py
```

Single runs:

```bash
python harness.py single --tool aiqa --api shoplite --mode hybrid --model gpt-4.1-mini --run 1
python harness.py single --tool schemathesis --api taskboard --run 1
python harness.py adaptive --run 1 --model gpt-4.1-mini
```

Raw results are stored in `benchmark/results/`, aggregated results in
`benchmark/results_summary.json`.

## Limitations

- The evaluation was performed on two educational test beds with seeded defects;
  generalisation to industrial APIs requires further study.
- The quality of rule extraction depends on the chosen LLM. The study compared
  `gpt-4.1-mini`, `gpt-4o-mini` and `gpt-5.4-mini`.
- Documentation is sent to an external LLM provider unless a local model is
  configured via `OPENAI_BASE_URL`.
- State rules that depend on server-side data are checked only dynamically.

## Citation

```bibtex
@mastersthesis{aiqaops2026,
  author = {Krylov Dmytro},
  title  = {Documentation Analysis Methods for Automated API Testing},
  school = {V. N. Karazin Kharkiv National University},
  year   = {2026},
  type   = {Master's thesis}
}
```

Scientific supervisor: Mariia Rodinko.
