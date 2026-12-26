"""Customer systems that a generated application connects to.

Each kind declares its non-secret settings, its secrets, the environment variables the generated code must read,
guidance for the agents that write that code, and a live connection test. Secrets are encrypted at rest, never placed
in a model prompt and never returned by the API: agents only ever see kinds, settings and variable names.
"""
from __future__ import annotations

import base64
import json
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx
import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ProjectConnection, ProjectRequirement
from ..netguard import UnsafeTarget, check_host
from ..security import decrypt_secret, encrypt_secret


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    secret: bool = False
    required: bool = True
    help: str = ""
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    group: str  # data|integration|store
    fields: tuple[FieldSpec, ...]
    env: dict[str, str] = field(default_factory=dict)  # field key -> environment variable in the generated app
    guidance: str = ""


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DB_ENGINES = ("postgresql", "mysql", "mariadb", "sqlserver", "oracle", "mongodb")
DEFAULT_PORTS = {"postgresql": 5432, "mysql": 3306, "mariadb": 3306, "sqlserver": 1433, "oracle": 1521, "mongodb": 27017}

KINDS: dict[str, Kind] = {k.key: k for k in [
    Kind("external_database", "External database", "data", (
        FieldSpec("engine", "Engine", choices=DB_ENGINES),
        FieldSpec("host", "Host"),
        FieldSpec("port", "Port", required=False),
        FieldSpec("database", "Database name"),
        FieldSpec("username", "Username"),
        FieldSpec("password", "Password", secret=True),
        FieldSpec("ssl", "Require TLS", required=False, choices=("true", "false")),
        FieldSpec("mode", "How the app may use it", required=False, choices=("read_write", "read_only"),
                  help="read_only: the app must never write to or migrate this database"),
    ), env={"engine": "EXTERNAL_DB_ENGINE", "host": "EXTERNAL_DB_HOST", "port": "EXTERNAL_DB_PORT",
            "database": "EXTERNAL_DB_NAME", "username": "EXTERNAL_DB_USER", "password": "EXTERNAL_DB_PASSWORD",
            "ssl": "EXTERNAL_DB_SSL"},
        guidance="The customer's existing database is the system of record. Connect with a pooled driver for the "
                 "engine, read every connection value from the environment variables listed, never create, alter or "
                 "drop tables in it unless the requirement says so (when mode is read_only, never write at all), "
                 "keep the platform's own tables in the application database, and add a health check that reports "
                 "whether the external database is reachable."),
    Kind("microsoft_excel", "Microsoft 365 – OneDrive / SharePoint Excel", "integration", (
        FieldSpec("tenant_id", "Microsoft Entra tenant ID"),
        FieldSpec("client_id", "App registration (client) ID"),
        FieldSpec("client_secret", "Client secret", secret=True),
        FieldSpec("drive_user", "OneDrive owner (user principal name or ID)",
                  help="The account whose OneDrive holds the workbook, e.g. ops@contoso.com"),
        FieldSpec("file_path", "Workbook path in OneDrive", help="e.g. /Receipts/receipts.xlsx"),
        FieldSpec("table", "Excel table name", help="A formatted table in the workbook, e.g. Receipts"),
    ), env={"tenant_id": "MS_TENANT_ID", "client_id": "MS_CLIENT_ID", "client_secret": "MS_CLIENT_SECRET",
            "drive_user": "MS_DRIVE_USER", "file_path": "MS_EXCEL_FILE_PATH", "table": "MS_EXCEL_TABLE"},
        guidance="Use Microsoft Graph with the OAuth2 client-credentials flow (token from "
                 "https://login.microsoftonline.com/{MS_TENANT_ID}/oauth2/v2.0/token, scope "
                 "https://graph.microsoft.com/.default; the app registration needs the Files.ReadWrite.All application "
                 "permission with admin consent). Append rows with POST https://graph.microsoft.com/v1.0/users/"
                 "{MS_DRIVE_USER}/drive/root:{MS_EXCEL_FILE_PATH}:/workbook/tables/{MS_EXCEL_TABLE}/rows "
                 "(body {\"values\": [[...]]}; column order must match the table header) and read them with GET .../rows. "
                 "Do this in the backend only, behind an adapter with retries (honour 429 Retry-After), a timeout and an "
                 "outbox so a record saved in the application database is always eventually written to Excel; the "
                 "admin web app shows each record's sync status and can re-sync failed rows."),
    Kind("google_sheets", "Google Sheets", "integration", (
        FieldSpec("spreadsheet_id", "Spreadsheet ID"),
        FieldSpec("sheet", "Sheet (tab) name"),
        FieldSpec("service_account_json", "Service account JSON key", secret=True,
                  help="Share the spreadsheet with the service account's email address"),
    ), env={"spreadsheet_id": "GOOGLE_SHEETS_ID", "sheet": "GOOGLE_SHEETS_TAB",
            "service_account_json": "GOOGLE_SERVICE_ACCOUNT_JSON"},
        guidance="Use the Google Sheets API v4 with the service account (scope "
                 "https://www.googleapis.com/auth/spreadsheets); append with spreadsheets.values.append "
                 "(valueInputOption=USER_ENTERED). Backend only, behind an adapter with retries and an outbox, with sync "
                 "status visible in the admin web app."),
    Kind("google_drive_excel", "Google Drive – Excel workbook (.xlsx)", "integration", (
        FieldSpec("file_id", "Drive file ID", help="From the file's link: drive.google.com/file/d/<file ID>/view"),
        FieldSpec("sheet", "Worksheet name", help="e.g. Sheet1 — the first row holds the column headers"),
        FieldSpec("service_account_json", "Service account JSON key", secret=True,
                  help="Share the file with the service account's email address as an Editor"),
    ), env={"file_id": "GDRIVE_XLSX_FILE_ID", "sheet": "GDRIVE_XLSX_SHEET",
            "service_account_json": "GOOGLE_SERVICE_ACCOUNT_JSON"},
        guidance="The workbook is a real .xlsx file stored in Google Drive (not a Google Sheet). Use the Drive API v3 "
                 "with the service account (scope https://www.googleapis.com/auth/drive): download it with GET "
                 "https://www.googleapis.com/drive/v3/files/{GDRIVE_XLSX_FILE_ID}?alt=media&supportsAllDrives=true, "
                 "append rows under the header row of GDRIVE_XLSX_SHEET with openpyxl (match columns by header name, "
                 "keep existing rows and formatting untouched), and upload it back with PATCH "
                 "https://www.googleapis.com/upload/drive/v3/files/{id}?uploadType=media&supportsAllDrives=true. "
                 "Drive has no row-level append for .xlsx, so run all writes through one backend worker that takes "
                 "an advisory lock, re-downloads before each write, checks the file's version has not changed before "
                 "uploading and retries if it has; batch pending rows from an outbox; never let the mobile app touch "
                 "Drive. The admin web app shows each record's sync status, can re-sync failed rows and links to the "
                 "file (https://drive.google.com/file/d/{id}/view)."),
    Kind("realtime_video", "Video and audio meetings (LiveKit)", "integration", (
        FieldSpec("server_url", "LiveKit server URL", help="wss://<project>.livekit.cloud, or your self-hosted wss:// URL"),
        FieldSpec("api_key", "API key"),
        FieldSpec("api_secret", "API secret", secret=True),
    ), env={"server_url": "LIVEKIT_URL", "api_key": "LIVEKIT_API_KEY", "api_secret": "LIVEKIT_API_SECRET"},
        guidance="Meetings run on a LiveKit WebRTC media server (LiveKit Cloud or self-hosted); the application never "
                 "relays media itself. The backend owns meetings (id, title, host, schedule, passcode, waiting room, "
                 "lock, recording consent), authorises each join and mints a short-lived LiveKit access token signed "
                 "with LIVEKIT_API_SECRET (HS256; claims iss=LIVEKIT_API_KEY, sub=user id, name, exp at most 2 hours, "
                 "video={room, roomJoin: true, canPublish, canSubscribe, canPublishData, roomAdmin only for hosts}); "
                 "host actions (mute, remove, end for all) go through the LiveKit RoomService API from the backend. The "
                 "Flutter app uses the livekit_client package (Room(roomOptions: RoomOptions(adaptiveStream: true, "
                 "dynacast: true, defaultVideoPublishOptions: VideoPublishOptions(simulcast: true))), "
                 "room.connect(url, token) with the token fetched from the backend, room.createListener() events for "
                 "participants and tracks, localParticipant.setMicrophoneEnabled / setCameraEnabled / "
                 "setScreenShareEnabled, camera and microphone toggles, front/back camera, "
                 "speaker view and grid, screen share, in-meeting chat over data messages, raise hand, reconnect on "
                 "network change) and the web app uses livekit-client for browsers. The secret never leaves the "
                 "backend. A self-hosted LiveKit needs its own UDP/TCP media ports opened on its server; LiveKit Cloud "
                 "needs none."),
    Kind("document_extraction", "Photo / document data extraction", "integration", (
        FieldSpec("provider", "Provider", choices=("azure_document_intelligence", "google_vision", "openai",
                                                   "ollama_vision")),
        FieldSpec("endpoint", "Endpoint URL", required=False,
                  help="Azure resource endpoint, or your Ollama URL for a self-hosted vision model"),
        FieldSpec("model", "Model", required=False, help="e.g. prebuilt-receipt, gpt-4.1-mini, qwen2.5vl:7b"),
        FieldSpec("api_key", "API key", secret=True, required=False),
    ), env={"provider": "EXTRACTION_PROVIDER", "endpoint": "EXTRACTION_ENDPOINT", "model": "EXTRACTION_MODEL",
            "api_key": "EXTRACTION_API_KEY"},
        guidance="The mobile app captures a photo with the camera (Flutter image_picker, compressed to at most 2 MP) "
                 "and uploads it to the backend; the backend extracts structured fields through a provider-neutral "
                 "extractor interface selected by EXTRACTION_PROVIDER (Azure Document Intelligence prebuilt models, "
                 "Google Vision OCR, an OpenAI vision model with a JSON schema, or a self-hosted Ollama vision model), "
                 "validates them against a typed schema, stores the image and the fields with a confidence score, lets "
                 "a person correct low-confidence fields in the admin web app, and only then syncs them onward."),
    Kind("google_play", "Google Play Console", "store", (
        FieldSpec("package_name", "Application ID", help="e.g. com.acme.clinic — must match the Play Console app"),
        FieldSpec("track", "Release track", required=False, choices=("internal", "alpha", "beta", "production")),
        FieldSpec("release_status", "Release status", required=False, choices=("completed", "draft"),
                  help="Use draft until the app's first release has been reviewed in Play Console"),
        FieldSpec("service_account_json", "Service account JSON key", secret=True,
                  help="Service account with release permission in Play Console → Users and permissions"),
    ), guidance=""),
    Kind("app_store", "Apple App Store Connect", "store", (
        FieldSpec("bundle_id", "Bundle ID", help="e.g. com.acme.clinic — must match the App Store Connect app"),
        FieldSpec("team_id", "Apple Developer Team ID"),
        FieldSpec("issuer_id", "App Store Connect API issuer ID"),
        FieldSpec("key_id", "App Store Connect API key ID"),
        FieldSpec("api_key_p8", "App Store Connect API private key (.p8 contents)", secret=True),
        FieldSpec("certificate_p12_base64", "Distribution certificate (.p12, base64)", secret=True),
        FieldSpec("certificate_password", "Certificate password", secret=True),
        FieldSpec("provisioning_profile_base64", "App Store provisioning profile (base64)", secret=True),
    ), guidance=""),
    Kind("android_signing", "Android upload key", "store", (
        FieldSpec("alias", "Key alias"),
        FieldSpec("keystore_base64", "Keystore (.jks or .p12, base64)", secret=True),
        FieldSpec("store_password", "Keystore password", secret=True),
        FieldSpec("key_password", "Key password", secret=True),
    ), guidance=""),
]}


