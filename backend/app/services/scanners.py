"""Static QA checks and security scanning executed by the worker.

These checks never execute generated code: they parse/compile only. Executing generated tests
requires an isolated sandbox worker (see docs/ARCHITECTURE.md) and is reported as not executed
when no sandbox is configured.
"""
from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

SECRET_RULES = [
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}"), "critical"),
    ("github-token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}"), "critical"),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "critical"),
    ("generic-api-key", re.compile(r"(?i)(api[_-]?key|secret|token)\s*[:=]\s*['\"][A-Za-z0-9_\-]{24,}['\"]"), "high"),
    ("hardcoded-password", re.compile(r"(?i)password\s*[:=]\s*['\"](?!\$\{|<|changeme|example|your|\*{3})[^'\"]{6,}['\"]"), "high"),
    ("stripe-live-key", re.compile(r"sk_live_[0-9a-zA-Z]{20,}"), "critical"),
]

SAST_RULES = [
    ("py-eval", re.compile(r"\beval\s*\("), "high", (".py",), "Use of eval() on dynamic input"),
    ("py-exec", re.compile(r"\bexec\s*\("), "high", (".py",), "Use of exec()"),
    ("py-shell-true", re.compile(r"subprocess\.\w+\(.*shell\s*=\s*True"), "high", (".py",), "subprocess with shell=True"),
    ("py-pickle", re.compile(r"pickle\.loads?\("), "medium", (".py",), "Unpickling untrusted data"),
    # The SQL keyword and the interpolation must sit in the same string literal (a callback after a constant query
    # such as query('SELECT NOW()', (err) => {...}) is not concatenation).
    ("sql-concat", re.compile(r"(?i)(execute|query)\s*\(\s*(f['\"][^'\"\n]*\b(select|insert|update|delete)\b[^'\"\n]*\{|"
                              r"`[^`]*\b(select|insert|update|delete)\b[^`]*\$\{|"
                              r"['\"`][^'\"`\n]*\b(select|insert|update|delete)\b[^'\"`\n]*['\"`]\s*(\+|%\s*[\w(]))"), "high",
     (".py", ".js", ".ts", ".php", ".java"), "Possible SQL built by string concatenation"),
    # a mobile or browser app ships to every user, so a server-side secret referenced there is exposed
    ("client-side-secret", re.compile(r"(?i)\b[A-Z0-9_]*(API_SECRET|SECRET_KEY|CLIENT_SECRET|JWT_SECRET|SERVICE_ACCOUNT)\b"),
     "high", (".dart", ".jsx", ".tsx", ".swift", ".kt"), "Server-side secret referenced in client app code; mint "
     "short-lived tokens on the backend instead"),
    ("js-eval", re.compile(r"\beval\s*\(|new Function\s*\("), "high", (".js", ".ts", ".tsx", ".jsx"), "Dynamic code evaluation"),
    ("react-dangerous-html", re.compile(r"dangerouslySetInnerHTML"), "medium", (".tsx", ".jsx"), "Raw HTML injection point"),
    ("jwt-none", re.compile(r"(?i)algorithms?\s*=\s*\[?['\"]none['\"]"), "critical", (".py", ".js", ".ts"), "JWT 'none' algorithm"),
    ("tls-verify-off", re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false"), "high",
     (".py", ".js", ".ts"), "TLS verification disabled"),
    ("cors-wildcard-credentials", re.compile(r"allow_origins\s*=\s*\[\s*['\"]\*['\"]\s*\].*allow_credentials\s*=\s*True", re.S),
     "medium", (".py",), "Wildcard CORS with credentials"),
    ("debug-enabled", re.compile(r"(?i)\bDEBUG\s*=\s*True\b"), "low", (".py",), "Debug mode enabled"),
]


# Deployment config (compose, Kubernetes, CI, Dockerfiles, .env) that sets a secret to a literal value instead of
# ${VAR} substitution or a secret store reference.
_CONFIG_SECRET = re.compile(r"""^\s*-?\s*["']?[A-Z0-9_]*(SECRET|PASSWORD|PASSWD|TOKEN|API_KEY|PRIVATE_KEY)[A-Z0-9_]*["']?\s*[:=]\s*"""
                            r"""["']?(?!\$\{|\$\(|\$[A-Z_]|<|changeme|change-me|example|your|secretKeyRef|\s*$)"""
                            r"""[^\s'"#]{6,}""")


