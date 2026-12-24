"""Portability: workspaces and artifacts on an S3-compatible store (moto), so api and worker need no shared disk;
migration from the local volume; and per-role model servers."""
import io
import zipfile

import pytest
from moto import mock_aws

from app.config import get_settings
from app.db import SessionLocal
from app.models import Artifact
from app.services import model_gateway, storage


@pytest.fixture()
def s3(monkeypatch):
    with mock_aws():
        import boto3

        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="asf-test")
        s = get_settings()
        for k, v in {"storage_backend": "s3", "s3_bucket": "asf-test", "s3_prefix": "prod", "s3_region": "us-east-1",
                     "s3_access_key_id": "x", "s3_secret_access_key": "y"}.items():
            monkeypatch.setattr(s, k, v)
        storage.reset_backend()
        yield boto3.client("s3", region_name="us-east-1")
    storage.reset_backend()


def test_workspace_and_artifacts_live_in_object_storage(s3, client):
    from tests.conftest import register

    register(client, "S3 Org", "s3org@example.com")
    pid = client.post("/api/v1/projects", json={"name": "S3 Project", "requirement": "Build a web app with login."}).json()["id"]
    with SessionLocal() as db:
        from app.models import Project

        p = db.get(Project, pid)
        storage.write_workspace_file(p.tenant_id, pid, "web/index.html", "<h1>Hi</h1>")
        storage.write_workspace_file(p.tenant_id, pid, "api/main.py", "print('ok')\n")
        with pytest.raises(ValueError):
            storage.write_workspace_file(p.tenant_id, pid, "../escape.txt", "x")
        art = storage.store_bytes(db, p.tenant_id, pid, "report", "r.md", b"# report")
        db.commit()
        aid, tenant = art.id, p.tenant_id
        assert art.path == f"{tenant}/{pid}/artifacts/{art.sha256[:16]}_r.md"  # a key, not a disk path
        with storage.materialized_workspace(tenant, pid) as d:
            assert (d / "web/index.html").read_text() == "<h1>Hi</h1>"
    keys = {o["Key"] for o in s3.list_objects_v2(Bucket="asf-test")["Contents"]}
    assert f"prod/{tenant}/{pid}/workspace/web/index.html" in keys
    head = s3.head_object(Bucket="asf-test", Key=f"prod/{tenant}/{pid}/workspace/api/main.py")
    assert head["ServerSideEncryption"] == "AES256"
    assert storage.read_workspace(tenant, pid) == {"api/main.py": "print('ok')\n", "web/index.html": "<h1>Hi</h1>"}
    tree = client.get(f"/api/v1/projects/{pid}/workspace").json()
    assert [t["path"] for t in tree] == ["api/main.py", "web/index.html"]
    assert client.get(f"/api/v1/projects/{pid}/workspace/file", params={"path": "web/index.html"}).json()["content"] == "<h1>Hi</h1>"
    dl = client.get(f"/api/v1/projects/{pid}/artifacts/{aid}/download")
    assert dl.status_code == 200 and dl.content == b"# report" and "attachment" in dl.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(storage.zip_workspace(tenant, pid, {"MANIFEST.json": "{}"})))
    assert sorted(z.namelist()) == ["MANIFEST.json", "api/main.py", "web/index.html"]


def test_migration_copies_local_files_and_rewrites_paths(tmp_path, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "artifact_dir", str(tmp_path))
    storage.reset_backend()
    with SessionLocal() as db:
        from app.models import Project, Tenant

        t = db.query(Tenant).first()
        p = db.query(Project).filter(Project.tenant_id == t.id).first() or db.query(Project).first()
        storage.write_workspace_file(p.tenant_id, p.id, "README.md", "# local")
        art = storage.store_bytes(db, p.tenant_id, p.id, "report", "old.md", b"old bytes")
        art.path = str(tmp_path / art.path)  # an older row with an absolute local path
        db.commit()
        aid, tenant, pid = art.id, p.tenant_id, p.id
    assert storage.read_artifact(_art(aid)) == b"old bytes"  # legacy absolute paths still work
    with mock_aws():
        import boto3

        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="asf-mig")
        for k, v in {"storage_backend": "s3", "s3_bucket": "asf-mig", "s3_prefix": "", "s3_region": "us-east-1",
                     "s3_access_key_id": "x", "s3_secret_access_key": "y"}.items():
            monkeypatch.setattr(s, k, v)
        storage.reset_backend()
        from app import storage_migrate

        storage_migrate.main([])  # rows from other tests may point at files this temp volume never had
        a = _art(aid)
        assert not a.path.startswith("/") and storage.read_artifact(a) == b"old bytes"
        assert storage.read_workspace(tenant, pid)["README.md"] == "# local"
    storage.reset_backend()


