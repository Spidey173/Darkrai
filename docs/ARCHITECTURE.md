# Architecture, AST Rules, and Known Limitations

This document covers Darkrai's internal pipeline, Python AST security rules, benchmark observations, and known limitations. For production runbooks, see [OPERATIONS.md](OPERATIONS.md); for open-source evaluation results against Bandit, see [EVALUATION.md](EVALUATION.md).

## 1. Webhook Ingest, Worker Separation & Queue Pipeline

- **Raw-Byte HMAC Verification**: `X-Hub-Signature-256` is verified on raw request bytes against `settings.GITHUB_WEBHOOK_SECRET` before JSON parsing or database queries. Repository webhook registration (`POST /api/v1/repos/{id}/enable`) uses the exact same global `GITHUB_WEBHOOK_SECRET`.
- **API / Worker Separation & Cross-Process Event Streaming**: The API process (`backend.app.main`) does not start an embedded background worker unless `RUN_EMBEDDED_WORKER=true` is explicitly configured (default `false`). Production deployments run the dedicated `worker` service (`python -m backend.app.worker`) to prevent duplicate event processing. `EventStreamBroker` bridges standalone workers and API instances over Redis Pub/Sub (`darkrai:stream:events`) using per-instance origin IDs to prevent duplicate delivery (preserving embedded-worker mode and the dashboard's 8-second polling fallback if Redis is unavailable).
- **Alembic Migration Authority & PostgreSQL CI**: In production (`APP_ENV=production`), `Base.metadata.create_all` is disabled; schema updates are applied once via the `migrate` service (`alembic upgrade head`) before API and worker instances start. CI runs fast SQLite unit tests plus a dedicated PostgreSQL 16 integration job (`TEST_DATABASE_URL`) exercising `SELECT ... FOR UPDATE SKIP LOCKED`, Alembic migrations, transactions, and JSON persistence.
- **Concurrent Ingest Deduplication**: `X-GitHub-Delivery` IDs have a unique database constraint; duplicate deliveries catch `IntegrityError` and return HTTP `200` (`deduplicated`).
- **Backpressure & Backlog Drain**: When Redis queue depth reaches `MAX_QUEUE_DEPTH` (default `10000`), events are still persisted to PostgreSQL as `pending` (`queue_backend="db_backpressure"`) and drained by the recovery scanner in batches of `RECOVERY_SCAN_BATCH_SIZE` (default `100`) every 15 seconds.
- **Lease Heartbeats & Tenant-Scoped DLQ Replay**: Active workers renew `lease_expires_at` periodically. Crashed worker leases are reclaimed by `recover_stranded_events()`. Events failing after `MAX_EVENT_RETRIES` (default `3`) route to the dead-letter queue (`darkrai:queue:dlq`), replayable via `POST /api/v1/dashboard/dlq/replay` strictly scoped to the authenticated user's owned repositories and validated against UUID schemas.
- **Outbound Slack SSRF Protection & Strict Rule Schemas**: Slack webhook URLs are restricted to HTTPS on `hooks.slack.com` matching `/services/T.../B.../<token>`, verified to resolve exclusively to public IPs, and dispatched with `follow_redirects=False`. Automation rules validate `event_type` (`issues`, `pull_request`), condition operators, and the 6 supported action types (`add_label`, `create_comment`, `send_slack`, `ast_security_scan`, `ai_pr_review`, `auto_label_semantic`).
- **AI PR Review Integration**: Gemini and OpenAI PR reviews are invoked over `httpx` REST APIs (passing API keys in headers rather than query strings) with observable `fallback_reason` reporting whenever falling back to the deterministic AST heuristic engine.

## 2. Python AST Security Linter

Instead of running `ast.parse()` on incomplete unified diff hunks, Darkrai fetches full `.py` files from the GitHub Contents API at the PR head SHA, parses the full AST, and filters findings to changed line numbers:

- `AST_SEC_001_DANGEROUS_EXEC`: Bare `eval()` / `exec()` with dynamic arguments (ignores method calls like `model.eval()` and constant literals).
- `AST_SEC_002_COMMAND_INJECTION`: `os.system()`, `os.popen()`, and `subprocess` calls with `shell=True`.
- `AST_SEC_003_SQL_INJECTION`: Dynamic SQL strings (f-strings, `%`, `.format()`, `+`) passed to `execute()`, `executemany()`, or `raw()`, with one-hop local variable tracking.
- `AST_SEC_004_INSECURE_DESERIALIZATION`: `pickle.loads()` and `yaml.load()` without `SafeLoader`.
- `AST_SEC_005_HARDCODED_SECRET`: High-entropy secrets assigned to sensitive variable names or matching token patterns.
- `AST_SEC_006_INSECURE_TEMPFILE`: Deprecated `tempfile.mktemp()`.
- `AST_SEC_007_WILDCARD_IMPORT`: `from module import *`.

## 3. Known Limitations

1. **No inter-procedural taint tracking**: Uses scope-local one-hop variable tracking; does not track aliasing (`e = eval; e(x)`) or cross-function data flow.
2. **No per-repository event ordering**: Shared Redis queue (`BRPOP`) provides at-least-once execution without strict per-repo FIFO ordering.
3. **Global webhook secret (V2 enhancement)**: Currently uses a single canonical `GITHUB_WEBHOOK_SECRET` so raw-byte HMAC verification completes before `json.loads()` or database lookups (mitigating unauthenticated parser/DB DoS). Supporting per-repository secret rotation via the existing `Repository.webhook_secret_encrypted` column is planned for V2 using a repository-scoped ingress URL (`/api/v1/webhooks/github/{repo_id}`), preserving pre-parse raw-byte signature verification.
4. **Python only**: Non-Python files are skipped by the AST linter.
5. **Non-atomic GitHub action idempotency**: Comment/label deduplication uses list-then-post checks with `<!-- darkrai-idempotency:{hash} -->` markers; concurrent redeliveries can still race.
6. **Single-machine benchmark scope**: `benchmarks/sustained_ingest.py` measured ~95 req/s sustained (p50 10 ms, p95 20 ms, p99 63 ms, 0% errors) and saturated at 179 req/s on a 200 req/s target on a single API container and M1 laptop.
