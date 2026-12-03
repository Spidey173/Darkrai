#!/usr/bin/env python3
"""
Runs ASTSecurityLinter and Bandit across real-world Python repositories.
Collects findings, breaks them down by category, and outputs summary statistics.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

# Add repo root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.services.ast_reviewer import ASTSecurityLinter


DEFAULT_REPOS_DIR = Path(
    os.environ.get("EVAL_REPOS_DIR", str(Path(tempfile.gettempdir()) / "eval_repos"))
)
DEFAULT_OUTPUT_FILE = Path(
    os.environ.get(
        "EVAL_OUTPUT_FILE",
        str(Path(tempfile.gettempdir()) / "real_world_eval_results.json"),
    )
)

REPO_SPECS = [
    ("bottlepy/bottle", "bottle"),
    ("encode/starlette", "starlette"),
    ("pallets/flask", "flask"),
    ("psf/requests", "requests"),
]


def find_python_files(repo_path: str) -> List[str]:
    """Finds all .py files in a repo path, ignoring git/virtualenvs/caches."""
    py_files = []
    for root, dirs, files in os.walk(repo_path):
        # Skip hidden or test caches
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("venv", ".venv", "tests", "test", "__pycache__", "build", "dist")]
        for f in files:
            if f.endswith(".py"):
                py_files.append(os.path.join(root, f))
    return py_files


def run_darkrai_linter(py_files: List[str], base_dir: str) -> List[Dict[str, Any]]:
    """Runs Darkrai's ASTSecurityLinter over a list of python files."""
    all_findings = []
    for path in py_files:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                code = f.read()
            rel_path = os.path.relpath(path, base_dir)
            report = ASTSecurityLinter.analyze_code(code, filename=rel_path)
            for f in report.findings:
                all_findings.append({
                    "tool": "darkrai",
                    "file": rel_path,
                    "line": f.line,
                    "rule": f.rule_id,
                    "category": f.rule_id,
                    "severity": f.severity,
                    "message": f.message,
                    "code_snippet": f.snippet,
                })
        except Exception as e:
            print(f"Darkrai error parsing {path}: {e}")
    return all_findings


def run_bandit(repo_dir: str) -> List[Dict[str, Any]]:
    """Runs Bandit across repo directory and parses JSON output."""
    try:
        # Exclude tests directory
        cmd = ["bandit", "-r", repo_dir, "-x", f"{repo_dir}/tests,{repo_dir}/test", "-f", "json", "-q"]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        data = json.loads(res.stdout) if res.stdout.strip() else {}
        results = data.get("results", [])
        findings = []
        for r in results:
            findings.append({
                "tool": "bandit",
                "file": os.path.relpath(r.get("filename", ""), repo_dir),
                "line": r.get("line_number"),
                "rule": r.get("test_id"),
                "category": r.get("test_name"),
                "severity": r.get("issue_severity"),
                "message": r.get("issue_text"),
                "code_snippet": r.get("code", "").strip(),
            })
        return findings
    except Exception as e:
        print(f"Bandit run error for {repo_dir}: {e}")
        return []


def main():
    parser = argparse.ArgumentParser(
        description="Run Darkrai ASTSecurityLinter and Bandit across open-source Python repositories."
    )
    parser.add_argument(
        "--repos-dir",
        type=Path,
        default=DEFAULT_REPOS_DIR,
        help="Directory containing cloned evaluation repositories (default: <temp>/eval_repos or EVAL_REPOS_DIR).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_FILE,
        help="Output JSON summary path (default: <temp>/real_world_eval_results.json or EVAL_OUTPUT_FILE).",
    )
    args = parser.parse_args()

    print("=" * 80)
    print("RUNNING REAL-WORLD AST EVALUATION")
    print("=" * 80)

    summary = {
        "repos": {},
        "darkrai_totals": {},
        "bandit_totals": {},
        "all_darkrai_findings": [],
        "all_bandit_findings": [],
    }

    for repo_name, repo_subdir in REPO_SPECS:
        repo_path = str(args.repos_dir / repo_subdir)
        if not os.path.isdir(repo_path):
            print(f"Skipping {repo_name} (not found at {repo_path})")
            continue

        py_files = find_python_files(repo_path)
        print(f"\nAnalyzing {repo_name} ({len(py_files)} source .py files)...")

        darkrai_findings = run_darkrai_linter(py_files, repo_path)
        bandit_findings = run_bandit(repo_path)

        print(f"  -> Darkrai findings: {len(darkrai_findings)}")
        print(f"  -> Bandit findings:  {len(bandit_findings)}")

        # Count by category
        darkrai_by_rule = {}
        for f in darkrai_findings:
            darkrai_by_rule[f["rule"]] = darkrai_by_rule.get(f["rule"], 0) + 1
            summary["darkrai_totals"][f["rule"]] = summary["darkrai_totals"].get(f["rule"], 0) + 1

        bandit_by_rule = {}
        for f in bandit_findings:
            key = f"{f['rule']} ({f['category']})"
            bandit_by_rule[key] = bandit_by_rule.get(key, 0) + 1
            summary["bandit_totals"][key] = summary["bandit_totals"].get(key, 0) + 1

        summary["repos"][repo_name] = {
            "source_files": len(py_files),
            "darkrai_count": len(darkrai_findings),
            "darkrai_by_rule": darkrai_by_rule,
            "bandit_count": len(bandit_findings),
            "bandit_by_rule": bandit_by_rule,
        }

        for f in darkrai_findings:
            f["repo"] = repo_name
            summary["all_darkrai_findings"].append(f)
        for f in bandit_findings:
            f["repo"] = repo_name
            summary["all_bandit_findings"].append(f)

    # Save findings for inspection
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"\nResults written to {args.output}")

    print("\n" + "=" * 80)
    print("TOTAL FINDINGS SUMMARY")
    print("=" * 80)
    print(f"Darkrai Total Findings: {len(summary['all_darkrai_findings'])}")
    for r, count in sorted(summary["darkrai_totals"].items(), key=lambda x: -x[1]):
        print(f"  - {r}: {count}")

    print(f"\nBandit Total Findings: {len(summary['all_bandit_findings'])}")
    for r, count in sorted(summary["bandit_totals"].items(), key=lambda x: -x[1]):
        print(f"  - {r}: {count}")


if __name__ == "__main__":
    main()
