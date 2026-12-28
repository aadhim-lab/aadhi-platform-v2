"""Work out how to run a generated app for a preview, without asking the user.

Input is the project workspace (path -> text). Output is a :class:`Plan`: which folder holds the web front end and
how to build it, which folder holds the server and how to start it, which throwaway services it needs (PostgreSQL,
Redis, MongoDB, MySQL), the environment to give it, and the two shell scripts the preview runner executes
(``.asf-preview/build.sh`` with internet access, ``.asf-preview/run.sh`` without).

Everything here is deterministic and conservative. When an app cannot be run (for example a Flutter-only mobile
project), :attr:`Plan.problem` says why in plain words. Small, safe repairs that only touch the preview copy are
listed in :attr:`Plan.notes`, so the user sees exactly what the preview did differently from the generated code.
"""
from __future__ import annotations

import json
import re
import secrets
import shlex
from dataclasses import dataclass, field
from pathlib import PurePosixPath

BACKEND_PORT = 3000
PUBLIC_ORIGIN_DEFAULT = "https://preview.intelliaadhi.io"
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".next", "__pycache__", ".venv", "venv", "coverage", ".dart_tool",
             "android", "ios", ".asf-preview", "tests", "test", "__tests__", "e2e", "k8s", "docs", ".github"}
NODE_SERVER_DEPS = {"express", "fastify", "koa", "@nestjs/core", "@hapi/hapi", "hapi", "restify", "@adonisjs/core",
                    "hono", "@feathersjs/feathers", "socket.io", "polka", "sails"}
NODE_FULLSTACK = {"next": "next", "nuxt": "nuxt", "@remix-run/serve": "remix", "@sveltejs/kit": "sveltekit"}
SPA_DEPS = {"vite", "react-scripts", "@vue/cli-service", "@angular/cli", "@angular/core", "parcel", "webpack",
            "svelte", "preact", "solid-js", "@vitejs/plugin-react"}
NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants", "crypto", "dgram", "dns",
    "domain", "events", "fs", "http", "http2", "https", "inspector", "module", "net", "os", "path", "perf_hooks",
    "process", "punycode", "querystring", "readline", "repl", "stream", "string_decoder", "sys", "timers", "tls",
    "trace_events", "tty", "url", "util", "v8", "vm", "wasi", "worker_threads", "zlib",
}
_REQUIRE = re.compile(r"""(?:require\(\s*|from\s+|import\s+)['"]([^'"./][^'"]*)['"]""")
_NODE_ENV = re.compile(r"process\.env\.([A-Z][A-Z0-9_]{1,63})|process\.env\[['\"]([A-Z][A-Z0-9_]{1,63})['\"]\]")
_PY_ENV = re.compile(r"""os\.(?:environ\.get|getenv|environ\[)\(?\s*['"]([A-Z][A-Z0-9_]{1,63})['"]""")
_PY_SETTINGS_FIELD = re.compile(r"^\s{4}([a-z][a-z0-9_]{1,63})\s*:\s*[A-Za-z_\[\]| ]+(?:=|$)", re.M)
_LOCALHOST = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0):\d{2,5}")
_SECRETISH = re.compile(r"SECRET|TOKEN|_KEY$|^KEY$|PASSWORD|PASSWD|SALT|PRIVATE|SIGNING|ENCRYPTION|JWT")
_URLISH = re.compile(r"_URL$|_URI$|_HOST$|_ENDPOINT$|_DSN$")
FRONTEND_API_VARS = ("VITE_API_URL", "VITE_API_BASE_URL", "VITE_BACKEND_URL", "VITE_SERVER_URL", "REACT_APP_API_URL",
                     "REACT_APP_API_BASE_URL", "REACT_APP_BACKEND_URL", "NEXT_PUBLIC_API_URL", "NEXT_PUBLIC_API_BASE_URL",
                     "NEXT_PUBLIC_BACKEND_URL", "VUE_APP_API_URL", "NUXT_PUBLIC_API_BASE", "PUBLIC_API_URL", "API_URL",
                     "API_BASE_URL", "BACKEND_URL")