def _is_deploy_config(path: str) -> bool:
    p = path.lower()
    name = p.rsplit("/", 1)[-1]
    return p.endswith((".yml", ".yaml")) or name in (".env", "dockerfile") or name.startswith("dockerfile.")


def secret_scan(files: dict[str, str]) -> list[dict]:
    out = []
    for path, content in files.items():
        if path.endswith((".example", ".sample", ".md")):
            continue
        if _is_deploy_config(path) and not _is_test_path(path):
            for i, line in enumerate(content.splitlines(), 1):
                if _CONFIG_SECRET.search(line):
                    out.append({"scanner": "secrets", "rule": "config-secret-value", "severity": "high", "file": path,
                                "line": i, "message": "A secret is set to a literal value in deployment config; use "
                                                      "${VAR:?VAR is required} from an untracked .env or the platform's "
                                                      "secret store"})
        for i, line in enumerate(content.splitlines(), 1):
            for rule, pat, sev in SECRET_RULES:
                if pat.search(line):
                    msg = f"Potential secret ({rule})"
                    if rule in ("hardcoded-password", "generic-api-key") and _is_test_path(path):
                        # a made-up password for a throwaway test user is test data, not a credential; real key
                        # formats (AWS, GitHub, Stripe, private keys) stay critical everywhere
                        sev, msg = "low", f"Test data that looks like a credential ({rule}); keep it fake"
                    out.append({"scanner": "secrets", "rule": rule, "severity": sev, "file": path, "line": i,
                                "message": msg})
    return out


def sast_scan(files: dict[str, str]) -> list[dict]:
    out = []
    for path, content in files.items():
        for rule, pat, sev, exts, msg in SAST_RULES:
            if not path.endswith(exts):
                continue
            for i, line in enumerate(content.splitlines(), 1):
                if pat.search(line):
                    out.append({"scanner": "sast", "rule": rule, "severity": sev, "file": path, "line": i, "message": msg})
    return out


def dependency_review(files: dict[str, str]) -> list[dict]:
    """Flag unpinned dependencies (supply-chain hygiene)."""
    out = []
    req = files.get("requirements.txt") or files.get("backend/requirements.txt") or ""
    for i, line in enumerate(req.splitlines(), 1):
        s = line.strip()
        if s and not s.startswith(("#", "-")) and "==" not in s:
            out.append({"scanner": "dependencies", "rule": "unpinned-python-dependency", "severity": "low",
                        "file": "requirements.txt", "line": i, "message": f"Unpinned dependency: {s}"})
    for name in [p for p in files if p.endswith("package.json")]:
        try:
            pkg = json.loads(files[name])
        except json.JSONDecodeError:
            continue
        for section in ("dependencies", "devDependencies"):
            for dep, ver in (pkg.get(section) or {}).items():
                if isinstance(ver, str) and ver in ("*", "latest", ""):
                    out.append({"scanner": "dependencies", "rule": "unpinned-npm-dependency", "severity": "low",
                                "file": name, "line": 0, "message": f"Unpinned dependency: {dep}@{ver}"})
    return out


_ESM = re.compile(r"^\s*(import\s[^(]|import\s*\{|export\s)", re.M)
_JSX = re.compile(r"(return\s*\(?\s*<[A-Za-z>]|=>\s*\(?\s*<[A-Za-z>]|<\/[A-Za-z][\w.]*>|<[A-Z][\w.]*(\s[^<>]*)?\/>)")


def _node_error(stderr: str) -> str:
    """The useful part of node --check output: the error and its line, not the trailing 'Node.js vX' banner."""
    lines = [ln for ln in stderr.strip().splitlines() if ln.strip()]
    err = next((ln.strip() for ln in lines if re.match(r"\s*\w*Error\b", ln)), lines[-1] if lines else "Syntax error")
    m = re.search(r":(\d+)\s*$", lines[0]) if lines else None
    return f"line {m.group(1)}: {err}" if m else err


