"""App integrity checks: the mistakes that broke the first Kalandurai build are each caught, with no false alarms on
the same app once fixed, and Android screen sharing gets its foreground service automatically."""
import xml.etree.ElementTree as ET

from app.services import integrity
from app.services import mobile_platform_setup as setup
from tests.test_android_platform import TEMPLATE_MANIFEST

A = "{http://schemas.android.com/apk/res/android}"

# What the platform first generated for Kalandurai, cut down to the lines that broke it.
BROKEN = {
    "src/app.js": "const express = require('express');\nconst { errorMiddleware } = require('./middleware/errorMiddleware');\n"
                  "const authRoutes = require('./routes/authRoutes');\nconst app = express();\n"
                  "app.use('/api/auth', authRoutes);\napp.listen(process.env.PORT || 3000);\n",
    "src/routes/authRoutes.js": "const express = require('express');\nconst router = express.Router();\n"
                                "const { login, logout } = require('../controllers/authController');\n"
                                "router.post('/login', login);\nmodule.exports = router;\n",
    "src/controllers/authController.js": "const logger = require('../utils/logger');\n"
                                         "exports.login = (req, res) => res.json({});\n",
    "mobile/pubspec.yaml": "name: kalandurai\ndependencies:\n  livekit_client: ^2.0.0\n",
    "mobile/lib/main.dart": "void main() {\n  final url = String.fromEnvironment('API_BASE_URL');\n}\n",
    "mobile/lib/services/meeting_service.dart": "class MeetingService {\n  static const base = 'http://localhost:3000/api';\n"
                                                "  Future list() => http.get(Uri.parse('$base/meetings'));\n}\n",
    "mobile/lib/services/auth_service.dart":
        "class AuthService {\n  static const base = 'https://api.example.com/api';\n"
        "  Future<void> signup(String email, String password, String firstName, String lastName) async {\n"
        "    await ApiClient.post('/auth/register', {'email': email});\n  }\n"
        "  Future<void> login(String email, String password) async { await ApiClient.post('/auth/login', {}); }\n}\n",
    "mobile/lib/screens/signup_screen.dart":
        "void submit() {\n  AuthService().signup(_firstNameController.text.trim(), _lastNameController.text.trim(),\n"
        "      _emailController.text.trim(), _passwordController.text);\n}\n"
        "String? check(String v) => RegExp(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\\. [a-zA-Z]{2,}$').hasMatch(v) ? null "
        ": 'Enter a valid email';\n",
    "mobile/lib/screens/home_screen.dart": "final meetings = [Meeting(title: 'Team Standup', host: 'John Doe')];\n",
    "mobile/lib/screens/meeting_room_screen.dart": "Future share() async { await room.localParticipant!"
                                                   ".setScreenShareEnabled(true); }\n",
}

FIXED = {
    "server/package.json": '{"name": "k", "scripts": {"start": "node server.js"}, "dependencies": {"express": "^4"}}',
    "server/server.js": "const express = require('express');\nconst app = express();\nconst auth = express.Router();\n"
                        "auth.post(['/register', '/signup'], (q, r) => r.json({}));\nauth.post('/login', (q, r) => r.json({}));\n"
                        "app.use(['/auth', '/api/auth'], auth);\nconst meetings = express.Router();\n"
                        "meetings.get('/', (q, r) => r.json([]));\nmeetings.post('/join', (q, r) => r.json({}));\n"
                        "app.use('/api/meetings', meetings);\napp.listen(process.env.PORT || 3000);\n",
    "mobile/pubspec.yaml": "name: kalandurai\ndependencies:\n  livekit_client: ^2.0.0\n  flutter_background: ^1.3.1\n",
    "mobile/platform/android_manifest_additions.xml":
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
        '<service android:name="de.julianassmann.flutter_background.IsolateHolderService" '
        'android:foregroundServiceType="mediaProjection"/></application></manifest>',
    "mobile/lib/main.dart": "const url = String.fromEnvironment('API_BASE_URL', defaultValue: 'http://localhost:3000');\n",
    "mobile/lib/services/auth_service.dart":
        "class AuthService {\n  static const base = String.fromEnvironment('API_BASE_URL');\n"
        "  Future<void> signup({required String email, required String password, String? firstName}) async {\n"
        "    await ApiClient.post('/api/auth/register', {'email': email});\n  }\n}\n",
    "mobile/lib/services/meeting_service.dart": "Future list() => ApiClient.get('/api/meetings');\n"
                                                "Future join() => ApiClient.post('/api/meetings/join', {});\n",
    "mobile/lib/screens/signup_screen.dart":
        "void submit() {\n  AuthService().signup(email: _emailController.text.trim(), password: _passwordController.text,\n"
        "      firstName: _firstNameController.text.trim());\n}\n"
        "String? check(String v) => RegExp(r'^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$').hasMatch(v.trim()) ? null : 'Enter a valid email';\n",
    "mobile/lib/screens/home_screen.dart": "final meetings = await MeetingService().list();\n",
    "mobile/lib/screens/meeting_room_screen.dart":
        "Future share() async {\n  await Helper.requestCapturePermission();\n"
        "  await FlutterBackground.enableBackgroundExecution();\n"
        "  await room.localParticipant!.setScreenShareEnabled(true);\n}\n",
    "mobile/test/signup_test.dart": "final users = ['John Doe'];\n",  # tests may use sample people
}