@dataclass
class Part:
    dir: str  # workspace-relative folder, "" for the root
    kind: str  # node | python | next | nuxt | remix | sveltekit | spa | static
    install: str = ""
    build: str = ""
    start: str = ""
    out_dir: str = ""  # built web files (spa/static)


@dataclass
class Plan:
    frontend: Part | None = None
    backend: Part | None = None
    services: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    build_env: dict[str, str] = field(default_factory=dict)
    migrations: list[str] = field(default_factory=list)  # .sql files run in order against PostgreSQL
    generated: dict[str, str] = field(default_factory=dict)  # files added to the preview copy only
    rewrites: dict[str, str] = field(default_factory=dict)  # files changed in the preview copy only
    notes: list[str] = field(default_factory=list)
    problem: str = ""

    def summary(self) -> dict:
        def part(p: Part | None) -> dict | None:
            return None if p is None else {"dir": p.dir or ".", "kind": p.kind}

        return {"frontend": part(self.frontend), "backend": part(self.backend), "services": self.services,
                "migrations": len(self.migrations), "notes": self.notes, "problem": self.problem}

    def runner_plan(self) -> dict:
        return {"services": self.services, "env": self.env, "build_env": self.build_env}


# --------------------------------------------------------------------------------------------- helpers
def _dir(path: str) -> str:
    d = str(PurePosixPath(path).parent)
    return "" if d == "." else d


def _join(d: str, name: str) -> str:
    return f"{d}/{name}" if d else name


