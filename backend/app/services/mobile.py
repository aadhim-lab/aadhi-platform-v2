"""Mobile app delivery: test builds (Android APK, iPhone simulator), sharing with testers, and store releases.

Builds run on GitHub-hosted runners in the customer's own repository, using the workflow in mobile_workflow.yml,
which the platform adds to every publication that contains a Flutter app. The platform starts a build by pushing an
asf-* tag on the published asf/* branch, watches the run, and stores the resulting files as project artifacts.

Store releases use the customer's own Google Play / App Store Connect accounts. They always need an approved
"store_release" approval, and store credentials are copied into the repository's Actions secrets only for that run.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..models import (
    Approval,
    BackgroundJob,
    Branch,
    MobileBuild,
    Project,
    ProjectConnection,
    ReleaseRecord,
    Repository,
    RepositoryConnection,
)
from ..security import create_purpose_token, decode_purpose_token, decrypt_secret
from . import connections, storage
from .github import GitHub, GitHubError

WORKFLOW_PATH = ".github/workflows/asf-mobile.yml"
WORKFLOW = (Path(__file__).with_name("mobile_workflow.yml")).read_text()
SETUP_PATH = ".github/asf/platform_setup.py"  # run by the workflow: permissions, manifest and Info.plist additions
SETUP = (Path(__file__).with_name("mobile_platform_setup.py")).read_text()
ARTIFACT_KINDS = {"android-apk": ("apk", "application/vnd.android.package-archive"),
                  "android-aab": ("aab", "application/octet-stream"),
                  "ios-simulator": ("zip", "application/zip"),
                  "ios-ipa": ("ipa", "application/octet-stream")}
WATCH_SECONDS = 60
MAX_WATCH = timedelta(hours=3)
DOWNLOAD_PURPOSE = "mobile-download"
MAX_TESTERS = 20


class MobileError(ValueError):
    pass


class Reschedule(RuntimeError):
    """Run the job again later without using up an attempt (used while waiting for a CI run)."""

    def __init__(self, seconds: int):
        super().__init__(f"waiting {seconds}s")
        self.seconds = seconds


def has_mobile_app(paths) -> bool:
    return any(p.endswith("pubspec.yaml") for p in paths)


def workflow_files(files: dict[str, str]) -> dict[str, str]:
    """Files to add to a publication so the customer's repository can build the mobile app."""
    if not has_mobile_app(files):
        return {}
    return {p: c for p, c in ((WORKFLOW_PATH, WORKFLOW), (SETUP_PATH, SETUP)) if p not in files}


def app_id_for(project: Project, conns: dict[str, ProjectConnection]) -> str:
    for kind, key in (("google_play", "package_name"), ("app_store", "bundle_id")):
        if kind in conns and conns[kind].config.get(key):
            return conns[kind].config[key]
    slug = re.sub(r"[^a-z0-9]", "", project.name.lower())[:30] or "app"
    if slug[0].isdigit():
        slug = "app" + slug
    return f"io.intelliaadhi.{slug}"


def _conns(db: Session, project_id: str) -> dict[str, ProjectConnection]:
    return {c.kind: c for c in connections.project_connections(db, project_id)}


def _repo(db: Session, project: Project) -> tuple[Repository, GitHub]:
    if not project.repository_id:
        raise MobileError("Connect a GitHub repository to this project first: builds run on GitHub.")
    repo = db.get(Repository, project.repository_id)
    conn = db.get(RepositoryConnection, repo.connection_id)
    return repo, GitHub(decrypt_secret(conn.token_enc))


def _branch(db: Session, project: Project) -> Branch:
    br = db.scalars(select(Branch).where(Branch.project_id == project.id).order_by(Branch.created_at.desc())).first()
    if not br:
        raise MobileError("Publish the project to GitHub first: the build runs on the published branch.")
    return br


