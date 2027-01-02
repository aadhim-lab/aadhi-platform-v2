"""Platform setup for generated mobile apps (permissions, manifest, Info.plist) and the Drive Excel and video
meeting connections."""
from __future__ import annotations

import json
import plistlib
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import jwt

from app.security import encrypt_secret
from app.services import connections, mobile, planner, requirements
from app.services import mobile_platform_setup as setup

A = "{http://schemas.android.com/apk/res/android}name"

# what `flutter create` writes (abridged): no INTERNET permission outside debug builds
TEMPLATE_MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:label="kalandurai" android:name="${applicationName}" android:icon="@mipmap/ic_launcher">
        <activity android:name=".MainActivity" android:exported="true" android:launchMode="singleTop">
            <intent-filter>
                <action android:name="android.intent.action.MAIN"/>
                <category android:name="android.intent.category.LAUNCHER"/>
            </intent-filter>
        </activity>
        <meta-data android:name="flutterEmbedding" android:value="2" />
    </application>
</manifest>
"""

ADDITIONS = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.READ_SMS"/>
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>
    <application>
        <service android:name=".MessageListener" android:exported="false"
                 android:permission="android.permission.BIND_NOTIFICATION_LISTENER_SERVICE">
            <intent-filter><action android:name="android.service.notification.NotificationListenerService"/></intent-filter>
        </service>
    </application>
    <main-activity>
        <intent-filter>
            <action android:name="android.intent.action.SEND"/>
            <category android:name="android.intent.category.DEFAULT"/>
            <data android:mimeType="text/plain"/>
        </intent-filter>
    </main-activity>
</manifest>
"""


def _app(tmp_path, deps: list[str], additions: str | None = None):
    (tmp_path / "pubspec.yaml").write_text("name: kalandurai\ndependencies:\n  flutter:\n    sdk: flutter\n"
                                           + "".join(f"  {d}: ^1.0.0\n" for d in deps))
    mf = tmp_path / "android/app/src/main"
    mf.mkdir(parents=True)
    (mf / "AndroidManifest.xml").write_text(TEMPLATE_MANIFEST)
    if additions:
        (tmp_path / "platform").mkdir()
        (tmp_path / "platform/android_manifest_additions.xml").write_text(additions)
    return mf / "AndroidManifest.xml"


def _perms(path) -> list[str]:
    return [e.get(A) for e in ET.parse(path).getroot().findall("uses-permission")]


def test_android_setup_adds_internet_package_permissions_and_declared_components(tmp_path):
    path = _app(tmp_path, ["livekit_client", "flutter_local_notifications"], ADDITIONS)
    notes = setup.android(str(tmp_path))
    perms = _perms(path)
    for p in ("INTERNET", "CAMERA", "RECORD_AUDIO", "BLUETOOTH_CONNECT", "POST_NOTIFICATIONS", "FOREGROUND_SERVICE"):
        assert f"android.permission.{p}" in perms
    # Play only allows SMS access for default SMS apps: the build drops it and says so
    assert "android.permission.READ_SMS" not in perms
    assert any(n.startswith("removed android.permission.READ_SMS") for n in notes)
    root = ET.parse(path).getroot()
    app = root.find("application")
    assert [s.get(A) for s in app.findall("service")] == [".MessageListener"]
    main = app.find("activity")
    actions = [a.get(A) for f in main.findall("intent-filter") for a in f.findall("action")]
    assert actions == ["android.intent.action.MAIN", "android.intent.action.SEND"]
    assert app.find("meta-data").get(A) == "flutterEmbedding"  # the template's own entries are kept

    # running twice (a re-build) adds nothing twice
    setup.android(str(tmp_path))
    assert sorted(_perms(path)) == sorted(perms)
    main = ET.parse(path).getroot().find("application/activity")
    assert len(main.findall("intent-filter")) == 2
    assert len(ET.parse(path).getroot().findall("application/service")) == 1


def test_android_setup_keeps_restricted_permission_only_when_allowed(tmp_path):
    path = _app(tmp_path, [], ADDITIONS)
    setup.android(str(tmp_path), allow_restricted=True)
    assert "android.permission.READ_SMS" in _perms(path)


def test_android_setup_for_a_camera_app_matches_the_old_behaviour_plus_internet(tmp_path):
    path = _app(tmp_path, ["image_picker", "http"])
    setup.android(str(tmp_path))
    assert _perms(path) == ["android.permission.INTERNET", "android.permission.CAMERA"]


def test_ios_setup_adds_usage_descriptions_and_app_keys(tmp_path):
    (tmp_path / "pubspec.yaml").write_text("name: x\ndependencies:\n  livekit_client: ^2.0.0\n  image_picker: ^1.0.0\n")
    (tmp_path / "ios/Runner").mkdir(parents=True)
    with open(tmp_path / "ios/Runner/Info.plist", "wb") as f:
        plistlib.dump({"CFBundleName": "x", "UIBackgroundModes": ["fetch"]}, f)
    (tmp_path / "platform").mkdir()
    (tmp_path / "platform/ios_info_plist.json").write_text(json.dumps(
        {"NSCameraUsageDescription": "Kalandurai uses the camera for your video"}))
    setup.ios(str(tmp_path))
    with open(tmp_path / "ios/Runner/Info.plist", "rb") as f:
        pl = plistlib.load(f)
    assert pl["NSCameraUsageDescription"] == "Kalandurai uses the camera for your video"  # the app's text wins
    assert pl["NSMicrophoneUsageDescription"]
    assert pl["NSPhotoLibraryUsageDescription"]
    assert pl["UIBackgroundModes"] == ["fetch", "audio", "voip"]
    assert pl["CFBundleName"] == "x"