def _skipped(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return any(p in SKIP_DIRS for p in parts[:-1])


def _pkg(files: dict[str, str], path: str) -> dict | None:
    try:
        data = json.loads(files[path])
    except (KeyError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _deps(pkg: dict) -> set[str]:
    out: set[str] = set()
    for k in ("dependencies", "devDependencies", "peerDependencies"):
        v = pkg.get(k)
        if isinstance(v, dict):
            out |= set(v)
    return out


def _under(files: dict[str, str], d: str) -> dict[str, str]:
    pre = f"{d}/" if d else ""
    return {p: c for p, c in files.items() if p.startswith(pre) and not _skipped(p[len(pre):] if pre else p)}


def _npm_install(files: dict[str, str], d: str) -> str:
    if _join(d, "pnpm-lock.yaml") in files:
        return "corepack pnpm install --frozen-lockfile || corepack pnpm install"
    if _join(d, "yarn.lock") in files:
        return "corepack yarn install --frozen-lockfile || corepack yarn install"
    if _join(d, "package-lock.json") in files:
        return "npm ci --include=dev || npm install --include=dev"
    return "npm install --include=dev --no-package-lock"


def _script_cmd(pkg: dict, name: str) -> str:
    return f"npm run {name}" if isinstance(pkg.get("scripts"), dict) and pkg["scripts"].get(name) else ""


def _node_entry(files: dict[str, str], d: str, pkg: dict | None) -> str:
    if pkg:
        main = pkg.get("main")
        if isinstance(main, str) and _join(d, main.lstrip("./")) in files:
            return main.lstrip("./")
    for cand in ("server.js", "src/server.js", "index.js", "src/index.js", "app.js", "src/app.js", "server/index.js",
                 "server.mjs", "src/server.mjs", "index.mjs", "src/main.js"):
        path = _join(d, cand)
        if path in files and re.search(r"\.listen\(|createServer\(|fastify\(|new Koa|NestFactory", files[path]):
            return cand
    return ""


def _external_modules(sources: dict[str, str]) -> set[str]:
    mods: set[str] = set()
    for content in sources.values():
        for m in _REQUIRE.findall(content):
            if m.startswith("node:"):
                continue
            name = "/".join(m.split("/")[:2]) if m.startswith("@") else m.split("/")[0]
            if name and name not in NODE_BUILTINS and re.match(r"^(@[a-z0-9._-]+/)?[a-z0-9._-]+$", name):
                mods.add(name)
    return mods


# --------------------------------------------------------------------------------------------- detection
def _find_node_parts(files: dict[str, str]) -> tuple[list[Part], list[Part]]:
    backends: list[Part] = []
    frontends: list[Part] = []
    for path in sorted(p for p in files if PurePosixPath(p).name == "package.json" and not _skipped(p)):
        d, pkg = _dir(path), _pkg(files, path)
        if pkg is None:
            continue
        deps = _deps(pkg)
        install = _npm_install(files, d)
        full = next((kind for dep, kind in NODE_FULLSTACK.items() if dep in deps), "")
        if full:
            start = {"next": f"npx next start -p {BACKEND_PORT} -H 127.0.0.1",
                     "nuxt": "node .output/server/index.mjs", "remix": "npm run start",
                     "sveltekit": "node build"}[full]
            backends.append(Part(d, full, install, _script_cmd(pkg, "build") or "npm run build", start))
            continue
        if deps & NODE_SERVER_DEPS:
            entry = _node_entry(files, d, pkg)
            start = _script_cmd(pkg, "start")
            script = str((pkg.get("scripts") or {}).get("start", ""))
            m = re.match(r"^node\s+(\S+)$", script.strip())
            if m and _join(d, m.group(1).lstrip("./")) not in files:
                start = ""  # the start script runs a file that does not exist
            if not start or re.search(r"\b(nodemon|ts-node-dev|vite)\b", script):
                start = f"node {shlex.quote(entry)}" if entry else ""
            build = _script_cmd(pkg, "build") if "typescript" in deps or (pkg.get("scripts") or {}).get("build") else ""
            backends.append(Part(d, "node", install, build, start))
            continue
        if deps & SPA_DEPS or _script_cmd(pkg, "build"):
            out = "dist"
            if "react-scripts" in deps:
                out = "build"
            elif "@angular/core" in deps:
                out = f"dist/{pkg.get('name', 'app')}/browser"
            frontends.append(Part(d, "spa", install, _script_cmd(pkg, "build") or "npx vite build", out_dir=out))
    return backends, frontends


def _find_python_backend(files: dict[str, str]) -> Part | None:
    reqs = [p for p in files if PurePosixPath(p).name in ("requirements.txt", "pyproject.toml") and not _skipped(p)]
    for path in sorted(reqs, key=lambda p: (p.count("/"), p)):
        d = _dir(path)
        py = {p: c for p, c in _under(files, d).items() if p.endswith(".py")}
        install = ("python3 -m pip install --user -r requirements.txt" if path.endswith("requirements.txt")
                   else "python3 -m pip install --user .")
        if _join(d, "manage.py") in files:
            return Part(d, "python", install, "python3 manage.py collectstatic --noinput || true",
                        f"python3 manage.py migrate --noinput && python3 manage.py runserver 127.0.0.1:{BACKEND_PORT} --noreload")
        for p, c in sorted(py.items(), key=lambda kv: (kv[0].count("/"), kv[0])):
            m = re.search(r"^(\w+)\s*=\s*FastAPI\(", c, re.M)
            if m:
                mod = p[len(d) + 1 if d else 0:-3].replace("/", ".")
                return Part(d, "python", install + " && python3 -m pip install --user 'uvicorn[standard]'", "",
                            f"python3 -m uvicorn {mod}:{m.group(1)} --host 127.0.0.1 --port {BACKEND_PORT}")
            m = re.search(r"^(\w+)\s*=\s*Flask\(", c, re.M)
            if m:
                mod = p[len(d) + 1 if d else 0:-3].replace("/", ".")
                return Part(d, "python", install + " && python3 -m pip install --user gunicorn", "",
                            f"python3 -m gunicorn -b 127.0.0.1:{BACKEND_PORT} -w 2 {mod}:{m.group(1)}")
    return None


def _orphan_node_server(files: dict[str, str], claimed: set[str]) -> tuple[Part, str] | None:
    """A Node server with no package.json (seen in generated code): give the preview one listing what it requires."""
    for cand in ("src/server.js", "server.js", "src/index.js", "index.js", "backend/server.js", "server/index.js",
                 "backend/src/server.js", "api/server.js", "src/app.js", "app.js"):
        if cand not in files or not re.search(r"\.listen\(", files[cand] + files.get(_join(_dir(cand), "app.js"), "")):
            continue
        root = _dir(cand)
        root = _dir(root) if PurePosixPath(root).name == "src" else root
        if root in claimed or _join(root, "package.json") in files:
            continue
        sources = {p: c for p, c in _under(files, root).items() if p.endswith((".js", ".cjs", ".mjs"))}
        mods = sorted(_external_modules(sources))
        rel_entry = cand[len(root) + 1:] if root else cand
        pkg = {"name": "preview-server", "private": True, "main": rel_entry,
               "dependencies": {m: "*" for m in mods}}
        return Part(root, "node", "npm install --no-package-lock", "", f"node {shlex.quote(rel_entry)}"), \
            json.dumps(pkg, indent=2) + "\n"
    return None


def _backend_score(files: dict[str, str], b: Part) -> int:
    name = b.dir.lower()
    score = 0
    score += 3 if b.kind in NODE_FULLSTACK.values() else 0
    score += 2 if name in ("", "backend", "server", "api", "src") or name.startswith(("backend/", "server/", "api/")) else 0
    score -= 3 if "admin" in name else 0
    score -= 1 if any(w in name for w in ("public", "web", "site", "landing", "marketing", "docs")) else 0
    routes = sum(1 for p in _under(files, b.dir) if re.search(r"(^|/)(routes|controllers|api)/", p))
    score += min(routes, 5)
    return score


def _static_site(files: dict[str, str]) -> Part | None:
    for cand in ("index.html", "public/index.html", "web/index.html", "site/index.html", "frontend/index.html"):
        if cand in files and not any(k.startswith(_dir(cand) + "/package.json") for k in files):
            return Part(_dir(cand), "static", out_dir="")
    return None


def _services(files: dict[str, str], backend: Part | None) -> list[str]:
    if backend is None:
        return []
    text = "\n".join(c for p, c in _under(files, backend.dir).items()
                     if p.endswith((".js", ".ts", ".mjs", ".cjs", ".py", "package.json", "requirements.txt", ".prisma",
                                    "pyproject.toml", ".env.example")))
    out = []
    if re.search(r"""['"]pg['"]|postgres|psycopg|asyncpg|sqlalchemy|knex|sequelize|typeorm|DATABASE_URL|"""
                  r"""drizzle-orm|prisma|django""", text, re.I):
        out.append("mysql" if re.search(r"mysql2?['\"]|pymysql|mysqlclient", text) and not re.search(
            r"postgres|psycopg|['\"]pg['\"]", text, re.I) else "postgres")
    if re.search(r"""mongoose|['"]mongodb['"]|pymongo|motor\b|MONGO_URI|MONGODB_URI""", text):
        out.append("mongo")
    if re.search(r"""['"](?:ioredis|redis|bull|bullmq)['"]|\bredis\b.*import|import redis|REDIS_URL""", text):
        out.append("redis")
    return out


def _migrations(files: dict[str, str]) -> list[str]:
    for d in ("db/migrations", "migrations", "database/migrations", "sql", "db", "database", "backend/db/migrations",
              "backend/migrations", "server/migrations"):
        sql = sorted(p for p in files if _dir(p) == d and p.endswith(".sql"))
        if sql:
            seeds = sorted(p for p in files if _dir(p) in (f"{_dir(d) or d}/seeds", "db/seeds", "seeds") and p.endswith(".sql"))
            return sql + seeds
    schema = [p for p in ("schema.sql", "db/schema.sql", "database/schema.sql", "backend/schema.sql") if p in files]
    return schema


def _env_names(files: dict[str, str], part: Part | None) -> set[str]:
    if part is None:
        return set()
    names: set[str] = set()
    for p, c in _under(files, part.dir).items():
        if p.endswith((".js", ".ts", ".mjs", ".cjs", ".tsx", ".jsx")):
            for a, b in _NODE_ENV.findall(c):
                names.add(a or b)
        elif p.endswith(".py"):
            names |= set(_PY_ENV.findall(c))
            if "BaseSettings" in c:
                names |= {f.upper() for f in _PY_SETTINGS_FIELD.findall(c)}
    return names


def _env_example(files: dict[str, str], d: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in (".env.example", ".env.sample", "env.example", ".env.template"):
        text = files.get(_join(d, name)) or files.get(name) or ""
        for line in text.splitlines():
            m = re.match(r"^\s*([A-Z][A-Z0-9_]{1,63})\s*=\s*(.*)$", line)
            if m:
                out.setdefault(m.group(1), m.group(2).strip().strip("'\""))
    return out


def _backend_env(files: dict[str, str], backend: Part | None, origin: str) -> dict[str, str]:
    if backend is None:
        return {}
    env: dict[str, str] = {}
    example = _env_example(files, backend.dir)
    for name in sorted(_env_names(files, backend) | set(example)):
        value = example.get(name, "")
        if _SECRETISH.search(name):
            env[name] = secrets.token_hex(32)  # never reuse a sample secret
        elif name in ("NODE_ENV",):
            continue
        elif _URLISH.search(name):
            if re.search(r"DATABASE|DB_|MONGO|REDIS|POSTGRES|MYSQL", name):
                pass  # the runner supplies database addresses
            elif re.search(r"FRONTEND|CLIENT|APP_URL|PUBLIC_URL|(^|_)BASE_URL|ORIGIN|CORS", name):
                env[name] = origin
            # other URLs (databases come from the runner; third-party services stay unset)
        elif value and not _LOCALHOST.search(value) and len(value) < 200:
            env[name] = value
    for name in ("CORS_ORIGIN", "CORS_ORIGINS", "ALLOWED_ORIGINS", "FRONTEND_URL", "CLIENT_URL", "APP_URL", "PUBLIC_URL"):
        if name in env or name in _env_names(files, backend):
            env[name] = origin
    env["PORT"] = str(BACKEND_PORT)
    env["HOST"] = "127.0.0.1"
    return env


def _frontend_api_env(files: dict[str, str], frontend: Part, origin: str) -> dict[str, str]:
    example = _env_example(files, frontend.dir)
    used = _env_names(files, frontend) | {
        m for c in _under(files, frontend.dir).values() for m in re.findall(r"import\.meta\.env\.([A-Z][A-Z0-9_]+)", c)}
    env = {}
    for name in FRONTEND_API_VARS:
        if name in used or name in example:
            sample = example.get(name, "")
            env[name] = origin + ("/api" if sample.rstrip("/").endswith("/api") else "")
    return env


# --------------------------------------------------------------------------------------------- scripts
def _sh(lines: list[str]) -> str:
    return "#!/usr/bin/env bash\nset -euo pipefail\ncd /app\n" + "\n".join(lines) + "\n"


def _build_script(plan: Plan) -> str:
    lines = ['echo "[asf-preview] build started"']
    for part in (plan.backend, plan.frontend):
        if part is None or part.kind == "static":
            continue
        where = shlex.quote(part.dir or ".")
        lines.append(f'echo "[asf-preview] {part.kind} in {part.dir or "."}"')
        if part.install:
            lines.append(f"(cd {where} && {part.install})")
        if part.build:
            lines.append(f"(cd {where} && {part.build})")
    lines.append('echo "[asf-preview] build finished"')
    return _sh(lines)


def _run_script(plan: Plan) -> str:
    lines = []
    if plan.migrations and "postgres" in plan.services:
        lines.append('echo "[asf-preview] preparing the database"')
        for m in plan.migrations:
            q = shlex.quote(m)
            lines.append(f'psql "$DATABASE_URL" -v ON_ERROR_STOP=0 -q -f {q} >/dev/null 2>&1 '
                         f'&& echo "  ran {m}" || echo "  {m} reported errors (continuing)"')
    if plan.backend is not None:
        where = shlex.quote(plan.backend.dir or ".")
        lines.append(f'echo "[asf-preview] starting the app server: {plan.backend.start}"')
        lines.append(f"(cd {where} && exec {plan.backend.start}) &")
        lines.append("BACK=$!")
        lines.append(f'for i in $(seq 1 120); do (echo > /dev/tcp/127.0.0.1/{BACKEND_PORT}) 2>/dev/null && break; '
                     'kill -0 $BACK 2>/dev/null || { echo "[asf-preview] the app server stopped"; wait $BACK; exit 1; }; '
                     'sleep 1; done')
    lines.append("exec node /opt/asf/serve.js")
    return _sh(lines)


# --------------------------------------------------------------------------------------------- entry point
def make_plan(files: dict[str, str], origin: str = PUBLIC_ORIGIN_DEFAULT) -> Plan:
    plan = Plan()
    backends, frontends = _find_node_parts(files)
    candidates = [b for b in backends if b.start]
    py = _find_python_backend(files)
    if py:
        candidates.append(py)
    orphan = _orphan_node_server(files, {f.dir for f in frontends} | {b.dir for b in backends})
    if orphan:
        candidates.append(orphan[0])
    backend = max(candidates, key=lambda b: _backend_score(files, b), default=None)
    if backend is None and backends:
        backend = backends[0]  # reported below as having no way to start
    if orphan and backend is orphan[0]:
        plan.generated[_join(backend.dir, "package.json")] = orphan[1]
        plan.notes.append(f"The server in {backend.dir or 'the project root'} had no package.json, so the preview "
                          "added one listing the packages its code requires.")
    if backend is None and not backends and not frontends:
        static = _static_site(files)
        if static:
            plan.frontend = static
    # Prefer the front end that is not the admin console when there are several.
    if frontends:
        frontends.sort(key=lambda f: (("admin" in f.dir) + ("mobile" in f.dir), f.dir.count("/"), f.dir))
        plan.frontend = frontends[0]
        if len(frontends) > 1:
            plan.notes.append(f"The project has {len(frontends)} web front ends; the preview shows {plan.frontend.dir or 'the root one'}.")
    plan.backend = backend
    if backend and backend.kind in NODE_FULLSTACK.values():
        plan.frontend = None  # Next/Nuxt/Remix/SvelteKit serve their own pages
    if plan.backend is None and plan.frontend is None:
        if any(PurePosixPath(p).name == "pubspec.yaml" for p in files):
            plan.problem = ("This project is a Flutter mobile app with no web part to run. Use the Android or iPhone "
                            "build on the Delivery tab instead.")
        else:
            plan.problem = "No runnable web app or server was found in this project's files."
        return plan
    if plan.backend and not plan.backend.start:
        plan.problem = (f"The server in {plan.backend.dir or 'the project root'} has no start script and no entry file "
                        "that starts listening, so the preview cannot start it.")
        return plan

    plan.services = _services(files, plan.backend)
    if "postgres" in plan.services:
        plan.migrations = _migrations(files)
    plan.env = _backend_env(files, plan.backend, origin)
    plan.env["ASF_PREVIEW"] = "1"
    if plan.backend is not None:
        plan.env["ASF_BACKEND_PORT"] = str(BACKEND_PORT)
    if plan.frontend is not None:
        plan.env["ASF_STATIC_DIR"] = "/app/" + "/".join(x for x in (plan.frontend.dir, plan.frontend.out_dir) if x)
        plan.build_env = _frontend_api_env(files, plan.frontend, origin)
        # Front-end code that calls http://localhost:<port> would reach the visitor's own computer: point it at the
        # preview instead, in the preview copy only.
        for p, c in _under(files, plan.frontend.dir).items():
            if p.endswith((".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".html", ".mjs")) and _LOCALHOST.search(c):
                plan.rewrites[p] = _LOCALHOST.sub(origin, c)
        if plan.rewrites:
            plan.notes.append(f"{len(plan.rewrites)} front-end file(s) called http://localhost; the preview points "
                              "them at the preview address instead.")
    plan.build_env["NODE_ENV"] = "development"  # install dev dependencies needed for building
    if plan.backend is not None and plan.backend.kind in ("node", "next", "nuxt", "remix", "sveltekit"):
        plan.env.setdefault("NODE_ENV", "production")
    plan.generated[".asf-preview/build.sh"] = _build_script(plan)
    plan.generated[".asf-preview/run.sh"] = _run_script(plan)
    return plan
