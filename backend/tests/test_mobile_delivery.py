"""Mobile delivery and customer systems: connections (secrets never leave the platform), the generated build workflow,
test builds with tester download links, and store releases behind approval. GitHub is the in-memory REST fake."""
import base64
import io
import json
import zipfile
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.serialization import pkcs12
from nacl.public import SealedBox
from sqlalchemy import select, update

from app.db import SessionLocal
from app.models import BackgroundJob, ProjectConnection, ReleaseRecord, Task
from app.services import connections, mobile, requirements, runtime, storage
from app.services import github as github_mod
from app.worker import run_once
from tests import stub_github
from tests.conftest import register

REQ = ("Build an Android and iPhone app in Flutter: field staff take a photo of a receipt with the camera, the app "
       "uploads it, the system extracts the data and adds a row to an Excel workbook on OneDrive, and the admin web app "
       "shows every receipt with its sync status. Publish to Google Play and the App Store.")


@pytest.fixture()
def gh(monkeypatch):
    srv, url = stub_github.start()
    monkeypatch.setattr(github_mod, "API", url)
    stub_github.reset()
    yield stub_github.STATE["repo"]
    srv.shutdown()


def drain(n=30):
    for _ in range(n):
        if not run_once():
            return


def _due_now():
    with SessionLocal() as db:
        db.execute(update(BackgroundJob).where(BackgroundJob.status == "queued")
                   .values(run_after=datetime.now(timezone.utc)))
        db.commit()


def _apk_zip(name="app-release.apk", data=b"PK\x03\x04fake-apk-bytes"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, data)
    return buf.getvalue()


def _project(client, org, email, with_repo=True):
    register(client, org, email)
    pid = client.post("/api/v1/projects", json={"name": "Receipt Capture", "requirement": REQ}).json()["id"]
    if with_repo:
        cid = client.post("/api/v1/integrations/github", json={"token": stub_github.TOKEN}).json()["id"]
        repo_id = client.post(f"/api/v1/integrations/github/{cid}/import", json={"full_names": ["acme/shop"]}).json()[0]["id"]
        assert client.patch(f"/api/v1/projects/{pid}", json={"repository_id": repo_id}).status_code == 200
    return pid


def _released_with_flutter_app(pid):
    with SessionLocal() as db:
        from app.models import Project

        p = db.get(Project, pid)
        storage.write_workspace_file(p.tenant_id, p.id, "mobile/pubspec.yaml", "name: receipt_capture\n")
        storage.write_workspace_file(p.tenant_id, p.id, "mobile/lib/main.dart", "void main() {}\n")
        db.add(ReleaseRecord(tenant_id=p.tenant_id, project_id=p.id, version="1.0.0", passed=True, gates={}))
        db.commit()


def test_requirement_brings_in_mobile_admin_web_integrations_and_extraction():
    caps = set(requirements.required_capabilities(REQ, "new_product"))
    assert {"mobile_development", "frontend_development", "third_party_integration", "ai_engineering"} <= caps


def test_plan_has_flutter_app_and_admin_web_with_store_badges(client):
    register(client, "Plan Mobile Org", "planmobile@example.com")
    pid = client.post("/api/v1/projects", json={"name": "Receipts", "requirement": REQ}).json()["id"]
    client.post(f"/api/v1/projects/{pid}/analyse")
    assert client.post(f"/api/v1/projects/{pid}/plan").status_code == 200
    with SessionLocal() as db:
        tasks = {t.key: t for t in db.scalars(select(Task).where(Task.project_id == pid))}
    assert tasks["T-WEB"].title == "Admin web app & public website"
    assert "STORE_ANDROID_URL" in tasks["T-WEB"].objective and "STORE_IOS_URL" in tasks["T-WEB"].objective
    assert "Flutter" in tasks["T-MOB"].objective and "android/" in tasks["T-MOB"].objective
    assert "T-INT" in tasks and "T-AI" in tasks