class ConnectionError_(ValueError):
    pass


def validate(kind: str, config: dict, secrets: dict, existing_secrets: dict | None = None) -> tuple[dict, dict]:
    spec = KINDS.get(kind)
    if not spec:
        raise ConnectionError_(f"Unknown connection type: {kind}")
    clean_cfg, clean_sec = {}, dict(existing_secrets or {})
    for f in spec.fields:
        src = secrets if f.secret else config
        val = src.get(f.key)
        if val is None or val == "":
            if f.required and not (f.secret and clean_sec.get(f.key)):
                raise ConnectionError_(f"{f.label} is required")
            continue
        val = str(val).strip()
        if len(val) > 20000:
            raise ConnectionError_(f"{f.label} is too long")
        if f.choices and val not in f.choices:
            raise ConnectionError_(f"{f.label} must be one of: {', '.join(f.choices)}")
        (clean_sec if f.secret else clean_cfg)[f.key] = val
    if kind == "external_database":
        port = clean_cfg.get("port") or str(DEFAULT_PORTS[clean_cfg["engine"]])
        if not port.isdigit() or not 0 < int(port) < 65536:
            raise ConnectionError_("Port must be a number between 1 and 65535")
        clean_cfg["port"] = port
    for key in ("service_account_json",):
        if key in clean_sec and key in secrets:
            try:
                sa = json.loads(clean_sec[key])
                assert sa.get("client_email") and sa.get("private_key")
            except (ValueError, AssertionError) as e:
                raise ConnectionError_("Service account JSON must contain client_email and private_key") from e
    return clean_cfg, clean_sec


