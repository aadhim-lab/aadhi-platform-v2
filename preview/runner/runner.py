"""ASF preview runner.

Builds and runs one generated app per preview in capped Docker containers:

* build: the app's install/build script runs with internet access (to fetch packages), capped, time-limited;
* run: the app (and a throwaway database if it needs one) runs on its own internal Docker network with no
  internet access. Only the preview gateway is attached to that network, under the alias ``p-<key>``;
* every preview is removed when it expires (24 hours by default) or is stopped.

The runner is the only component with the Docker socket. It listens on the platform's private network and
every call needs the shared ``ASF_PREVIEW_RUNNER_TOKEN``. It never mounts host paths into a preview and never
passes platform secrets to one.
"""
from __future__ import annotations

import hmac
import io
import json
import logging
import os
import re
import secrets
import tarfile
import threading
import time
from dataclasses import asdict, dataclass, field

import docker
import httpx
from docker.errors import APIError, ImageNotFound, NotFound
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile

log = logging.getLogger("asf.preview")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

TOKEN = os.environ.get("ASF_PREVIEW_RUNNER_TOKEN", "")
# Without a shared token, the runner asks the platform whether a request's signature is genuine.
PLATFORM_URL = os.environ.get("ASF_PLATFORM_URL", "http://api:8000").rstrip("/")
BASE_IMAGE = os.environ.get("ASF_PREVIEW_BASE_IMAGE", "ghcr.io/aadhim-lab/aadhi-platform-v2/preview-base:feat-asf-platform")
GATEWAY = os.environ.get("ASF_PREVIEW_GATEWAY_CONTAINER", "")  # container name or id of the gateway
MAX_ACTIVE = int(os.environ.get("ASF_PREVIEW_MAX_ACTIVE", "2"))
TTL_HOURS = float(os.environ.get("ASF_PREVIEW_TTL_HOURS", "24"))
BUILD_TIMEOUT = int(os.environ.get("ASF_PREVIEW_BUILD_TIMEOUT", "900"))
START_TIMEOUT = int(os.environ.get("ASF_PREVIEW_START_TIMEOUT", "180"))
APP_MEM = os.environ.get("ASF_PREVIEW_APP_MEM", "768m")
APP_CPUS = float(os.environ.get("ASF_PREVIEW_APP_CPUS", "1"))
BUILD_MEM = os.environ.get("ASF_PREVIEW_BUILD_MEM", "2g")
BUILD_CPUS = float(os.environ.get("ASF_PREVIEW_BUILD_CPUS", "1.5"))
SIDECAR_MEM = os.environ.get("ASF_PREVIEW_SIDECAR_MEM", "256m")
LABEL = "asf.preview"
KEY_RE = re.compile(r"^[a-z0-9]{32}$")
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
SIDECARS = {
    "postgres": {"image": "postgres:16-alpine", "aliases": ["db", "postgres", "postgresql"], "port": 5432},
    "redis": {"image": "redis:7-alpine", "aliases": ["redis", "cache"], "port": 6379},
    "mongo": {"image": "mongo:7", "aliases": ["mongo", "mongodb"], "port": 27017},
    "mysql": {"image": "mysql:8.4", "aliases": ["mysql", "mariadb"], "port": 3306},
}
HARDENING = {
    "cap_drop": ["ALL"],
    "security_opt": ["no-new-privileges:true"],
    "pids_limit": 512,
    "init": True,
    "log_config": {"type": "json-file", "config": {"max-size": "5m", "max-file": "1"}},
}
LOG_TAIL = 400

client = docker.from_env()
app = FastAPI(title="ASF preview runner", docs_url=None, redoc_url=None, openapi_url=None)
_lock = threading.Lock()


@dataclass
class Preview:
    key: str
    project: str
    status: str = "queued"  # queued, building, starting, running, failed, stopped
    step: str = ""
    error: str = ""
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    build_log: str = ""
    app_log: str = ""


_previews: dict[str, Preview] = {}


_verified: dict[str, float] = {}