def store_readiness(db: Session, project: Project, platform: str) -> list[str]:
    """What is still missing before a store release can run. Empty means ready."""
    c = _conns(db, project.id)
    missing = []
    if platform == "android":
        if "google_play" not in c:
            missing.append("Google Play Console details")
        elif c["google_play"].status == "failed":
            missing.append("a working Google Play connection (its last test failed)")
        if "android_signing" not in c:
            missing.append("an Android upload key (add yours or generate one)")
    else:
        sec = connections.secrets_of(c["app_store"]) if "app_store" in c else {}
        if "app_store" not in c:
            missing.append("App Store Connect details")
        elif not all(sec.get(k) for k in ("certificate_p12_base64", "provisioning_profile_base64")):
            missing.append("the iPhone distribution certificate and provisioning profile")
    return missing


def request_build(db: Session, project: Project, platform: str, purpose: str, user_id: str,
                  api_base_url: str = "") -> MobileBuild:
    if platform not in ("android", "ios") or purpose not in ("test", "store"):
        raise MobileError("Unknown platform or purpose")
    _repo(db, project)
    br = _branch(db, project)
    if not has_mobile_app(storage.read_workspace(project.tenant_id, project.id, max_chars=2_000_000)):
        raise MobileError("This project has no Flutter mobile app (pubspec.yaml) to build.")
    if purpose == "store" and (missing := store_readiness(db, project, platform)):
        raise MobileError("Before publishing to the store, add " + "; ".join(missing) + ".")
    active = db.scalars(select(MobileBuild).where(MobileBuild.project_id == project.id, MobileBuild.platform == platform,
                                                  MobileBuild.status.in_(("queued", "building")))).first()
    if active and not db.scalars(select(BackgroundJob.id).where(
            BackgroundJob.kind.in_(("mobile_build", "mobile_watch")), BackgroundJob.status.in_(("queued", "running")),
            BackgroundJob.payload["mobile_build_id"].as_string() == active.id)).first():
        active.status, active.error = "failed", "The build job stopped before finishing."  # stale: nothing follows it
        active = None
    if active:
        raise MobileError(f"A {platform} build is already running.")
    b = MobileBuild(tenant_id=project.tenant_id, project_id=project.id, platform=platform, purpose=purpose,
                    ref=br.name, requested_by=user_id, store={"api_base_url": api_base_url.strip()} if api_base_url else {})
    db.add(b)
    db.flush()
    if purpose == "store":
        store = "Google Play" if platform == "android" else "App Store Connect (TestFlight)"
        c = _conns(db, project.id)
        target = (c["google_play"].config.get("track", "internal") + " track") if platform == "android" else "TestFlight"
        rec = db.scalars(select(ReleaseRecord).where(ReleaseRecord.project_id == project.id)
                         .order_by(ReleaseRecord.created_at.desc())).first()
        gates = ("Release gates passed. " if rec and rec.passed else
                 "WARNING: the latest release did not pass all release gates. ")
        ap = Approval(tenant_id=project.tenant_id, project_id=project.id, kind="store_release",
                      title=f"Publish {project.name} to {store}",
                      summary=gates + f"Build the {platform} app from {br.name}, sign it with the customer's key and upload it "
                              f"to {store} ({target}). Store credentials are placed in the repository's Actions secrets "
                              "for this run.",
                      risk="high", payload={"mobile_build_id": b.id, "platform": platform}, requested_by=user_id)
        db.add(ap)
        db.flush()
        b.status, b.approval_id = "awaiting_approval", ap.id
        audit.notify(db, project.tenant_id, ap.title, "Waiting for approval before anything is sent to the store.",
                     link="/approvals", kind="approval")
    else:
        _enqueue(db, b, "mobile_build")
    audit.record(db, "mobile.build_requested", tenant_id=project.tenant_id, actor_id=user_id, resource_type="mobile_build",
                 resource_id=b.id, data={"platform": platform, "purpose": purpose, "ref": br.name})
    return b


def _enqueue(db: Session, b: MobileBuild, kind: str, delay: int = 0) -> None:
    db.add(BackgroundJob(tenant_id=b.tenant_id, project_id=b.project_id, kind=kind, payload={"mobile_build_id": b.id},
                         max_attempts=4, run_after=datetime.now(timezone.utc) + timedelta(seconds=delay)))