def save(db: Session, conn: ProjectConnection, secrets: dict) -> None:
    conn.secrets_enc = encrypt_secret(json.dumps(secrets)) if secrets else ""


def secrets_of(conn: ProjectConnection) -> dict:
    return json.loads(decrypt_secret(conn.secrets_enc)) if conn.secrets_enc else {}


def public(conn: ProjectConnection) -> dict:
    spec = KINDS[conn.kind]
    present = set(secrets_of(conn))
    return {"id": conn.id, "kind": conn.kind, "label": spec.label, "group": spec.group, "name": conn.name,
            "config": conn.config, "secrets_set": sorted(present), "status": conn.status, "last_test": conn.last_test,
            "env": {spec.env[k]: k for k in spec.env}, "updated_at": conn.updated_at}


def catalogue() -> list[dict]:
    return [{"kind": k.key, "label": k.label, "group": k.group, "guidance": k.guidance,
             "fields": [{"key": f.key, "label": f.label, "secret": f.secret, "required": f.required, "help": f.help,
                         "choices": list(f.choices)} for f in k.fields]} for k in KINDS.values()]


def project_connections(db: Session, project_id: str) -> list[ProjectConnection]:
    return list(db.scalars(select(ProjectConnection).where(ProjectConnection.project_id == project_id)
                           .order_by(ProjectConnection.kind, ProjectConnection.name)))