def test_publication_ships_the_setup_script_with_the_workflow():
    files = mobile.workflow_files({"mobile/pubspec.yaml": "name: a"})
    assert set(files) == {mobile.WORKFLOW_PATH, mobile.SETUP_PATH}
    assert "platform_setup.py\" android" in files[mobile.WORKFLOW_PATH]
    assert "platform_setup.py\" ios" in files[mobile.WORKFLOW_PATH]
    assert "PlistBuddy -c \"Add :NSCamera" not in files[mobile.WORKFLOW_PATH]
    assert mobile.workflow_files({"web/package.json": "{}"}) == {}


def test_requirements_for_the_three_example_apps_get_the_right_capabilities():
    video = requirements.required_capabilities(
        "Android video meeting app with video calls, screen share and chat, like Zoom", "new_product")
    todo = requirements.required_capabilities(
        "Android to-do list and daily tracker that suggests tasks from messages shared from other apps", "new_product")
    ocr = requirements.required_capabilities(
        "Android app: image text extraction from a camera photo, saved into an Excel file in Google Drive",
        "new_product")
    assert {"mobile_development", "third_party_integration"} <= set(video)
    assert {"mobile_development", "ai_engineering"} <= set(todo)
    assert {"mobile_development", "ai_engineering", "third_party_integration"} <= set(ocr)


def test_mobile_task_guidance_follows_play_sms_policy():
    project = SimpleNamespace(kind="new_product", requirement="Android app", name="x", id="p", repository_id=None)
    specs = planner.build_task_specs(project, {"required_capabilities": ["mobile_development", "frontend_development",
                                                                         "backend_development"]})
    mob = next(s for s in specs if s.key == "T-MOB")
    text = mob.objective
    assert "never request READ_SMS" in text and "android_manifest_additions.xml" in text


def _conn(kind, config, secrets):
    return SimpleNamespace(kind=kind, config=config, secrets_enc=encrypt_secret(json.dumps(secrets)))


