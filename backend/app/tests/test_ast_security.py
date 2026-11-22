import pytest
from backend.app.services.ast_reviewer import ASTSecurityLinter

def test_ast_linter_safe_code():
    safe_code = """
def calculate_metrics(items: list[int]) -> int:
    total = sum(items)
    return total * 2

class UserProfile:
    def __init__(self, username: str):
        self.username = username
"""
    report = ASTSecurityLinter.analyze_code(safe_code, filename="safe_module.py")
    assert report.is_safe is True
    assert report.risk_score == 0
    assert report.total_findings == 0
    assert "PASS: SAFE" in report.generate_markdown_summary()

def test_ast_linter_dangerous_exec():
    unsafe_code = """
def dynamic_eval(payload: str):
    return eval(payload)

def dynamic_exec(script: str):
    exec(script)
"""
    report = ASTSecurityLinter.analyze_code(unsafe_code, filename="unsafe_exec.py")
    assert report.is_safe is False
    assert report.risk_score >= 40
    rule_ids = [f.rule_id for f in report.findings]
    assert "AST_SEC_001_DANGEROUS_EXEC" in rule_ids
    assert any(f.severity == "CRITICAL" for f in report.findings)

def test_ast_linter_shell_command_injection():
    unsafe_code = """
import os
import subprocess

def run_user_cmd(cmd: str):
    os.system(cmd)
    subprocess.Popen(f"ls {cmd}", shell=True)
"""
    report = ASTSecurityLinter.analyze_code(unsafe_code, filename="cmd_inject.py")
    assert report.is_safe is False
    rule_ids = [f.rule_id for f in report.findings]
    assert "AST_SEC_002_COMMAND_INJECTION" in rule_ids
    assert len([f for f in report.findings if f.rule_id == "AST_SEC_002_COMMAND_INJECTION"]) >= 2

def test_ast_linter_sql_injection():
    unsafe_code = """
def query_user(cursor, user_id: str):
    cursor.execute(f"SELECT * FROM users WHERE id = '{user_id}'")
"""
    report = ASTSecurityLinter.analyze_code(unsafe_code, filename="db_query.py")
    assert report.is_safe is False
    rule_ids = [f.rule_id for f in report.findings]
    assert "AST_SEC_003_SQL_INJECTION" in rule_ids
    assert any(f.severity == "HIGH" for f in report.findings)

def test_ast_linter_insecure_deserialization():
    unsafe_code = """
import pickle

def unpack_data(raw_bytes: bytes):
    return pickle.loads(raw_bytes)
"""
    report = ASTSecurityLinter.analyze_code(unsafe_code, filename="pickle_test.py")
    assert report.is_safe is False
    rule_ids = [f.rule_id for f in report.findings]
    assert "AST_SEC_004_INSECURE_DESERIALIZATION" in rule_ids

def test_ast_linter_hardcoded_secrets():
    unsafe_code = """
GITHUB_TOKEN = "ghp_1234567890abcdefghijklmnopqrstuv"
AWS_KEY = "AKIA1234567890ABCDEF"
"""
    report = ASTSecurityLinter.analyze_code(unsafe_code, filename="credentials.py")
    assert report.is_safe is False
    rule_ids = [f.rule_id for f in report.findings]
    assert "AST_SEC_005_HARDCODED_SECRET" in rule_ids

def test_ast_linter_insecure_tempfile_and_wildcard():
    code = """
import tempfile
from math import *

def make_scratch():
    path = tempfile.mktemp()
    return path
"""
    report = ASTSecurityLinter.analyze_code(code, filename="temp_test.py")
    rule_ids = [f.rule_id for f in report.findings]
    assert "AST_SEC_006_INSECURE_TEMPFILE" in rule_ids
    assert "AST_SEC_007_WILDCARD_IMPORT" in rule_ids

def test_ast_linter_syntax_error_handling():
    invalid_syntax = "def broken_code( : invalid"
    report = ASTSecurityLinter.analyze_code(invalid_syntax, filename="broken.py")
    assert report.is_safe is False
    assert report.parse_error is not None
    assert "AST_SYNTAX_ERROR" in [f.rule_id for f in report.findings]

def test_ast_linter_git_unified_diff_safe():
    git_diff = """diff --git a/backend/app/utils/calc.py b/backend/app/utils/calc.py
index 1234567..89abcdef 100644
--- a/backend/app/utils/calc.py
+++ b/backend/app/utils/calc.py
@@ -10,4 +10,6 @@ def compute_total(values: list[float]) -> float:
     subtotal = sum(values)
-    return subtotal
+    tax = subtotal * 0.05
+    return subtotal + tax
"""
    report = ASTSecurityLinter.analyze_code(git_diff, filename="PR_42.py")
    assert report.is_safe is True
    assert report.risk_score == 0
    assert report.total_findings == 0
    assert report.parse_error is None