def _checks(files):
    return {(f["check"], f["file"]) for f in integrity.run(files)}


def test_every_mistake_in_the_first_kalandurai_build_is_caught():
    found = integrity.run(BROKEN)
    kinds = {f["check"] for f in found}
    assert kinds == {"server_files", "server_packages", "api_contract", "argument_order", "compile_time_env",
                     "localhost", "sample_data", "email_pattern", "screen_share"}
    by = {(f["check"], f["file"]): f["message"] for f in found}
    assert "first" in by[("argument_order", "mobile/lib/screens/signup_screen.dart")].lower()
    assert "./middleware/errorMiddleware" in by[("server_files", "src/app.js")]
    assert "`logout`" in by[("server_files", "src/routes/authRoutes.js")]  # imported but never exported
    assert "../utils/logger" in by[("server_files", "src/controllers/authController.js")]
    assert "package.json" in by[("server_packages", "src/app.js")]
    # the register call has no server route; login does (the base address carries /api)
    contract = [f for f in found if f["check"] == "api_contract"]
    assert any("/auth/register" in f["message"] for f in contract)
    assert not any("`/auth/login`" in f["message"] for f in contract)
    assert all(f["severity"] == "high" and f["line"] >= 1 for f in found)


def test_the_fixed_app_passes():
    assert integrity.run(FIXED) == []


def test_routes_mounted_through_files_and_fastapi_prefixes_are_understood():
    files = {
        "api/package.json": '{"dependencies": {"express": "4"}, "scripts": {"start": "node index.js"}}',
        "api/index.js": "const express = require('express');\nconst v1 = require('./v1');\nconst app = express();\n"
                        "app.use('/api', v1);\napp.listen(8080);\n",
        "api/v1.js": "const express = require('express');\nconst r = express.Router();\nconst items = require('./items');\n"
                     "r.use('/items', items);\nmodule.exports = r;\n",
        "api/items.js": "const express = require('express');\nconst router = express.Router();\n"
                        "router.get('/:id', (q, s) => s.json({}));\nmodule.exports = router;\n",
        "py/main.py": "from fastapi import FastAPI\nfrom . import things\napp = FastAPI()\n"
                      "app.include_router(things.router, prefix='/v2')\n",
        "py/things.py": "from fastapi import APIRouter\nrouter = APIRouter(prefix='/things')\nP = '/{tid}/parts'\n"
                        "@router.get('')\ndef ls(): ...\n@router.get(P + '/count')\ndef n(): ...\n",
        "web/src/api.ts": "export const one = (id: string) => api.get(`/api/items/${id}`);\n"
                          "export const ts = () => api.get('/v2/things');\nexport const c = (t: string) => "
                          "api.get(`/v2/things/${t}/parts/count`);\nexport const bad = () => api.get('/api/orders');\n",
    }
    found = [f for f in integrity.run(files) if f["check"] == "api_contract"]
    assert [f["message"].split("`")[3] for f in found] == ["/api/orders"]


def test_an_app_with_calls_but_no_server_is_told_to_build_one():
    found = integrity.run({"mobile/lib/api.dart": "Future a() => ApiClient.get('/api/tasks');\n"})
    assert [f["check"] for f in found] == ["api_contract"]
    assert "no server code" in found[0]["message"]


def test_localhost_only_as_a_fallback_is_allowed_and_build_folders_are_ignored():
    files = {"web/src/config.ts": "export const API = process.env.NEXT_PUBLIC_API || 'http://localhost:8000';\n",
             "web/.next/chunk.js": "fetch('http://localhost:3000/x')\n",
             "mobile/build/x.dart": "final u = String.fromEnvironment('X');\n"}
    assert integrity.run(files) == []


