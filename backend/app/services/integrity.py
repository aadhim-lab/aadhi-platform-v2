"""App integrity checks: deterministic checks that a generated app can actually run and that its parts fit together.

Syntax checks pass code that can never work. These checks catch the mistakes that made generated apps fail in real
use, each with a concrete instruction so the correction step can fix it:

  server_files     a server that imports files that do not exist, or names that those files do not export
  server_packages  a server with no package.json, or that uses packages package.json does not list
  api_contract     the app calls API paths that no server route answers
  argument_order   a call passes values to the wrong parameters (for example the first name as the email)
  compile_time_env Dart String.fromEnvironment outside a const context (release builds then use the default)
  localhost        a hard-coded localhost address in app code that will run on phones or in browsers
  sample_data      hard-coded sample people or records shown as if they were real
  email_pattern    an email check that rejects ordinary addresses
  screen_share     Android screen sharing without the media-projection foreground service (Android closes the app)

Every finding is {"check", "severity", "file", "line", "message"}. Nothing is executed.
"""
from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass

NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants", "crypto", "dgram",
    "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2", "https", "inspector", "module", "net",
    "os", "path", "perf_hooks", "process", "punycode", "querystring", "readline", "repl", "stream", "string_decoder",
    "sys", "timers", "tls", "trace_events", "tty", "url", "util", "v8", "vm", "wasi", "worker_threads", "zlib", "test",
}
SERVER_PACKAGES = {"express", "fastify", "koa", "@nestjs/core", "@hapi/hapi", "hapi", "restify", "socket.io"}
JS_EXT = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts")
FRONTEND_EXT = (".jsx", ".tsx", ".vue", ".svelte")
RESOLVE_EXT = ("", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", "/index.js", "/index.ts", "/index.mjs")
TEST_DIRS = ("/test/", "/tests/", "/__tests__/", "/spec/", "/fixtures/", "/mocks/", "/seeds/", "/e2e/", "/docs/")


@dataclass
class Finding:
    check: str
    file: str
    line: int
    message: str
    severity: str = "high"

    def as_dict(self) -> dict:
        return {"check": self.check, "severity": self.severity, "file": self.file, "line": self.line,
                "message": self.message}


def _is_test(path: str) -> bool:
    p = "/" + path.lower()
    return any(d in p for d in TEST_DIRS) or bool(re.search(r"([._-](test|spec))\.\w+$|_test\.\w+$", p))


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _strip_comments(src: str) -> str:
    """Blank out // and /* */ comments, keeping line numbers and string contents."""
    out, i, n = [], 0, len(src)
    quote = None
    while i < n:
        c = src[i]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "'\"`":
            quote = c
            out.append(c)
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("\n" * src.count("\n", i, j))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


# --------------------------------------------------------------------------------------------- JavaScript servers
_REQUIRE = re.compile(r"""(?:require\(\s*|import\s*\(\s*|\bfrom\s+|^\s*import\s+)(['"])([^'"\n]+)\1""", re.M)
_DESTRUCTURE = re.compile(r"""(?:const|let|var)\s*\{([^}]*)\}\s*=\s*require\(\s*['"](\.[^'"]+)['"]\s*\)""")
_NAMED_IMPORT = re.compile(r"""import\s*(?:\w+\s*,\s*)?\{([^}]*)\}\s*from\s*['"](\.[^'"]+)['"]""")


def _js_files(files: dict[str, str]) -> dict[str, str]:
    return {p: c for p, c in files.items() if p.endswith(JS_EXT) and not p.endswith(".d.ts")
            and "node_modules/" not in p and not c.startswith("[truncated")}


def _resolve(base: str, spec: str, files: dict[str, str]) -> str | None:
    target = posixpath.normpath(posixpath.join(posixpath.dirname(base), spec))
    for ext in RESOLVE_EXT:
        if target + ext in files:
            return target + ext
    if target.endswith(".js"):  # TypeScript projects import './x.js' for './x.ts'
        for ext in (".ts", ".tsx"):
            if target[:-3] + ext in files:
                return target[:-3] + ext
    return None


def _exports(src: str) -> set[str] | None:
    """Names a CommonJS or ES module exports, or None when that cannot be told reliably."""
    names: set[str] = set()
    found = False
    for m in re.finditer(r"module\.exports\s*=\s*\{([^}]*)\}", src, re.S):
        found = True
        for part in m.group(1).split(","):
            part = part.strip()
            if not part or part.startswith("..."):
                if part.startswith("..."):
                    return None
                continue
            key = re.match(r"(?:async\s+)?([A-Za-z_$][\w$]*)", part)
            if key:
                names.add(key.group(1))
    if re.search(r"module\.exports\s*=\s*(?!\{)", src):
        return None  # a single function, class or object variable: its members are unknown here
    for m in re.finditer(r"(?:module\.)?exports\.([A-Za-z_$][\w$]*)\s*=", src):
        found = True
        names.add(m.group(1))
    for m in re.finditer(r"export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)", src):
        found = True
        names.add(m.group(1))
    for m in re.finditer(r"export\s*\{([^}]*)\}", src):
        found = True
        for part in m.group(1).split(","):
            bits = part.strip().split(" as ")
            if bits[-1].strip():
                names.add(bits[-1].strip())
    if re.search(r"export\s+\*", src):
        return None
    return names if found else None


def _package_scope(path: str, packages: dict[str, dict]) -> tuple[str | None, dict]:
    d = posixpath.dirname(path)
    while True:
        cand = (d + "/package.json") if d else "package.json"
        if cand in packages:
            return cand, packages[cand]
        if not d:
            return None, {}
        d = posixpath.dirname(d)


def _bare_name(spec: str) -> str:
    if spec.startswith("@"):
        return "/".join(spec.split("/")[:2])
    return spec.split("/")[0]


def _is_server_file(src: str) -> bool:
    return bool(re.search(r"""require\(\s*['"](express|fastify|koa|@nestjs/core|@hapi/hapi)['"]|from\s+['"](express|fastify|koa)['"]"""
                          r"""|\.listen\(\s*(process\.env\.PORT|\d{2,5}|PORT)""", src))


def check_js_servers(files: dict[str, str]) -> list[Finding]:
    js = _js_files(files)
    packages: dict[str, dict] = {}
    for p, c in files.items():
        if p.endswith("package.json") and "node_modules/" not in p:
            try:
                packages[p] = json.loads(c)
            except (json.JSONDecodeError, ValueError):
                pass
    out: list[Finding] = []
    server_files = {p for p, c in js.items() if not _is_test(p) and _is_server_file(c)}
    # the server's own code: files reachable from a server entry by relative imports
    reach, todo = set(server_files), list(server_files)
    while todo:
        p = todo.pop()
        for m in _REQUIRE.finditer(_strip_comments(js[p])):
            spec = m.group(2)
            if spec.startswith("."):
                r = _resolve(p, spec, files)
                if r and r in js and r not in reach:
                    reach.add(r)
                    todo.append(r)
    missing_pkg_reported: set[str] = set()
    for p in sorted(reach):
        src = _strip_comments(js[p])
        scope, pkg = _package_scope(p, packages)
        deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {}), **pkg.get("peerDependencies", {})}
        for m in _REQUIRE.finditer(src):
            spec, line = m.group(2), _line_of(src, m.start())
            if spec.startswith("."):
                if not _resolve(p, spec, files):
                    out.append(Finding("server_files", p, line,
                                       f"`{p}` imports `{spec}`, but that file does not exist. Create it with the code "
                                       f"this file expects, or import an existing module instead."))
                continue
            if spec.startswith(("node:", "@/", "~/", "#")) or _bare_name(spec) in NODE_BUILTINS:
                continue
            name = _bare_name(spec)
            if scope is None:
                root = p.split("/")[0] if "/" in p else ""
                if root not in missing_pkg_reported:
                    missing_pkg_reported.add(root)
                    out.append(Finding("server_packages", p, line,
                                       f"The server code (`{p}`) uses npm packages such as `{name}` but there is no "
                                       f"package.json for it, so it cannot be installed or started. Add a package.json "
                                       f"{'in ' + root + '/ ' if root else 'at the project root '}listing every package "
                                       f"the server requires, with a \"start\" script that runs the server entry file."))
                continue
            if name not in deps:
                out.append(Finding("server_packages", p, line,
                                   f"`{p}` uses the npm package `{name}`, which `{scope}` does not list. Add it to "
                                   f"\"dependencies\" in {scope} (or stop using it)."))
        for rx in (_DESTRUCTURE, _NAMED_IMPORT):
            for m in rx.finditer(src):
                target = _resolve(p, m.group(2), files)
                if not target or target not in files:
                    continue
                exported = _exports(_strip_comments(files[target]))
                if exported is None:
                    continue
                for raw in m.group(1).split(","):
                    name = raw.strip().split(":")[0].split(" as ")[0].strip()
                    if name and re.match(r"^[A-Za-z_$][\w$]*$", name) and name not in exported:
                        out.append(Finding("server_files", p, _line_of(src, m.start()),
                                           f"`{p}` imports `{name}` from `{m.group(2)}`, but `{target}` does not export "
                                           f"it (it exports: {', '.join(sorted(exported)) or 'nothing'}). Export it there "
                                           f"or import the right name."))
    # package.json start script that points at a missing file
    for scope, pkg in packages.items():
        start = (pkg.get("scripts") or {}).get("start", "")
        m = re.search(r"\bnode\s+([\w./-]+\.(?:m|c)?js)\b", start)
        if m:
            base = posixpath.dirname(scope)
            target = posixpath.normpath(posixpath.join(base, m.group(1)))
            if target not in files:
                out.append(Finding("server_packages", scope, 1,
                                   f"The \"start\" script in {scope} runs `{m.group(1)}`, which does not exist. Point it "
                                   f"at the real server entry file."))
    return out