def static_checks(files: dict[str, str], timeout: int = 60) -> dict:
    """Syntax validation without execution. Returns a test-run style report."""
    results = []
    node = shutil.which("node")
    with tempfile.TemporaryDirectory(prefix="asf-qa-") as tmp:
        for path, content in files.items():
            if content.startswith("[truncated"):
                continue
            ext = Path(path).suffix.lower()
            status, detail = "skipped", ""
            if ext == ".py":
                try:
                    ast.parse(content, filename=path)
                    status = "passed"
                except SyntaxError as e:
                    status, detail = "failed", f"SyntaxError line {e.lineno}: {e.msg}"
            elif ext == ".json":
                try:
                    json.loads(content)
                    status = "passed"
                except json.JSONDecodeError as e:
                    status, detail = "failed", f"Invalid JSON: {e.msg} (line {e.lineno})"
            elif ext in (".js", ".mjs", ".cjs") and node:
                if ext == ".js" and _JSX.search(content):
                    results.append({"file": path, "status": "skipped",
                                    "detail": "JSX needs the app's build step; not checked offline"})
                    continue
                # ES module syntax in a .js file is valid for bundlers and "type": "module" packages; check it as a module
                if ext == ".js" and _ESM.search(content):
                    ext = ".mjs"
                f = Path(tmp) / ("c" + ext)
                f.write_text(content, encoding="utf-8")
                try:
                    r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, timeout=timeout)
                    status = "passed" if r.returncode == 0 else "failed"
                    detail = _node_error(r.stderr) if r.returncode else ""
                except subprocess.TimeoutExpired:
                    status, detail = "failed", "Syntax check timed out"
            elif ext in (".yml", ".yaml", ".toml", ".ts", ".tsx", ".jsx", ".html", ".css", ".md", ".sql", ".txt", ".env",
                         ".example", ".dockerfile", ""):
                status, detail = "skipped", "No offline validator for this file type"
            results.append({"file": path, "status": status, "detail": detail})
    passed = sum(r["status"] == "passed" for r in results)
    failed = sum(r["status"] == "failed" for r in results)
    skipped = sum(r["status"] == "skipped" for r in results)
    return {"kind": "static", "passed": passed, "failed": failed, "skipped": skipped, "results": results,
            "note": "Syntax/structure validation only. Generated tests are not executed without an isolated sandbox worker."}


# Wording that marks unfinished or simulated behaviour in shipped source code. Governance: never present mock data as
# production data, so this is a high finding the review step sends back for correction.
_PLACEHOLDER = re.compile(
    r"(in a real (implementation|app|application)|for now,? we('ll| will)? (simulate|mock|fake|hard-?code)|"
    r"\bsimulat(e|es|ed|ing) (the )?(connection|response|call|login|payment|upload|api|data)|"
    r"\b(mock|fake|dummy) (data|participants?|users?|response|results?)\b|TODO: implement|not implemented yet|"
    r"placeholder (implementation|logic|data))", re.I)
_SOURCE_EXT = (".py", ".js", ".jsx", ".ts", ".tsx", ".dart", ".kt", ".swift", ".java", ".go", ".rb", ".php", ".cs")


def _is_test_path(path: str) -> bool:
    p = "/" + path.lower()
    return any(x in p for x in ("/test/", "/tests/", "/__tests__/", "/spec/", "/fixtures/", "/mocks/", "/seeds/")) or \
        any(p.endswith(x) for x in ("_test.dart", ".test.js", ".test.ts", ".spec.js", ".spec.ts", "_test.py", "_test.go"))


def placeholder_scan(files: dict[str, str]) -> list[dict]:
    """Shipped source code that simulates or stubs what the requirement asks for (one finding per file)."""
    out = []
    for path, content in files.items():
        if not path.endswith(_SOURCE_EXT) or _is_test_path(path):
            continue
        for n, line in enumerate(content.splitlines(), 1):
            if _PLACEHOLDER.search(line):
                out.append({"severity": "high", "file": path, "line": n,
                            "message": f"Simulated or unfinished behaviour at line {n} ('{line.strip()[:120]}'). "
                                       "Replace it with the real implementation using the configured services; when a "
                                       "service is not configured, show that clearly instead of fake data."})
                break
    return out