def test_qa_reports_integrity_findings_as_release_blocking_defects():
    from app.services import runtime

    src = open(runtime.__file__, encoding="utf-8").read()
    assert "integrity.run(files)" in src and "App and server do not match" in src


def test_screen_share_service_is_added_for_call_apps(tmp_path):
    (tmp_path / "pubspec.yaml").write_text("name: kalandurai\ndependencies:\n  livekit_client: ^2.0.0\n"
                                           "  flutter_background: ^1.3.1\n")
    mf = tmp_path / "android/app/src/main"
    mf.mkdir(parents=True)
    (mf / "AndroidManifest.xml").write_text(TEMPLATE_MANIFEST)
    notes = setup.android(str(tmp_path))
    root = ET.parse(mf / "AndroidManifest.xml").getroot()
    perms = {e.get(A + "name") for e in root.findall("uses-permission")}
    assert {"android.permission.FOREGROUND_SERVICE", "android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION",
            "android.permission.POST_NOTIFICATIONS"} <= perms
    svc = root.findall("application/service")
    assert [(s.get(A + "name"), s.get(A + "foregroundServiceType")) for s in svc] == [
        ("de.julianassmann.flutter_background.IsolateHolderService", "mediaProjection")]
    assert "added the screen-share foreground service" in notes
    setup.android(str(tmp_path))  # a re-build adds nothing twice
    assert len(ET.parse(mf / "AndroidManifest.xml").getroot().findall("application/service")) == 1


def test_no_screen_share_service_without_a_call_package(tmp_path):
    (tmp_path / "pubspec.yaml").write_text("name: tracker\ndependencies:\n  flutter_background: ^1.3.1\n")
    mf = tmp_path / "android/app/src/main"
    mf.mkdir(parents=True)
    (mf / "AndroidManifest.xml").write_text(TEMPLATE_MANIFEST)
    setup.android(str(tmp_path))
    root = ET.parse(mf / "AndroidManifest.xml").getroot()
    assert root.findall("application/service") == []


# --------------------------------------------------------------------------------------------- run check
import httpx  # noqa: E402
import pytest  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import AppPreview, Project  # noqa: E402
from app.services import preview, run_check  # noqa: E402
from tests.test_previews import StubRunner  # noqa: E402

SERVER = {
    "server/package.json": '{"name": "s", "scripts": {"start": "node index.js"}, "dependencies": {"express": "4"}}',
    "server/index.js": "const express = require('express');\nconst app = express();\n"
                       "app.get('/health', (q, r) => r.json({ok: true}));\n"
                       "app.post('/api/auth/register', (q, r) => r.status(201).json({}));\n"
                       "app.post('/api/auth/login', (q, r) => r.json({token: 't'}));\n"
                       "app.listen(process.env.PORT || 3000);\n",
}


class App:
    """The running app behind the preview gateway."""

    def __init__(self, register=201, login=200):
        self.codes = {"/api/auth/register": register, "/api/auth/login": login, "/health": 200}
        self.seen = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert "asf_preview=" in request.headers.get("cookie", "")
        self.seen.append((request.method, request.url.path))
        code = self.codes.get(request.url.path, 404)
        return httpx.Response(code, json={"error": "Email is not valid"} if code == 400 else {})


@pytest.fixture()
def project(client):
    from tests.conftest import login

    login(client)
    pid = client.post("/api/v1/projects", json={"name": "Run check", "requirement": "A sign-up app"}).json()["id"]
    with SessionLocal() as db:
        p = db.get(Project, pid)
        db.expunge(p)
        return p


@pytest.fixture()
def wired(monkeypatch, project):
    from app.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "preview_runner_url", "http://runner.test")
    monkeypatch.setattr(s, "preview_runner_token", "runner-token")
    monkeypatch.setattr(s, "preview_public_url", "https://preview.test")
    stub = StubRunner()
    monkeypatch.setattr(preview, "_health", {"at": float("inf"), "ok": True})
    monkeypatch.setattr(preview, "_client", lambda key: httpx.Client(
        base_url="http://runner.test", transport=httpx.MockTransport(stub.handler),
        headers={"Authorization": "Bearer runner-token"}))
    monkeypatch.setattr(preview, "_bundle", lambda project, plan: b"bundle")
    monkeypatch.setattr(run_check.time, "sleep", lambda s: None)
    return stub