# --------------------------------------------------------------------------------------------- API contract
_PARAM = re.compile(r"(\$\{[^}]*\}|\$[A-Za-z_]\w*|:[A-Za-z_]\w*|\{[^}/]*\}|<[^>/]*>)")


def _norm(path: str) -> str:
    path = path.split("?")[0].split("#")[0]
    path = _PARAM.sub("*", path)
    path = re.sub(r"/+", "/", path).rstrip("/")
    return path or "/"


def _match(client: str, server: str) -> bool:
    a, b = client.strip("/").split("/"), server.strip("/").split("/")
    if b and b[-1] == "**":
        return len(a) >= len(b) - 1 and all(x == y or y == "*" or x == "*" for x, y in zip(a, b[:-1]))
    return len(a) == len(b) and all(x == y or x == "*" or y == "*" for x, y in zip(a, b))


_CLIENT_CALL = re.compile(
    r"""(?:ApiClient|_api|api|apiClient|client|http|dio|axios|Dio\(\)|fetch|request|_client|_http)\s*\.?\s*"""
    r"""(?:get|post|put|patch|delete)?\s*(?:<[^>]*>)?\(\s*(?:Uri\.parse\(\s*)?(['"`])((?:\$\{?\w+\}?)?(/[^'"`\s]*))\1""")