def test_livekit_connection_test_signs_a_room_list_token():
    seen = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            auth = self.headers.get("Authorization", "")[7:]
            try:
                claims = jwt.decode(auth, "s3cret-value", algorithms=["HS256"])
                ok = claims["iss"] == "APIkey" and claims["video"] == {"roomList": True}
            except jwt.PyJWTError:
                ok = False
            seen["path"] = self.path
            body = json.dumps({"rooms": [{"name": "standup"}]} if ok else {"code": "unauthenticated"}).encode()
            self.send_response(200 if ok else 401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"ws://127.0.0.1:{srv.server_port}"
    try:
        good = connections.run_test(_conn("realtime_video", {"server_url": url, "api_key": "APIkey"},
                                          {"api_secret": "s3cret-value"}), allow_private=True)
        bad = connections.run_test(_conn("realtime_video", {"server_url": url, "api_key": "APIkey"},
                                         {"api_secret": "wrong"}), allow_private=True)
    finally:
        srv.shutdown()
    assert good["ok"], good
    assert "1 room(s)" in good["detail"] and seen["path"] == "/twirp/livekit.RoomService/ListRooms"
    assert not bad["ok"] and "rejected" in bad["detail"]
    # a private address is refused unless explicitly allowed
    blocked = connections.run_test(_conn("realtime_video", {"server_url": url, "api_key": "k"}, {"api_secret": "s"}))
    assert not blocked["ok"]
    assert "s3cret-value" not in json.dumps([good, bad, blocked])


def test_drive_excel_connection_checks_type_and_edit_rights(monkeypatch):
    monkeypatch.setattr(connections, "_google_token", lambda sa, scope: "tok")
    answers = {}

    class R:
        def __init__(self, code, body):
            self.status_code, self._b = code, body

        def json(self):
            return self._b

    def fake_get(url, **kw):
        answers["url"], answers["auth"] = url, kw["headers"]["Authorization"]
        return answers["reply"]

    monkeypatch.setattr(connections.httpx, "get", fake_get)
    c = _conn("google_drive_excel", {"file_id": "abc123", "sheet": "Sheet1"}, {"service_account_json": "{}"})
    answers["reply"] = R(200, {"name": "receipts.xlsx", "mimeType": connections.XLSX_MIME,
                               "capabilities": {"canEdit": True}})
    ok = connections.run_test(c)
    assert ok["ok"] and "receipts.xlsx" in ok["detail"]
    assert answers["url"].endswith("/drive/v3/files/abc123") and answers["auth"] == "Bearer tok"
    answers["reply"] = R(200, {"name": "Sheet", "mimeType": "application/vnd.google-apps.spreadsheet",
                               "capabilities": {"canEdit": True}})
    assert "Google Sheets connection" in connections.run_test(c)["detail"]
    answers["reply"] = R(200, {"name": "r.xlsx", "mimeType": connections.XLSX_MIME, "capabilities": {"canEdit": False}})
    assert "not edit" in connections.run_test(c)["detail"]
    answers["reply"] = R(404, {})
    assert "Share it" in connections.run_test(c)["detail"]


def test_new_kinds_are_in_the_catalogue_with_env_vars_and_no_secret_in_the_brief():
    assert {"google_drive_excel", "realtime_video"} <= set(connections.KINDS)
    assert connections.KINDS["realtime_video"].env["api_secret"] == "LIVEKIT_API_SECRET"
    assert connections.KINDS["google_drive_excel"].env["file_id"] == "GDRIVE_XLSX_FILE_ID"


def test_systems_the_requirement_needs_are_briefed_before_they_are_connected(client):
    from sqlalchemy import select as _select

    from app.db import SessionLocal
    from app.models import Project, ProjectConnection, Task
    from app.services import runtime
    from tests.conftest import register

    register(client, "Implied Org", "implied@example.com")
    req = ("Build an Android app with video meetings for teams, and save image text extraction results into an "
           "Excel file in Google Drive.")
    pid = client.post("/api/v1/projects", json={"name": "Implied", "requirement": req}).json()["id"]
    assert connections.implied_kinds(req) == ["realtime_video", "google_drive_excel", "document_extraction"]
    with SessionLocal() as db:
        proj = db.get(Project, pid)
        task = Task(tenant_id=proj.tenant_id, project_id=pid, key="T-INT", title="x", kind="develop",
                    capability="third_party_integration", input_context={})
        ctx = runtime.build_context(db, proj, task, include_files=False)
        assert db.scalars(_select(ProjectConnection).where(ProjectConnection.project_id == pid)).first() is None
    assert "LIVEKIT_API_SECRET" in ctx and "GDRIVE_XLSX_FILE_ID" in ctx and "EXTRACTION_PROVIDER" in ctx
    assert "(not connected yet)" in ctx and "never fake results" in ctx
    assert "GOOGLE_SHEETS_ID" not in ctx
    assert connections.implied_kinds("A simple notes app") == []


def test_pubspec_setup_adds_sdk_constraint_and_missing_asset_folders(tmp_path):
    (tmp_path / "pubspec.yaml").write_text(
        "name: kalandurai_mobile\nversion: 1.0.0+1\n\ndependencies:\n  flutter:\n    sdk: flutter\n\nflutter:\n"
        "  uses-material-design: true\n  assets:\n    - assets/images/\n    - assets/logo.png\n")
    notes = setup.pubspec(str(tmp_path))
    text = (tmp_path / "pubspec.yaml").read_text()
    assert "environment:\n  sdk: '>=3.3.0 <4.0.0'" in text
    assert (tmp_path / "assets/images").is_dir()
    assert "assets/logo.png" not in text and "assets/images/" in text
    assert len(notes) == 3
    assert setup.pubspec(str(tmp_path)) == []  # nothing left to fix


def test_pubspec_setup_adds_flutter_test_when_the_app_has_tests(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "pubspec.yaml").write_text("name: app\nenvironment:\n  sdk: '>=3.3.0 <4.0.0'\n\ndependencies:\n  flutter:\n"
                                           "    sdk: flutter\n\nflutter:\n  uses-material-design: true\n")
    assert setup.pubspec(str(tmp_path)) == ["added flutter_test for the app's tests"]
    import yaml

    doc = yaml.safe_load((tmp_path / "pubspec.yaml").read_text())
    assert doc["dev_dependencies"] == {"flutter_test": {"sdk": "flutter"}} and doc["flutter"]["uses-material-design"]
    assert setup.pubspec(str(tmp_path)) == []


def test_pubspec_setup_repairs_imports_of_the_apps_own_files_under_a_wrong_package_name(tmp_path):
    (tmp_path / "lib/screens").mkdir(parents=True)
    (tmp_path / "lib/screens/home.dart").write_text("class Home {}\n")
    (tmp_path / "lib/main.dart").write_text("import 'package:flutter/material.dart';\n"
                                            "import 'package:kalandurai_mobile/screens/home.dart';\n"
                                            "import 'package:livekit_client/livekit_client.dart';\n")
    (tmp_path / "pubspec.yaml").write_text("name: kalandurai\nenvironment:\n  sdk: '>=3.3.0 <4.0.0'\n")
    assert setup.pubspec(str(tmp_path)) == ["pointed 1 import(s) of the app's own files at package:kalandurai"]
    src = (tmp_path / "lib/main.dart").read_text()
    assert "package:kalandurai/screens/home.dart" in src
    assert "package:flutter/material.dart" in src and "package:livekit_client/livekit_client.dart" in src
    assert setup.pubspec(str(tmp_path)) == []