# requirement wording that means the application needs a kind of customer system (checked in this order)
IMPLIED_BY = {
    "realtime_video": ("video call", "video meeting", "video conferenc", "webrtc", "livekit", "zoom"),
    "google_drive_excel": ("excel in gdrive", "excel in google drive", "excel workbook (.xlsx) stored in",
                           ".xlsx in google drive", "excel file in google drive", "excel in drive"),
    "google_sheets": ("google sheet",),
    "microsoft_excel": ("onedrive", "sharepoint", "office 365", "microsoft 365"),
    "document_extraction": ("text extraction", "extract text", "extracts the text", "ocr", "extract data",
                            "extracts data", "extract the data", "extracts the data", "scan receipt", "receipt"),
    "external_database": ("external database", "external db", "existing database"),
}


def implied_kinds(text: str) -> list[str]:
    t = " ".join(text.lower().split())
    out = [k for k, words in IMPLIED_BY.items() if any(w in t for w in words)]
    if "google_drive_excel" in out and "google_sheets" in out and "google sheet" not in t:
        out.remove("google_sheets")
    return out


def _requirement_text(db: Session, project_id: str) -> str:
    return "\n".join(db.scalars(select(ProjectRequirement.content).where(ProjectRequirement.project_id == project_id)))


def agent_brief(db: Session, project_id: str) -> str:
    """What the agents may know about the customer's systems: kinds, settings and variable names — never secrets.

    Systems the requirement needs but that are not connected yet are included too, so the code is written against
    the same variables; the customer adds the details in the Connections tab before deploying."""
    lines = []
    connected = set()
    for c in project_connections(db, project_id):
        spec = KINDS[c.kind]
        connected.add(c.kind)
        if spec.group == "store":
            continue
        settings = {k: v for k, v in c.config.items() if k in spec.env or k == "mode"}
        env = ", ".join(spec.env.values())
        lines.append(f"### {spec.label} ({c.name})\nSettings: {json.dumps(settings)}\nEnvironment variables to read: {env}\n"
                     f"{spec.guidance}")
    for kind in implied_kinds(_requirement_text(db, project_id)):
        if kind in connected:
            continue
        spec = KINDS[kind]
        lines.append(f"### {spec.label} (not connected yet)\nThe customer adds the details in the Connections tab before "
                     f"deployment. Until then the app must start, report the integration as not configured in its health "
                     f"check and admin web app, and never fake results.\nEnvironment variables to read: "
                     f"{', '.join(spec.env.values())}\n{spec.guidance}")
    if not lines:
        return ""
    return ("## Customer systems this application must use\nCredentials are provided at deploy time through the "
            "environment variables below; never hard-code them and list every variable in .env.example.\n\n"
            + "\n\n".join(lines))


