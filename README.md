# ⚡ Darkrai — Signed-webhook pipeline for GitHub PRs, with a Python AST security linter

[![CI Pipeline](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/Pytest-65%20Tests%20Passing-brightgreen?style=flat-square&logo=pytest)](backend/app/tests/)
[![Coverage](https://img.shields.io/badge/Coverage-73%25-brightgreen?style=flat-square)](backend/app/tests/)
[![Backend](https://img.shields.io/badge/Backend-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](backend/)
[![Frontend](https://img.shields.io/badge/Frontend-Next.js%2015-black?style=flat-square&logo=next.js&logoColor=white)](frontend/)
[![Queue](https://img.shields.io/badge/Queue-Redis%20%2B%20DLQ-DC382D?style=flat-square&logo=redis&logoColor=white)](backend/app/services/queue.py)
[![License](https://img.shields.io/badge/License-MIT-lightgrey?style=flat-square)](LICENSE)

🔗 **[Live Demo Console (Vercel)](https://darkrai17.vercel.app/)** | 📦 **[GitHub Repository](https://github.com/Spidey173/Darkrai)**

---

## ⚡ At a Glance

| | |
| :--- | :--- |
| **What it is** | A GitHub webhook service that stores each event, processes it through a Redis-backed worker queue (retries + dead-letter queue), and runs a Python AST security linter on the files changed in a pull request. |
| **Problem it targets** | Regex-based checkers flag harmless code (like PyTorch `model.eval()`) and miss simple multi-line SQL patterns. Naive webhook handlers also lose events when a worker crashes or GitHub retries a delivery. |
| **Key design choices** | HMAC-SHA256 is checked on the raw request bytes before any JSON parsing or DB access. Delivery IDs are deduplicated with a unique constraint. Events are written to the database before being queued, so a failed Redis push or a crashed worker is recovered by a lease-based scanner. Above a configurable queue depth (`MAX_QUEUE_DEPTH`), events are still stored but skip the live queue. |
| **Delivery semantics** | At-least-once. No per-repository ordering. GitHub comments and labels are made idempotent via deterministic HTML comment markers (`<!-- darkrai-idempotency:{hash} -->`) and label presence checks; other actions have no deduplication guards. Because list-then-post is not atomic, two concurrent redeliveries can still race and double-post. |
| **AST linter** | 7 rules (eval/exec, shell injection, SQL injection, unsafe deserialization, hardcoded secrets, insecure tempfiles, wildcard imports) with one-hop variable tracking. No taint analysis, Python only. Zero false positives on a 30-snippet author-written set; on 4 open-source repos it reported 6 findings (2 unsafe deserializations, 4 dynamic eval/exec framework internals; all 6 matched the targeted AST patterns, with 0 false positives on methods or constants). Recall on real code is not measured. Details in [`docs/EVALUATION.md`](docs/EVALUATION.md). |
| **Measured performance** | Raw HMAC check: ~2 µs (function-level only). ~95 req/s sustained: p50 10 ms / p95 20 ms / p99 63 ms, 0% errors. At a 200 req/s target it saturated (179 req/s achieved, p95 1.2 s, p99 2.1 s, max 5.2 s). Single API container, load generator on the same M1 laptop, so not a production capacity number. |
| **Tests** | 65 passing, 73% coverage. Includes an automated subprocess `SIGKILL` test verifying lease reclamation by `recover_stranded_events()` (tested on SQLite in test harness, looped 10x with 0 failures) and concurrent duplicate-delivery handling. |
| **Scope** | The Vercel console is a demo and shows "Demo / Offline" unless pointed at a running backend. Docker images build; full-stack compose run: **VERIFIED** (FastAPI, Redis, PostgreSQL, Worker all running healthy). |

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

- **HMAC Verification**: Requests are verified on raw request byte buffers before `json.loads` or database queries, avoiding JSON parsing overhead and DB hits on unauthenticated traffic.
- **Concurrent Ingest Deduplication**: Delivery IDs are constrained uniquely in the database. Concurrent duplicate deliveries catch database `IntegrityError` and return HTTP 200 `deduplicated` without raising 500 errors.
- **Backpressure & Backlog Drain**: If the Redis queue depth reaches `MAX_QUEUE_DEPTH` (default: 10,000), webhook ingestion still persists the event to PostgreSQL with status `pending`, but skips the live Redis push (`queue_backend="db_backpressure"`). The recovery scanner drains these events in batches of 100 (configurable via `RECOVERY_SCAN_BATCH_SIZE`) every 15 seconds (~400 events/min per worker). A backlog of 10,000 shed events takes ~25 minutes to drain under a single worker.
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

# 4. Run multi-service production stack with Docker Compose
docker compose up -d

# 5. Run sustained webhook ingest benchmark
python3 benchmarks/sustained_ingest.py --target-url http://localhost:8000/api/v1/webhooks/github --rates 50 100 200 --duration 30
```
*Open [http://localhost:8000](http://localhost:8000) or navigate the dashboard at [http://localhost:3000](http://localhost:3000).*

---

## ⚠️ Known Limitations

1. **No Inter-Procedural Taint Tracking**: The AST linter uses syntax tree inspection with scope-local one-hop variable tracking (e.g. `q = "SELECT ... " + id; cur.execute(q)`). It does not perform whole-program symbolic execution, pointer aliasing analysis (`e = eval; e(x)`), or dynamic runtime tracing.
2. **No Per-Repository Event Ordering**: Events are pushed onto a shared Redis queue and processed concurrently across worker pools via `BRPOP`. Darkrai guarantees at-least-once execution, but does not enforce FIFO event ordering per repository or PR.
3. **Global Webhook Secret**: Ingestion uses a single shared secret (`GITHUB_WEBHOOK_SECRET`) for all connected repositories rather than resolving per-repo secrets before authentication.
4. **Python Language Scope Only**: The AST security linter specifically inspects Python source files (`.py`). Non-Python diffs and assets are skipped by the AST analysis engine.
5. **Console Separation**: The deployed Next.js console on Vercel serves as an interface demonstration and requires configuring `NEXT_PUBLIC_API_URL` to receive live telemetry from an operational self-hosted backend.
6. **Recovery Scanner Backlog Drain Rate**: When the live Redis queue sheds load due to backpressure, the recovery scanner drains pending database events in batches of 100 (configurable via `RECOVERY_SCAN_BATCH_SIZE`) every 15 seconds (~400 events/min per worker instance). A backlog of 10,000 shed events takes ~25 minutes to drain under a single worker unless multiple worker instances or a larger batch size are configured.
7. **Non-Atomic Action Idempotency**: GitHub comment and label deduplication uses a list-then-post check with idempotency markers (`<!-- darkrai-idempotency:{hash} -->`). Because GitHub's API does not support conditional atomic creation, two concurrent redeliveries of the same event can race in the window between checking existing comments and posting a new comment, potentially resulting in duplicate comments.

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

For a complete breakdown of real-world evaluations across open-source repositories (`bottle`, `starlette`, `flask`, `requests`), see **[`docs/EVALUATION.md`](docs/EVALUATION.md)**.
</details>

<details>
<summary><strong>2. Durable Event Persistence & Lease Recovery</strong></summary>

- **At-Least-Once Delivery**: Webhook events are committed to `webhook_events` with status `pending` before enqueuing to Redis.
- **Worker Lease Heartbeats**: While an event is processing, a background task renews `lease_expires_at` every 10 seconds.
- **Lease Recovery Scanner**: If a worker crashes midway through a task (`SIGKILL`), the recovery scanner discovers expired leases (`WHERE status = 'processing' AND lease_expires_at < NOW()`) and safely re-enqueues the event. Tested via automated subprocess `SIGKILL` integration test (`test_worker_crash_sigkill_reclaimed_by_recovery_scanner`), verified across 10 consecutive loop runs with 0 failures.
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