def _verify(key: str, authorization: str) -> None:
    """A request is allowed with the shared token, or with the platform's signature for that preview key."""
    if TOKEN:
        if hmac.compare_digest(authorization, f"Bearer {TOKEN}"):
            return
        raise HTTPException(401, "unauthorized")
    sig = authorization.removeprefix("Signature ").strip()
    if not KEY_RE.match(key) or not re.fullmatch(r"[a-f0-9]{64}", sig):
        raise HTTPException(401, "unauthorized")
    cache_key = f"{key}:{sig}"
    if _verified.get(cache_key, 0) > time.time():
        return
    try:
        r = httpx.post(f"{PLATFORM_URL}/api/v1/previews/verify", json={"key": key, "signature": sig}, timeout=10)
    except httpx.HTTPError:
        raise HTTPException(503, "platform not reachable") from None
    if r.status_code != 200:
        raise HTTPException(401, "unauthorized")
    _verified[cache_key] = time.time() + 600


def _names(key: str) -> dict[str, str]:
    return {"net": f"asfp-{key}", "vol": f"asfp-{key}-app", "app": f"asfp-{key}-app", "build": f"asfp-{key}-build",
            "alias": f"p-{key}"}


def _labels(p: Preview, role: str) -> dict[str, str]:
    return {LABEL: p.key, f"{LABEL}.role": role, f"{LABEL}.project": p.project[:64],
            f"{LABEL}.expires": str(int(p.expires_at))}


def _tail(text: str, n: int = LOG_TAIL) -> str:
    lines = text.splitlines()
    return "\n".join(lines[-n:])


def _pull(image: str) -> None:
    try:
        client.images.get(image)
    except ImageNotFound:
        log.info("pulling %s", image)
        client.images.pull(image)


def _clean_env(env: dict) -> dict[str, str]:
    out = {}
    for k, v in (env or {}).items():
        if ENV_NAME_RE.match(str(k)) and isinstance(v, (str, int, float, bool)):
            out[str(k)] = str(v)[:4000]
    return out


def _destroy(key: str) -> None:
    """Remove every container, the network and the volume of one preview. Safe to call twice."""
    n = _names(key)
    for c in client.containers.list(all=True, filters={"label": f"{LABEL}={key}"}):
        try:
            c.remove(force=True)
        except NotFound:
            pass
    try:
        net = client.networks.get(n["net"])
        if GATEWAY:
            try:
                net.disconnect(GATEWAY, force=True)
            except (APIError, NotFound):
                pass
        net.remove()
    except NotFound:
        pass
    for v in client.volumes.list(filters={"label": f"{LABEL}={key}"}):
        try:
            v.remove(force=True)
        except (APIError, NotFound):
            pass


def _run_build(p: Preview, n: dict, env: dict[str, str]) -> None:
    p.status, p.step = "building", "Installing packages and building"
    c = client.containers.run(
        BASE_IMAGE, ["bash", "/app/.asf-preview/build.sh"], name=n["build"], detach=True,
        volumes={n["vol"]: {"bind": "/app", "mode": "rw"}}, working_dir="/app", environment=env,
        mem_limit=BUILD_MEM, memswap_limit=BUILD_MEM, nano_cpus=int(BUILD_CPUS * 1e9),
        labels=_labels(p, "build"), network_mode="bridge", **HARDENING)
    deadline = time.time() + BUILD_TIMEOUT
    while True:
        c.reload()
        p.build_log = _tail(c.logs().decode("utf-8", "replace"))
        if c.status == "exited":
            break
        if time.time() > deadline:
            c.kill()
            raise RuntimeError(f"The build took longer than {BUILD_TIMEOUT // 60} minutes and was stopped.")
        time.sleep(3)
    code = c.wait().get("StatusCode", 1)
    p.build_log = _tail(c.logs().decode("utf-8", "replace"))
    c.remove(force=True)
    if code != 0:
        raise RuntimeError(f"The build failed (exit code {code}). The end of the build log shows why.")