def decide_store_release(db: Session, approval: Approval, approved: bool) -> None:
    b = db.get(MobileBuild, approval.payload.get("mobile_build_id"))
    if not b or b.status != "awaiting_approval":
        return
    if approved:
        b.status = "queued"
        _enqueue(db, b, "mobile_build")
    else:
        b.status = "rejected"


def _sync_repo_settings(db: Session, project: Project, b: MobileBuild, gh: GitHub, full: str) -> None:
    c = _conns(db, project.id)
    app_id = app_id_for(project, c)
    variables = {"ASF_APP_ID": app_id, "ASF_APP_NAME": project.name[:100]}
    api = b.store.get("api_base_url") or next((x.store.get("api_base_url") for x in db.scalars(
        select(MobileBuild).where(MobileBuild.project_id == project.id).order_by(MobileBuild.created_at.desc()))
        if x.store.get("api_base_url")), "")
    if api:
        variables["ASF_API_BASE_URL"] = api
    if "app_store" in c:
        a = c["app_store"].config
        variables.update({"ASF_IOS_BUNDLE_ID": a.get("bundle_id", app_id), "ASF_IOS_TEAM_ID": a.get("team_id", ""),
                          "ASF_ASC_ISSUER_ID": a.get("issuer_id", ""), "ASF_ASC_KEY_ID": a.get("key_id", "")})
    if "google_play" in c:
        variables["ASF_PLAY_TRACK"] = c["google_play"].config.get("track") or "internal"
        variables["ASF_PLAY_STATUS"] = c["google_play"].config.get("release_status") or "completed"
    for k, v in variables.items():
        if v:
            gh.set_variable(full, k, v)
    if b.purpose != "store":
        return  # test builds never receive store credentials
    secrets: dict[str, str] = {}
    if b.platform == "android":
        ks = connections.secrets_of(c["android_signing"])
        secrets = {"ASF_ANDROID_KEYSTORE_BASE64": ks["keystore_base64"], "ASF_ANDROID_STORE_PASSWORD": ks["store_password"],
                   "ASF_ANDROID_KEY_PASSWORD": ks.get("key_password") or ks["store_password"],
                   "ASF_ANDROID_KEY_ALIAS": c["android_signing"].config.get("alias", "upload"),
                   "ASF_PLAY_SERVICE_ACCOUNT_JSON": connections.secrets_of(c["google_play"])["service_account_json"]}
    else:
        s = connections.secrets_of(c["app_store"])
        secrets = {"ASF_IOS_CERTIFICATE_P12_BASE64": s["certificate_p12_base64"],
                   "ASF_IOS_CERTIFICATE_PASSWORD": s.get("certificate_password", ""),
                   "ASF_IOS_PROVISIONING_PROFILE_BASE64": s["provisioning_profile_base64"],
                   "ASF_ASC_API_KEY_P8": s["api_key_p8"]}
    for k, v in secrets.items():
        gh.set_secret(full, k, v)


def build_job(db: Session, job: BackgroundJob) -> dict:
    """Push the asf-* tag that starts the workflow run."""
    b = db.get(MobileBuild, job.payload["mobile_build_id"])
    project = db.get(Project, b.project_id)
    repo, gh = _repo(db, project)
    try:
        _sync_repo_settings(db, project, b, gh, repo.full_name)
        sha = gh.branch_head(repo.full_name, b.ref)
        tag = f"asf-{'store' if b.purpose == 'store' else 'build'}-{b.platform}-{b.id[:12]}"
        gh.create_tag(repo.full_name, tag, sha)
    except GitHubError as e:
        if e.status in (401, 403, 404):
            b.status, b.error = "failed", (f"GitHub refused the request ({e}). The GitHub token needs Contents, Actions, "
                                           "Secrets and Variables write permission on the repository.")
            audit.notify(db, project.tenant_id, "Mobile build needs GitHub access", b.error,
                         link=f"/projects/{project.id}?tab=delivery", kind="blocker")
            return {"error": b.error}
        raise
    b.commit_sha, b.status, b.store = sha, "building", {**b.store, "tag": tag, "started_at": datetime.now(timezone.utc).isoformat()}
    _enqueue(db, b, "mobile_watch", delay=WATCH_SECONDS)
    return {"tag": tag, "sha": sha}