def test_connections_keep_secrets_out_of_api_and_agent_context(client):
    pid = _project(client, "Conn Org", "conn@example.com", with_repo=False)
    cat = {c["kind"]: c for c in client.get("/api/v1/connections/catalogue").json()}
    assert {"external_database", "microsoft_excel", "google_play", "app_store", "android_signing"} <= set(cat)
    assert client.put(f"/api/v1/projects/{pid}/connections", json={
        "kind": "external_database", "config": {"engine": "postgresql", "host": "db.example.com"}}).status_code == 422
    r = client.put(f"/api/v1/projects/{pid}/connections", json={
        "kind": "external_database", "config": {"engine": "postgresql", "host": "127.0.0.1", "database": "erp",
                                                "username": "app", "mode": "read_only"},
        "secrets": {"password": "S3cret-db-pass!"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["secrets_set"] == ["password"] and "S3cret" not in json.dumps(body)
    assert body["config"]["port"] == "5432"
    r = client.put(f"/api/v1/projects/{pid}/connections", json={
        "kind": "microsoft_excel", "config": {"tenant_id": "t", "client_id": "c", "drive_user": "ops@contoso.com",
                                              "file_path": "/Receipts/receipts.xlsx", "table": "Receipts"},
        "secrets": {"client_secret": "graph-secret-value"}})
    assert r.status_code == 200, r.text
    # updating without the secret keeps the stored one
    r = client.put(f"/api/v1/projects/{pid}/connections", json={
        "kind": "microsoft_excel", "config": {"tenant_id": "t", "client_id": "c2", "drive_user": "ops@contoso.com",
                                              "file_path": "/Receipts/receipts.xlsx", "table": "Receipts"}})
    assert r.status_code == 200 and r.json()["secrets_set"] == ["client_secret"]
    listed = client.get(f"/api/v1/projects/{pid}/connections").json()
    assert "graph-secret-value" not in json.dumps(listed) and "S3cret" not in json.dumps(listed)
    with SessionLocal() as db:
        from app.models import Project

        proj = db.get(Project, pid)
        stored = db.scalars(select(ProjectConnection).where(ProjectConnection.project_id == pid)).all()
        assert all("S3cret" not in c.secrets_enc and "graph-secret" not in c.secrets_enc for c in stored)
        task = Task(tenant_id=proj.tenant_id, project_id=pid, key="T-INT", title="x", kind="develop",
                    capability="third_party_integration", input_context={})
        ctx = runtime.build_context(db, proj, task, include_files=False)
    assert "EXTERNAL_DB_PASSWORD" in ctx and "MS_CLIENT_SECRET" in ctx and "workbook/tables" in ctx
    assert "S3cret-db-pass!" not in ctx and "graph-secret-value" not in ctx


def test_database_connection_test_reports_failure_without_leaking(client):
    pid = _project(client, "DbTest Org", "dbtest@example.com", with_repo=False)
    c = client.put(f"/api/v1/projects/{pid}/connections", json={
        "kind": "external_database", "config": {"engine": "postgresql", "host": "127.0.0.1", "port": "5432",
                                                "database": "asf_test", "username": "asf"},
        "secrets": {"password": "wrong-password"}}).json()
    r = client.post(f"/api/v1/projects/{pid}/connections/{c['id']}/test").json()
    assert r["status"] in ("failed", "verified")  # local test DB may trust local connections
    assert "wrong-password" not in json.dumps(r)
    c2 = client.put(f"/api/v1/projects/{pid}/connections", json={
        "kind": "external_database", "name": "legacy", "config": {"engine": "mysql", "host": "127.0.0.1", "port": "1",
                                                                  "database": "x", "username": "y"},
        "secrets": {"password": "p"}}).json()
    r2 = client.post(f"/api/v1/projects/{pid}/connections/{c2['id']}/test").json()
    assert r2["status"] == "failed" and "Could not connect" in r2["last_test"]["detail"]


def test_private_database_hosts_are_blocked_for_trial_orgs(monkeypatch):
    from app.models import ProjectConnection as PC

    c = PC(kind="external_database", config={"engine": "mysql", "host": "10.0.0.5", "port": "3306"}, secrets_enc="")
    res = connections.run_test(c, allow_private=False)
    assert res["status"] == "failed" and res["detail"].startswith("Blocked")


def test_generated_upload_key_is_a_valid_keystore_and_backup_is_audited(client):
    pid = _project(client, "Key Org", "key@example.com", with_repo=False)
    k = client.post(f"/api/v1/projects/{pid}/connections/android-upload-key")
    assert k.status_code == 201, k.text
    assert k.json()["status"] == "verified" and "keystore_base64" in k.json()["secrets_set"]
    assert client.post(f"/api/v1/projects/{pid}/connections/android-upload-key").status_code == 409
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/v1/projects/{pid}/connections/{k.json()['id']}/upload-key-backup").content))
    readme = z.read("README.txt").decode()
    password = readme.split("Keystore password: ")[1].splitlines()[0]
    key, cert, _ = pkcs12.load_key_and_certificates(z.read("upload-key.p12"), password.encode())
    assert key.key_size == 4096 and cert is not None


def test_test_build_download_link_and_email(client, gh, monkeypatch):
    pid = _project(client, "Build Org", "build@example.com")
    ov = client.get(f"/api/v1/projects/{pid}/mobile").json()
    assert ov["published_branch"] is None
    assert client.post(f"/api/v1/projects/{pid}/mobile/builds", json={"platform": "android"}).status_code == 409
    _released_with_flutter_app(pid)
    assert client.post(f"/api/v1/projects/{pid}/mobile/publish").status_code == 202
    drain()
    # the publication carries the build workflow, on an asf/* branch only
    pushed = {e["path"] for c in gh.trees.values() for e in c}
    assert mobile.WORKFLOW_PATH in pushed and "main" not in [k for k in gh.refs if gh.refs[k] != gh.base_sha]
    assert mobile.WORKFLOW in gh.blobs.values()
    ov = client.get(f"/api/v1/projects/{pid}/mobile").json()
    assert ov["has_mobile_app"] and ov["published_branch"].startswith("asf/")

    b = client.post(f"/api/v1/projects/{pid}/mobile/builds",
                    json={"platform": "android", "api_base_url": "https://api.receipts.example.com"})
    assert b.status_code == 201, b.text
    bid = b.json()["id"]
    assert client.post(f"/api/v1/projects/{pid}/mobile/builds", json={"platform": "android"}).status_code == 409
    drain()
    tag = next(iter(gh.tags))
    assert tag.startswith("asf-build-android-") and gh.tags[tag] == gh.refs[ov["published_branch"]]
    assert gh.variables["ASF_API_BASE_URL"] == "https://api.receipts.example.com"
    assert gh.variables["ASF_APP_ID"] == "io.intelliaadhi.receiptcapture"
    assert gh.secrets == {}  # test builds never receive store credentials
    _due_now()
    drain()  # run still in progress -> watch reschedules without using attempts
    build = client.get(f"/api/v1/projects/{pid}/mobile").json()["builds"][0]
    assert build["status"] == "building" and build["run_url"]
    gh.finish_run(tag, "success", {"android-apk": _apk_zip()})
    _due_now()
    drain()
    build = client.get(f"/api/v1/projects/{pid}/mobile").json()["builds"][0]
    assert build["status"] == "succeeded", build
    art = build["artifacts"][0]
    assert art["name"].endswith(".apk") and art["kind"] == "android-apk"

    link = client.post(f"/api/v1/projects/{pid}/mobile/builds/{bid}/link", params={"artifact_id": art["artifact_id"]}).json()
    path = link["url"].split("/api/v1", 1)[1]
    client.cookies.clear()
    dl = client.get("/api/v1" + path)
    assert dl.status_code == 200 and dl.content == b"PK\x03\x04fake-apk-bytes"
    assert dl.headers["content-type"] == "application/vnd.android.package-archive"
    assert client.get("/api/v1" + path[:-3] + "abc").status_code == 404

    from tests.conftest import login

    login(client, "build@example.com", "TenantPassw0rd!1")
    sent = []
    monkeypatch.setattr("app.mailer.send_mail", lambda to, subject, text, html=None: sent.append((to, subject, text)))
    r = client.post(f"/api/v1/projects/{pid}/mobile/builds/{bid}/share",
                    json={"artifact_id": art["artifact_id"], "emails": ["qa1@example.com", "QA1@example.com", "qa2@example.com"],
                          "note": "Please test the receipt flow"})
    assert r.status_code == 200, r.text
    assert r.json()["sent"] == ["qa1@example.com", "qa2@example.com"]
    assert "/api/v1/public/mobile-downloads/" in sent[0][2] and "Android" in sent[0][1]


def test_store_release_needs_details_and_approval_and_seals_secrets(client, gh):
    pid = _project(client, "Store Org", "store@example.com")
    _released_with_flutter_app(pid)
    client.post(f"/api/v1/projects/{pid}/mobile/publish")
    drain()
    r = client.post(f"/api/v1/projects/{pid}/mobile/builds", json={"platform": "android", "purpose": "store"})
    assert r.status_code == 409 and "Google Play" in r.json()["detail"]
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    sa = json.dumps({"client_email": "release@acme.iam.gserviceaccount.com", "private_key": pem})
    assert client.put(f"/api/v1/projects/{pid}/connections", json={
        "kind": "google_play", "config": {"package_name": "com.acme.receipts", "track": "internal"},
        "secrets": {"service_account_json": sa}}).status_code == 200
    client.post(f"/api/v1/projects/{pid}/connections/android-upload-key")
    r = client.post(f"/api/v1/projects/{pid}/mobile/builds", json={"platform": "android", "purpose": "store"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "awaiting_approval"
    drain()
    assert gh.tags == {} and gh.secrets == {}  # nothing happens before approval
    ap = [a for a in client.get("/api/v1/approvals?status=pending").json() if a["kind"] == "store_release"][0]
    assert "Google Play" in ap["title"] and ap["risk"] == "high"
    assert client.post(f"/api/v1/approvals/{ap['id']}/decide", json={"decision": "approved"}).status_code == 200
    drain()
    tag = next(iter(gh.tags))
    assert tag.startswith("asf-store-android-")
    assert gh.variables["ASF_APP_ID"] == "com.acme.receipts" and gh.variables["ASF_PLAY_TRACK"] == "internal"
    assert {"ASF_ANDROID_KEYSTORE_BASE64", "ASF_PLAY_SERVICE_ACCOUNT_JSON", "ASF_ANDROID_KEY_ALIAS"} <= set(gh.secrets)
    opened = SealedBox(gh.secret_key).decrypt(base64.b64decode(gh.secrets["ASF_PLAY_SERVICE_ACCOUNT_JSON"])).decode()
    assert json.loads(opened)["client_email"] == "release@acme.iam.gserviceaccount.com"
    gh.finish_run(tag, "success", {"android-aab": _apk_zip("app-release.aab", b"aab")})
    _due_now()
    drain()
    build = client.get(f"/api/v1/projects/{pid}/mobile").json()["builds"][0]
    assert build["status"] == "published" and build["artifacts"][0]["name"].endswith(".aab")


def test_failed_build_reports_the_run(client, gh):
    pid = _project(client, "Fail Org", "failbuild@example.com")
    _released_with_flutter_app(pid)
    client.post(f"/api/v1/projects/{pid}/mobile/publish")
    drain()
    client.post(f"/api/v1/projects/{pid}/mobile/builds", json={"platform": "ios"})
    drain()
    tag = next(iter(gh.tags))
    assert tag.startswith("asf-build-ios-")
    gh.finish_run(tag, "failure")
    _due_now()
    drain()
    build = client.get(f"/api/v1/projects/{pid}/mobile").json()["builds"][0]
    assert build["status"] == "failed" and "failed on GitHub" in build["error"] and build["run_url"]


def test_publication_hides_personal_email_and_republish_fast_forwards(gh):
    from app.services.github import GitHub

    g = GitHub(stub_github.TOKEN)
    g.publish("acme/shop", "main", "asf/shop-1", {"a.txt": "1"}, "first", "PR", "body")
    first = gh.refs["asf/shop-1"]
    g.publish("acme/shop", "main", "asf/shop-1", {"a.txt": "2"}, "second", "PR", "body")
    second = gh.commits[gh.refs["asf/shop-1"]]
    assert second["parents"] == [first]
    assert second["author"]["email"] == "7+acme-bot@users.noreply.github.com" == second["committer"]["email"]


def test_updating_an_existing_actions_variable_accepts_204(gh):
    from app.services.github import GitHub

    assert GitHub(stub_github.TOKEN).patch("/repos/acme/shop/actions/variables/ASF_APP_ID",
                                            {"name": "ASF_APP_ID", "value": "x"}) == {}


def test_a_build_whose_job_died_does_not_block_the_next_one(client, gh):
    from app.models import BackgroundJob, MobileBuild

    pid = _project(client, "Stale Org", "stalebuild@example.com")
    _released_with_flutter_app(pid)
    client.post(f"/api/v1/projects/{pid}/mobile/publish")
    drain()
    first = client.post(f"/api/v1/projects/{pid}/mobile/builds", json={"platform": "android"}).json()
    with SessionLocal() as db:  # the job gave up (as after an unexpected error) and left the build queued
        for j in db.query(BackgroundJob).filter(BackgroundJob.project_id == pid, BackgroundJob.kind == "mobile_build"):
            j.status = "failed"
        db.commit()
    r = client.post(f"/api/v1/projects/{pid}/mobile/builds", json={"platform": "android"})
    assert r.status_code == 201, r.text
    with SessionLocal() as db:
        assert db.get(MobileBuild, first["id"]).status == "failed"
