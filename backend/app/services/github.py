"""GitHub provider adapter (REST v3).

Tokens are supplied per tenant (fine-grained PAT or GitHub App installation token), stored encrypted
and only decrypted inside this module. Publication always goes to a new feature branch plus a pull
request (Mode A). Protected branches are never written.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass

import httpx

API = "https://api.github.com"
MAX_FILE_BYTES = 200_000


class GitHubError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


@dataclass
class GitHub:
    token: str

    def _req(self, method: str, path: str, **kw) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "asf-platform",
        }
        try:
            r = httpx.request(method, API + path, headers=headers, timeout=60, **kw)
        except httpx.HTTPError as e:
            raise GitHubError("GitHub is unreachable") from e
        if r.status_code >= 400:
            msg = ""
            try:
                msg = r.json().get("message", "")
            except ValueError:
                pass
            raise GitHubError(f"GitHub {r.status_code}: {msg}", r.status_code)
        return r

    def get(self, path: str, **params) -> dict | list:
        return self._req("GET", path, params=params).json()

    def post(self, path: str, body: dict) -> dict:
        return self._req("POST", path, json=body).json()

    def patch(self, path: str, body: dict) -> dict:
        r = self._req("PATCH", path, json=body)
        return r.json() if r.content else {}  # some endpoints (Actions variables) answer 204 No Content

    def put(self, path: str, body: dict) -> None:
        self._req("PUT", path, json=body)

    # ---------------------------------------------------------------- identity & repos
    def whoami(self) -> dict:
        return self.get("/user")

    def list_repos(self, page: int = 1) -> list[dict]:
        return self.get("/user/repos", per_page=100, page=page, sort="pushed")

    def repo(self, full_name: str) -> dict:
        return self.get(f"/repos/{full_name}")

    def branch_protected(self, full_name: str, branch: str) -> bool:
        try:
            return bool(self.get(f"/repos/{full_name}/branches/{branch}").get("protected"))
        except GitHubError:
            return True  # unknown -> treat as protected

    # ---------------------------------------------------------------- discovery
    def discover(self, full_name: str) -> dict:
        repo = self.repo(full_name)
        branch = repo["default_branch"]
        head = self.get(f"/repos/{full_name}/commits/{branch}")
        tree = self.get(f"/repos/{full_name}/git/trees/{head['sha']}", recursive="1")
        paths = [t["path"] for t in tree.get("tree", []) if t["type"] == "blob"]
        languages = self.get(f"/repos/{full_name}/languages")
        markers = {
            "package.json": "Node.js", "requirements.txt": "Python", "pyproject.toml": "Python", "go.mod": "Go",
            "pom.xml": "Java (Maven)", "build.gradle": "Java/Kotlin (Gradle)", "composer.json": "PHP", "Gemfile": "Ruby",
            "Cargo.toml": "Rust", "Dockerfile": "Docker", "docker-compose.yml": "Docker Compose",
            "next.config.js": "Next.js", "next.config.mjs": "Next.js", "angular.json": "Angular", "pubspec.yaml": "Flutter",
        }
        stack = sorted({v for p in paths for k, v in markers.items() if p.endswith(k)})
        ci = [p for p in paths if p.startswith(".github/workflows/") or p in (".gitlab-ci.yml", "Jenkinsfile")]
        tests = [p for p in paths if "test" in p.lower()][:200]
        migrations = [p for p in paths if "migration" in p.lower()][:200]
        readme = ""
        for cand in ("README.md", "readme.md", "README"):
            if cand in paths:
                readme = self.read_file(full_name, cand, head["sha"])[:6000]
                break
        return {
            "full_name": full_name,
            "default_branch": branch,
            "baseline_sha": head["sha"],
            "baseline_message": head["commit"]["message"][:300],
            "file_count": len(paths),
            "languages": languages,
            "stack": stack,
            "ci": ci,
            "tests": tests,
            "migrations": migrations,
            "paths": paths[:3000],
            "readme": readme,
            "private": repo.get("private", True),
            "permissions": repo.get("permissions", {}),
        }

    def read_file(self, full_name: str, path: str, ref: str) -> str:
        data = self.get(f"/repos/{full_name}/contents/{path}", ref=ref)
        if isinstance(data, dict) and data.get("encoding") == "base64" and data.get("size", 0) <= MAX_FILE_BYTES:
            return base64.b64decode(data["content"]).decode("utf-8", errors="replace")
        return ""

    def noreply_identity(self) -> dict | None:
        """Commit as the account's private GitHub noreply address, so a personal email never lands in history
        (GitHub would otherwise use the account's primary email)."""
        try:
            u = self.whoami()
        except GitHubError:
            return None
        if not u.get("id") or not u.get("login"):
            return None
        return {"name": u.get("name") or u["login"], "email": f"{u['id']}+{u['login']}@users.noreply.github.com"}

    # ---------------------------------------------------------------- publication
    def publish(self, full_name: str, base_branch: str, new_branch: str, files: dict[str, str],
                message: str, pr_title: str, pr_body: str) -> dict:
        if not new_branch.startswith("asf/"):
            raise GitHubError("Autonomous publication may only create asf/* feature branches")
        base = self.get(f"/repos/{full_name}/git/ref/heads/{base_branch}")
        base_sha = base["object"]["sha"]
        base_commit = self.get(f"/repos/{full_name}/git/commits/{base_sha}")
        entries = []
        for path, content in sorted(files.items()):
            blob = self.post(f"/repos/{full_name}/git/blobs", {"content": content, "encoding": "utf-8"})
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        tree = self.post(f"/repos/{full_name}/git/trees", {"base_tree": base_commit["tree"]["sha"], "tree": entries})
        # A republish adds a commit on top of the existing feature branch (a fast-forward), never rewrites it.
        parent = base_sha
        try:
            parent = self.get(f"/repos/{full_name}/git/ref/heads/{new_branch}")["object"]["sha"]
        except GitHubError as e:
            if e.status != 404:
                raise
        commit_body = {"message": message, "tree": tree["sha"], "parents": [parent]}
        ident = self.noreply_identity()
        if ident:
            commit_body["author"] = commit_body["committer"] = ident
        commit = self.post(f"/repos/{full_name}/git/commits", commit_body)
        try:
            self.post(f"/repos/{full_name}/git/refs", {"ref": f"refs/heads/{new_branch}", "sha": commit["sha"]})
        except GitHubError as e:
            if e.status != 422:
                raise
            self.patch(f"/repos/{full_name}/git/refs/heads/{new_branch}", {"sha": commit["sha"], "force": False})
        try:
            pr = self.post(f"/repos/{full_name}/pulls",
                           {"title": pr_title, "head": new_branch, "base": base_branch, "body": pr_body, "draft": False})
        except GitHubError as e:
            if e.status != 422:
                raise
            prs = self.get(f"/repos/{full_name}/pulls", head=f"{full_name.split('/')[0]}:{new_branch}", state="open")
            pr = prs[0] if prs else {"number": 0, "html_url": "", "state": "unknown"}
        return {"base_sha": base_sha, "commit_sha": commit["sha"], "pr_number": pr.get("number", 0),
                "pr_url": pr.get("html_url", ""), "pr_state": pr.get("state", "open")}

    def checks(self, full_name: str, sha: str) -> dict:
        data = self.get(f"/repos/{full_name}/commits/{sha}/check-runs", per_page=100)
        runs = data.get("check_runs", [])
        return {
            "total": len(runs),
            "runs": [{"name": r["name"], "status": r["status"], "conclusion": r.get("conclusion")} for r in runs],
        }

    # ---------------------------------------------------------------- mobile builds (GitHub Actions)
    def create_tag(self, full_name: str, tag: str, sha: str) -> None:
        """Lightweight tag that triggers the generated build workflow. Only asf-* tags are ever created."""
        if not tag.startswith("asf-"):
            raise GitHubError("The platform may only create asf-* tags")
        self.post(f"/repos/{full_name}/git/refs", {"ref": f"refs/tags/{tag}", "sha": sha})

    def branch_head(self, full_name: str, branch: str) -> str:
        return self.get(f"/repos/{full_name}/git/ref/heads/{branch}")["object"]["sha"]

    def set_variable(self, full_name: str, name: str, value: str) -> None:
        try:
            self.post(f"/repos/{full_name}/actions/variables", {"name": name, "value": value})
        except GitHubError as e:
            if e.status not in (409, 422):
                raise
            self.patch(f"/repos/{full_name}/actions/variables/{name}", {"name": name, "value": value})

    def set_secret(self, full_name: str, name: str, value: str) -> None:
        """Repository Actions secret, encrypted client-side with the repository's public key (libsodium sealed box)."""
        from nacl import encoding, public

        key = self.get(f"/repos/{full_name}/actions/secrets/public-key")
        box = public.SealedBox(public.PublicKey(key["key"].encode(), encoding.Base64Encoder()))
        sealed = base64.b64encode(box.encrypt(value.encode())).decode()
        self.put(f"/repos/{full_name}/actions/secrets/{name}", {"encrypted_value": sealed, "key_id": key["key_id"]})

    def runs_for_tag(self, full_name: str, tag: str) -> list[dict]:
        data = self.get(f"/repos/{full_name}/actions/runs", branch=tag, event="push", per_page=20)
        return [r for r in data.get("workflow_runs", []) if r.get("head_branch") == tag]

    def run_artifacts(self, full_name: str, run_id: int) -> list[dict]:
        return self.get(f"/repos/{full_name}/actions/runs/{run_id}/artifacts", per_page=50).get("artifacts", [])

    def failed_job_logs(self, full_name: str, run_id: int, max_chars: int = 400_000) -> str:
        """Plain-text logs of the run's failed jobs (GitHub redirects to short-lived storage)."""
        jobs = self.get(f"/repos/{full_name}/actions/runs/{run_id}/jobs", per_page=50).get("jobs", [])
        out = []
        for j in jobs:
            if j.get("conclusion") == "failure":
                r = self._req("GET", f"/repos/{full_name}/actions/jobs/{j['id']}/logs", follow_redirects=True)
                out.append(r.text[-max_chars:])
        return "\n".join(out)

    def download_artifact(self, full_name: str, artifact_id: int, max_bytes: int = 400_000_000) -> bytes:
        """Artifact zip. GitHub redirects to short-lived storage; httpx drops the token on the cross-origin hop."""
        r = self._req("GET", f"/repos/{full_name}/actions/artifacts/{artifact_id}/zip", follow_redirects=True)
        if len(r.content) > max_bytes:
            raise GitHubError("Build artifact is larger than the platform accepts")
        return r.content