def _with_app(monkeypatch, app):
    real = run_check.smoke
    monkeypatch.setattr(run_check, "smoke", lambda base, key, routes, http=None: real(
        base, key, routes, httpx.Client(transport=httpx.MockTransport(app.handler))))


def test_run_check_passes_when_the_server_starts_and_sign_up_and_sign_in_work(wired, monkeypatch, project):
    app = App()
    _with_app(monkeypatch, app)
    r = run_check.run(project, SERVER)
    assert r["status"] == "passed" and "sign-up and sign-in worked" in r["detail"]
    assert [p for _, p in app.seen] == ["/health", "/api/auth/register", "/api/auth/login"]
    assert ("DELETE" in {m for m, _ in wired.calls})  # the sandbox is removed afterwards
    with SessionLocal() as db:  # and it is not shown to the customer as their preview
        assert preview.latest(db, project.id) is None or preview.latest(db, project.id).plan.get("purpose") != "run_check"
        assert db.query(AppPreview).filter(AppPreview.project_id == project.id).all()[-1].status == "stopped"


def test_run_check_fails_when_sign_up_refuses_a_real_email(wired, monkeypatch, project):
    _with_app(monkeypatch, App(register=400))
    r = run_check.run(project, SERVER)
    assert r["status"] == "failed"
    assert "refused a valid new user" in r["findings"][0]["message"]
    assert r["findings"][0]["file"] == "server/package.json"


def test_run_check_fails_with_the_server_log_when_it_crashes(wired, monkeypatch, project):
    wired.state = {}
    orig = wired.handler

    def crashed(request):
        if request.method == "GET":
            return httpx.Response(200, json={"status": "failed", "error": "The app stopped while starting.",
                                             "app_log": "Error: Cannot find module './utils/logger'"})
        return orig(request)

    monkeypatch.setattr(preview, "_client", lambda key: httpx.Client(
        base_url="http://runner.test", transport=httpx.MockTransport(crashed),
        headers={"Authorization": "Bearer runner-token"}))
    r = run_check.run(project, SERVER)
    assert r["status"] == "failed" and "Cannot find module './utils/logger'" in r["findings"][0]["message"]


def test_run_check_is_not_run_without_a_preview_service_and_never_claims_a_pass(monkeypatch, project):
    monkeypatch.setattr(preview, "enabled", lambda: False)
    r = run_check.run(project, SERVER)
    assert r["status"] == "not_run" and r["findings"] == []


def test_a_project_with_server_routes_but_no_way_to_start_fails(project):
    r = run_check.run(project, {"api/routes.py": "from fastapi import APIRouter\nrouter = APIRouter()\n"
                                                 "@router.get('/x')\ndef x(): ...\n"})
    assert r["status"] in ("failed", "not_run")


# --------------------------------------------------------------------------------------------- fixes are verified
def test_two_copies_of_the_server_are_reported_with_the_files_to_delete():
    files = {"src/server.js": "const express = require('express');\nconst app = express();\napp.listen(3000);\n",
             "src/routes/a.js": "module.exports = {};\n",
             "server/package.json": '{"dependencies": {"express": "4"}, "scripts": {"start": "node src/server.js"}}',
             "server/src/server.js": "const express = require('express');\nconst app = express();\n"
                                     "app.listen(process.env.PORT);\n"}
    found = [f for f in integrity.run(files) if f["check"] == "duplicate_server"]
    assert len(found) == 1 and found[0]["file"] == "src/server.js"
    assert "Keep only server/" in found[0]["message"] and "src/routes/a.js" in found[0]["message"]


def test_agents_can_delete_generated_files_but_never_in_an_existing_system(project):
    from types import SimpleNamespace

    from app.services import runtime, storage

    storage.write_workspace_file(project.tenant_id, project.id, "src/old.js", "x")
    task = SimpleNamespace(id="t", project_id=project.id, tenant_id=project.tenant_id, key="T-FIX01")
    logs = []
    runtime_log = runtime.log
    runtime.log = lambda db, t, msg, *a, **k: logs.append(msg)
    try:
        project.kind = "enhancement"
        assert runtime.write_files(None, project, task, [{"path": "src/old.js", "delete": True}]) == []
        assert storage.read_workspace_file(project.tenant_id, project.id, "src/old.js") == b"x"
        project.kind = "new_product"
        assert runtime.write_files(None, project, task, [{"path": "src/old.js", "delete": True}]) == ["src/old.js"]
        assert storage.read_workspace_file(project.tenant_id, project.id, "src/old.js") is None
    finally:
        runtime.log = runtime_log