_BASE_JOIN = re.compile(r"""(['"`])\$\{?(?:baseUrl|_baseUrl|apiBase|apiUrl|API_URL|API_BASE_URL|baseURL|BASE_URL|base)\}?(/[^'"`\s]*)\1""")

_EXPRESS_ROUTE = re.compile(r"""\b(\w+)\.(get|post|put|patch|delete|all)\(\s*(\[[^\]]*\]|(['"`])(/[^'"`]*)\4)""")
_EXPRESS_USE = re.compile(r"""\b(\w+)\.use\(\s*(\[[^\]]*\]|(['"`])(/[^'"`]*)\3)\s*,\s*([^)]*)\)""")
_EXPRESS_ROUTER_ROUTE = re.compile(r"""\b(\w+)\.route\(\s*(['"`])(/[^'"`]*)\2\s*\)\s*\.(get|post|put|patch|delete)""")
_PY_ROUTE = re.compile(r"""@(\w+)\.(get|post|put|patch|delete|api_route|route)\(\s*"""
                       r"""((?:[A-Z_][A-Z0-9_]*\s*\+\s*)?['"](?:/[^'"]*)?['"]|[A-Z_][A-Z0-9_]*)""")
_PY_CONST = re.compile(r"""^([A-Z_][A-Z0-9_]*)\s*=\s*['"](/[^'"]*)['"]\s*$""", re.M)
SKIP_DIRS = ("node_modules/", ".next/", "build/", "dist/", ".dart_tool/", "coverage/", "vendor/", ".git/", "out/")
_PY_PREFIX = re.compile(r"""(\w+)\s*=\s*APIRouter\([^)]*prefix\s*=\s*['"](/[^'"]*)['"]""")
_PY_INCLUDE = re.compile(r"""include_router\(\s*([\w.]+)[^)]*?prefix\s*=\s*['"](/[^'"]*)['"]""")
_FLASK_BP = re.compile(r"""(\w+)\s*=\s*Blueprint\([^)]*url_prefix\s*=\s*['"](/[^'"]*)['"]""")


def _client_files(files: dict[str, str], server: set[str]) -> dict[str, str]:
    out = {}
    for p, c in files.items():
        if _is_test(p) or p in server or c.startswith("[truncated"):
            continue
        segs = set(p.lower().split("/")[:-1])
        if p.endswith(".dart") or p.endswith(FRONTEND_EXT) or (
                p.endswith((".js", ".ts")) and not _is_server_file(c) and "node_modules/" not in p
                and segs & {"web", "frontend", "client", "mobile", "app", "ui", "pages", "components", "admin", "public"}):
            out[p] = c
    return out