def watch_job(db: Session, job: BackgroundJob) -> dict:
    """Follow the workflow run; when it finishes, keep its build files as project artifacts."""
    b = db.get(MobileBuild, job.payload["mobile_build_id"])
    if b.status != "building":
        return {"status": b.status}
    project = db.get(Project, b.project_id)
    repo, gh = _repo(db, project)
    started = datetime.fromisoformat(b.store.get("started_at"))
    overdue = datetime.now(timezone.utc) - started > MAX_WATCH
    # Only the platform's own build workflow counts: other workflows in the customer's repo (a server image,
    # tests) can also run on the build tag and must not be mistaken for the app build.
    runs = [r for r in gh.runs_for_tag(repo.full_name, b.store["tag"]) if r.get("path") == WORKFLOW_PATH]
    if not runs:
        if datetime.now(timezone.utc) - started > timedelta(minutes=20):
            return _finish(db, project, b, "failed", "GitHub did not start the build. Check that Actions is enabled "
                                                     f"for {repo.full_name} and the workflow file was published.")
        raise Reschedule(WATCH_SECONDS)
    run = runs[0]
    b.run_id, b.run_url = int(run["id"]), run.get("html_url", "")
    if run.get("status") != "completed":
        if overdue:
            return _finish(db, project, b, "failed", "The build took longer than 3 hours.")
        raise Reschedule(WATCH_SECONDS)
    stored = []
    for a in gh.run_artifacts(repo.full_name, b.run_id):
        if a.get("name") not in ARTIFACT_KINDS or a.get("expired"):
            continue
        ext, mime = ARTIFACT_KINDS[a["name"]]
        with zipfile.ZipFile(io.BytesIO(gh.download_artifact(repo.full_name, a["id"]))) as z:
            member = next((n for n in z.namelist() if not n.endswith("/")), None)
            if not member:
                continue
            data = z.read(member)
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", project.name).strip("-")[:40] or "app"
        name = f"{slug}-{b.platform}-{a['name'].split('-', 1)[1]}-{b.id[:6]}.{ext}"
        art = storage.store_bytes(db, project.tenant_id, project.id, "mobile_build", name, data, mime=mime,
                                  meta={"mobile_build_id": b.id, "platform": b.platform, "kind": a["name"],
                                        "commit": b.commit_sha, "run_url": b.run_url})
        stored.append({"artifact_id": art.id, "name": name, "kind": a["name"], "size": len(data)})
    b.artifacts = stored
    if run.get("conclusion") != "success":
        errors = []
        try:
            errors = analyzer_errors(gh.failed_job_logs(repo.full_name, b.run_id), _app_dir(project))
        except GitHubError:
            pass
        if errors:
            from . import runtime

            sent = runtime.add_build_defects(db, project, errors, b.run_url)
            b.store = {**b.store, "compile_errors": len(errors)}
            return _finish(db, project, b, "failed", f"The app does not compile: {len(errors)} error(s) from flutter analyze. "
                                                     + ("They were sent to the developer who wrote each file."
                                                        if sent else "Use Fix and re-check to send them for correction."))
        return _finish(db, project, b, "failed", f"The build failed on GitHub ({run.get('conclusion')}). Open the run for "
                                                 "the log.")
    return _finish(db, project, b, "published" if b.purpose == "store" else "succeeded", "")


_ANALYZER = re.compile(r"^\s*error\s+\u2022\s+(?P<msg>.+?)\s+\u2022\s+(?P<file>[\w./-]+\.dart):(?P<line>\d+):\d+\s+\u2022\s+(?P<code>\w+)")


def _app_dir(project: Project) -> str:
    paths = storage.read_workspace(project.tenant_id, project.id, max_chars=2_000_000)
    pubs = sorted((p for p in paths if p.endswith("pubspec.yaml")), key=len)
    return str(Path(pubs[0]).parent) if pubs else ""


