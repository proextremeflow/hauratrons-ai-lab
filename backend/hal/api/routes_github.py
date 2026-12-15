"""Release Center: GitHub Actions builds, APK retrieval, Google Play status.

Reading build state and importing artifacts needs no approval. Triggering a
workflow always creates an approval request first; workflows whose name or
path suggests release, signing, publishing or deployment additionally need
the workflow name typed as confirmation.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import artifacts, audit, play_publisher
from ..db import get_db, session_scope, utcnow
from ..github_client import GitHubClient, GitHubConfig, extract_apks
from ..models import Approval, Job, Project, Provider
from ..providers.base import ProviderError
from ..security import crypto
from ..security.crypto import MasterKeyError
from .deps import Principal, current_principal

router = APIRouter(prefix="/api")


def _client(db: Session) -> tuple[GitHubClient, Provider]:
    prov = db.scalar(select(Provider).where(Provider.kind == "github", Provider.enabled.is_(True)))
    if prov is None or not prov.secret_enc:
        raise HTTPException(409, "No GitHub provider is configured. Add one in Agent Registry → Providers with a fine-grained token.")
    try:
        token = crypto.decrypt(prov.secret_enc)
    except MasterKeyError as exc:
        raise HTTPException(500, str(exc)) from exc
    return GitHubClient(GitHubConfig(token=token, allowed_repos=(prov.settings or {}).get("allowed_repos", []))), prov


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ProviderError as exc:
        raise HTTPException(502 if exc.status is None or exc.status >= 500 else 400, str(exc)) from exc


@router.get("/github/status")
def github_status(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    prov = db.scalar(select(Provider).where(Provider.kind == "github"))
    projects = db.scalars(select(Project).where(Project.github_repo != "")).all()
    return {
        "configured": bool(prov and prov.secret_enc and prov.enabled),
        "provider": prov.name if prov else None,
        "allowed_repos": (prov.settings or {}).get("allowed_repos", []) if prov else [],
        "last_test_ok": prov.last_test_ok if prov else None,
        "last_test_message": prov.last_test_message if prov else "",
        "projects": [{"id": x.id, "name": x.name, "repo": x.github_repo, "branch": x.default_branch} for x in projects],
        "play": play_publisher.status(),
    }


@router.get("/github/repos/{owner}/{repo}/workflows")
def workflows(owner: str, repo: str, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    gh, _ = _client(db)
    try:
        return _call(gh.workflows, f"{owner}/{repo}")
    finally:
        gh.close()


@router.get("/github/repos/{owner}/{repo}/runs")
def runs(owner: str, repo: str, branch: str | None = None, p: Principal = Depends(current_principal),
         db: Session = Depends(get_db)) -> list[dict]:
    gh, _ = _client(db)
    try:
        return _call(gh.runs, f"{owner}/{repo}", 20, branch)
    finally:
        gh.close()


@router.get("/github/repos/{owner}/{repo}/pulls")
def pulls(owner: str, repo: str, state: str = "open", p: Principal = Depends(current_principal),
          db: Session = Depends(get_db)) -> list[dict]:
    gh, _ = _client(db)
    try:
        return _call(gh.pulls, f"{owner}/{repo}", state)
    finally:
        gh.close()


@router.get("/github/repos/{owner}/{repo}/pulls/{number}/checks")
def pull_checks(owner: str, repo: str, number: int, p: Principal = Depends(current_principal),
                db: Session = Depends(get_db)) -> dict:
    gh, _ = _client(db)
    try:
        return _call(gh.pull_checks, f"{owner}/{repo}", number)
    finally:
        gh.close()


@router.get("/github/repos/{owner}/{repo}/runs/{run_id}/artifacts")
def run_artifacts(owner: str, repo: str, run_id: int, p: Principal = Depends(current_principal),
                  db: Session = Depends(get_db)) -> list[dict]:
    gh, _ = _client(db)
    try:
        return _call(gh.run_artifacts, f"{owner}/{repo}", run_id)
    finally:
        gh.close()


@router.post("/github/repos/{owner}/{repo}/artifacts/{artifact_id}/import")
def import_artifact(owner: str, repo: str, artifact_id: int, p: Principal = Depends(current_principal)) -> dict:
    full = f"{owner}/{repo}"
    with session_scope() as db:
        gh, _ = _client(db)
        project = db.scalar(select(Project).where(Project.github_repo == full))
        project_id = project.id if project else None
    try:
        info = _call(gh.artifact_info, full, artifact_id)
        data = _call(gh.download_artifact, full, artifact_id)
    finally:
        gh.close()
    try:
        apks = extract_apks(data)
    except (ProviderError, ValueError) as exc:
        raise HTTPException(400, f"The artifact is not a readable zip: {exc}") from exc
    stored = []
    with session_scope() as db:
        meta = {"repo": full, "github_artifact_id": artifact_id, "github_name": info.get("name"),
                "workflow_run": (info.get("workflow_run") or {}).get("id"), "head_sha": (info.get("workflow_run") or {}).get("head_sha")}
        z = artifacts.store_bytes(db, data, name=f"{info.get('name', 'artifact')}.zip", kind="ci-artifact",
                                  media_type="application/zip", project_id=project_id, meta=meta)
        stored.append({"id": z.id, "name": z.name, "sha256": z.sha256, "size": z.size})
        for name, content in apks:
            a = artifacts.store_bytes(db, content, name=name, kind="apk" if name.endswith(".apk") else "aab",
                                      media_type="application/vnd.android.package-archive", project_id=project_id, meta=meta)
            stored.append({"id": a.id, "name": a.name, "sha256": a.sha256, "size": a.size})
        audit.record(db, p.name, "github_artifact_import", target=f"{full}#{artifact_id}", ip=p.ip,
                     details={"files": [s["name"] for s in stored]})
    return {"stored": stored, "apk_count": len(apks)}


class DispatchIn(BaseModel):
    ref: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._/-]+$")
    workflow_name: str = Field(default="", max_length=200)
    protected: bool = False


@router.post("/github/repos/{owner}/{repo}/workflows/{workflow_id}/dispatch")
def request_dispatch(owner: str, repo: str, workflow_id: int, body: DispatchIn, p: Principal = Depends(current_principal),
                     db: Session = Depends(get_db)) -> dict:
    gh, _ = _client(db)
    full = f"{owner}/{repo}"
    try:
        wfs = _call(gh.workflows, full)
    finally:
        gh.close()
    wf = next((w for w in wfs if w["id"] == workflow_id), None)
    if wf is None:
        raise HTTPException(404, "Workflow not found in this repository.")
    a = Approval(
        kind="github_dispatch", title=f"Run workflow {wf['name']} on {full}@{body.ref}",
        detail=("PROTECTED workflow (release/sign/publish/deploy). Type the workflow name to approve. " if wf["protected"] else "")
        + f"Triggers {wf['path']} with workflow_dispatch on {body.ref}.",
        payload={"repo": full, "workflow_id": workflow_id, "workflow_name": wf["name"], "ref": body.ref, "protected": wf["protected"]},
    )
    db.add(a)
    db.flush()
    audit.record(db, p.name, "github_dispatch_requested", target=f"{full}:{wf['name']}", ip=p.ip, details={"ref": body.ref})
    return {"approval_id": a.id, "protected": wf["protected"]}


def decide_dispatch(db: Session, a: Approval, p: Principal, approve: bool, note: str, confirm_text: str) -> None:
    if a.status != "pending":
        raise HTTPException(409, f"Approval is already {a.status}.")
    pl = a.payload or {}
    if approve and pl.get("protected") and confirm_text.strip() != pl.get("workflow_name"):
        raise HTTPException(400, "Type the exact workflow name to approve a protected workflow.")
    a.decided_by = p.name
    a.decided_at = utcnow()
    a.note = note
    if not approve:
        a.status = "rejected"
        return
    gh, _ = _client(db)
    try:
        _call(gh.dispatch, pl["repo"], pl["workflow_id"], pl["ref"])
    finally:
        gh.close()
    a.status = "approved"
    audit.record(db, p.name, "github_dispatch", target=f"{pl['repo']}:{pl.get('workflow_name')}", ip=p.ip, details={"ref": pl["ref"]})


@router.get("/releases")
def releases(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    from ..models import Task

    out = []
    for t in db.scalars(select(Task).where(Task.key == "release_candidate", Task.status.in_(("awaiting_approval", "succeeded")))
                        .order_by(Task.id.desc()).limit(50)):
        job = db.get(Job, t.job_id)
        out.append({"job_id": t.job_id, "job_title": job.title if job else "?", "status": t.status, "output": t.output,
                    "finished_at": t.finished_at.isoformat() + "Z" if t.finished_at else None})
    return out