# ---------------------------------------------------------------------------------------------------- live tests
def _tcp(host: str, port: int, timeout: float = 6.0) -> None:
    with socket.create_connection((host, port), timeout=timeout):
        pass


def _google_token(sa: dict, scope: str) -> str:
    now = int(time.time())
    assertion = jwt.encode({"iss": sa["client_email"], "scope": scope, "aud": "https://oauth2.googleapis.com/token",
                            "iat": now, "exp": now + 600}, sa["private_key"], algorithm="RS256")
    r = httpx.post("https://oauth2.googleapis.com/token", timeout=20,
                   data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
    if r.status_code != 200:
        raise ConnectionError_(f"Google rejected the service account ({r.status_code}): {r.json().get('error_description', '')}")
    return r.json()["access_token"]


def run_test(conn: ProjectConnection, allow_private: bool = False) -> dict:
    """Prove the connection works with the least privilege possible. Returns {ok, status, detail}."""
    cfg, sec = conn.config, secrets_of(conn)
    try:
        if conn.kind == "external_database":
            host, port = cfg["host"], int(cfg["port"])
            check_host(host, allow_private)
            if cfg["engine"] == "postgresql":
                import psycopg

                with psycopg.connect(host=host, port=port, dbname=cfg["database"], user=cfg["username"],
                                     password=sec.get("password", ""), connect_timeout=8,
                                     sslmode="require" if cfg.get("ssl") == "true" else "prefer") as c:
                    version = c.execute("select version()").fetchone()[0]
                return {"ok": True, "status": "verified", "detail": f"Signed in. {version[:80]}"}
            _tcp(host, port)
            return {"ok": True, "status": "reachable",
                    "detail": f"{cfg['engine']} port {port} is reachable. Credentials are checked when the app first connects."}
        if conn.kind == "microsoft_excel":
            r = httpx.post(f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/token", timeout=20, data={
                "client_id": cfg["client_id"], "client_secret": sec.get("client_secret", ""),
                "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"})
            if r.status_code != 200:
                raise ConnectionError_(f"Microsoft sign-in failed: {r.json().get('error_description', r.status_code)}"[:300])
            h = {"Authorization": f"Bearer {r.json()['access_token']}"}
            path = cfg["file_path"] if cfg["file_path"].startswith("/") else "/" + cfg["file_path"]
            base = f"https://graph.microsoft.com/v1.0/users/{cfg['drive_user']}/drive/root:{path}:"
            f = httpx.get(base, headers=h, timeout=20)
            if f.status_code != 200:
                raise ConnectionError_(f"Workbook not found or no access ({f.status_code}). Check the path and the "
                                       "Files.ReadWrite.All application permission.")
            t = httpx.get(f"{base}/workbook/tables/{cfg['table']}/headerRowRange", headers=h, timeout=30)
            if t.status_code != 200:
                raise ConnectionError_(f"Table '{cfg['table']}' was not found in the workbook ({t.status_code}).")
            cols = (t.json().get("values") or [[]])[0]
            return {"ok": True, "status": "verified", "detail": f"Workbook and table found. Columns: {', '.join(map(str, cols))[:300]}",
                    "columns": cols}
        if conn.kind == "google_sheets":
            token = _google_token(json.loads(sec["service_account_json"]), "https://www.googleapis.com/auth/spreadsheets")
            r = httpx.get(f"https://sheets.googleapis.com/v4/spreadsheets/{cfg['spreadsheet_id']}",
                          params={"fields": "properties.title,sheets.properties.title"},
                          headers={"Authorization": f"Bearer {token}"}, timeout=20)
            if r.status_code != 200:
                raise ConnectionError_(f"Spreadsheet not accessible ({r.status_code}). Share it with the service account.")
            tabs = [s["properties"]["title"] for s in r.json().get("sheets", [])]
            if cfg["sheet"] not in tabs:
                raise ConnectionError_(f"Tab '{cfg['sheet']}' not found. Tabs: {', '.join(tabs)}")
            return {"ok": True, "status": "verified", "detail": f"Spreadsheet '{r.json()['properties']['title']}' is writable."}
        if conn.kind == "google_drive_excel":
            token = _google_token(json.loads(sec["service_account_json"]), "https://www.googleapis.com/auth/drive")
            r = httpx.get(f"https://www.googleapis.com/drive/v3/files/{cfg['file_id']}", timeout=20,
                          params={"fields": "name,mimeType,capabilities/canEdit", "supportsAllDrives": "true"},
                          headers={"Authorization": f"Bearer {token}"})
            if r.status_code != 200:
                raise ConnectionError_(f"File not accessible ({r.status_code}). Share it with the service account.")
            meta = r.json()
            if meta.get("mimeType") != XLSX_MIME:
                raise ConnectionError_(f"'{meta.get('name')}' is not an .xlsx file ({meta.get('mimeType')}). Use the "
                                       "Google Sheets connection for a Google Sheet.")
            if not meta.get("capabilities", {}).get("canEdit"):
                raise ConnectionError_(f"The service account can read '{meta['name']}' but not edit it. Share it as Editor.")
            return {"ok": True, "status": "verified", "detail": f"Workbook '{meta['name']}' is editable."}
        if conn.kind == "realtime_video":
            url = cfg["server_url"].strip()
            scheme = url.split("://", 1)[0] if "://" in url else ""
            insecure = scheme in ("ws", "http")
            if scheme not in ("wss", "https") and not (insecure and allow_private):
                raise ConnectionError_("The server URL must start with wss:// (or https://).")
            http_url = ("http://" if insecure else "https://") + url.split("://", 1)[1].rstrip("/")
            host = http_url.split("/")[2].split(":")[0]
            check_host(host, allow_private=allow_private)
            now = int(time.time())
            token = jwt.encode({"iss": cfg["api_key"], "sub": "asf-connection-test", "nbf": now - 5, "exp": now + 120,
                                "video": {"roomList": True}}, sec["api_secret"], algorithm="HS256")
            r = httpx.post(f"{http_url}/twirp/livekit.RoomService/ListRooms", json={}, timeout=20,
                           headers={"Authorization": f"Bearer {token}"})
            if r.status_code in (401, 403):
                raise ConnectionError_("LiveKit rejected the API key or secret.")
            if r.status_code != 200:
                raise ConnectionError_(f"LiveKit server answered {r.status_code}. Check the server URL.")
            return {"ok": True, "status": "verified",
                    "detail": f"LiveKit accepted the key. {len(r.json().get('rooms', []))} room(s) open now."}
        if conn.kind == "google_play":
            token = _google_token(json.loads(sec["service_account_json"]), "https://www.googleapis.com/auth/androidpublisher")
            pkg = cfg["package_name"]
            r = httpx.post(f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{pkg}/edits",
                           headers={"Authorization": f"Bearer {token}"}, json={}, timeout=20)
            if r.status_code != 200:
                raise ConnectionError_(f"Play Console refused access to {pkg} ({r.status_code}). Create the app in "
                                       "Play Console and grant the service account release permission.")
            httpx.delete(f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{pkg}/edits/"
                         f"{r.json()['id']}", headers={"Authorization": f"Bearer {token}"}, timeout=20)
            return {"ok": True, "status": "verified", "detail": f"Play Console accepts releases for {pkg}."}
        if conn.kind == "app_store":
            now = datetime.now(timezone.utc)
            token = jwt.encode({"iss": cfg["issuer_id"], "iat": now, "exp": now + timedelta(minutes=10),
                                "aud": "appstoreconnect-v1"}, sec["api_key_p8"], algorithm="ES256",
                               headers={"kid": cfg["key_id"], "typ": "JWT"})
            r = httpx.get("https://api.appstoreconnect.apple.com/v1/apps", params={"filter[bundleId]": cfg["bundle_id"]},
                          headers={"Authorization": f"Bearer {token}"}, timeout=20)
            if r.status_code != 200:
                raise ConnectionError_(f"App Store Connect refused the API key ({r.status_code}).")
            if not r.json().get("data"):
                raise ConnectionError_(f"No App Store Connect app has bundle ID {cfg['bundle_id']}. Create it first.")
            missing = [k for k in ("certificate_p12_base64", "certificate_password", "provisioning_profile_base64") if not sec.get(k)]
            detail = f"App Store Connect app found for {cfg['bundle_id']}."
            return {"ok": True, "status": "verified" if not missing else "reachable",
                    "detail": detail + (" Add the distribution certificate and provisioning profile to sign builds."
                                        if missing else " Signing assets present.")}
        if conn.kind == "android_signing":
            from cryptography.hazmat.primitives.serialization import pkcs12

            raw = base64.b64decode(sec["keystore_base64"])
            try:
                key, cert, _ = pkcs12.load_key_and_certificates(raw, sec.get("store_password", "").encode())
            except ValueError as e:
                if raw[:4] == b"\xfe\xed\xfe\xed":  # legacy JKS: verified by the build, not here
                    return {"ok": True, "status": "reachable", "detail": "JKS keystore stored; the build verifies its passwords."}
                raise ConnectionError_("The keystore could not be opened with that password.") from e
            subject = cert.subject.rfc4514_string() if cert else ""
            return {"ok": True, "status": "verified", "detail": f"Upload key opened ({subject[:120]})."}
        if conn.kind == "document_extraction":
            ep = cfg.get("endpoint", "")
            if ep:
                from urllib.parse import urlsplit

                u = urlsplit(ep)
                check_host(u.hostname or "", allow_private)
                _tcp(u.hostname or "", u.port or (443 if u.scheme == "https" else 80))
            return {"ok": True, "status": "reachable" if ep else "untested",
                    "detail": "Endpoint reachable. Extraction is verified by the generated app's tests." if ep
                    else "Saved. Extraction is verified by the generated app's tests."}
    except UnsafeTarget as e:
        msg = str(e)
        return {"ok": False, "status": "failed", "detail": msg if "could not be found" in msg else f"Blocked: {msg}"}
    except ConnectionError_ as e:
        return {"ok": False, "status": "failed", "detail": str(e)}
    except (OSError, httpx.HTTPError) as e:
        return {"ok": False, "status": "failed", "detail": f"Could not connect: {type(e).__name__}"}
    except Exception as e:  # noqa: BLE001 - driver errors are reported, never raised to the API
        return {"ok": False, "status": "failed", "detail": f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"}
    return {"ok": False, "status": "failed", "detail": "No test for this connection type"}


def generate_android_upload_key(app_name: str) -> dict:
    """Create a PKCS12 upload key (Android accepts PKCS12 keystores) for customers who don't have one yet."""
    import secrets as pysecrets

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=4096)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, (app_name or "App")[:60] + " upload key")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=365 * 30)).sign(key, hashes.SHA256()))
    password = pysecrets.token_urlsafe(24)
    data = pkcs12.serialize_key_and_certificates(b"upload", key, cert, None, BestAvailableEncryption(password.encode()))
    return {"alias": "upload", "keystore_base64": base64.b64encode(data).decode(), "store_password": password,
            "key_password": password}
