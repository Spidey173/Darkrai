# AST Linter Security Evaluation: Real-World Repositories vs. Synthetic Benchmarks

## Executive Summary & Methodology Disclosure

Earlier evaluation runs (such as the 100% precision / 95.65% F1 score mentioned in initial documentation) were measured on a **24-snippet synthetic micro-benchmark suite authored by the project maintainers**. Synthetic benchmarks are useful for unit testing AST node visitors against edge cases (e.g., distinguishing bare `eval()` from dataframe `.eval()`), but they inherently overfit and **do not reflect real-world repository precision**.

To provide an empirical, honest evaluation, we evaluated **Darkrai's `ASTSecurityLinter`** and the industry-standard **`Bandit` (v1.8.x)** against 4 widely used production open-source Python repositories (108 total source files, excluding test directories and virtual environments):
1. **`bottlepy/bottle`** (micro-framework, 2 core files)
2. **`encode/starlette`** (ASGI framework, 49 source files)
3. **`pallets/flask`** (WSGI web framework, 35 source files)
4. **`psf/requests`** (HTTP library, 22 source files)

---

## 1. Quantitative Findings Breakdown

### Aggregate Findings Across 108 Production Files

| Tool | Total Findings | High-Severity AST Patterns | Noise / Low-Severity Alerts (`assert`, imports) |
| :--- | :---: | :---: | :---: |
| **Darkrai `ASTSecurityLinter`** | **6** | **6** (100%) | **0** (0%) |
| **Bandit** | **206** | **9** (4.4%) | **197** (95.6%) |

### Findings by Category & Rule

#### Darkrai `ASTSecurityLinter` (6 findings total):
- `AST_SEC_001_DANGEROUS_EXEC` (Dynamic `eval()` / `exec()`): **4**
  - `bottle.py:3762` — `eval('%s.%s' % (module, target), namespace)`
  - `bottle.py:4153` — `exec(self.co, env)` (SimpleTemplate engine execution)
  - `src/flask/config.py:209` — `exec(compile(config_file.read(), filename, "exec"), d.__dict__)`
  - `src/flask/cli.py:1022` — `eval(compile(f.read(), startup, "exec"), ctx)`
- `AST_SEC_004_INSECURE_DESERIALIZATION` (`pickle.loads()`): **2**
  - `bottle.py:1184` — `dst = pickle.loads(base64.b64decode(msg))`
  - `bottle.py:2980` — `return pickle.loads(base64.b64decode(msg))`

#### Bandit (206 findings total):
- `B101` (`assert_used`): **179** (86.9% of all Bandit findings)
- `B110` (`try_except_pass`): **3**
- `B105` (`hardcoded_password_string`): **3**
- `B301` (`pickle_blacklist`): **2**
- `B307` (`eval_blacklist`): **2**
- `B102` (`exec_used`): **2**
- `B324` (`hashlib_sha1`): **2**
- `B412` (`CGIHandler_blacklist`): **2**
- `B702` (`use_of_mako_templates`): **2**
- `B106` (`hardcoded_password_funcarg`): **2**
- `B403` (`import_pickle_blacklist`): **1**
- `B404` (`import_subprocess_blacklist`): **1**
- `B603` (`subprocess_without_shell_equals_true`): **1**
- `B701` (`jinja2_autoescape_false`): **1**
- `B108` (`hardcoded_tmp_directory`): **1**
- `B107` (`hardcoded_password_default`): **1**
- `B704` (`markupsafe_markup_xss`): **1**

---

## 2. Qualitative Manual Sample Classification (20 Findings per Tool)

### Darkrai (All 6 Findings Classified)

| # | Location | Rule | Snippet | Classification | Notes |
| :- | :--- | :--- | :--- | :---: | :--- |
| 1 | `bottle.py:1184` | `AST_SEC_004` | `pickle.loads(base64.b64decode(msg))` | **True Positive** | Unsafe deserialization in signed cookie parsing (historical CVE-2014-6440 pattern). |
| 2 | `bottle.py:2980` | `AST_SEC_004` | `pickle.loads(base64.b64decode(msg))` | **True Positive** | Unsafe deserialization in auth/session handling. |
| 3 | `bottle.py:3762` | `AST_SEC_001` | `eval('%s.%s' % (module, target), namespace)` | **True Positive** | Dynamic code execution on string interpolation. |
| 4 | `bottle.py:4153` | `AST_SEC_001` | `exec(self.co, env)` | **Context-Dependent** | Template compiler execution; legitimate framework feature, but high-risk API. |
| 5 | `flask/config.py:209` | `AST_SEC_001` | `exec(compile(config_file.read(), ...))` | **Context-Dependent** | Config file loader; by-design behavior in Flask, flags execution of untrusted config. |
| 6 | `flask/cli.py:1022` | `AST_SEC_001` | `eval(compile(f.read(), startup, ...))` | **Context-Dependent** | Shell startup script execution; intentional user-directed feature. |

