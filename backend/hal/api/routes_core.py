"""Production API: system status, providers, agents, projects, jobs, approvals,
artifacts, executions, finance, knowledge base and device inventory."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, estimate, finance, runner_client
from ..db import get_db, session_scope, utcnow
from ..models import (AgentRole, Approval, Artifact, Device, Execution, Heartbeat, Job, KnowledgeDoc, LogEntry, ModelPrice,
                      Project, Provider, ProviderCall, Setting, Task)
from ..providers.adapters import PROVIDER_KINDS
from ..providers.base import ProviderError
from ..providers.registry import build_adapter, check_url
from ..security import crypto
from ..security.crypto import MasterKeyError
from ..workflow import engine
from ..workflow.pipeline import PIPELINE_FOR_KIND, PIPELINES
from .deps import Principal, current_principal, stream_principal

router = APIRouter(prefix="/api")


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def _get(db: Session, model: Any, ident: int, what: str) -> Any:
    obj = db.get(model, ident)
    if obj is None:
        raise HTTPException(404, f"{what} not found.")
    return obj


# --- system ---------------------------------------------------------------------------


@router.get("/system/status")
def system_status(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    now = utcnow()
    beats = {h.component: h for h in db.scalars(select(Heartbeat))}
    w = beats.get("worker")
    ready, reason, hb = runner_client.readiness()
    providers = [{"id": x.id, "name": x.name, "kind": x.kind, "enabled": x.enabled, "last_test_ok": x.last_test_ok,
                  "last_test_at": iso(x.last_test_at)} for x in db.scalars(select(Provider).order_by(Provider.name))]
    return {
        "worker": {"online": bool(w and now - w.ts < timedelta(seconds=30)), "last_seen": iso(w.ts) if w else None,
                   "info": w.info if w else {}},
        "runner": {"ready": ready, "reason": reason, "heartbeat": hb},
        "master_key": crypto.master_key_available(),
        "providers": providers,
    }


@router.get("/overview")
def overview(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    counts = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    pending = db.scalar(select(func.count()).select_from(Approval).where(Approval.status == "pending")) or 0
    recent = db.scalars(select(Job).order_by(Job.id.desc()).limit(8)).all()
    return {
        "jobs_by_status": counts,
        "pending_approvals": pending,
        "month_spend_usd": finance.spent_this_month(db),
        "global_monthly_budget_usd": finance.global_monthly_budget(db),
        "recent_jobs": [_job_row(db, j) for j in recent],
    }


# --- providers --------------------------------------------------------------------------


def _provider_out(x: Provider, db: Session) -> dict:
    prices = db.scalars(select(ModelPrice).where(ModelPrice.provider_id == x.id).order_by(ModelPrice.model)).all()
    settings = dict(x.settings or {})
    if "workflow" in settings:
        settings["workflow"] = f"stored ({len(json.dumps(settings['workflow']))} bytes)"
    return {
        "id": x.id, "kind": x.kind, "kind_label": PROVIDER_KINDS.get(x.kind, {}).get("label", x.kind), "name": x.name,
        "base_url": x.base_url, "has_secret": bool(x.secret_enc), "secret_hint": x.secret_hint, "enabled": x.enabled,
        "default_model": x.default_model, "monthly_budget_usd": x.monthly_budget_usd, "settings": settings,
        "last_test_at": iso(x.last_test_at), "last_test_ok": x.last_test_ok, "last_test_message": x.last_test_message,
        "models": x.models_cache or [], "month_spend_usd": finance.spent_this_month(db, x.id),
        "prices": [{"model": m.model, "input_per_mtok_usd": m.input_per_mtok_usd, "output_per_mtok_usd": m.output_per_mtok_usd}
                   for m in prices],
    }


class ProviderIn(BaseModel):
    kind: str = Field(max_length=32)
    name: str = Field(min_length=1, max_length=64)
    base_url: str = Field(default="", max_length=255)
    secret: str | None = Field(default=None, max_length=4096)
    default_model: str = Field(default="", max_length=128)
    monthly_budget_usd: float = Field(default=0.0, ge=0, le=100000)
    enabled: bool = True
    allowed_repos: list[str] | None = None
    workflow_json: str | None = Field(default=None, max_length=500_000)


def _apply_provider(x: Provider, body: ProviderIn, db: Session) -> None:
    if body.kind not in PROVIDER_KINDS:
        raise HTTPException(400, "Unknown provider kind.")
    try:
        x.base_url = check_url(body.kind, body.base_url) if body.base_url else ""
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if PROVIDER_KINDS[body.kind]["private_only"] and not x.base_url:
        raise HTTPException(400, "Enter the private network address, for example http://100.64.0.10:11434.")
    x.kind = body.kind
    x.name = body.name.strip()
    x.default_model = body.default_model.strip()
    x.monthly_budget_usd = body.monthly_budget_usd
    x.enabled = body.enabled
    settings = dict(x.settings or {})
    if body.allowed_repos is not None:
        repos = [r.strip() for r in body.allowed_repos if r.strip()]
        if any(not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", r) for r in repos):
            raise HTTPException(400, "Allowed repositories must look like owner/name.")
        settings["allowed_repos"] = repos
    if body.workflow_json is not None and body.workflow_json.strip():
        try:
            wf = json.loads(body.workflow_json)
        except ValueError as exc:
            raise HTTPException(400, "The workflow is not valid JSON.") from exc
        if not isinstance(wf, dict) or "{{prompt}}" not in body.workflow_json:
            raise HTTPException(400, "Use an API-format ComfyUI workflow containing the placeholder {{prompt}}.")
        settings["workflow"] = wf
    x.settings = settings
    if body.secret:
        try:
            x.secret_enc = crypto.encrypt(body.secret.strip())
        except MasterKeyError as exc:
            raise HTTPException(500, f"Cannot encrypt the secret: {exc}") from exc
        x.secret_hint = crypto.secret_hint(body.secret)


@router.get("/providers")
def list_providers(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    return {"kinds": PROVIDER_KINDS,
            "providers": [_provider_out(x, db) for x in db.scalars(select(Provider).order_by(Provider.name))]}


@router.post("/providers")
def create_provider(body: ProviderIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    if db.scalar(select(Provider).where(Provider.name == body.name.strip())):
        raise HTTPException(400, "A provider with this name exists.")
    x = Provider(kind=body.kind, name=body.name)
    _apply_provider(x, body, db)
    if PROVIDER_KINDS[body.kind]["needs_secret"] and not x.secret_enc:
        raise HTTPException(400, "This provider needs an API key or token.")
    db.add(x)
    db.flush()
    audit.record(db, p.name, "provider_create", target=x.name, ip=p.ip, details={"kind": x.kind, "secret_set": bool(body.secret)})
    return _provider_out(x, db)


@router.put("/providers/{provider_id}")
def update_provider(provider_id: int, body: ProviderIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    x = _get(db, Provider, provider_id, "Provider")
    if body.kind != x.kind:
        raise HTTPException(400, "The provider kind cannot change. Create a new provider instead.")
    _apply_provider(x, body, db)
    audit.record(db, p.name, "provider_update", target=x.name, ip=p.ip, details={"secret_changed": bool(body.secret)})
    return _provider_out(x, db)


@router.delete("/providers/{provider_id}")
def delete_provider(provider_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    x = _get(db, Provider, provider_id, "Provider")
    audit.record(db, p.name, "provider_delete", target=x.name, ip=p.ip)
    db.delete(x)
    return {"ok": True}


@router.post("/providers/{provider_id}/test")
def test_provider(provider_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    x = _get(db, Provider, provider_id, "Provider")
    try:
        if x.kind == "github":
            from ..github_client import GitHubClient, GitHubConfig

            gh = GitHubClient(GitHubConfig(token=crypto.decrypt(x.secret_enc or ""), allowed_repos=(x.settings or {}).get("allowed_repos", [])))
            try:
                ok, message = gh.test()
            finally:
                gh.close()
            models: list[str] = []
        else:
            adapter = build_adapter(x)
            try:
                res = adapter.test()
            finally:
                adapter.close()
            ok, message, models = res.ok, res.message, res.models
    except (ProviderError, MasterKeyError, ValueError) as exc:
        ok, message, models = False, str(exc), []
    x.last_test_at = utcnow()
    x.last_test_ok = ok
    x.last_test_message = message[:4000]
    if models:
        x.models_cache = models[:500]
    audit.record(db, p.name, "provider_test", target=x.name, outcome="ok" if ok else "failure", ip=p.ip)
    return _provider_out(x, db)


class PriceIn(BaseModel):
    model: str = Field(min_length=1, max_length=128)
    input_per_mtok_usd: float = Field(ge=0, le=10000)
    output_per_mtok_usd: float = Field(ge=0, le=10000)


@router.put("/providers/{provider_id}/prices")
def set_price(provider_id: int, body: PriceIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    x = _get(db, Provider, provider_id, "Provider")
    row = db.scalar(select(ModelPrice).where(ModelPrice.provider_id == x.id, ModelPrice.model == body.model))
    if row is None:
        row = ModelPrice(provider_id=x.id, model=body.model)
        db.add(row)
    row.input_per_mtok_usd = body.input_per_mtok_usd
    row.output_per_mtok_usd = body.output_per_mtok_usd
    audit.record(db, p.name, "price_set", target=f"{x.name}/{body.model}", ip=p.ip,
                 details={"input": body.input_per_mtok_usd, "output": body.output_per_mtok_usd})
    db.flush()
    return _provider_out(x, db)


@router.delete("/providers/{provider_id}/prices/{model:path}")
def delete_price(provider_id: int, model: str, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    x = _get(db, Provider, provider_id, "Provider")
    row = db.scalar(select(ModelPrice).where(ModelPrice.provider_id == x.id, ModelPrice.model == model))
    if row:
        db.delete(row)
        audit.record(db, p.name, "price_delete", target=f"{x.name}/{model}", ip=p.ip)
    db.flush()
    return _provider_out(x, db)


# --- agents --------------------------------------------------------------------------------


def _agent_out(r: AgentRole, db: Session) -> dict:
    prov = db.get(Provider, r.provider_id) if r.provider_id else None
    used_by = [s.title for pipe in PIPELINES.values() for s in pipe if s.agent_role == r.key]
    return {"key": r.key, "name": r.name, "responsibility": r.responsibility, "provider_id": r.provider_id,
            "provider_name": prov.name if prov else None, "model": r.model,
            "effective_model": r.model or (prov.default_model if prov else ""), "max_output_tokens": r.max_output_tokens,
            "temperature": r.temperature, "system_prompt": r.system_prompt, "enabled": r.enabled,
            "used_by_stages": sorted(set(used_by))}


@router.get("/agents")
def list_agents(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    return [_agent_out(r, db) for r in db.scalars(select(AgentRole).order_by(AgentRole.id))]


class AgentIn(BaseModel):
    provider_id: int | None = None
    model: str = Field(default="", max_length=128)
    max_output_tokens: int = Field(default=4000, ge=256, le=64000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    system_prompt: str = Field(default="", max_length=20000)
    enabled: bool = True


@router.put("/agents/{key}")
def update_agent(key: str, body: AgentIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    r = db.scalar(select(AgentRole).where(AgentRole.key == key))
    if r is None:
        raise HTTPException(404, "Agent role not found.")
    if body.provider_id is not None:
        prov = _get(db, Provider, body.provider_id, "Provider")
        if not PROVIDER_KINDS.get(prov.kind, {}).get("chat"):
            raise HTTPException(400, f"{prov.name} cannot serve a language-model agent.")
    r.provider_id = body.provider_id
    r.model = body.model.strip()
    r.max_output_tokens = body.max_output_tokens
    r.temperature = body.temperature
    r.system_prompt = body.system_prompt
    r.enabled = body.enabled
    audit.record(db, p.name, "agent_update", target=key, ip=p.ip, details={"provider_id": body.provider_id, "model": body.model})
    return _agent_out(r, db)


# --- projects --------------------------------------------------------------------------------


def _project_out(x: Project, db: Session) -> dict:
    jobs = db.scalar(select(func.count()).select_from(Job).where(Job.project_id == x.id)) or 0
    return {"id": x.id, "slug": x.slug, "name": x.name, "description": x.description, "kind": x.kind,
            "pipeline": PIPELINE_FOR_KIND.get(x.kind, "planning"), "github_repo": x.github_repo,
            "default_branch": x.default_branch, "jobs": jobs, "created_at": iso(x.created_at)}


@router.get("/projects")
def list_projects(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    return [_project_out(x, db) for x in db.scalars(select(Project).order_by(Project.id))]


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    kind: str = Field(pattern=r"^(python|android_capacitor|generic)$")
    description: str = Field(default="", max_length=4000)
    github_repo: str = Field(default="", max_length=128, pattern=r"^$|^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    default_branch: str = Field(default="main", max_length=128)


@router.post("/projects")
def create_project(body: ProjectIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    if db.scalar(select(Project).where(Project.slug == body.slug)):
        raise HTTPException(400, "A project with this slug exists.")
    x = Project(**body.model_dump())
    db.add(x)
    db.flush()
    audit.record(db, p.name, "project_create", target=x.slug, ip=p.ip)
    return _project_out(x, db)


# --- jobs ------------------------------------------------------------------------------------


def _job_row(db: Session, j: Job) -> dict:
    project = db.get(Project, j.project_id)
    tasks = engine.tasks_of(db, j.id)
    done = sum(1 for t in tasks if t.status in engine.DONE_TASK_STATES)
    return {"id": j.id, "title": j.title, "status": j.status, "status_reason": j.status_reason,
            "project": project.name if project else "?", "project_id": j.project_id, "budget_usd": j.budget_usd,
            "spent_usd": j.spent_usd, "created_at": iso(j.created_at), "finished_at": iso(j.finished_at),
            "progress": {"done": done, "total": len(tasks)}, "pipeline": (j.options or {}).get("pipeline")}


def _task_out(t: Task) -> dict:
    return {"id": t.id, "key": t.key, "title": t.title, "agent_role": t.agent_role, "status": t.status,
            "depends_on": t.depends_on, "requires_approval": t.requires_approval, "attempts": t.attempts,
            "max_attempts": t.max_attempts, "output": t.output, "feedback": t.feedback, "error": t.error,
            "cost_usd": t.cost_usd, "input_tokens": t.input_tokens, "output_tokens": t.output_tokens,
            "started_at": iso(t.started_at), "finished_at": iso(t.finished_at), "not_before": iso(t.not_before)}


class JobIn(BaseModel):
    project_id: int
    title: str = Field(min_length=3, max_length=200)
    directive: str = Field(min_length=20, max_length=20000)
    budget_usd: float = Field(gt=0, le=1000)
    max_task_attempts: int = Field(default=3, ge=1, le=6)
    max_fix_cycles: int = Field(default=2, ge=0, le=5)
    architecture_gate: bool = True


@router.post("/jobs")
def create_job(body: JobIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    project = _get(db, Project, body.project_id, "Project")
    job = engine.create_job(db, project, title=body.title.strip(), directive=body.directive.strip(), budget_usd=body.budget_usd,
                            created_by=p.name, max_task_attempts=body.max_task_attempts, max_fix_cycles=body.max_fix_cycles,
                            architecture_gate=body.architecture_gate)
    audit.record(db, p.name, "job_create", target=f"job:{job.id}", ip=p.ip, details={"budget_usd": body.budget_usd})
    return _job_row(db, job)


class EstimateIn(BaseModel):
    project_id: int
    directive: str = Field(default="", max_length=20000)
    budget_usd: float = Field(default=1.0, gt=0, le=1000)
    max_task_attempts: int = Field(default=3, ge=1, le=6)
    max_fix_cycles: int = Field(default=2, ge=0, le=5)


@router.post("/jobs/estimate")
def estimate_job(body: EstimateIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    """Cost upper bound and blockers for a job before it is created. Makes no provider calls."""
    project = _get(db, Project, body.project_id, "Project")
    return estimate.estimate_job(db, PIPELINE_FOR_KIND.get(project.kind, "planning"), body.directive,
                                 budget_usd=body.budget_usd, max_task_attempts=body.max_task_attempts,
                                 max_fix_cycles=body.max_fix_cycles)


@router.get("/jobs")
def list_jobs(status: str | None = None, project_id: int | None = None, limit: int = 50,
              p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Job).order_by(Job.id.desc()).limit(min(max(limit, 1), 200))
    if status:
        q = q.where(Job.status == status)
    if project_id:
        q = q.where(Job.project_id == project_id)
    return [_job_row(db, j) for j in db.scalars(q)]


@router.get("/jobs/{job_id}")
def get_job(job_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    j = _get(db, Job, job_id, "Job")
    out = _job_row(db, j)
    out["directive"] = j.directive
    out["options"] = j.options
    out["max_fix_cycles"] = j.max_fix_cycles
    out["fix_cycles"] = j.fix_cycles
    out["tasks"] = [_task_out(t) for t in engine.tasks_of(db, j.id)]
    out["approvals"] = [_approval_out(a) for a in db.scalars(select(Approval).where(Approval.job_id == j.id).order_by(Approval.id.desc()))]
    out["artifacts"] = [_artifact_out(a) for a in db.scalars(select(Artifact).where(Artifact.job_id == j.id).order_by(Artifact.id))]
    out["calls"] = [{"ts": iso(c.ts), "provider": c.provider_name, "model": c.model, "purpose": c.purpose, "ok": c.ok,
                     "input_tokens": c.input_tokens, "output_tokens": c.output_tokens, "cost_usd": c.cost_usd,
                     "latency_ms": c.latency_ms, "error": c.error}
                    for c in db.scalars(select(ProviderCall).where(ProviderCall.job_id == j.id).order_by(ProviderCall.id))]
    out["executions"] = [_execution_out(e, brief=True) for e in
                         db.scalars(select(Execution).where(Execution.job_id == j.id).order_by(Execution.id))]
    return out


def _job_action(job_id: int, action: str, p: Principal, db: Session) -> dict:
    j = _get(db, Job, job_id, "Job")
    try:
        {"pause": engine.pause, "resume": engine.resume, "cancel": engine.cancel}[action](db, j, p.name)
    except engine.InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    audit.record(db, p.name, f"job_{action}", target=f"job:{j.id}", ip=p.ip)
    return _job_row(db, j)


@router.post("/jobs/{job_id}/pause")
def pause_job(job_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    return _job_action(job_id, "pause", p, db)


@router.post("/jobs/{job_id}/resume")
def resume_job(job_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    return _job_action(job_id, "resume", p, db)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    return _job_action(job_id, "cancel", p, db)


class BudgetIn(BaseModel):
    budget_usd: float = Field(gt=0, le=1000)


@router.post("/jobs/{job_id}/budget")
def set_job_budget(job_id: int, body: BudgetIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    j = _get(db, Job, job_id, "Job")
    old = j.budget_usd
    j.budget_usd = body.budget_usd
    engine.log(j.id, f"Budget changed from ${old:.2f} to ${body.budget_usd:.2f} by {p.name}.", db=db)
    audit.record(db, p.name, "job_budget", target=f"job:{j.id}", ip=p.ip, details={"from": old, "to": body.budget_usd})
    return _job_row(db, j)


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    t = _get(db, Task, task_id, "Stage")
    try:
        engine.retry_task(db, t, p.name)
    except engine.InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    audit.record(db, p.name, "task_retry", target=f"task:{t.id}", ip=p.ip)
    return _task_out(t)


def _log_out(e: LogEntry) -> dict:
    return {"id": e.id, "job_id": e.job_id, "task_id": e.task_id, "ts": iso(e.ts), "level": e.level, "source": e.source,
            "message": e.message}


@router.get("/jobs/{job_id}/logs")
def job_logs(job_id: int, after: int = 0, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    q = select(LogEntry).where(LogEntry.job_id == job_id, LogEntry.id > after).order_by(LogEntry.id).limit(1000)
    return [_log_out(e) for e in db.scalars(q)]


async def _stream(request: Request, job_id: int | None, after: int):
    last = after
    if job_id is None and last == 0:
        with session_scope() as db:
            last = max((db.scalar(select(func.max(LogEntry.id))) or 0) - 100, 0)
    idle = 0
    while True:
        if await request.is_disconnected():
            break
        with session_scope() as db:
            q = select(LogEntry).where(LogEntry.id > last).order_by(LogEntry.id).limit(200)
            if job_id is not None:
                q = q.where(LogEntry.job_id == job_id)
            rows = [_log_out(e) for e in db.scalars(q)]
        for r in rows:
            last = r["id"]
            yield f"id: {r['id']}\nevent: log\ndata: {json.dumps(r)}\n\n"
        idle = 0 if rows else idle + 1
        if idle and idle % 15 == 0:
            yield ": keep-alive\n\n"
        await asyncio.sleep(1.0)


@router.get("/jobs/{job_id}/stream")
def job_stream(job_id: int, request: Request, after: int = 0, user: str = Depends(stream_principal)) -> StreamingResponse:
    last = int(request.headers.get("last-event-id") or after or 0)
    return StreamingResponse(_stream(request, job_id, last), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/logs/stream")
def all_stream(request: Request, after: int = 0, user: str = Depends(stream_principal)) -> StreamingResponse:
    last = int(request.headers.get("last-event-id") or after or 0)
    return StreamingResponse(_stream(request, None, last), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/logs/recent")
def recent_logs(limit: int = 200, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(LogEntry).order_by(LogEntry.id.desc()).limit(min(max(limit, 1), 1000))).all()
    return [_log_out(e) for e in reversed(rows)]


# --- approvals ----------------------------------------------------------------------------------


def _approval_out(a: Approval) -> dict:
    return {"id": a.id, "kind": a.kind, "status": a.status, "job_id": a.job_id, "task_id": a.task_id, "title": a.title,
            "detail": a.detail, "payload": a.payload, "requested_at": iso(a.requested_at), "decided_by": a.decided_by,
            "decided_at": iso(a.decided_at), "note": a.note}


@router.get("/approvals")
def list_approvals(status: str = "pending", p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Approval).order_by(Approval.id.desc()).limit(200)
    if status != "all":
        q = q.where(Approval.status == status)
    return [_approval_out(a) for a in db.scalars(q)]


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=2000)
    confirm_text: str = Field(default="", max_length=200)


@router.post("/approvals/{approval_id}/{decision}")
def decide(approval_id: int, decision: str, body: DecisionIn, p: Principal = Depends(current_principal),
           db: Session = Depends(get_db)) -> dict:
    if decision not in ("approve", "reject"):
        raise HTTPException(404, "Unknown decision.")
    a = _get(db, Approval, approval_id, "Approval")
    if a.kind == "github_dispatch":
        from .routes_github import decide_dispatch

        decide_dispatch(db, a, p, decision == "approve", body.note, body.confirm_text)
    else:
        try:
            engine.decide(db, a, p.name, decision == "approve", body.note)
        except engine.InvalidTransition as exc:
            raise HTTPException(409, str(exc)) from exc
    audit.record(db, p.name, f"approval_{decision}", target=f"approval:{a.id}", ip=p.ip,
                 details={"kind": a.kind, "job_id": a.job_id, "note": body.note[:200]})
    return _approval_out(a)


# --- artifacts and executions ------------------------------------------------------------------------


def _artifact_out(a: Artifact) -> dict:
    return {"id": a.id, "job_id": a.job_id, "task_id": a.task_id, "project_id": a.project_id, "name": a.name, "kind": a.kind,
            "media_type": a.media_type, "size": a.size, "sha256": a.sha256, "meta": a.meta, "created_at": iso(a.created_at)}


@router.get("/artifacts")
def list_artifacts(kind: str | None = None, job_id: int | None = None, limit: int = 100,
                   p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Artifact).order_by(Artifact.id.desc()).limit(min(max(limit, 1), 500))
    if kind:
        q = q.where(Artifact.kind == kind)
    if job_id:
        q = q.where(Artifact.job_id == job_id)
    return [_artifact_out(a) for a in db.scalars(q)]


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> FileResponse:
    from ..artifacts import artifact_path

    a = _get(db, Artifact, artifact_id, "Artifact")
    audit.record(db, p.name, "artifact_download", target=f"artifact:{a.id}", ip=p.ip)
    db.commit()  # release the write lock before streaming a possibly large file
    return FileResponse(artifact_path(a), filename=a.name, media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.get("/artifacts/{artifact_id}/image")
def artifact_image(artifact_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> FileResponse:
    from ..artifacts import artifact_path

    a = _get(db, Artifact, artifact_id, "Artifact")
    if a.media_type not in ("image/png", "image/jpeg", "image/webp"):
        raise HTTPException(415, "Not an image artifact.")
    return FileResponse(artifact_path(a), media_type=a.media_type,
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'"})


@router.get("/artifacts/{artifact_id}/preview")
def preview_artifact(artifact_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    import io
    import zipfile

    from ..artifacts import artifact_path

    a = _get(db, Artifact, artifact_id, "Artifact")
    path = artifact_path(a)
    if a.media_type in ("text/markdown", "text/plain", "application/json"):
        return {"type": "text", "text": path.read_bytes()[:300_000].decode("utf-8", "replace")}
    if a.media_type == "application/zip" and a.size < 20 * 1024 * 1024:
        files = []
        with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as zf:
            for info in zf.infolist()[:60]:
                entry = {"path": info.filename, "size": info.file_size}
                if info.file_size < 60_000 and info.filename.endswith((".py", ".md", ".txt", ".json", ".toml", ".cfg", ".ini")):
                    entry["text"] = zf.read(info).decode("utf-8", "replace")
                files.append(entry)
        return {"type": "zip", "files": files}
    return {"type": "binary", "text": ""}


def _execution_out(e: Execution, brief: bool = False) -> dict:
    out = {"id": e.id, "exec_uid": e.exec_uid, "job_id": e.job_id, "task_id": e.task_id, "profile": e.profile, "status": e.status,
           "exit_code": e.exit_code, "duration_ms": e.duration_ms, "summary": e.summary, "created_at": iso(e.created_at),
           "finished_at": iso(e.finished_at)}
    if not brief:
        out["stdout"] = e.stdout
        out["stderr"] = e.stderr
    return out


@router.get("/executions")
def list_executions(limit: int = 50, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Execution).order_by(Execution.id.desc()).limit(min(max(limit, 1), 200))
    return [_execution_out(e, brief=True) for e in db.scalars(q)]


@router.get("/executions/{execution_id}")
def get_execution(execution_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    return _execution_out(_get(db, Execution, execution_id, "Execution"))


# --- finance ----------------------------------------------------------------------------------------


@router.get("/finance/summary")
def finance_summary(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    start = finance.month_start()
    by_provider = db.execute(
        select(ProviderCall.provider_name, func.sum(ProviderCall.cost_usd), func.sum(ProviderCall.input_tokens),
               func.sum(ProviderCall.output_tokens), func.count())
        .where(ProviderCall.ts >= start).group_by(ProviderCall.provider_name)
    ).all()
    by_model = db.execute(
        select(ProviderCall.provider_name, ProviderCall.model, func.sum(ProviderCall.cost_usd), func.count())
        .where(ProviderCall.ts >= start).group_by(ProviderCall.provider_name, ProviderCall.model)
    ).all()
    day = func.date(ProviderCall.ts)
    daily = db.execute(select(day, func.sum(ProviderCall.cost_usd)).where(ProviderCall.ts >= utcnow() - timedelta(days=30))
                       .group_by(day).order_by(day)).all()
    jobs = db.scalars(select(Job).where(Job.spent_usd > 0).order_by(Job.spent_usd.desc()).limit(20)).all()
    failed_calls = db.scalar(select(func.count()).select_from(ProviderCall).where(ProviderCall.ts >= start, ProviderCall.ok.is_(False))) or 0
    providers = db.scalars(select(Provider).order_by(Provider.name)).all()
    return {
        "month_start": iso(start),
        "month_spend_usd": finance.spent_this_month(db),
        "global_monthly_budget_usd": finance.global_monthly_budget(db),
        "failed_calls": failed_calls,
        "by_provider": [{"provider": r[0], "cost_usd": float(r[1] or 0), "input_tokens": int(r[2] or 0),
                         "output_tokens": int(r[3] or 0), "calls": r[4]} for r in by_provider],
        "by_model": [{"provider": r[0], "model": r[1], "cost_usd": float(r[2] or 0), "calls": r[3]} for r in by_model],
        "daily": [{"day": str(r[0]), "cost_usd": float(r[1] or 0)} for r in daily],
        "jobs": [{"id": j.id, "title": j.title, "spent_usd": j.spent_usd, "budget_usd": j.budget_usd, "status": j.status} for j in jobs],
        "budgets": [{"id": x.id, "provider": x.name, "kind": x.kind, "monthly_budget_usd": x.monthly_budget_usd,
                     "month_spend_usd": finance.spent_this_month(db, x.id)} for x in providers],
    }


class FinanceSettingsIn(BaseModel):
    global_monthly_budget_usd: float = Field(ge=0, le=100000)


@router.put("/finance/settings")
def finance_settings(body: FinanceSettingsIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    row = db.get(Setting, "global_monthly_budget_usd") or Setting(key="global_monthly_budget_usd")
    old = row.value
    row.value = body.global_monthly_budget_usd
    db.merge(row)
    audit.record(db, p.name, "global_budget", ip=p.ip, details={"from": old, "to": body.global_monthly_budget_usd})
    return {"global_monthly_budget_usd": body.global_monthly_budget_usd}


# --- knowledge base -----------------------------------------------------------------------------------


class DocIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=100_000)
    project_id: int | None = None
    use_in_prompts: bool = True


def _doc_out(d: KnowledgeDoc) -> dict:
    return {"id": d.id, "title": d.title, "body": d.body, "project_id": d.project_id, "use_in_prompts": d.use_in_prompts,
            "updated_at": iso(d.updated_at), "chars": len(d.body)}


@router.get("/knowledge")
def list_docs(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    return [_doc_out(d) for d in db.scalars(select(KnowledgeDoc).order_by(KnowledgeDoc.updated_at.desc()))]


@router.post("/knowledge")
def create_doc(body: DocIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    d = KnowledgeDoc(**body.model_dump())
    db.add(d)
    db.flush()
    audit.record(db, p.name, "knowledge_create", target=f"doc:{d.id}", ip=p.ip)
    return _doc_out(d)


@router.put("/knowledge/{doc_id}")
def update_doc(doc_id: int, body: DocIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    d = _get(db, KnowledgeDoc, doc_id, "Document")
    for k, v in body.model_dump().items():
        setattr(d, k, v)
    audit.record(db, p.name, "knowledge_update", target=f"doc:{d.id}", ip=p.ip)
    return _doc_out(d)


@router.delete("/knowledge/{doc_id}")
def delete_doc(doc_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    d = _get(db, KnowledgeDoc, doc_id, "Document")
    db.delete(d)
    audit.record(db, p.name, "knowledge_delete", target=f"doc:{doc_id}", ip=p.ip)
    return {"ok": True}


# --- IoT device inventory ----------------------------------------------------------------------------------


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: str = Field(default="", max_length=48)
    network: str = Field(default="", max_length=64)
    address: str = Field(default="", max_length=128)
    status: str = Field(default="planned", pattern=r"^(planned|lab|active|retired)$")
    notes: str = Field(default="", max_length=4000)


def _device_out(d: Device) -> dict:
    return {"id": d.id, "name": d.name, "kind": d.kind, "network": d.network, "address": d.address, "status": d.status,
            "notes": d.notes, "created_at": iso(d.created_at)}


@router.get("/devices")
def list_devices(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    return [_device_out(d) for d in db.scalars(select(Device).order_by(Device.name))]


@router.post("/devices")
def create_device(body: DeviceIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    d = Device(**body.model_dump())
    db.add(d)
    db.flush()
    audit.record(db, p.name, "device_create", target=d.name, ip=p.ip)
    return _device_out(d)


@router.put("/devices/{device_id}")
def update_device(device_id: int, body: DeviceIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    d = _get(db, Device, device_id, "Device")
    for k, v in body.model_dump().items():
        setattr(d, k, v)
    audit.record(db, p.name, "device_update", target=d.name, ip=p.ip)
    return _device_out(d)


@router.delete("/devices/{device_id}")
def delete_device(device_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    d = _get(db, Device, device_id, "Device")
    db.delete(d)
    audit.record(db, p.name, "device_delete", target=d.name, ip=p.ip)
    return {"ok": True}