def _server_routes(files: dict[str, str]) -> tuple[list[str], set[str]]:
    """Every server route as a normalized path, and the files that define server code (Express or FastAPI/Flask)."""
    js = {p: _strip_comments(c) for p, c in _js_files(files).items() if not _is_test(p)}
    routes: list[str] = []
    server_files: set[str] = set()
    # A router is (file, variable). mounts[(file, var)] = {((parent file, parent var), prefix)}
    mounts: dict[tuple[str, str], set[tuple[tuple[str, str], str]]] = {}
    exported: dict[str, str] = {}  # file -> the router variable it exports
    for p, src in js.items():
        m = re.search(r"module\.exports\s*=\s*(\w+)\s*;?", src) or re.search(r"export\s+default\s+(\w+)\s*;?", src)
        if m:
            exported[p] = m.group(1)
    for p, src in js.items():
        var_file = {}
        for m in re.finditer(r"""(?:const|let|var)\s+(\w+)\s*=\s*require\(\s*['"](\.[^'"]+)['"]\s*\)""", src):
            r = _resolve(p, m.group(2), files)
            if r:
                var_file[m.group(1)] = r
        for m in re.finditer(r"""import\s+(\w+)\s+from\s+['"](\.[^'"]+)['"]""", src):
            r = _resolve(p, m.group(2), files)
            if r:
                var_file[m.group(1)] = r
        for m in _EXPRESS_USE.finditer(src):
            prefixes = re.findall(r"""['"`](/[^'"`]*)['"`]""", m.group(2))
            for arg in re.split(r"\s*,\s*", m.group(5)):
                arg = arg.strip()
                m2 = re.match(r"""require\(\s*['"](\.[^'"]+)['"]""", arg)
                target_file = _resolve(p, m2.group(1), files) if m2 else var_file.get(arg)
                if target_file:
                    key = (target_file, exported.get(target_file, "router"))
                elif re.match(r"^[A-Za-z_$][\w$]*$", arg):
                    key = (p, arg)  # a router defined in this same file
                else:
                    continue
                mounts.setdefault(key, set()).update(((p, m.group(1)), pre) for pre in prefixes)
                server_files.add(p)

    def full_prefixes(key: tuple[str, str], depth: int = 0) -> set[str]:
        if depth > 5 or key not in mounts:
            return {""}
        return {outer + pre for parent, pre in mounts[key] for outer in full_prefixes(parent, depth + 1)}

    skip_vars = {"axios", "http", "https", "api", "client", "request", "fetch", "$", "res", "req", "map", "cache",
                 "headers", "params", "searchParams", "router_", "localStorage", "sessionStorage", "redis"}
    for p, src in js.items():
        found = [(m.group(1), path) for m in _EXPRESS_ROUTE.finditer(src) if m.group(1) not in skip_vars
                 for path in ([m.group(5)] if m.group(5) is not None else
                              re.findall(r"""['"`](/[^'"`]*)['"`]""", m.group(3)))]
        found += [(m.group(1), m.group(3)) for m in _EXPRESS_ROUTER_ROUTE.finditer(src)]
        if not found:
            continue
        if not (_is_server_file(src) or "Router(" in src or any(k[0] == p for k in mounts)):
            continue
        server_files.add(p)
        for var, path in found:
            key = (p, var)
            if key not in mounts and exported.get(p) == var:
                key = (p, var)
            for pre in full_prefixes(key):
                routes.append(_norm(pre + path))
    # FastAPI / Flask
    py = {p: c for p, c in files.items() if p.endswith(".py") and not _is_test(p)}
    own_prefix: dict[tuple[str, str], str] = {}
    by_module: dict[str, set[str]] = {}
    global_prefix: set[str] = set()
    for p, c in py.items():
        for m in _PY_PREFIX.finditer(c):
            own_prefix[(p, m.group(1))] = m.group(2)
        for m in _FLASK_BP.finditer(c):
            own_prefix[(p, m.group(1))] = m.group(2)
        for m in _PY_INCLUDE.finditer(c):
            name = m.group(1)
            if "." in name:
                by_module.setdefault(name.split(".")[0], set()).add(m.group(2))
            else:
                global_prefix.add(m.group(2))  # a loop over routers, or an imported router name
                by_module.setdefault(name, set()).add(m.group(2))
    for p, c in py.items():
        consts = dict(_PY_CONST.findall(c))
        for m in _PY_ROUTE.finditer(c):
            expr = m.group(3)
            const = re.match(r"([A-Z_][A-Z0-9_]*)", expr)
            lit = re.search(r"""['"]([^'"]*)['"]""", expr)
            path = (consts.get(const.group(1), "") if const else "") + (lit.group(1) if lit else "")
            if const and const.group(1) not in consts:
                continue
            server_files.add(p)
            mod = posixpath.splitext(posixpath.basename(p))[0]
            own = own_prefix.get((p, m.group(1)), "")
            outer = by_module.get(mod) or by_module.get(m.group(1)) or global_prefix or {""}
            for o in outer:
                routes.append(_norm(o + own + path))
    return routes, server_files


