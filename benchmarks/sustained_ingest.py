#!/usr/bin/env python3
"""
Sustained Webhook Ingest Benchmark for Darkrai.

Measures sustained-rate throughput, p50/p95/p99 latency, and error rates for
the Darkrai webhook ingestion pipeline (HMAC verification -> DB insert -> queue dispatch).

Usage:
    # Against running server (e.g., Docker Compose PostgreSQL):
    python benchmarks/sustained_ingest.py --target-url http://localhost:8000/api/v1/webhooks/github --rates 50 100 200 --duration 30

    # In-process ASGI test against current database setting:
    python benchmarks/sustained_ingest.py --in-process --rates 50 100 --duration 10
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import platform
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx


def get_system_hardware_info() -> Dict[str, str]:
    """Collects host hardware, OS, and runtime environment specifications."""
    info = {
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": platform.python_version(),
        "cpu": platform.processor() or "Unknown CPU",
        "cpu_count": str(os.cpu_count() or 1),
    }

    # Extract macOS CPU branding if on Darwin
    if platform.system() == "Darwin":
        try:
            res = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                info["cpu"] = res.stdout.strip()
        except Exception:
            pass

    return info


def check_docker_postgres_status() -> Tuple[bool, str]:
    """Checks whether Docker daemon and PostgreSQL container are reachable."""
    try:
        res = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return False, "Docker daemon is not running."
        
        ps_res = subprocess.run(
            ["docker", "compose", "ps", "--services", "--filter", "status=running"],
            capture_output=True,
            text=True,
            check=False,
        )
        running_services = ps_res.stdout.split()
        if "postgres" not in running_services:
            return False, "Docker is running, but 'postgres' container is not active."
        return True, "Docker PostgreSQL is active."
    except FileNotFoundError:
        return False, "Docker binary not found on host."
    except Exception as e:
        return False, f"Docker check failed: {str(e)}"


def compute_hmac_signature(secret: str, raw_body: bytes) -> str:
    """Computes standard GitHub sha256 HMAC signature."""
    mac = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256)
    return f"sha256={mac.hexdigest()}"


async def worker_sender(
    client: httpx.AsyncClient,
    target_url: str,
    secret: str,
    repo_name: str,
    queue: asyncio.Queue,
    results: List[Tuple[float, int, bool]],
):
    """Pulls task tickets from queue and executes individual HTTP POST requests."""
    while True:
        task = await queue.get()
        if task is None:
            queue.task_done()
            break

        delivery_id = str(uuid.uuid4())
        payload = {
            "action": "opened",
            "issue": {
                "number": 100,
                "title": "Sustained ingest benchmark load test issue",
                "body": "Automated benchmarking request",
            },
            "repository": {
                "full_name": repo_name,
            },
        }
        body = json.dumps(payload).encode("utf-8")
        signature = compute_hmac_signature(secret, body)

        headers = {
            "Content-Type": "application/json",
            "X-GitHub-Event": "issues",
            "X-GitHub-Delivery": delivery_id,
            "X-Hub-Signature-256": signature,
        }

        t_start = time.perf_counter()
        is_success = False
        status_code = 0
        try:
            resp = await client.post(target_url, content=body, headers=headers)
            status_code = resp.status_code
            is_success = status_code in (200, 202)
        except Exception:
            status_code = 599
            is_success = False
        t_latency = (time.perf_counter() - t_start) * 1000.0  # ms

        results.append((t_latency, status_code, is_success))
        queue.task_done()


def calculate_percentiles(latencies: List[float]) -> Dict[str, float]:
    """Calculates p50, p90, p95, p99, and max from latency measurements."""
    if not latencies:
        return {"p50": 0.0, "p90": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    sorted_lat = sorted(latencies)
    n = len(sorted_lat)

    def percentile(p: float) -> float:
        idx = int(round(p * (n - 1)))
        return sorted_lat[min(max(idx, 0), n - 1)]

    return {
        "p50": round(percentile(0.50), 2),
        "p90": round(percentile(0.90), 2),
        "p95": round(percentile(0.95), 2),
        "p99": round(percentile(0.99), 2),
        "max": round(sorted_lat[-1], 2),
    }


async def run_sustained_stage(
    target_url: str,
    target_rate: int,
    duration_secs: int,
    secret: str,
    repo_name: str,
    concurrency_pool: int = 50,
    in_process_app: Optional[object] = None,
) -> Dict[str, object]:
    """
    Executes a sustained rate benchmark for the specified duration and rate.
    Uses token pacing to dispatch requests at target_rate req/s.
    """
    queue: asyncio.Queue = asyncio.Queue()
    results: List[Tuple[float, int, bool]] = []

    if in_process_app:
        transport = httpx.ASGITransport(app=in_process_app)
        client = httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=30.0)
    else:
        client = httpx.AsyncClient(timeout=30.0)

    workers = [
        asyncio.create_task(
            worker_sender(client, target_url, secret, repo_name, queue, results)
        )
        for _ in range(concurrency_pool)
    ]

    total_requests_to_schedule = target_rate * duration_secs
    interval = 1.0 / float(target_rate)

    bench_start = time.perf_counter()
    for _ in range(total_requests_to_schedule):
        await queue.put(True)
        await asyncio.sleep(interval)

    # Wait for queue to drain
    await queue.join()

    # Stop workers
    for _ in range(concurrency_pool):
        await queue.put(None)
    await asyncio.gather(*workers)
    await client.aclose()

    total_time = time.perf_counter() - bench_start
    latencies = [r[0] for r in results]
    success_count = sum(1 for r in results if r[2])
    error_count = len(results) - success_count
    error_rate_pct = (error_count / len(results) * 100.0) if results else 0.0
    actual_rps = len(results) / total_time if total_time > 0 else 0.0

    percentiles = calculate_percentiles(latencies)

    return {
        "target_rate_rps": target_rate,
        "duration_s": duration_secs,
        "total_requests": len(results),
        "successful_requests": success_count,
        "failed_requests": error_count,
        "error_rate_pct": round(error_rate_pct, 2),
        "actual_throughput_rps": round(actual_rps, 2),
        "latencies_ms": percentiles,
    }


async def ensure_repo_seeded(repo_full_name: str) -> None:
    """Ensures repository exists in active database so benchmark webhooks are accepted."""
    try:
        from backend.app.db.session import async_session_maker
        from backend.app.models.user import User
        from backend.app.models.repository import Repository
        from backend.app.services.encryption import encrypt_token
        from sqlalchemy import select

        async with async_session_maker() as session:
            existing = (await session.execute(
                select(Repository).where(Repository.full_name == repo_full_name, Repository.is_active == True)
            )).scalar_one_or_none()
            if not existing:
                owner, name = repo_full_name.split("/", 1) if "/" in repo_full_name else ("benchowner", repo_full_name)
                user = User(
                    github_user_id=888899,
                    github_username=owner,
                    github_access_token_encrypted=encrypt_token("ghp_bench_placeholder_token")
                )
                session.add(user)
                await session.flush()
                repo = Repository(
                    user_id=user.id,
                    github_repo_id=999988,
                    name=name,
                    owner=owner,
                    full_name=repo_full_name,
                    is_active=True
                )
                session.add(repo)
                await session.commit()
    except Exception:
        # Non-fatal if connecting across networks
        pass


async def main_async():
    parser = argparse.ArgumentParser(description="Darkrai Sustained Ingest Benchmark")
    parser.add_argument(
        "--target-url",
        default="http://localhost:8000/api/v1/webhooks/github",
        help="Target webhook endpoint URL",
    )
    parser.add_argument(
        "--secret",
        default=None,
        help="Global webhook secret for HMAC signing (defaults to settings.GITHUB_WEBHOOK_SECRET from .env)",
    )
    parser.add_argument(
        "--repo",
        default="testowner/testrepo",
        help="Repository full_name matching a registered repository",
    )
    parser.add_argument(
        "--rates",
        nargs="+",
        type=int,
        default=[50, 100, 200],
        help="List of sustained request rates to test (e.g. 50 100 200)",
    )
    parser.add_argument(
        "--duration",
        type=int,
        default=30,
        help="Duration in seconds per rate stage",
    )
    parser.add_argument(
        "--in-process",
        action="store_true",
        help="Run against in-process ASGI app instead of external HTTP URL",
    )
    args = parser.parse_args()

    hw_info = get_system_hardware_info()
    docker_ok, docker_msg = check_docker_postgres_status()

    # Determine database engine
    from backend.app.core.config import settings

    db_engine = "PostgreSQL" if "postgres" in settings.DATABASE_URL else "SQLite"

    print("=" * 72)
    print("DARKRAI SUSTAINED INGESTION BENCHMARK")
    print("=" * 72)
    print(f"Hardware:    {hw_info['cpu']} ({hw_info['cpu_count']} logical cores)")
    print(f"OS:          {hw_info['os']}")
    print(f"Python:      {hw_info['python']}")
    print(f"Database:    {db_engine} ({settings.DATABASE_URL.split('@')[-1] if '@' in settings.DATABASE_URL else settings.DATABASE_URL})")
    print(f"Target URL:  {args.target_url if not args.in_process else 'In-Process ASGI FastAPI'}")
    print(f"Docker state:{docker_msg}")
    print("=" * 72)

    if not docker_ok and not args.in_process:
        print("\n[!] DOCKER POSTGRESQL NOT RUNNING:")
        print("    " + docker_msg)
        print("    Live sustained numbers against PostgreSQL are UNVERIFIED.")
        print("    To verify against production-equivalent PostgreSQL + Redis, run:")
        print("        docker compose up -d")
        print("        python benchmarks/sustained_ingest.py --target-url http://localhost:8000/api/v1/webhooks/github")
        print("    (You may pass --in-process to benchmark against the active local database configuration)\n")
        sys.exit(0)

    app_instance = None
    if args.in_process:
        from backend.app.main import app
        app_instance = app

    active_secret = args.secret or os.environ.get("GITHUB_WEBHOOK_SECRET") or settings.GITHUB_WEBHOOK_SECRET
    await ensure_repo_seeded(args.repo)

    stage_results = []
    for rate in args.rates:
        print(f"\n--> Running sustained stage: {rate} req/s for {args.duration}s ...")
        res = await run_sustained_stage(
            target_url=args.target_url,
            target_rate=rate,
            duration_secs=args.duration,
            secret=active_secret,
            repo_name=args.repo,
            concurrency_pool=max(50, rate // 2),
            in_process_app=app_instance,
        )
        stage_results.append(res)
        lat = res["latencies_ms"]
        print(f"    Completed: {res['total_requests']} reqs | Actual: {res['actual_throughput_rps']} rps | Errors: {res['error_rate_pct']}%")
        print(f"    Latency: p50={lat['p50']}ms | p90={lat['p90']}ms | p95={lat['p95']}ms | p99={lat['p99']}ms | max={lat['max']}ms")

    print("\n" + "=" * 72)
    print("SUMMARY RESULTS TABLE")
    print("=" * 72)
    print(f"{'Target (rps)':<12} | {'Actual (rps)':<12} | {'Errors (%)':<10} | {'p50 (ms)':<9} | {'p95 (ms)':<9} | {'p99 (ms)':<9}")
    print("-" * 72)
    for r in stage_results:
        lat = r["latencies_ms"]
        print(f"{r['target_rate_rps']:<12} | {r['actual_throughput_rps']:<12} | {r['error_rate_pct']:<10} | {lat['p50']:<9} | {lat['p95']:<9} | {lat['p99']:<9}")
    print("=" * 72)


if __name__ == "__main__":
    asyncio.run(main_async())