def _start_sidecars(p: Preview, n: dict, services: list[str]) -> dict[str, str]:
    env: dict[str, str] = {}
    for name in services:
        spec = SIDECARS.get(name)
        if not spec:
            continue
        _pull(spec["image"])
        password = secrets.token_hex(16)
        s_env, tmpfs = {}, {}
        if name == "postgres":
            s_env = {"POSTGRES_USER": "app", "POSTGRES_PASSWORD": password, "POSTGRES_DB": "app"}
            tmpfs = {"/var/lib/postgresql/data": "size=512m"}
            url = f"postgresql://app:{password}@db:5432/app"
            env.update({"DATABASE_URL": url, "POSTGRES_URL": url, "PGHOST": "db", "PGPORT": "5432", "PGUSER": "app",
                        "PGPASSWORD": password, "PGDATABASE": "app", "DB_HOST": "db", "DB_PORT": "5432", "DB_USER": "app",
                        "DB_USERNAME": "app", "DB_PASSWORD": password, "DB_NAME": "app", "DB_DATABASE": "app",
                        "POSTGRES_HOST": "db", "POSTGRES_USER": "app", "POSTGRES_PASSWORD": password, "POSTGRES_DB": "app"})
        elif name == "mysql":
            s_env = {"MYSQL_ROOT_PASSWORD": secrets.token_hex(16), "MYSQL_USER": "app", "MYSQL_PASSWORD": password,
                     "MYSQL_DATABASE": "app"}
            tmpfs = {"/var/lib/mysql": "size=512m"}
            env.setdefault("DATABASE_URL", f"mysql://app:{password}@mysql:3306/app")
            env.update({"MYSQL_HOST": "mysql", "MYSQL_USER": "app", "MYSQL_PASSWORD": password, "MYSQL_DATABASE": "app"})
        elif name == "redis":
            env.update({"REDIS_URL": "redis://redis:6379", "REDIS_HOST": "redis", "REDIS_PORT": "6379"})
        elif name == "mongo":
            tmpfs = {"/data/db": "size=512m"}
            env.update({"MONGODB_URI": "mongodb://mongo:27017/app", "MONGO_URI": "mongodb://mongo:27017/app",
                        "MONGO_URL": "mongodb://mongo:27017/app"})
        c = client.containers.create(
            spec["image"], name=f"asfp-{p.key}-{name}", environment=s_env, tmpfs=tmpfs,
            mem_limit=SIDECAR_MEM if name not in ("mongo", "mysql") else "512m", nano_cpus=int(0.5e9),
            labels=_labels(p, name), network=n["net"], networking_config=_endpoint(n["net"], spec["aliases"]),
            pids_limit=256, security_opt=["no-new-privileges:true"], log_config=HARDENING["log_config"])
        c.start()
        _wait_port(c, spec["port"], name)
    return env


def _endpoint(net: str, aliases: list[str]) -> dict:
    return {net: client.api.create_endpoint_config(aliases=aliases)}