def check_api_contract(files: dict[str, str]) -> list[Finding]:
    routes, server_files = _server_routes(files)
    clients = _client_files(files, server_files)
    calls: list[tuple[str, int, str]] = []
    for p, raw in clients.items():
        src = _strip_comments(raw)
        seen: set[str] = set()
        for rx in (_CLIENT_CALL, _BASE_JOIN):
            for m in rx.finditer(src):
                path = m.group(3) if rx is _CLIENT_CALL else m.group(2)
                if not path or path == "/" or path.startswith("//") or re.search(r"\.(png|jpe?g|svg|css|js|html|ico)$", path):
                    continue
                if path.split("/")[1] in ("", "assets", "static", "images", "login", "signup", "home", "dashboard") \
                        and rx is not _BASE_JOIN and not re.match(r"/(api|auth|v\d)\b", path):
                    continue  # app navigation routes, not API calls
                n = _norm(path)
                if re.search(r"[^/]\*$|^/?\*$", n):
                    continue  # the whole path is built at run time ('/api/v1${path}'); nothing to compare
                if n not in seen:
                    seen.add(n)
                    calls.append((p, _line_of(src, m.start()), n))
    if not calls:
        return []
    out: list[Finding] = []
    if not routes:
        p, line, _ = calls[0]
        sample = ", ".join(sorted({c[2] for c in calls})[:6])
        out.append(Finding("api_contract", p, line,
                           f"The app calls {len({c[2] for c in calls})} API path(s) ({sample}) but the project has no "
                           f"server code that answers them. Build the server endpoints the app calls (Express or "
                           f"FastAPI), with a package.json or requirements.txt and a start command."))
        return out
    normalized = sorted(set(routes))
    # the app's base address often carries a path prefix (https://api.example.com/api), so '/meetings' means '/api/meetings'
    bases = {""}
    for raw in clients.values():
        for m in re.finditer(r"""['"`](?:https?|wss?)://[^/'"`\s]+(/[\w/.-]*?)/?['"`]""", raw):
            if m.group(1) not in ("", "/"):
                bases.add(_norm(m.group(1)))
    for p, line, path in calls:
        if not any(_match(b.rstrip("/") + path if b != "/" else path, r) for r in normalized for b in bases):
            near = [r for r in normalized if r.rsplit("/", 1)[-1] == path.rsplit("/", 1)[-1]][:3]
            hint = f" The server has {', '.join(near)}; use the same path in the app or the server." if near else \
                " Add this route to the server, or call a path the server provides."
            out.append(Finding("api_contract", p, line, f"`{p}` calls `{path}`, but no server route answers it.{hint}"))
    return out


# --------------------------------------------------------------------------------------------- argument order
_DART_SIG = re.compile(r"(?:static\s+)?(?:Future<[^>]*>+\??|[\w<>?]+)\s+(\w+)\s*\(\s*((?:(?:final\s+)?[\w<>?]+\s+\w+\s*,\s*)+"
                       r"(?:final\s+)?[\w<>?]+\s+\w+)\s*,?\s*\)\s*(?:async\s*)?\{")
_JS_SIG = re.compile(r"(?:async\s+)?(?:function\s+(\w+)|(\w+)\s*[:=]\s*(?:async\s*)?(?:function)?\s*|^\s*(?:static\s+)?(?:async\s+)?(\w+))"
                     r"\s*\(\s*([A-Za-z_$][\w$]*(?:\s*,\s*[A-Za-z_$][\w$]*)+)\s*\)\s*(?:=>\s*)?\{", re.M)
_WORDS = {"email": {"email", "mail"}, "password": {"password", "pass", "pwd"}, "first": {"first", "firstname", "given"},
          "last": {"last", "lastname", "surname", "family"}, "phone": {"phone", "mobile"}, "user": {"username"},
          "name": {"name", "fullname"}, "title": {"title"}, "date": {"date"}, "time": {"time"}, "id": {"id"},
          "code": {"code", "otp"}, "amount": {"amount", "price"}}