def test_a_correction_that_did_not_fix_its_finding_is_detected(project):
    from types import SimpleNamespace

    from app.services import runtime, storage

    storage.write_workspace_file(project.tenant_id, project.id, "mobile/lib/main.dart",
                                 "void main() {\n  final u = String.fromEnvironment('API_BASE_URL');\n}\n")
    d = {"file": "mobile/lib/main.dart", "message": "[compile_time_env] line 2: `String.fromEnvironment` is used ..."}
    task = SimpleNamespace(input_context={"defects": [d]})
    assert runtime._unfixed_integrity(project, task)  # the agent claimed a fix, but nothing changed
    storage.write_workspace_file(project.tenant_id, project.id, "mobile/lib/main.dart",
                                 "const u = String.fromEnvironment('API_BASE_URL');\n")
    assert runtime._unfixed_integrity(project, task) == []
    assert runtime._unfixed_integrity(project, SimpleNamespace(input_context={"defects": [{"message": "plain"}]})) == []


def test_mechanical_problems_are_fixed_by_the_platform_itself():
    files = {"server/package.json": '{"name": "s", "dependencies": {"express": "^4.21.2"}}',
             "server/index.js": "const express = require('express');\nconst cors = require('cors');\n"
                                "const x = require('some-new-lib');\nconst app = express();\napp.listen(3000);\n",
             "mobile/lib/main.dart": "Widget build(c) {\n  final String apiBaseUrl = String.fromEnvironment('API_BASE_URL');\n"
                                     "  return Text(apiBaseUrl);\n}\n"}
    fixed, notes = integrity.autofix(files)
    deps = __import__("json").loads(fixed["server/package.json"])["dependencies"]
    assert deps == {"express": "^4.21.2", "cors": "^2.8.5", "some-new-lib": "latest"}
    assert "const String apiBaseUrl = String.fromEnvironment(" in fixed["mobile/lib/main.dart"]
    assert integrity.run({**files, **fixed}) == []
    assert len(notes) == 2


def test_argument_order_ignores_names_shared_by_different_functions():
    files = {"server/models/task.js": "class Task {\n  constructor(title, description, userId) {}\n}\n",
             "server/models/user.js": "class User {\n  constructor(username, email, password) {}\n}\n"
                                      "const u = new User(username, email, password);\n"}
    assert [f for f in integrity.run(files) if f["check"] == "argument_order"] == []


def test_fake_passwords_in_tests_do_not_block_a_release_but_real_keys_do():
    from app.services import scanners

    found = scanners.secret_scan({
        "tests/integration/auth.test.js": "const user = { email: 'a@b.co', password: 'Passw0rd123!' };\n"
                                          "const key = 'AKIA" + "ABCDEFGHIJKLMNOP';\n",
        "server/config.js": "const db = { password: 'SuperSecret99' };\n"})
    sev = {(f["file"], f["rule"]): f["severity"] for f in found}
    assert sev[("tests/integration/auth.test.js", "hardcoded-password")] == "low"
    assert sev[("tests/integration/auth.test.js", "aws-access-key")] == "critical"
    assert sev[("server/config.js", "hardcoded-password")] == "high"


def test_literal_secrets_in_deployment_config_are_found_but_substitutions_are_not():
    from app.services import scanners

    found = scanners.secret_scan({
        "docker-compose.yml": "services:\n  api:\n    environment:\n      JWT_SECRET: devsecret123\n"
                              "      DB_PASSWORD: ${DB_PASSWORD:?DB_PASSWORD is required}\n      - API_TOKEN=${API_TOKEN}\n",
        "k8s/configmap.yaml": "data:\n  DB_PASSWORD: postgres123\n  LOG_LEVEL: info\n",
        "k8s/deploy.yaml": "env:\n  - name: JWT_SECRET\n    valueFrom:\n      secretKeyRef:\n        name: app\n"})
    hits = sorted((f["file"], f["line"]) for f in found if f["rule"] == "config-secret-value")
    assert hits == [("docker-compose.yml", 4), ("k8s/configmap.yaml", 2)]


def test_review_guesses_about_unseen_code_do_not_block_a_release():
    from app.services import runtime

    assert runtime._SPECULATIVE.search("Authentication middleware implementation needs verification")
    assert runtime._SPECULATIVE.search("the file is truncated and doesn't show the complete validation logic")
    assert not runtime._SPECULATIVE.search("JWT secret is hardcoded in docker-compose.yml")
