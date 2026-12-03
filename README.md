# Darkrai

[![CI](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

A durable GitHub webhook processor and Python AST security linter for engineering teams automating PR security checks, issue triage, and Slack alerts.

## Demo

[Live Console (Vercel)](https://darkrai17.vercel.app/) — the landing page requires a configured backend (`BACKEND_URL`) for GitHub OAuth sign-in, or open `/dashboard?demo=1` (or set `NEXT_PUBLIC_DEMO_MODE=true`) for an explicit **read-only demo mode** using mock telemetry with all write actions disabled.

![Darkrai Observability Command Center](Demo/dashboard-overview.png)
![Darkrai Automation Rules](Demo/automation-rules.png)

## Key Features

- **Catch Python security issues on every PR**: Inspects full changed `.py` files via AST parsing (exec/eval, shell injection, SQL injection, unsafe deserialization, hardcoded secrets, insecure tempfiles, wildcard imports) and maps findings to modified lines without flagging benign method calls like `.eval()`.
- **Keep webhooks durable under crashes and spikes**: Verifies HMAC-SHA256 signatures on raw bytes, deduplicates delivery IDs, persists events to PostgreSQL before queuing, and recovers stranded jobs via worker lease heartbeats and a dead-letter queue.
- **Automate issue and PR triage without duplicate noise**: Runs configurable simple and compound (`all`/`any`, `regex_match`, `gt`/`lt`, `in_list`, `ast_risk`) rules to apply GitHub labels, post comments, run AST/AI PR reviews, and send Slack notifications with idempotency markers.
- **Monitor queue health in real time**: Track live webhook streams (bridged across containers via Redis Pub/Sub), queue depth, retries, and tenant-scoped DLQ replays from the web console.

## Tech Stack

Python 3.12 · FastAPI · PostgreSQL · Redis · SQLAlchemy · Alembic · Next.js 15 · TypeScript · Vitest · Docker

## Quick Start (Fresh Clone)

**Prerequisites**: Docker Desktop (recommended) or Python 3.12 (`.python-version`) + Node.js >= 20 (`.nvmrc`).

### Option A: Docker Compose (macOS, Linux, Windows)

```bash
git clone https://github.com/Spidey173/Darkrai.git && cd Darkrai
cp .env.example .env
# Generate and set SECRET_KEY, ENCRYPTION_KEY, and GITHUB_WEBHOOK_SECRET in .env
docker compose up -d
```

API runs on `http://localhost:8000` (Swagger UI at `http://localhost:8000/docs`).
Docker Compose runs a one-shot `migrate` service (`alembic upgrade head`) before starting `api` and standalone `worker` services.

### Option B: Local Development & Tests

```bash
# 1. Backend virtual environment & pinned dependencies
python3 -m venv .venv
source .venv/bin/activate                  # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.lock
pip install --no-deps -e .
pytest -c pytest.ini -v                    # run the backend test suite

# 2. Frontend console (http://localhost:3000)
cd frontend
cp .env.example .env.local                 # optional: set BACKEND_URL or NEXT_PUBLIC_DEMO_MODE
npm ci
npm run typecheck && npm run lint && npm test && npm run build
npm run dev
```

| Variable | Purpose | Default / Notes |
| :--- | :--- | :--- |
| `GITHUB_WEBHOOK_SECRET` | Verifies `X-Hub-Signature-256` on incoming webhooks and registers GitHub repo hooks | Required in production (min 16 chars) |
| `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` | GitHub OAuth sign-in and repo management | Required for UI login |
| `SECRET_KEY` / `ENCRYPTION_KEY` | JWT signing (min 32 chars) and Fernet token encryption | Required in production; dev fallbacks rejected in prod |
| `DATABASE_URL` / `REDIS_URL` | PostgreSQL and Redis connection strings | Pre-configured in `docker-compose.yml` |
| `RUN_EMBEDDED_WORKER` | Enables in-process worker inside API lifespan | `false` (keep `false` when running standalone `worker`) |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` | Optional LLM-assisted PR review summaries (via `httpx` REST) | Optional; falls back to AST heuristic engine |
| `BACKEND_URL` | Backend URL used by Next.js `/api/*` rewrites | `http://localhost:8000` |

## Architecture

```mermaid
flowchart LR
    GH[GitHub Webhooks] -->|Signed POST| API[FastAPI API]
    API -->|Persist & Deduplicate| PG[(PostgreSQL)]
    API -->|Enqueue| RD[(Redis Queue + DLQ)]
    RD -->|Consume + Lease| WK[Worker Service]
    WK -->|AST Lint + Actions| GH
    WK -->|Live Stream| UI[Next.js Console]
```

FastAPI validates signatures and commits events to PostgreSQL before pushing to Redis, while the standalone worker (`backend.app.worker`) claims leases, runs the AST linter and rule actions, and streams updates to the Next.js console.

- API Reference: `http://localhost:8000/docs` (Swagger UI)
- Deep Dive & Limitations: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Production Runbook: [docs/OPERATIONS.md](docs/OPERATIONS.md)
- AST Linter vs. Bandit Evaluation: [docs/EVALUATION.md](docs/EVALUATION.md)
