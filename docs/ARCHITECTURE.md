# Architecture, AST Rules, and Known Limitations

This document covers Darkrai's internal pipeline, Python AST security rules, benchmark observations, and known limitations. For production runbooks, see [OPERATIONS.md](OPERATIONS.md); for open-source evaluation results against Bandit, see [EVALUATION.md](EVALUATION.md).

## 1. Webhook Ingest & Queue Pipeline

- **Raw-Byte HMAC Verification**: `X-Hub-Signature-256` is verified on raw request bytes before JSON parsing or database queries.
- **Concurrent Ingest Deduplication**: `X-GitHub-Delivery` IDs have a unique database constraint; duplicate deliveries catch `IntegrityError` and return HTTP `200` (`deduplicated`).
- **Backpressure & Backlog Drain**: When Redis queue depth reaches `MAX_QUEUE_DEPTH` (default `10000`), events are still persisted to PostgreSQL as `pending` (`queue_backend="db_backpressure"`) and drained by the recovery scanner in batches of `RECOVERY_SCAN_BATCH_SIZE` (default `100`) every 15 seconds.
- **Lease Heartbeats & DLQ**: Active workers renew `lease_expires_at` every 10 seconds. Crashed worker leases are reclaimed by `recover_stranded_events()`. Events failing after `MAX_EVENT_RETRIES` (default `3`) with exponential backoff and jitter move to the dead-letter queue (`darkrai:queue:dlq`), replayable via `POST /api/v1/dashboard/dlq/replay`.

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
3. **Global webhook secret**: Uses a single `GITHUB_WEBHOOK_SECRET` rather than per-repository secrets.
4. **Python only**: Non-Python files are skipped by the AST linter.
5. **Non-atomic GitHub action idempotency**: Comment/label deduplication uses list-then-post checks with `<!-- darkrai-idempotency:{hash} -->` markers; concurrent redeliveries can still race.
6. **Single-machine benchmark scope**: `benchmarks/sustained_ingest.py` measured ~95 req/s sustained (p50 10 ms, p95 20 ms, p99 63 ms, 0% errors) and saturated at 179 req/s on a 200 req/s target on a single API container and M1 laptop.

