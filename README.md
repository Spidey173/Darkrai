# ⚡ Darkrai — Event-Driven DevSecOps Automation & AST Security Linter

[![CI Pipeline](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/Pytest-62%20Tests%20Passing-brightgreen?style=flat-square&logo=pytest)](backend/app/tests/)
[![Coverage](https://img.shields.io/badge/Coverage-73%25-brightgreen?style=flat-square)](backend/app/tests/)
[![Backend](https://img.shields.io/badge/Backend-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](backend/)
[![Frontend](https://img.shields.io/badge/Frontend-Next.js%2015-black?style=flat-square&logo=next.js&logoColor=white)](frontend/)
[![Queue](https://img.shields.io/badge/Queue-Redis%20%2B%20DLQ-DC382D?style=flat-square&logo=redis&logoColor=white)](backend/app/services/queue.py)
[![License](https://img.shields.io/badge/License-MIT-lightgrey?style=flat-square)](LICENSE)

🔗 **[Live Monitoring Console](https://darkrai17.vercel.app/)** | 📦 **[GitHub Repository](https://github.com/Spidey173/Darkrai)**

---

## ⚡ At A Glance: Problem, Architecture, Proof & Scope

| Dimension | Specification |
| :--- | :--- |
| **Problem** | Naive text regex matchers produce false alerts on benign object methods (e.g. PyTorch `model.eval()`) while missing multi-line SQL formatting and string concatenations (`"SELECT " + user_id`). Meanwhile, unbuffered webhook handlers crash or lose state during bursty GitHub webhook traffic. |
| **Architecture** | **FastAPI webhook gateway** validating HMAC-SHA256 signatures over raw request bytes before JSON decoding or database lookups; **Durable Event Log with Worker Lease Recovery** persisting events before queueing; **Redis worker queue with Dead Letter Queue (DLQ)**; and a **Python AST Security Linter** with one-hop variable tracking. |
| **Delivery Semantics** | **At-least-once delivery** with **idempotent action reconciliation**. If a background worker terminates abruptly (`SIGKILL`), the stranded lease recovery scanner reclaims unacknowledged events. Side effects (GitHub PR comments, labels) carry deterministic idempotency markers to prevent duplicate actions upon redelivery. |
| **Empirical Latency** | **Raw HMAC Verification**: **0.002 ms (2 µs)** p50 across 100–1,000 concurrent requests.<br>**Full Ingest (HMAC + DB Lookup + Commit)** under concurrency (Apple M1, 8 cores):<br>• 100 concurrent: p50: 226ms \| p95: 366ms \| p99: 464ms<br>• 500 concurrent: p50: 912ms \| p95: 1,378ms \| p99: 1,454ms<br>• 1,000 concurrent: p50: 1,869ms \| p95: 2,872ms \| p99: 3,001ms |
| **Scope & Boundaries** | Next.js 15 monitoring console running on Vercel (with live telemetry when connected to backend and explicit Demo/Offline indication when disconnected); FastAPI background worker, Redis 7, and PostgreSQL running locally or in Docker. |
| **Verified Test Suite** | **62 / 62 Pytests passing (73% code coverage)** including raw HMAC verification before JSON parse, deduplication race handling, fork PR head-repo fetching, rate limit backoff, SQL concatenation detection, and one-hop variable tracking. |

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

# 3. Run verified test suite (62 automated Pytests)
pytest -c pytest.ini backend/app/tests -v

# 4. Run local development API
uvicorn backend.app.main:app --reload
```
*Open [http://localhost:8000](http://localhost:8000) or navigate the dashboard at [http://localhost:3000](http://localhost:3000).*

---

## ⚠️ Known Limitations

1. **No Inter-Procedural Taint Tracking**: The AST linter uses syntax tree inspection with scope-local one-hop variable tracking (e.g. `q = "SELECT ... " + id; cur.execute(q)`). It does not perform whole-program symbolic execution, pointer aliasing analysis (`e = eval; e(x)`), or dynamic runtime tracing.
2. **No Per-Repository Event Ordering**: Events are pushed onto a shared Redis queue and processed concurrently across worker pools via `BRPOP`. Darkrai guarantees at-least-once execution, but does not enforce FIFO event ordering per repository or PR.
3. **No Queue Backpressure Throttling**: The Redis worker queue currently appends tasks via unbounded `LPUSH`. Under sustained traffic exceeding worker throughput, operators must monitor queue depth and scale workers horizontally.
4. **Python Language Scope**: The AST security linter specifically inspects Python source files (`.py`). Other file types are skipped by the AST scanner.

---

## 📚 Deep Design Rationale

<details>
<summary><strong>1. Python Abstract Syntax Tree (AST) Security Rules</strong></summary>

Darkrai compiles incoming Python source code into formal AST nodes (`ast.parse`) rather than naive regex text scans:
- **`AST_SEC_001_DANGEROUS_EXEC`**: Flags `eval()` and `exec()` only when called as bare built-in functions with dynamic arguments. Benign method invocations like PyTorch `model.eval()` and constant expressions like `eval("1+1")` are ignored.
- **`AST_SEC_002_COMMAND_INJECTION`**: Flags `os.system()`, `os.popen()`, and `subprocess` executions where `shell=True`.
- **`AST_SEC_003_SQL_INJECTION`**: Flags raw SQL queries inside `execute()`, `executemany()`, or `raw()` using f-strings, `%` formatting, `.format()`, or `+` string concatenation, with one-hop variable tracking across enclosing function scopes.
- **`AST_SEC_004_INSECURE_DESERIALIZATION`**: Flags unpickling (`pickle.loads`) and unsafe YAML parsing (`yaml.load` without `SafeLoader`).
- **`AST_SEC_005_HARDCODED_SECRET`**: Flags high-entropy credentials assigned to sensitive identifiers (`API_KEY`, `GITHUB_TOKEN`, `AWS_KEY`).
- **`AST_SEC_006_INSECURE_TEMPFILE`**: Flags deprecated `tempfile.mktemp()`.
- **`AST_SEC_007_WILDCARD_IMPORT`**: Flags wildcard imports (`from module import *`).

#### Empirical AST Benchmark (30 Unseen Held-Out Code Snippets)

| Detection Engine | Precision | Recall (Blockers) | F1-Score | Accuracy |
| :--- | :--- | :--- | :--- | :--- |
| **Darkrai AST Linter** | **100.00%** | **80.00%** (93.3% all) | **88.89%** | **90.00%** |
| **Naive Regex Scanner** | 63.64% | 46.67% | 53.85% | 60.00% |
| **Bandit v1.8+** | 86.67% | 86.67% | 86.67% | 86.67% |

*Tested across 30 labeled code patterns (15 vulnerable, 15 benign). Darkrai achieves 0 false positives on benign patterns like PyTorch `model.eval()`, Pandas `df.eval()`, and safe parameterized queries.*
</details>

<details>
<summary><strong>2. Durable Event Persistence & Lease Recovery</strong></summary>

- **At-Least-Once Delivery**: Webhook events are committed to `webhook_events` with status `pending` before enqueuing to Redis.
- **Worker Lease Heartbeats**: While an event is processing, a background task renews `lease_expires_at` every 10 seconds.
- **Lease Recovery Scanner**: If a worker crashes midway through a task (`SIGKILL`), the recovery scanner discovers expired leases (`WHERE status = 'processing' AND lease_expires_at < NOW()`) and safely re-enqueues the event.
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
│   │   ├── tests/        # 62 automated Pytest tests (73% coverage)
│   │   ├── main.py       # FastAPI application entrypoint
│   │   └── worker.py     # Background worker daemon & stranded lease recovery scanner
│   ├── alembic/          # Database schema migrations
│   └── requirements.txt  # Backend dependencies
├── frontend/             # Next.js 15 App Router monitoring dashboard & landing page
├── docs/                 # Production runbook & operations guide
├── docker-compose.yml    # Multi-service local deployment (API, worker, Postgres, Redis)
└── Dockerfile            # Non-root multi-stage production container build
```
</details>

---

## 📄 License
This project is open-source under the [MIT License](LICENSE).