- **AST Rule Precision** (Did it match the targeted dangerous construct without syntactic false positives?): **100% (6 / 6)**.
- **Actionable Flaw Precision** (Real security vulnerabilities requiring immediate code patching): **~33% - 50%** (2 critical deserialization vectors; 4 intentional framework internals).

---

### Bandit (20 Sample Findings Classified)

| # | Location | Rule | Snippet | Classification | Notes |
| :- | :--- | :--- | :--- | :---: | :--- |
| 1 | `bottle.py:94` | `B403` | `import pickle` | **False Positive / Noise** | Simply importing standard library `pickle` is not a vulnerability. |
| 2 | `bottle.py:1184` | `B301` | `pickle.loads(...)` | **True Positive** | High-severity unsafe deserialization. |
| 3 | `bottle.py:1639` | `B101` | `assert issubclass(cls, ...)` | **False Positive / Noise** | Internal class invariant assertion, not an auth bypass. |
| 4 | `bottle.py:2108` | `B110` | `except Exception: pass` | **False Positive / Noise** | Harmless type coercion fallback. |
| 5 | `bottle.py:2538` | `B110` | `except Exception: pass` | **False Positive / Noise** | Cleanup close fallback. |
| 6 | `bottle.py:2803` | `B324` | `hashlib.sha1(...)` | **False Positive** | HTTP ETag header generation; not used for password or signature security. |
| 7 | `bottle.py:2980` | `B301` | `pickle.loads(...)` | **True Positive** | Unsafe deserialization in session parsing. |
| 8 | `bottle.py:3387` | `B412` | `from wsgiref.handlers import CGIHandler` | **False Positive / Noise** | Standard library CGI module import. |
| 9 | `bottle.py:3393` | `B412` | `CGIHandler().run(...)` | **False Positive / Noise** | Standard CGI invocation adapter. |
| 10 | `bottle.py:3762` | `B307` | `eval(...)` | **True Positive** | Dynamic string `eval()`. |
| 11 | `bottle.py:3811` | `B404` | `import subprocess` | **False Positive / Noise** | Subprocess module import. |
| 12 | `bottle.py:3825` | `B603` | `subprocess.Popen(args, env=environ)` | **Context-Dependent** | Bottle reloader child process. |
| 13 | `bottle.py:4032` | `B702` | `Template(...)` (Mako) | **False Positive** | Mako template adapter instantiation. |
| 14 | `bottle.py:4034` | `B702` | `Template(...)` (Mako) | **False Positive** | Mako template file loader adapter. |
| 15 | `bottle.py:4070` | `B701` | `Environment(loader=...)` | **True Positive / Advisory** | Jinja2 environment created without explicit `autoescape=True`. |
| 16 | `bottle.py:4153` | `B102` | `exec(self.co, env)` | **True Positive** | Dynamic code object execution. |
| 17 | `starlette/benchmarks:...:95` | `B101` | `assert messages[0]["type"]...` | **False Positive / Noise** | Benchmark response assertion. |
| 18 | `starlette/benchmarks:...:96` | `B101` | `assert messages[0]["status"]...` | **False Positive / Noise** | Benchmark response assertion. |
| 19 | `starlette/benchmarks:...:99` | `B101` | `assert headers["content-length"]...` | **False Positive / Noise** | Benchmark response assertion. |
| 20 | `starlette/benchmarks:...:102` | `B101` | `assert messages[1:] == [...]` | **False Positive / Noise** | Benchmark response assertion. |

- **Bandit Sample Precision**: **25% (5 / 20)**.
- **Bandit Signal-to-Noise Ratio**: Over **86%** of findings across all repositories were `assert_used` (B101), which causes high alert fatigue in CI/CD environments.

---

## 3. Conclusions & Real-World Trade-Offs

1. **Precision vs. Recall Scope**:
   - Darkrai intentionally limits its rules to high-confidence dangerous patterns (`eval`/`exec`, shell command injection, SQL injection with string concatenation, unsafe pickle/yaml deserialization, high-entropy secrets, insecure tempfiles).
   - This keeps alert volume low (6 findings across 108 files) with **0% alert noise from standard assertions or standard library imports**.
2. **Framework Internals vs. User Code**:
   - In mature web frameworks (`flask`, `bottle`), dynamic code evaluation (`exec`/`eval`) is occasionally used deliberately (e.g., config loaders, template compilation). A pure AST linter cannot know intent without inter-procedural taint analysis.
3. **Caveat on Benchmark Claims**:
   - "100% precision / 95% F1" claims must only be quoted with the explicit caveat that they reflect a synthetic unit-test suite.
   - On real-world codebases, Darkrai achieves high syntactic precision (avoiding method `.eval()` and constant literals) and zero alert spam, but like all static pattern linters, requires developer review to distinguish intentional framework features from user vulnerabilities.
