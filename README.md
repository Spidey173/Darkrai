# Darkrai

[![CI](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Darkrai/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

A durable GitHub webhook processor and Python AST security linter for engineering teams automating PR security checks, issue triage, and Slack alerts.

## Demo

[Live Console (Vercel)](https://darkrai17.vercel.app/) *(runs in offline demo mode unless pointed at a self-hosted backend via `BACKEND_URL`)*

![Darkrai Observability Command Center](Demo/dashboard-overview.png)
![Darkrai Automation Rules](Demo/automation-rules.png)

## Key Features

- **Catch Python security issues on every PR**: Inspects full changed `.py` files via AST parsing (exec/eval, shell injection, SQL injection, unsafe deserialization, hardcoded secrets, insecure tempfiles, wildcard imports) and maps findings to modified lines without flagging benign method calls like `.eval()`.
- **Keep webhooks durable under crashes and spikes**: Verifies HMAC-SHA256 signatures on raw bytes, deduplicates delivery IDs, persists events to PostgreSQL before queuing, and recovers stranded jobs via worker lease heartbeats and a dead-letter queue.
- **Automate issue and PR triage without duplicate noise**: Runs configurable keyword rules to apply GitHub labels, post comments, and send Slack notifications with idempotency markers.
- **Monitor queue health in real time**: Track live webhook streams, queue depth, retries, and DLQ replays from the web console.

## Tech Stack

Python 3.12 · FastAPI · PostgreSQL · Redis · SQLAlchemy · Alembic · Next.js 15 · TypeScript · Vitest · Docker

## Quick Start

```bash
git clone https://github.com/Spidey173/Darkrai.git && cd Darkrai
cp .env.example .env
# Set strong SECRET_KEY, ENCRYPTION_KEY, and GITHUB_WEBHOOK_SECRET in .env before starting Docker Compose
docker compose up -d
cd frontend && npm install && npm run dev   # optional: web console on :3000
pytest -c pytest.ini -v                     # optional: run 89 backend tests
cd frontend && npm test                     # optional: run 16 frontend tests
```

API runs on `http://localhost:8000` (Swagger UI at `http://localhost:8000/docs`).
Docker Compose runs a one-shot `migrate` service (`alembic upgrade head`) before starting `api` and standalone `worker` services.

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
