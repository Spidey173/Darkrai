# ⚡ Darkrai — Event-Driven DevSecOps Automation & AST Security Linter

[![CI Pipeline](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/Pytest-65%20Tests%20Passing-brightgreen?style=flat-square&logo=pytest)](backend/app/tests/)
[![Coverage](https://img.shields.io/badge/Coverage-73%25-brightgreen?style=flat-square)](backend/app/tests/)
[![Backend](https://img.shields.io/badge/Backend-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](backend/)
[![Frontend](https://img.shields.io/badge/Frontend-Next.js%2015-black?style=flat-square&logo=next.js&logoColor=white)](frontend/)
[![Queue](https://img.shields.io/badge/Queue-Redis%20%2B%20DLQ-DC382D?style=flat-square&logo=redis&logoColor=white)](backend/app/services/queue.py)
[![License](https://img.shields.io/badge/License-MIT-lightgrey?style=flat-square)](LICENSE)

🔗 **[Live Demo Console (Vercel)](https://darkrai17.vercel.app/)** | 📦 **[GitHub Repository](https://github.com/Spidey173/Darkrai)**

---

## ⚡ At A Glance: Problem, Architecture, Proof & Scope

| Dimension | Specification |
| :--- | :--- |
| **Problem** | Naive text regex matchers produce false alerts on benign object methods (e.g. PyTorch `model.eval()`) while missing multi-line SQL formatting and string concatenations (`"SELECT " + user_id`). Meanwhile, unbuffered webhook handlers crash or lose state during bursty GitHub webhook traffic. |
| **Architecture** | **FastAPI webhook gateway** validating HMAC-SHA256 signatures over raw request bytes before JSON decoding or database lookups; **Durable Event Log with Worker Lease Recovery** persisting events before queueing; **Redis worker queue with Dead Letter Queue (DLQ)**; and a **Python AST Security Linter** with one-hop variable tracking. |
| **Delivery Semantics** | **At-least-once delivery** with **idempotent action reconciliation**. Events are persisted to the database with status `pending` before queue dispatch. If a background worker terminates abruptly (`SIGKILL`), the stranded lease recovery scanner reclaims unacknowledged events. Side effects (GitHub PR comments, labels) carry deterministic idempotency markers to prevent duplicate actions upon redelivery. Events are dispatched concurrently without per-repository FIFO ordering guarantees. |
| **Webhook Secret** | **Global Webhook Secret**: Darkrai authenticates webhooks using a single global secret (`GITHUB_WEBHOOK_SECRET`) validated against raw bytes before any database query or JSON parsing. Per-repository secrets are not resolved prior to authentication to eliminate unauthenticated database lookups and timing side-channels. |
| **Measured Latency** | • **Raw HMAC Verification**: **0.002 ms (2 µs)** p50 across 100–1,000 concurrent requests.<br>• **Full Ingest (PostgreSQL Sustained Ingest)**: **UNVERIFIED** (Docker daemon offline during local audit). A sustained-rate benchmark harness is provided in [`benchmarks/sustained_ingest.py`](benchmarks/sustained_ingest.py) measuring p50/p95/p99 under 50, 100, and 200 req/s load. |
| **Scope & Boundaries** | **Next.js 15 monitoring console**: Hosted on Vercel as a client-side demo console. It displays a live status indicator when connected to a local backend via `NEXT_PUBLIC_API_URL`, and an explicit "Demo / Offline" indicator when no backend is reachable.<br>**Docker Deployment**: Configuration provided in `Dockerfile` and `docker-compose.yml`, marked **UNVERIFIED** until executed against an active Docker daemon. |
| **Verified Test Suite** | **65 / 65 Pytests passing (73% code coverage)** including raw HMAC verification before JSON parse, deduplication race handling, fork PR head-repo fetching, rate limit backoff, SQL concatenation detection, one-hop variable tracking, queue backpressure shedding, and subprocess worker `SIGKILL` crash recovery. |

---

## 🏗️ Architecture: Webhook Ingest, Queue & AST Pipeline

```text
┌─────────────────┐       ┌────────────────────────┐       ┌────────────────────────┐       ┌─────────────────┐
│ GitHub Webhook  │ ────► │ FastAPI Ingestion      │ ────► │ WebhookEvent Table     │ ────► │ Redis Worker    │ ────► Python AST Linter
│ (Signed POST)   │       │ (Raw HMAC Verify 2µs)  │       │ (Durable Ingest Log)   │       │ (Retry + DLQ)   │       (Full-file AST + Diff Map)
└─────────────────┘       └────────────────────────┘       └────────────────────────┘       └─────────┬───────┘
                                                                                                      │
                                                                                                      ▼
                                                                                           ┌──────────────────────┐
                                                                                           │ Real-Time Telemetry  │ ──► Next.js 15 Console
                                                                                           │ (WebSocket / SSE)    │     (Live / Offline Badges)
                                                                                           └──────────────────────┘
```

- **HMAC Verification Security**: Requests are verified on raw byte stream buffers before `json.loads` or database queries, neutralizing JSON parsing Denial-of-Service and DB connection starvation attacks.
- **Concurrent Ingest Deduplication**: Delivery IDs are constrained uniquely in the database. Concurrent duplicate deliveries catch database `IntegrityError` and return HTTP 200 `deduplicated` without throwing 500 errors.
- **Backpressure Handling**: Under high traffic, if Redis queue depth exceeds `MAX_QUEUE_DEPTH` (default: 10,000), webhook ingestion still persists the event durably to PostgreSQL with status `pending`, but sheds the live Redis enqueue (`queue_backend="db_backpressure"`). The background recovery scanner drains the backlog safely without dropping events or triggering 5xx errors that cause GitHub webhook deactivation.
- **AST Full-File Inspection**: Rather than invoking `ast.parse()` on syntactically incomplete unified diff hunks, Darkrai fetches the full file content from the GitHub Contents API at the PR head SHA, parses the complete AST, and maps findings back to changed line numbers.

---

## 🚀 Quickstart: Reproduce in 30 Seconds

```bash
# 1. Clone repository & setup virtual environment
git clone https://github.com/Spidey173/Darkrai.git
cd Darkrai
python3 -m venv venv && source venv/bin/activate

# 2. Install backend dependencies
pip install -r backend/requirements.txt

# 3. Run verified test suite (65 automated Pytests)
pytest -c pytest.ini backend/app/tests -v

# 4. Run local development API
uvicorn backend.app.main:app --reload
```
*Open [http://localhost:8000](http://localhost:8000) or navigate the dashboard at [http://localhost:3000](http://localhost:3000).*

---

## ⚠️ Known Limitations

1. **No Inter-Procedural Taint Tracking**: The AST linter uses syntax tree inspection with scope-local one-hop variable tracking (e.g. `q = "SELECT ... " + id; cur.execute(q)`). It does not perform whole-program symbolic execution, pointer aliasing analysis (`e = eval; e(x)`), or dynamic runtime tracing.
2. **No Per-Repository Event Ordering**: Events are pushed onto a shared Redis queue and processed concurrently across worker pools via `BRPOP`. Darkrai guarantees at-least-once execution, but does not enforce FIFO event ordering per repository or PR.
3. **Global Webhook Secret**: Ingestion uses a single shared secret (`GITHUB_WEBHOOK_SECRET`) for all connected repositories rather than per-repo custom webhook secrets.
4. **Python Language Scope Only**: The AST security linter specifically inspects Python source files (`.py`). Non-Python diffs and assets are skipped by the AST analysis engine.
5. **Console Separation**: The deployed Next.js console on Vercel serves as an interface demonstration and requires configuring `NEXT_PUBLIC_API_URL` to receive live telemetry from an operational self-hosted backend.
6. **Docker Status**: Docker builds (`Dockerfile` and `docker-compose.yml`) are configured with non-root security principles and health checks, but are marked **UNVERIFIED** in environments where the Docker daemon is offline during testing.

---

## 📚 Deep Design Rationale

<details>
<summary><strong>1. Python Abstract Syntax Tree (AST) Security Rules & Evaluation</strong></summary>

Darkrai compiles incoming Python source code into formal AST nodes (`ast.parse`) rather than naive regex text scans:
- **`AST_SEC_001_DANGEROUS_EXEC`**: Flags `eval()` and `exec()` only when called as bare built-in functions with dynamic arguments. Benign method invocations like PyTorch `model.eval()` and constant expressions like `eval("1+1")` are ignored.
- **`AST_SEC_002_COMMAND_INJECTION`**: Flags `os.system()`, `os.popen()`, and `subprocess` executions where `shell=True`.
- **`AST_SEC_003_SQL_INJECTION`**: Flags raw SQL queries inside `execute()`, `executemany()`, or `raw()` using f-strings, `%` formatting, `.format()`, or `+` string concatenation, with one-hop variable tracking across enclosing function scopes.
- **`AST_SEC_004_INSECURE_DESERIALIZATION`**: Flags unpickling (`pickle.loads`) and unsafe YAML parsing (`yaml.load` without `SafeLoader`).
- **`AST_SEC_005_HARDCODED_SECRET`**: Flags high-entropy credentials assigned to sensitive identifiers (`API_KEY`, `GITHUB_TOKEN`, `AWS_KEY`).
- **`AST_SEC_006_INSECURE_TEMPFILE`**: Flags deprecated `tempfile.mktemp()`.
- **`AST_SEC_007_WILDCARD_IMPORT`**: Flags wildcard imports (`from module import *`).

#### Real-World Repository Evaluation vs. Synthetic Benchmarks

For a complete breakdown of real-world evaluations across open-source repositories (`bottle`, `starlette`, `flask`, `requests`) compared against `Bandit` and synthetic test suites, see **[`docs/EVALUATION.md`](docs/EVALUATION.md)**:
- **Synthetic Micro-Benchmark (30 author-written snippets)**: Darkrai achieved 100% precision and 93.3% recall, confirming zero false positives on patterns like PyTorch `model.eval()` and Pandas `df.eval()`.
- **Real-World Repositories (108 source files)**: Darkrai generated 6 targeted high-severity findings (`pickle.loads`, dynamic `eval`/`exec`) with zero noise on standard assertions or imports. By contrast, Bandit generated 206 findings, over 86% of which were standard `assert_used` statements.
</details>

<details>
<summary><strong>2. Durable Event Persistence & Lease Recovery</strong></summary>

- **At-Least-Once Delivery**: Webhook events are committed to `webhook_events` with status `pending` before enqueuing to Redis.
- **Worker Lease Heartbeats**: While an event is processing, a background task renews `lease_expires_at` every 10 seconds.
- **Lease Recovery Scanner**: If a worker crashes midway through a task (`SIGKILL`), the recovery scanner discovers expired leases (`WHERE status = 'processing' AND lease_expires_at < NOW()`) and safely re-enqueues the event. Tested via automated subprocess `SIGKILL` integration test (`test_worker_crash_sigkill_reclaimed_by_recovery_scanner`).
- **Dead Letter Queue (DLQ)**: Payloads failing after 3 attempts with exponential backoff and random jitter are quarantined with stack trace telemetry. An operational replay endpoint (`POST /api/v1/dashboard/dlq/replay`) is provided.
</details>

<details>
<summary><strong>3. Repository Directory Structure</strong></summary>

```
Darkrai/
├── backend/
│   ├── app/
│   │   ├── api/          # FastAPI routers (webhooks, auth, repos, rules, dashboard)
│   │   ├── core/         # Settings, logging, and database session setup
│   │   ├── models/       # SQLAlchemy models (WebhookEvent, Repository, Rule, User, ActionLog)
│   │   ├── services/     # ASTReviewer, AIReviewer, GitHubClient, EventQueue, RuleEngine
│   │   ├── utils/        # HMAC verification, JWT authentication, encryption
│   │   ├── tests/        # 65 automated Pytest tests (73% coverage)
│   │   ├── main.py       # FastAPI application entrypoint
│   │   └── worker.py     # Background worker daemon & stranded lease recovery scanner
│   ├── alembic/          # Database schema migrations
│   └── requirements.txt  # Backend dependencies
├── benchmarks/           # Sustained webhook ingest load testing benchmark
├── frontend/             # Next.js 15 App Router monitoring dashboard & landing page
├── docs/                 # Evaluation methodology, runbooks & architecture docs
├── docker-compose.yml    # Multi-service local deployment (API, worker, Postgres, Redis)
└── Dockerfile            # Non-root multi-stage production container build
```
</details>

---

## 📄 License
This project is open-source under the [MIT License](LICENSE).