def analyzer_errors(log: str, app_dir: str, limit: int = 60) -> list[dict]:
    """Compile errors from the workflow's flutter analyze output, as workspace paths."""
    seen, out = set(), []
    for raw in log.splitlines():
        line = re.sub(r"^\S+Z\s", "", raw)  # GitHub timestamp prefix
        m = _ANALYZER.match(line)
        if not m:
            continue
        f = m.group("file") if not app_dir or app_dir == "." else f"{app_dir}/{m.group('file')}"
        key = (f, m.group("line"), m.group("code"))
        if key in seen:
            continue
        seen.add(key)
        out.append({"file": f, "line": int(m.group("line")), "code": m.group("code"), "message": m.group("msg")[:300]})
        if len(out) >= limit:
            break
    return out


def job_gave_up(db: Session, job: BackgroundJob) -> None:
    b = db.get(MobileBuild, (job.payload or {}).get("mobile_build_id"))
    if b and b.status in ("queued", "building"):
        _finish(db, db.get(Project, b.project_id), b, "failed", f"The platform could not run the build: {job.error}"[:500])


def _finish(db: Session, project: Project, b: MobileBuild, status: str, error: str) -> dict:
    b.status, b.error = status, error
    b.store = {**b.store, "finished_at": datetime.now(timezone.utc).isoformat()}
    label = {"android": "Android", "ios": "iPhone"}[b.platform]
    if status == "succeeded":
        title, body, kind = f"{label} test build ready", "Download it or email it to testers from the Delivery tab.", "success"
    elif status == "published":
        where = "Google Play" if b.platform == "android" else "TestFlight"
        title, body, kind = f"{label} build uploaded to {where}", b.run_url, "success"
    else:
        title, body, kind = f"{label} build failed", error, "blocker"
    audit.notify(db, project.tenant_id, title, body, link=f"/projects/{project.id}?tab=delivery", kind=kind)
    audit.record(db, f"mobile.build_{status}", tenant_id=project.tenant_id, actor_label="asf:mobile",
                 resource_type="mobile_build", resource_id=b.id, data={"run": b.run_url, "artifacts": len(b.artifacts)})
    return {"status": status, "artifacts": b.artifacts}


# ------------------------------------------------------------------------------------------- sharing with testers
def download_token(artifact_id: str, days: int = 7) -> str:
    return create_purpose_token(artifact_id, DOWNLOAD_PURPOSE, 0, hours=24 * days)


def artifact_from_token(token: str) -> str:
    return decode_purpose_token(token, DOWNLOAD_PURPOSE)["sub"]


def share(db: Session, project: Project, b: MobileBuild, artifact_id: str, emails: list[str], note: str,
          sender: str) -> dict:
    from ..mailer import send_mail

    if b.status not in ("succeeded", "published"):
        raise MobileError("Only a finished build can be shared.")
    art = next((a for a in b.artifacts if a["artifact_id"] == artifact_id), None)
    if not art:
        raise MobileError("That file is not part of this build.")
    emails = sorted({e.strip().lower() for e in emails if e.strip()})
    if not emails or len(emails) > MAX_TESTERS:
        raise MobileError(f"Share with 1 to {MAX_TESTERS} testers at a time.")
    link = f"{get_settings().public_url.rstrip('/')}/api/v1/public/mobile-downloads/{download_token(artifact_id)}"
    if b.platform == "android":
        how = ("On your Android phone, open the link, download the APK and allow installing apps from your browser when "
               "asked. This is a test build and is not from Google Play.")
    else:
        how = ("This is an iPhone simulator build. On a Mac with Xcode, unzip it and drag Runner.app onto a running "
               "iPhone simulator. Real-iPhone testing goes through TestFlight.")
    text = (f"{sender} shared a test build of {project.name} with you.\n\n{note.strip()}\n\nDownload (valid for 7 days):\n"
            f"{link}\n\n{how}\n").replace("\n\n\n", "\n\n")
    sent, failed = [], []
    for e in emails:
        try:
            send_mail(e, f"Test build: {project.name} ({'Android' if b.platform == 'android' else 'iPhone'})", text)
            sent.append(e)
        except Exception:  # noqa: BLE001 - reported per address
            failed.append(e)
    b.store = {**b.store, "shared": (b.store.get("shared") or []) + [
        {"at": datetime.now(timezone.utc).isoformat(), "count": len(sent), "artifact_id": artifact_id}]}
    return {"sent": sent, "failed": failed, "expires_in_days": 7}
