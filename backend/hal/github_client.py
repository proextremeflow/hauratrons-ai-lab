"""Minimal GitHub REST client for Actions builds and artifact retrieval.

Use a fine-grained personal access token restricted to the repositories you
list in the provider's ``allowed_repos`` setting, with these permissions:
Actions: read and write (dispatch + artifacts), Contents: read, Metadata: read.
Pull request and check views additionally need Pull requests: read and
Checks: read (Commit statuses: read for legacy status checks). The lab never
writes to pull requests: it does not comment, approve or merge.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from .providers.base import ProviderError

API = "https://api.github.com"
API_VERSION = "2022-11-28"
MAX_ARTIFACT_BYTES = 400 * 1024 * 1024
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
PROTECTED_WORKFLOW_RE = re.compile(r"(release|publish|sign|deploy|play|store|production|prod)", re.I)


@dataclass
class GitHubConfig:
    token: str
    allowed_repos: list[str]


class GitHubClient:
    def __init__(self, cfg: GitHubConfig, client: httpx.Client | None = None, api: str = API):
        self.cfg = cfg
        self.api = api.rstrip("/")
        self._client = client or httpx.Client(timeout=httpx.Timeout(60.0, connect=10.0), follow_redirects=False)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cfg.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "hauratrons-ai-lab/0.1",
        }

    def check_repo(self, repo: str) -> str:
        if not REPO_RE.match(repo):
            raise ProviderError("github: invalid repository name")
        if repo.lower() not in {r.lower() for r in self.cfg.allowed_repos}:
            raise ProviderError(f"github: repository {repo} is not in the allowed list")
        return repo

    def _get(self, path: str, **params: Any) -> Any:
        try:
            resp = self._client.get(f"{self.api}{path}", headers=self._headers(), params=params or None)
        except httpx.TransportError as exc:
            raise ProviderError(f"github: network error ({type(exc).__name__})", transient=True) from exc
        if resp.status_code >= 400:
            raise ProviderError(f"github: HTTP {resp.status_code}: {_msg(resp)}", status=resp.status_code,
                                transient=resp.status_code in (429, 500, 502, 503, 504))
        return resp.json()

    # -- read --------------------------------------------------------------

    def test(self) -> tuple[bool, str]:
        lines = []
        ok = True
        for repo in self.cfg.allowed_repos:
            try:
                data = self._get(f"/repos/{self.check_repo(repo)}")
                perms = data.get("permissions") or {}
                lines.append(f"{repo}: reachable (push={bool(perms.get('push'))}, default branch {data.get('default_branch')})")
            except ProviderError as exc:
                ok = False
                lines.append(f"{repo}: {exc}")
        if not self.cfg.allowed_repos:
            ok = False
            lines.append("No repositories are allowed yet. Add owner/name entries to allowed_repos.")
        return ok, "\n".join(lines)

    def workflows(self, repo: str) -> list[dict[str, Any]]:
        data = self._get(f"/repos/{self.check_repo(repo)}/actions/workflows", per_page=100)
        out = []
        for w in data.get("workflows", []):
            out.append({
                "id": w.get("id"), "name": w.get("name"), "path": w.get("path"), "state": w.get("state"),
                "protected": bool(PROTECTED_WORKFLOW_RE.search(f"{w.get('name', '')} {w.get('path', '')}")),
            })
        return out

    def runs(self, repo: str, per_page: int = 15, branch: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"per_page": min(max(per_page, 1), 50)}
        if branch:
            params["branch"] = branch
        data = self._get(f"/repos/{self.check_repo(repo)}/actions/runs", **params)
        return [
            {
                "id": r.get("id"), "name": r.get("name"), "branch": r.get("head_branch"), "sha": (r.get("head_sha") or "")[:12],
                "event": r.get("event"), "status": r.get("status"), "conclusion": r.get("conclusion"),
                "created_at": r.get("created_at"), "html_url": r.get("html_url"), "run_number": r.get("run_number"),
            }
            for r in data.get("workflow_runs", [])
        ]

    def run_artifacts(self, repo: str, run_id: int) -> list[dict[str, Any]]:
        data = self._get(f"/repos/{self.check_repo(repo)}/actions/runs/{int(run_id)}/artifacts", per_page=100)
        return [
            {"id": a.get("id"), "name": a.get("name"), "size": a.get("size_in_bytes"), "expired": a.get("expired"),
             "created_at": a.get("created_at"), "expires_at": a.get("expires_at")}
            for a in data.get("artifacts", [])
        ]

    def artifact_info(self, repo: str, artifact_id: int) -> dict[str, Any]:
        return self._get(f"/repos/{self.check_repo(repo)}/actions/artifacts/{int(artifact_id)}")

    def download_artifact(self, repo: str, artifact_id: int) -> bytes:
        """Download an artifact zip. The redirect target is fetched without the token."""
        info = self.artifact_info(repo, artifact_id)
        if info.get("expired"):
            raise ProviderError("github: artifact has expired")
        if int(info.get("size_in_bytes") or 0) > MAX_ARTIFACT_BYTES:
            raise ProviderError("github: artifact is larger than the import limit")
        url = f"{self.api}/repos/{self.check_repo(repo)}/actions/artifacts/{int(artifact_id)}/zip"
        resp = self._client.get(url, headers=self._headers())
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location", "")
            if urlparse(location).scheme != "https":
                raise ProviderError("github: refusing non-https artifact redirect")
            with httpx.Client(timeout=httpx.Timeout(300.0, connect=10.0), follow_redirects=True) as plain:
                with plain.stream("GET", location) as blob:
                    if blob.status_code >= 400:
                        raise ProviderError(f"github: artifact download failed with HTTP {blob.status_code}")
                    buf = io.BytesIO()
                    for chunk in blob.iter_bytes():
                        buf.write(chunk)
                        if buf.tell() > MAX_ARTIFACT_BYTES:
                            raise ProviderError("github: artifact exceeds the import limit")
                    return buf.getvalue()
        if resp.status_code >= 400:
            raise ProviderError(f"github: HTTP {resp.status_code}: {_msg(resp)}")
        return resp.content

    def pulls(self, repo: str, state: str = "open", per_page: int = 20) -> list[dict[str, Any]]:
        if state not in ("open", "closed", "all"):
            raise ProviderError("github: invalid pull request state")
        data = self._get(f"/repos/{self.check_repo(repo)}/pulls", state=state, per_page=min(max(per_page, 1), 50),
                         sort="updated", direction="desc")
        return [
            {
                "number": p.get("number"), "title": p.get("title"), "state": p.get("state"), "draft": bool(p.get("draft")),
                "merged": bool(p.get("merged_at")), "head": (p.get("head") or {}).get("ref"),
                "base": (p.get("base") or {}).get("ref"), "sha": ((p.get("head") or {}).get("sha") or "")[:12],
                "author": (p.get("user") or {}).get("login"), "updated_at": p.get("updated_at"),
                "html_url": p.get("html_url"),
            }
            for p in data
        ]

    def pull_checks(self, repo: str, number: int) -> dict[str, Any]:
        """Head commit check runs and legacy statuses for one pull request, with a summary verdict."""
        full = self.check_repo(repo)
        pr = self._get(f"/repos/{full}/pulls/{int(number)}")
        sha = (pr.get("head") or {}).get("sha") or ""
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ProviderError("github: pull request has no valid head commit")
        runs = self._get(f"/repos/{full}/commits/{sha}/check-runs", per_page=100).get("check_runs", [])
        statuses = self._get(f"/repos/{full}/commits/{sha}/status").get("statuses", [])
        checks = [
            {"name": c.get("name"), "status": c.get("status"), "conclusion": c.get("conclusion"),
             "html_url": c.get("html_url"), "app": (c.get("app") or {}).get("slug")}
            for c in runs
        ] + [
            {"name": s.get("context"), "status": "completed" if s.get("state") != "pending" else "in_progress",
             "conclusion": {"success": "success", "failure": "failure", "error": "failure"}.get(s.get("state") or "", None),
             "html_url": s.get("target_url"), "app": "status"}
            for s in statuses
        ]
        return {
            "number": pr.get("number"), "title": pr.get("title"), "state": pr.get("state"), "draft": bool(pr.get("draft")),
            "merged": bool(pr.get("merged")), "mergeable_state": pr.get("mergeable_state"), "sha": sha[:12],
            "html_url": pr.get("html_url"), "checks": checks, "verdict": checks_verdict(checks),
        }

    # -- write (approval-gated by the caller) -------------------------------

    def dispatch(self, repo: str, workflow_id: int | str, ref: str, inputs: dict[str, str] | None = None) -> None:
        wf = quote(str(workflow_id), safe="")
        body: dict[str, Any] = {"ref": ref}
        if inputs:
            body["inputs"] = inputs
        resp = self._client.post(
            f"{self.api}/repos/{self.check_repo(repo)}/actions/workflows/{wf}/dispatches", headers=self._headers(), json=body
        )
        if resp.status_code not in (200, 204):
            raise ProviderError(f"github: dispatch failed with HTTP {resp.status_code}: {_msg(resp)}")

    def close(self) -> None:
        self._client.close()


def checks_verdict(checks: list[dict[str, Any]]) -> str:
    """Summarise checks: "none", "pending", "failing" or "passing". Skipped and neutral count as passing."""
    if not checks:
        return "none"
    if any(c.get("conclusion") in ("failure", "timed_out", "cancelled", "action_required", "startup_failure") for c in checks):
        return "failing"
    if any(c.get("status") != "completed" for c in checks):
        return "pending"
    return "passing"


def extract_apks(zip_bytes: bytes, max_total: int = 800 * 1024 * 1024) -> list[tuple[str, bytes]]:
    """Return (file name, content) for each .apk/.aab inside an artifact zip, with zip-bomb limits."""
    out: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        total = sum(i.file_size for i in zf.infolist())
        if total > max_total:
            raise ProviderError("github: artifact expands beyond the size limit")
        for info in zf.infolist():
            name = info.filename.replace("\\", "/").split("/")[-1]
            if info.is_dir() or not name.lower().endswith((".apk", ".aab")):
                continue
            out.append((re.sub(r"[^A-Za-z0-9_.-]", "_", name), zf.read(info)))
    return out


def _msg(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("message", ""))[:200]
    except ValueError:
        return resp.text[:200]