def test_ast_linter_git_unified_diff_vulnerable():
    git_diff = """diff --git a/backend/app/handler.py b/backend/app/handler.py
index abcdef1..0123456 100644
--- a/backend/app/handler.py
+++ b/backend/app/handler.py
@@ -15,3 +15,6 @@ def handle_event(payload: dict):
     action = payload.get("action")
+    user_code = payload.get("code")
+    eval(user_code)
+    return True
"""
    report = ASTSecurityLinter.analyze_code(git_diff, filename="PR_99.py")
    assert report.is_safe is False
    assert report.risk_score >= 40
    rule_ids = [f.rule_id for f in report.findings]
    assert "AST_SEC_001_DANGEROUS_EXEC" in rule_ids

@pytest.mark.asyncio
async def test_github_client_rate_limit_backoff():
    """Verifies that GitHubClient handles 429 rate limit with backoff and retries."""
    from unittest.mock import patch, AsyncMock
    import httpx
    from backend.app.services.github_client import GitHubClient

    resp_429 = httpx.Response(status_code=429, headers={"Retry-After": "0.01"}, text="rate limited")
    resp_200 = httpx.Response(status_code=200, json=[{"id": 1, "name": "repo1"}])

    with patch("httpx.AsyncClient.request", side_effect=[resp_429, resp_200]) as mock_req, \
         patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        res = await GitHubClient.list_user_repos("token123")
        assert res == [{"id": 1, "name": "repo1"}]
        assert mock_req.call_count == 2
        mock_sleep.assert_called_once_with(0.01)

@pytest.mark.asyncio
async def test_github_client_diff_truncation_logged(caplog):
    """Verifies that truncated PR diffs trigger a warning log."""
    from unittest.mock import patch
    import httpx
    from backend.app.services.github_client import GitHubClient
    import logging

    large_diff = "diff --git a/file.py b/file.py\n" + ("+ line\n" * 100) + "warning: diff suppressed, diff too large"
    resp_truncated = httpx.Response(status_code=200, text=large_diff)

    with patch("httpx.AsyncClient.request", return_value=resp_truncated):
        with caplog.at_level(logging.WARNING):
            diff = await GitHubClient.fetch_pull_request_diff("token", "owner", "repo", 42)
            assert "diff too large" in diff
            assert any("truncated by GitHub" in record.message for record in caplog.records)

def test_ast_pipeline_full_file_linting_mapped_to_diff_lines():
    """
    Verifies that full file contents are analyzed with AST and findings are mapped
    to only changed line numbers, ignoring unmodified lines.
    """
    from backend.app.services.ast_reviewer import parse_changed_line_numbers

    full_file_content = """# Full valid python module
import os

def calculate(x):
    return x * 2

def dangerous_function(user_input):
    eval(user_input)

def safe_finish():
    return True
"""
    # Diff hunk that only touches line 5 (calculate change), not line 8 (where eval is)
    safe_patch = """@@ -4,3 +4,3 @@
 def calculate(x):
-    return x * 2
+    return x * 4
"""
    changed_lines = parse_changed_line_numbers(safe_patch)
    assert 5 in changed_lines
    assert 8 not in changed_lines

    # Analyze full valid file
    full_report = ASTSecurityLinter.analyze_code(full_file_content, filename="module.py")
    assert full_report.total_findings > 0  # Finds eval at line 8
    assert any(f.line == 8 for f in full_report.findings)

    # Filter findings to changed lines in PR
    pr_report = full_report.filter_to_changed_lines(changed_lines)
    # The vulnerability at line 8 was NOT in the PR's changed lines!
    assert pr_report.is_safe is True
    assert pr_report.total_findings == 0

    # Diff hunk that modifies line 8 (adding eval)
    vuln_patch = """@@ -7,3 +7,4 @@
 def dangerous_function(user_input):
+    eval(user_input)
"""
    vuln_changed = parse_changed_line_numbers(vuln_patch)
    assert 8 in vuln_changed
    pr_vuln_report = full_report.filter_to_changed_lines(vuln_changed)
    assert pr_vuln_report.is_safe is False
    assert pr_vuln_report.total_findings == 1
    assert pr_vuln_report.findings[0].line == 8