def _concept(text: str) -> str | None:
    t = re.sub(r"(Controller|Ctrl|Field|Input|_controller)", " ", text)
    words = {w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", t)}
    joined = re.sub(r"[^a-z]", "", t.lower())
    for concept in ("email", "password", "first", "last", "phone", "user", "title", "date", "time", "code", "amount"):
        keys = _WORDS[concept]
        if words & keys or any(k in joined for k in keys if len(k) > 4):
            if concept == "user" and "name" not in joined:
                continue
            return concept
    return None


def _split_args(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur)
    return [a.strip() for a in out]


_GENERIC_NAMES = {"constructor", "build", "init", "create", "update", "call", "run", "handle", "apply", "copyWith",
                  "toString", "fromJson", "toJson", "map", "then", "get", "post", "put", "patch", "delete"}


def check_argument_order(files: dict[str, str]) -> list[Finding]:
    sigs: dict[str, list[str]] = {}
    conflicting: set[str] = set()

    def remember(name: str, params: list[str]) -> None:
        if name in sigs and sigs[name] != params:
            conflicting.add(name)  # two functions share the name; which one a call means is unknown
        sigs.setdefault(name, params)

    for p, c in files.items():
        if _is_test(p) or c.startswith("[truncated"):
            continue
        if p.endswith(".dart"):
            for m in _DART_SIG.finditer(c):
                remember(m.group(1), [x.strip().split()[-1] for x in m.group(2).split(",")])
        elif p.endswith(JS_EXT + FRONTEND_EXT):
            for m in _JS_SIG.finditer(c):
                name = m.group(1) or m.group(2) or m.group(3)
                if name and name not in ("if", "for", "while", "switch", "catch", "function"):
                    remember(name, [x.strip() for x in m.group(4).split(",")])
    for name in [n for n in sigs if n in _GENERIC_NAMES or n in conflicting]:
        sigs.pop(name, None)
    out: list[Finding] = []
    for p, raw in files.items():
        if _is_test(p) or not p.endswith((".dart",) + JS_EXT + FRONTEND_EXT) or raw.startswith("[truncated"):
            continue
        src = _strip_comments(raw)
        for name, params in sigs.items():
            if len(params) < 2:
                continue
            for m in re.finditer(r"(?<![\w$])(?:\w+\.)?" + re.escape(name) + r"\s*\(", src):
                start = m.end()
                depth, i = 1, start
                while i < len(src) and depth:
                    depth += {"(": 1, ")": -1}.get(src[i], 0)
                    i += 1
                args = _split_args(src[start:i - 1])
                if len(args) != len(params) or any(":" in a.split("(")[0] for a in args):
                    continue  # named arguments or a different overload
                wrong = []
                for a, prm in zip(args, params):
                    ca, cp = _concept(a), _concept(prm)
                    if ca and cp and ca != cp:
                        wrong.append(f"`{a.strip()[:40]}` is passed as `{prm}`")
                if wrong:
                    out.append(Finding("argument_order", p, _line_of(src, m.start()),
                                       f"Arguments to `{name}` look out of order: {'; '.join(wrong[:3])}. The function "
                                       f"takes ({', '.join(params)}). Pass them in that order, or use named arguments."))
    return out


# --------------------------------------------------------------------------------------------- Dart and client rules
def check_dart_rules(files: dict[str, str]) -> list[Finding]:
    out: list[Finding] = []
    for p, raw in files.items():
        if not p.endswith(".dart") or _is_test(p):
            continue
        src = _strip_comments(raw)
        for m in re.finditer(r"\b(String|bool|int)\.fromEnvironment\s*\(", src):
            stmt_start = max(src.rfind(";", 0, m.start()), src.rfind("{", 0, m.start()), src.rfind("}", 0, m.start()))
            stmt = src[stmt_start + 1:m.start()]
            if not re.search(r"\bconst\b", stmt):
                out.append(Finding("compile_time_env", p, _line_of(src, m.start()),
                                   f"`{m.group(1)}.fromEnvironment` is used outside a const context, so release builds "
                                   f"always get the default value (for example the server address). Declare it with "
                                   f"`const`, e.g. `const baseUrl = String.fromEnvironment('API_BASE_URL', defaultValue: ...)`."))
        # an Android screen share needs a media-projection foreground service
        if re.search(r"setScreenShareEnabled\(\s*(true|[a-z_]\w*)", src):
            pubspec = next((c for q, c in files.items() if q.endswith("pubspec.yaml")
                            and p.startswith(posixpath.dirname(q))), "")
            manifest = "\n".join(c for q, c in files.items() if q.endswith("android_manifest_additions.xml"))
            if "flutter_background" not in pubspec or "mediaProjection" not in manifest or \
                    "requestCapturePermission" not in src:
                out.append(Finding("screen_share", p, _line_of(src, src.find("setScreenShareEnabled")),
                                   "Screen sharing on Android closes the app unless a media-projection foreground service "
                                   "runs first. Add `flutter_background` to pubspec.yaml; before "
                                   "`setScreenShareEnabled(true)` call `Helper.requestCapturePermission()` (flutter_webrtc), "
                                   "then `FlutterBackground.initialize(...)` and `FlutterBackground.enableBackgroundExecution()`; "
                                   "stop it after sharing. Declare in platform/android_manifest_additions.xml the "
                                   "FOREGROUND_SERVICE and FOREGROUND_SERVICE_MEDIA_PROJECTION permissions and the service "
                                   "`de.julianassmann.flutter_background.IsolateHolderService` with "
                                   "android:foregroundServiceType=\"mediaProjection\"."))
    return out


_LOCALHOST = re.compile(r"""(['"`])(https?|wss?)://(localhost|127\.0\.0\.1|10\.0\.2\.2|0\.0\.0\.0)(:\d+)?[^'"`]*\1""")


def check_localhost(files: dict[str, str]) -> list[Finding]:
    _, server_files = _server_routes(files)
    out: list[Finding] = []
    for p, raw in _client_files(files, server_files).items():
        src = _strip_comments(raw)
        for m in _LOCALHOST.finditer(src):
            line_text = src[src.rfind("\n", 0, m.start()) + 1:src.find("\n", m.end()) if src.find("\n", m.end()) > 0 else None]
            # allowed only as the fallback of a build-time setting or environment variable
            if re.search(r"defaultValue|fromEnvironment|process\.env|import\.meta\.env|\?\?|\|\||NEXT_PUBLIC_|VITE_", line_text):
                continue
            out.append(Finding("localhost", p, _line_of(src, m.start()),
                               f"`{p}` uses the fixed address {m.group(0)}. On a phone or another computer that is "
                               f"the device itself, so the app cannot reach the server. Read the server address from "
                               f"build configuration (Flutter: `const String.fromEnvironment('API_BASE_URL')`; web: an "
                               f"environment variable) and keep localhost only as the fallback."))
            break
    return out


_SAMPLE = re.compile(r"""['"](John Doe|Jane Doe|Jane Smith|John Smith|Alice Johnson|Bob Smith|Lorem ipsum[^'"]*|"""
                     r"""Team Standup|Project Review|Sample (User|Meeting|Project|Item)s?|Test User|"""
                     r"""(john|jane|user|test|demo)@example\.com)['"]""", re.I)


def check_sample_data(files: dict[str, str]) -> list[Finding]:
    _, server_files = _server_routes(files)
    out: list[Finding] = []
    for p, raw in files.items():
        if _is_test(p) or raw.startswith("[truncated") or not p.endswith((".dart",) + JS_EXT + FRONTEND_EXT + (".py",)):
            continue
        src = _strip_comments(raw)
        hits = list(_SAMPLE.finditer(src))
        if len(hits) >= 1 and not re.search(r"(hint|placeholder|labelText|hintText)\s*[:=]", src[max(0, hits[0].start() - 80):hits[0].start()]):
            out.append(Finding("sample_data", p, _line_of(src, hits[0].start()),
                               f"`{p}` shows hard-coded sample data ({hits[0].group(0)}) as if it were real. Load the "
                               f"real records from the server instead, and show an empty state when there are none."))
    return out


_DART_REGEX = re.compile(r"""RegExp\(\s*r?(['"])(.+?)\1""")
_JS_REGEX = re.compile(r"""(?<![\w)\]])/((?:\\/|[^/\n])+)/[gimsuy]*\.test\(""")
_GOOD_EMAILS = ("first.last@example.com", "user+tag@mail.example.co.in", "a@b.co")


def check_email_patterns(files: dict[str, str]) -> list[Finding]:
    out: list[Finding] = []
    for p, raw in files.items():
        if _is_test(p) or raw.startswith("[truncated") or not p.endswith((".dart",) + JS_EXT + FRONTEND_EXT):
            continue
        src = _strip_comments(raw)
        for rx in (_DART_REGEX, _JS_REGEX):
            for m in rx.finditer(src):
                pattern = m.group(2) if rx is _DART_REGEX else m.group(1)
                ctx = src[max(0, m.start() - 160):m.end() + 160].lower()
                if "@" not in pattern or "email" not in ctx:
                    continue
                try:
                    compiled = re.compile(pattern.replace("\\/", "/"))
                except re.error:
                    continue
                if not any(compiled.search(e) for e in _GOOD_EMAILS):
                    out.append(Finding("email_pattern", p, _line_of(src, m.start()),
                                       f"The email check `{pattern[:60]}` rejects ordinary addresses such as "
                                       f"first.last@example.com, so nobody can sign up. Use a simple, correct pattern such "
                                       f"as `^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$`."))
    return out


def check_duplicate_servers(files: dict[str, str]) -> list[Finding]:
    """Two copies of the server (src/ and server/src/) mean fixes land in one copy while the other still runs."""
    js = {p: c for p, c in _js_files(files).items() if not _is_test(p)}
    entries = sorted(p for p, c in js.items() if re.search(r"\.listen\(", _strip_comments(c)) and _is_server_file(c))
    roots: dict[str, list[str]] = {}
    for p in entries:
        roots.setdefault(p.split("/")[0] if "/" in p else "", []).append(p)
    if len(roots) < 2:
        return []
    keep = "server" if "server" in roots else max(roots, key=lambda r: len([q for q in js if q.startswith(r + "/")]))
    out = []
    for root, ps in sorted(roots.items()):
        if root == keep:
            continue
        stray = sorted(q for q in files if (q.startswith(root + "/") if root else "/" not in q)
                       and q.endswith(JS_EXT + (".json",)) and not _is_test(q))
        out.append(Finding("duplicate_server", ps[0], 1,
                           f"The project has two copies of the server: {keep or 'the root'}/ and {root or 'the root'}/. "
                           f"Keep only {keep or 'the root'}/: move anything it is missing there, then delete the other "
                           f"copy's files with {{\"path\": ..., \"delete\": true}} ({', '.join(stray[:12])}"
                           f"{' …' if len(stray) > 12 else ''})."))
    return out


CHECKS = (check_duplicate_servers, check_js_servers, check_api_contract, check_argument_order, check_dart_rules, check_localhost,
          check_sample_data, check_email_patterns)


# Versions for packages generated servers commonly use; anything else gets the newest release ("latest").
KNOWN_VERSIONS = {"express": "^4.21.2", "cors": "^2.8.5", "helmet": "^8.0.0", "express-rate-limit": "^7.5.0",
                  "express-validator": "^7.2.1", "bcryptjs": "^2.4.3", "bcrypt": "^5.1.1", "jsonwebtoken": "^9.0.2",
                  "pg": "^8.13.1", "dotenv": "^16.4.7", "morgan": "^1.10.0", "uuid": "^11.0.5", "joi": "^17.13.3",
                  "cookie-parser": "^1.4.7", "compression": "^1.7.5", "winston": "^3.17.0", "zod": "^3.24.1",
                  "nodemailer": "^6.9.16", "multer": "^1.4.5-lts.1", "knex": "^3.1.0", "sequelize": "^6.37.5",
                  "mongoose": "^8.9.3", "redis": "^4.7.0", "ioredis": "^5.4.2", "axios": "^1.7.9"}
_NONCONST_ENV = re.compile(r"\b(final|var)(\s+(?:String|bool|int)\s+|\s+)(\w+\s*=\s*(?:String|bool|int)\.fromEnvironment\()")


def autofix(files: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Mechanical fixes the platform makes itself before checking, the same way for every project:

    * an npm package the server code uses but its package.json does not list is added to "dependencies";
    * `final x = String.fromEnvironment(...)` becomes `const x = ...` (only the literal declaration form).

    Returns the changed files and one note per change. Nothing that needs judgement is touched."""
    changed: dict[str, str] = {}
    notes: list[str] = []
    missing: dict[str, set[str]] = {}
    for f in check_js_servers(files):
        m = re.search(r"uses the npm package `([^`]+)`, which `([^`]+)` does not list", f.message)
        if m:
            missing.setdefault(m.group(2), set()).add(m.group(1))
    for scope, names in sorted(missing.items()):
        try:
            pkg = json.loads(files[scope])
        except (KeyError, json.JSONDecodeError, ValueError):
            continue
        deps = pkg.setdefault("dependencies", {})
        added = sorted(n for n in names if n not in deps and re.fullmatch(r"(@[a-z0-9._-]+/)?[a-z0-9._-]+", n))
        for n in added:
            deps[n] = KNOWN_VERSIONS.get(n, "latest")
        if added:
            changed[scope] = json.dumps(pkg, indent=2) + "\n"
            notes.append(f"added {', '.join(added)} to {scope}")
    for p, c in files.items():
        if p.endswith(".dart") and not _is_test(p) and _NONCONST_ENV.search(c):
            # inside a function body `const` is still valid Dart for a compile-time constant
            new = _NONCONST_ENV.sub(lambda m: "const" + m.group(2) + m.group(3), c)
            if new != c:
                changed[p] = new
                notes.append(f"made String.fromEnvironment const in {p}")
    return changed, notes


def run(files: dict[str, str]) -> list[dict]:
    """All integrity findings for a workspace, at most one per check, file and line."""
    findings: list[dict] = []
    seen: set[tuple] = set()
    files = {p: c for p, c in files.items() if not any(d in "/" + p for d in ("/" + x for x in SKIP_DIRS))}
    for check in CHECKS:
        try:
            items = check(files)
        except Exception as e:  # a checker bug must not stop QA; it is reported for the platform team
            items = [Finding("checker_error", "", 0, f"{check.__name__} could not run: {e}", severity="low")]
        for f in items:
            key = (f.check, f.file, f.line)
            if key not in seen:
                seen.add(key)
                findings.append(f.as_dict())
    return findings