def _wait_port(c, port: int, name: str, timeout: int = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        c.reload()
        if c.status == "exited":
            raise RuntimeError(f"The preview {name} database stopped while starting.")
        code, _ = c.exec_run(["sh", "-c", f"nc -z 127.0.0.1 {port} 2>/dev/null || "
                              f"(echo > /dev/tcp/127.0.0.1/{port}) 2>/dev/null"], user="0")
        if code == 0:
            return
        time.sleep(2)
    raise RuntimeError(f"The preview {name} database did not start in time.")


def _start_app(p: Preview, n: dict, env: dict[str, str]) -> None:
    p.status, p.step = "starting", "Starting the app"
    c = client.containers.create(
        BASE_IMAGE, ["bash", "/app/.asf-preview/run.sh"], name=n["app"], working_dir="/app", environment=env,
        volumes={n["vol"]: {"bind": "/app", "mode": "rw"}}, mem_limit=APP_MEM, memswap_limit=APP_MEM,
        nano_cpus=int(APP_CPUS * 1e9), labels=_labels(p, "app"), network=n["net"],
        networking_config=_endpoint(n["net"], [n["alias"], "app"]), **HARDENING)
    c.start()
    deadline = time.time() + START_TIMEOUT
    backend_port = env.get("ASF_BACKEND_PORT", "")
    while time.time() < deadline:
        c.reload()
        p.app_log = _tail(c.logs().decode("utf-8", "replace"))
        if c.status == "exited":
            raise RuntimeError("The app stopped while starting. The end of the app log shows why.")
        front, _ = c.exec_run(["curl", "-s", "-o", "/dev/null", "-m", "3", "http://127.0.0.1:8080/"])
        back = 0
        if backend_port:
            back, _ = c.exec_run(["bash", "-c", f"(echo > /dev/tcp/127.0.0.1/{backend_port}) 2>/dev/null"])
        if front == 0 and back == 0:
            return
        time.sleep(3)
    raise RuntimeError(f"The app did not answer within {START_TIMEOUT // 60} minutes. The app log shows what it did.")


def _launch(p: Preview, bundle: bytes, plan: dict) -> None:
    n = _names(p.key)
    try:
        _pull(BASE_IMAGE)
        labels = _labels(p, "volume")
        client.volumes.create(n["vol"], labels=labels)
        # Load the app's files into the volume through a stopped container (no host paths involved).
        loader = client.containers.create(BASE_IMAGE, ["true"], name=f"asfp-{p.key}-load",
                                          volumes={n["vol"]: {"bind": "/app", "mode": "rw"}}, labels=_labels(p, "load"))
        try:
            if not loader.put_archive("/app", bundle):
                raise RuntimeError("Could not load the app's files.")
        finally:
            loader.remove(force=True)
        env = _clean_env(plan.get("env"))
        _run_build(p, n, _clean_env(plan.get("build_env")) | env)
        client.networks.create(n["net"], driver="bridge", internal=True, labels=_labels(p, "network"),
                               options={"com.docker.network.bridge.enable_icc": "true"})
        p.step = "Starting the database" if plan.get("services") else p.step
        env |= _start_sidecars(p, n, [s for s in plan.get("services", []) if s in SIDECARS])
        if GATEWAY:
            client.networks.get(n["net"]).connect(GATEWAY)
        _start_app(p, n, env)
        p.status, p.step = "running", "Running"
        log.info("preview %s running for project %s", p.key, p.project)
    except Exception as e:  # noqa: BLE001 - every failure is reported to the platform and cleaned up
        log.warning("preview %s failed: %s", p.key, e)
        try:
            c = client.containers.get(n["app"])
            p.app_log = _tail(c.logs().decode("utf-8", "replace"))
        except (NotFound, APIError):
            pass
        p.status, p.error = "failed", str(e)[:1000] if isinstance(e, RuntimeError) else f"Preview error: {e}"[:1000]
        _destroy(p.key)


def _attach_gateway() -> None:
    """Keep the gateway attached to every running preview's network (it loses them when it is recreated)."""
    if not GATEWAY:
        return
    try:
        gw = client.containers.get(GATEWAY)
    except NotFound:
        return
    attached = set((gw.attrs.get("NetworkSettings") or {}).get("Networks", {}))
    for net in client.networks.list(filters={"label": LABEL}):
        if net.name not in attached:
            try:
                net.connect(gw)
            except APIError as e:
                log.warning("could not attach gateway to %s: %s", net.name, e)


def _reaper() -> None:
    while True:
        time.sleep(30)
        now = time.time()
        _attach_gateway()
        try:
            seen = {c.labels.get(LABEL): float(c.labels.get(f"{LABEL}.expires", "0") or 0)
                    for c in client.containers.list(all=True, filters={"label": LABEL})}
            for key, exp in seen.items():
                if key and exp and exp < now:
                    log.info("preview %s expired", key)
                    _destroy(key)
                    if key in _previews:
                        _previews[key].status, _previews[key].step = "stopped", "Expired"
            with _lock:
                for key, p in list(_previews.items()):
                    if p.status in ("failed", "stopped") and now - p.created_at > TTL_HOURS * 3600 + 3600:
                        _previews.pop(key, None)
        except Exception as e:  # noqa: BLE001 - keep reaping
            log.warning("reaper: %s", e)


def _recover() -> None:
    """After a runner restart, previews whose app container still runs are listed as running again."""
    for c in client.containers.list(filters={"label": f"{LABEL}.role=app"}):
        key = c.labels.get(LABEL, "")
        if KEY_RE.match(key):
            _previews[key] = Preview(key=key, project=c.labels.get(f"{LABEL}.project", ""), status="running",
                                     step="Running", expires_at=float(c.labels.get(f"{LABEL}.expires", "0") or 0))
    for c in client.containers.list(all=True, filters={"label": f"{LABEL}.role=build"}):
        _destroy(c.labels.get(LABEL, ""))  # an interrupted build cannot be resumed


def _prepull() -> None:
    for image in [BASE_IMAGE, SIDECARS["postgres"]["image"]]:
        try:
            client.images.pull(image)  # refresh, so the first preview after a deploy does not wait for a download
        except APIError as e:
            log.warning("could not pull %s: %s", image, e)


@app.on_event("startup")
def _startup() -> None:
    _recover()
    threading.Thread(target=_reaper, daemon=True).start()
    threading.Thread(target=_prepull, daemon=True).start()


def _active() -> int:
    return sum(1 for p in _previews.values() if p.status in ("queued", "building", "starting", "running"))


@app.get("/v1/health")
def health() -> dict:
    client.ping()
    return {"ok": True, "active": _active(), "max_active": MAX_ACTIVE}


@app.post("/v1/previews", status_code=202)
async def create(key: str = Form(...), project: str = Form(...), plan: str = Form(...),
                 bundle: UploadFile = File(...), authorization: str = Header(default="")) -> dict:
    if not KEY_RE.match(key):
        raise HTTPException(400, "bad key")
    _verify(key, authorization)
    try:
        plan_d = json.loads(plan)
    except ValueError:
        raise HTTPException(400, "bad plan") from None
    data = await bundle.read()
    if len(data) > 200 * 1024 * 1024:
        raise HTTPException(413, "bundle too large")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
            for m in tf.getmembers():
                if m.name.startswith("/") or ".." in m.name.split("/") or m.issym() or m.islnk() or m.isdev():
                    raise HTTPException(400, "unsafe bundle")
    except tarfile.TarError:
        raise HTTPException(400, "bundle is not a tar archive") from None
    with _lock:
        # One preview per project: a new one replaces the old one.
        for old in [k for k, p in _previews.items() if p.project == project]:
            _destroy(old)
            _previews.pop(old, None)
        if _active() >= MAX_ACTIVE:
            raise HTTPException(429, f"All {MAX_ACTIVE} preview slots are in use. Try again later.")
        p = Preview(key=key, project=project, expires_at=time.time() + TTL_HOURS * 3600)
        _previews[key] = p
    threading.Thread(target=_launch, args=(p, data, plan_d), daemon=True).start()
    return _out(p)


def _out(p: Preview) -> dict:
    d = asdict(p)
    d.pop("key", None)
    return d


@app.get("/v1/previews/{key}")
def get(key: str, authorization: str = Header(default="")) -> dict:
    _verify(key, authorization)
    p = _previews.get(key)
    if not p:
        raise HTTPException(404, "not found")
    if p.status == "running":
        try:
            c = client.containers.get(_names(key)["app"])
            p.app_log = _tail(c.logs().decode("utf-8", "replace"))
            if c.status == "exited":
                p.status, p.error = "failed", "The app stopped. The end of the app log shows why."
                _destroy(key)
        except NotFound:
            p.status, p.step = "stopped", "Stopped"
    return _out(p)


@app.delete("/v1/previews/{key}")
def delete(key: str, authorization: str = Header(default="")) -> dict:
    if not KEY_RE.match(key):
        raise HTTPException(400, "bad key")
    _verify(key, authorization)
    _destroy(key)
    p = _previews.get(key)
    if p:
        p.status, p.step = "stopped", "Stopped"
    return {"ok": True}