def _art(aid):
    with SessionLocal() as db:
        a = db.get(Artifact, aid)
        db.expunge(a)
        return a


def test_each_model_role_can_use_its_own_server(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "local_model_url", "http://shared:11434")
    monkeypatch.setattr(s, "local_model_url_review", "http://review-box:11434")
    assert model_gateway.local_provider("review").base_url == "http://review-box:11434"
    assert model_gateway.local_provider("code").base_url == "http://shared:11434"
    # the shared server is the backup when the role's own server is down, before any paid provider
    chain = model_gateway.resolve_chain(None, None, "review")
    assert [c.base_url for c in chain[:2]] == ["http://review-box:11434", "http://shared:11434"]
    assert all(c.model == s.local_model_review for c in chain[:2])
    monkeypatch.setattr(s, "local_model_threads_review", 3)
    monkeypatch.setattr(s, "local_model_threads", 4)
    own, shared = model_gateway.local_providers("review")
    assert (own.num_thread, shared.num_thread) == (3, 4)  # each server gets threads for its own CPU cap
    monkeypatch.setattr(s, "local_model_url", "")
    assert model_gateway.local_provider("code") is None and s.local_models_enabled
    assert model_gateway.local_provider("review").base_url == "http://review-box:11434"


def test_worker_roles_split_tasks_and_jobs(monkeypatch):
    from app import worker

    s = get_settings()
    monkeypatch.setattr(s, "worker_roles", "jobs")
    assert worker.roles() == {"jobs"}
    monkeypatch.setattr(s, "worker_roles", "tasks")
    assert worker.roles() == {"tasks"}
    monkeypatch.setattr(s, "worker_roles", "bogus")
    assert worker.roles() == {"tasks", "jobs"}


def test_local_model_check_reports_speed_and_memory(monkeypatch):
    import httpx

    s = get_settings()
    monkeypatch.setattr(s, "local_model_url", "http://shared:11434")
    monkeypatch.setattr(s, "local_model_threads", 4)
    sent = []

    def post(url, json=None, timeout=None):
        sent.append(json)
        return httpx.Response(200, json={"response": "OK.", "eval_count": 40, "eval_duration": 8_000_000_000,
                                         "load_duration": 30_000_000_000}, request=httpx.Request("POST", url))

    def get(url, timeout=None):
        return httpx.Response(200, json={"models": [{"name": s.local_model_code, "size": 20 * 1024**3}]},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "get", get)
    rows = model_gateway.check_local_models()
    code = next(r for r in rows if r["role"] == "code")
    assert code["ok"] and code["tokens_per_second"] == 5.0 and code["load_seconds"] == 30.0 and code["memory_gb"] == 20.0
    assert all(b["options"]["num_thread"] == 4 and b["options"]["num_ctx"] == s.local_model_context for b in sent)


def test_unreachable_role_server_falls_back_to_shared_ollama_not_paid(monkeypatch):
    """The general role's own server is down: the same model runs on the shared server; no paid provider is called."""
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = []

    class Ollama(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):  # noqa: N802
            body = _json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            data = _json.dumps({"message": {"content": '{"ok": true}'}, "prompt_eval_count": 10, "eval_count": 5,
                                "done": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    s = get_settings()
    monkeypatch.setattr(s, "local_model_url", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setattr(s, "local_model_url_general", "http://127.0.0.1:9")  # nothing listens here
    monkeypatch.setattr(s, "local_model_threads_general", 3)
    monkeypatch.setattr(s, "local_model_threads", 4)
    paid = []
    for name in ("_anthropic", "_openai_compatible"):
        monkeypatch.setattr(model_gateway, name, lambda *a, **k: paid.append(a) or (_ for _ in ()).throw(AssertionError))
    try:
        out = model_gateway.complete_json(None, None, "system", "say ok", role="general")
    finally:
        srv.shutdown()
    assert out.data == {"ok": True} and out.source == "local" and not paid
    assert seen[0]["model"] == s.local_model_general and seen[0]["options"]["num_thread"] == 4
    assert len(out.attempts) == 1  # one failed try on the role's own server, then the shared one answered
