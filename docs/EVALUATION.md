# AST Linter Security Evaluation: Real-World Repositories vs. Synthetic Benchmarks

## Executive Summary & Methodology Disclosure

Earlier evaluation runs were measured on a **30-snippet synthetic micro-benchmark suite authored by the project maintainers**. Synthetic benchmarks are useful for unit testing AST node visitors against edge cases (e.g., distinguishing bare `eval()` from dataframe `.eval()`), but they inherently overfit and **do not reflect real-world repository precision**.

To provide an empirical, honest evaluation, we evaluated **Darkrai's `ASTSecurityLinter`** and **`Bandit` (v1.8.x)** across 4 widely used production open-source Python repositories (108 total source files, excluding test directories and virtual environments):
1. **`bottlepy/bottle`** (micro-framework, 2 core files)
2. **`encode/starlette`** (ASGI framework, 49 source files)
3. **`pallets/flask`** (WSGI web framework, 35 source files)
4. **`psf/requests`** (HTTP library, 22 source files)

---

## 1. Darkrai Findings Breakdown Across 108 Production Files

Across all 108 source files, Darkrai's `ASTSecurityLinter` flagged **6 findings**:

### Findings by Rule:
- **`AST_SEC_004_INSECURE_DESERIALIZATION`** (`pickle.loads()`): **2 findings**
  - `bottle.py:1184` — `dst = pickle.loads(base64.b64decode(msg))`
  - `bottle.py:2980` — `return pickle.loads(base64.b64decode(msg))`
- **`AST_SEC_001_DANGEROUS_EXEC`** (Dynamic `eval()` / `exec()`): **4 findings**
  - `bottle.py:3762` — `eval('%s.%s' % (module, target), namespace)` (Inside Bottle's `load(target)` app-loading helper)
  - `bottle.py:4153` — `exec(self.co, env)` (SimpleTemplate engine compiler execution)
  - `src/flask/config.py:209` — `exec(compile(config_file.read(), filename, "exec"), d.__dict__)` (Flask config file loader)
  - `src/flask/cli.py:1022` — `eval(compile(f.read(), startup, "exec"), ctx)` (Flask interactive shell startup execution)

Zero findings were triggered in `encode/starlette` or `psf/requests`.

---

## 2. Qualitative Classification of Darkrai Findings

| # | Location | Rule | Snippet | Classification | Context & Notes |
| :- | :--- | :--- | :--- | :---: | :--- |
| 1 | `bottle.py:1184` | `AST_SEC_004` | `pickle.loads(base64.b64decode(msg))` | **Real Risk Pattern** | Unsafe deserialization in signed cookie parsing. If cookie secret is weak or leaked, permits arbitrary code execution. |
| 2 | `bottle.py:2980` | `AST_SEC_004` | `pickle.loads(base64.b64decode(msg))` | **Real Risk Pattern** | Unsafe deserialization in session parsing. |
| 3 | `bottle.py:3762` | `AST_SEC_001` | `eval('%s.%s' % (module, target), namespace)` | **Intentional Framework Feature** | App-loading CLI helper (`load(target)`) resolving callable entrypoints from string specifications. |
| 4 | `bottle.py:4153` | `AST_SEC_001` | `exec(self.co, env)` | **Intentional Framework Feature** | SimpleTemplate engine executing compiled template bytecode. |
| 5 | `flask/config.py:209` | `AST_SEC_001` | `exec(compile(config_file.read(), ...))` | **Intentional Framework Feature** | Configuration file loader; by-design behavior in Flask. |
| 6 | `flask/cli.py:1022` | `AST_SEC_001` | `eval(compile(f.read(), startup, ...))` | **Intentional Framework Feature** | Interactive shell startup script execution. |

### Classification Summary:
- **Real-World Triage**: **2 of the 6 findings represent real risk patterns** (unsafe `pickle.loads` deserialization on cookie/session data), while **4 are intentional framework architecture features** (dynamic `eval`/`exec` in template engines, configuration file loaders, and CLI app-loading helpers).
- **Syntactic Filtering**: The AST visitor correctly avoids false alarms on method invocations (such as `.eval()`) and constant literals. However, like any static pattern matcher, distinguishing intentional framework internals from exploitable user vulnerabilities requires developer review or inter-procedural taint analysis.
- **Recall on Real-World Code**: **Not measured**. Because no ground-truth catalog of unpatched security vulnerabilities exists for these mature production libraries, absolute recall cannot be quantified.

---

## 3. Comparison with Bandit on Overlapping Rules (Recall Proxy)

To evaluate recall against an established tool without ground-truth labels, we compared Bandit's findings against Darkrai's across the same 108 files on their **overlapping rule categories**:
- **Dynamic code execution**: Bandit `B102` (`exec_used`), `B307` (`eval_blacklist`) vs. Darkrai `AST_SEC_001`
- **Unsafe deserialization**: Bandit `B301` (`pickle_blacklist`) vs. Darkrai `AST_SEC_004`
- **Shell / Command injection**: Bandit `B602` (`shell_equals_true`), `B603` (`subprocess_without_shell`), `B605` (`shell_call`) vs. Darkrai `AST_SEC_002`
- **SQL injection**: Bandit `B608` (`sql_expression`) vs. Darkrai `AST_SEC_003`

### Overlapping Results Breakdown:

| Rule Category | Bandit Findings (Rules) | Darkrai Findings (Rules) | Comparison & Omissions |
| :--- | :--- | :--- | :--- |
| **Deserialization** | 2 (`bottle.py:1184`, `2980` - B301) | 2 (`bottle.py:1184`, `2980` - AST_SEC_004) | **Exact match (100% agreement)** on `pickle.loads`. |
| **Dynamic Exec / Eval** | 4 (`bottle.py:3762`, `4153`, `flask/config.py:209`, `flask/cli.py:1022` - B102, B307) | 4 (`bottle.py:3762`, `4153`, `flask/config.py:209`, `flask/cli.py:1022` - AST_SEC_001) | **Exact match (100% agreement)** on dynamic `eval()`/`exec()`. |
| **Subprocess / Shell** | 1 (`bottle.py:3825` - B603) | 0 (AST_SEC_002) | **Bandit flagged an item Darkrai ignored**. In `bottle.py:3825`, `subprocess.Popen(args, env=environ)` is called with an argument list and `shell=False`. Bandit flags this under B603 (advisory for any subprocess call), whereas Darkrai intentionally scopes `AST_SEC_002` to `shell=True` or dynamic string execution (`os.system`). |
| **SQL Injection** | 0 (B608) | 0 (AST_SEC_003) | **Exact match (0 found)**. None of the 4 codebases contain raw SQL strings in source files. |

Across the overlapping security categories, Darkrai captured all 6 unsafe deserialization and dynamic execution calls identified by Bandit, while deliberately omitting advisory warnings on safe array-based subprocess calls.
