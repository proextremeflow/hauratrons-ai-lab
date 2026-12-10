"""Durable job state machine.

All state lives in the database, so a restarted worker continues where it
stopped: expired task leases return to ``ready`` and are picked up again.

Task states:  pending -> ready -> running -> succeeded | failed | awaiting_approval
              (skipped and cancelled are terminal; awaiting_approval -> succeeded on approval)
Job states:   queued -> running -> paused | awaiting_approval -> completed | failed | cancelled
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..db import session_scope, utcnow
from ..models import Approval, Job, LogEntry, Project, Task
from .pipeline import PIPELINE_FOR_KIND, PIPELINES

ACTIVE_JOB_STATES = {"queued", "running", "awaiting_approval"}
TERMINAL_JOB_STATES = {"completed", "failed", "cancelled"}
DONE_TASK_STATES = {"succeeded", "skipped"}
LEASE = timedelta(minutes=20)


class InvalidTransition(Exception):
    pass


def log(job_id: int | None, message: str, *, task_id: int | None = None, level: str = "info", source: str = "worker",
        db: Session | None = None) -> None:
    entry = LogEntry(job_id=job_id, task_id=task_id, level=level, source=source, message=message[:20000])
    if db is not None:
        db.add(entry)
        return
    with session_scope() as s:
        s.add(entry)


# --- creation -----------------------------------------------------------------


def create_job(db: Session, project: Project, *, title: str, directive: str, budget_usd: float, created_by: str,
               max_task_attempts: int = 3, max_fix_cycles: int = 2, architecture_gate: bool = True) -> Job:
    pipeline_name = PIPELINE_FOR_KIND.get(project.kind, "planning")
    job = Job(
        project_id=project.id, title=title, directive=directive, budget_usd=budget_usd, created_by=created_by,
        max_task_attempts=max_task_attempts, max_fix_cycles=max_fix_cycles, status="queued",
        options={"pipeline": pipeline_name, "architecture_gate": architecture_gate},
    )
    db.add(job)
    db.flush()
    for pos, st in enumerate(PIPELINES[pipeline_name]):
        gated = st.gate == "always" or (st.gate == "optional" and architecture_gate)
        db.add(Task(
            job_id=job.id, key=st.key, position=pos, title=st.title, agent_role=st.agent_role,
            depends_on=list(st.depends_on), requires_approval=gated, max_attempts=max_task_attempts,
            status="ready" if not st.depends_on else "pending",
        ))
    log(job.id, f"Job created by {created_by} with the {pipeline_name} pipeline, budget ${budget_usd:.2f}.", db=db)
    return job


# --- scheduling -----------------------------------------------------------------


def tasks_of(db: Session, job_id: int) -> list[Task]:
    return list(db.scalars(select(Task).where(Task.job_id == job_id).order_by(Task.position)))


def refresh_job(db: Session, job: Job) -> None:
    """Promote tasks whose dependencies are done and derive the job status."""
    if job.status in TERMINAL_JOB_STATES:
        return
    tasks = tasks_of(db, job.id)
    by_key = {t.key: t for t in tasks}
    for t in tasks:
        if t.status == "pending" and all(by_key[d].status in DONE_TASK_STATES for d in t.depends_on if d in by_key):
            t.status = "ready"
    if job.status == "paused":
        return
    states = {t.status for t in tasks}
    if all(t.status in DONE_TASK_STATES for t in tasks):
        job.status = "completed"
        job.finished_at = utcnow()
        job.status_reason = "All stages finished."
        log(job.id, "Job completed.", db=db)
    elif "failed" in states:
        failed = [t.title for t in tasks if t.status == "failed"]
        job.status = "failed"
        job.finished_at = utcnow()
        job.status_reason = f"Stage failed: {', '.join(failed)}. Fix the cause and retry the stage."
        log(job.id, job.status_reason, level="error", db=db)
    elif "awaiting_approval" in states and not states & {"ready", "running"}:
        job.status = "awaiting_approval"
        job.status_reason = "Waiting for owner approval."
    elif states & {"ready", "running"} or job.status == "queued":
        if job.status != "queued" or "running" in states:
            job.status = "running"


def refresh_active_jobs(db: Session) -> None:
    for job in db.scalars(select(Job).where(Job.status.in_(ACTIVE_JOB_STATES | {"paused"}))):
        refresh_job(db, job)


def recover_stale_leases(db: Session) -> int:
    now = utcnow()
    stale = list(db.scalars(select(Task).where(Task.status == "running", Task.lease_until < now)))
    for t in stale:
        t.status = "ready"
        t.lease_until = None
        log(t.job_id, f"{t.title}: worker lease expired, the stage will run again.", task_id=t.id, level="warn", db=db)
    return len(stale)


def claim_next(db: Session) -> Task | None:
    now = utcnow()
    candidates = db.execute(
        select(Task.id)
        .join(Job, Job.id == Task.job_id)
        .where(Task.status == "ready", Job.status.in_(ACTIVE_JOB_STATES))
        .where((Task.not_before.is_(None)) | (Task.not_before <= now))
        .order_by(Job.id, Task.position)
        .limit(5)
    ).scalars().all()
    for task_id in candidates:
        res = db.execute(
            update(Task)
            .where(Task.id == task_id, Task.status == "ready")
            .values(status="running", lease_until=now + LEASE, started_at=now, attempts=Task.attempts + 1, not_before=None)
        )
        if res.rowcount == 1:
            task = db.get(Task, task_id)
            assert task is not None
            db.refresh(task)
            job = db.get(Job, task.job_id)
            assert job is not None
            if job.status == "queued":
                job.status = "running"
                job.started_at = now
            return task
    return None


# --- task outcomes ---------------------------------------------------------------


def succeed(db: Session, task: Task, output: dict[str, Any] | None, summary: str) -> None:
    task.output = output
    task.error = ""
    task.lease_until = None
    task.finished_at = utcnow()
    job = db.get(Job, task.job_id)
    assert job is not None
    if task.requires_approval:
        task.status = "awaiting_approval"
        db.add(Approval(
            kind="stage_gate", job_id=task.job_id, task_id=task.id, title=f"Approve {task.title.lower()}: {job.title}",
            detail=summary,
        ))
        log(job.id, f"{task.title}: finished, waiting for owner approval. {summary}", task_id=task.id, db=db)
    else:
        task.status = "succeeded"
        log(job.id, f"{task.title}: done. {summary}", task_id=task.id, db=db)
    refresh_job(db, job)


def skip(db: Session, task: Task, reason: str) -> None:
    task.status = "skipped"
    task.error = reason
    task.lease_until = None
    task.finished_at = utcnow()
    log(task.job_id, f"{task.title}: skipped. {reason}", task_id=task.id, level="warn", db=db)
    job = db.get(Job, task.job_id)
    assert job is not None
    refresh_job(db, job)


def fail(db: Session, task: Task, error: str, *, transient: bool, retry_in_s: int = 30) -> None:
    task.lease_until = None
    task.error = error[:4000]
    if transient and task.attempts < task.max_attempts:
        task.status = "ready"
        task.not_before = utcnow() + timedelta(seconds=retry_in_s * task.attempts)
        log(task.job_id, f"{task.title}: attempt {task.attempts}/{task.max_attempts} failed, will retry: {error}",
            task_id=task.id, level="warn", db=db)
    else:
        task.status = "failed"
        task.finished_at = utcnow()
        log(task.job_id, f"{task.title}: failed after {task.attempts} attempt(s): {error}", task_id=task.id, level="error", db=db)
    job = db.get(Job, task.job_id)
    assert job is not None
    refresh_job(db, job)


def requeue(db: Session, task: Task, *, refund_attempt: bool = True) -> None:
    """Return a running task to ready without counting the attempt (pause, budget block, runner not ready)."""
    task.status = "ready"
    task.lease_until = None
    if refund_attempt and task.attempts > 0:
        task.attempts -= 1


def reopen_for_fix(db: Session, job: Job, feedback: str, source: str) -> bool:
    """Send implementation back with feedback. Returns False when the fix-cycle limit is reached."""
    if job.fix_cycles >= job.max_fix_cycles:
        log(job.id, f"{source} found problems, but the limit of {job.max_fix_cycles} fix cycles is reached.", level="error", db=db)
        return False
    job.fix_cycles += 1
    by_key = {t.key: t for t in tasks_of(db, job.id)}
    impl = by_key["implementation"]
    impl.status = "ready"
    impl.feedback = feedback[:8000]
    impl.attempts = 0
    impl.error = ""
    for key in ("review", "testing", "build", "release_candidate"):
        t = by_key.get(key)
        if t and t.status not in ("pending",):
            t.status = "pending"
            t.attempts = 0
            t.error = ""
    log(job.id, f"{source} requested changes; implementation runs again (fix cycle {job.fix_cycles}/{job.max_fix_cycles}).",
        level="warn", db=db)
    return True


# --- owner actions ------------------------------------------------------------------


def pause(db: Session, job: Job, actor: str, reason: str = "") -> None:
    if job.status not in ACTIVE_JOB_STATES:
        raise InvalidTransition(f"cannot pause a job that is {job.status}")
    job.status = "paused"
    job.status_reason = reason or f"Paused by {actor}."
    log(job.id, job.status_reason, db=db)


def resume(db: Session, job: Job, actor: str) -> None:
    if job.status != "paused":
        raise InvalidTransition(f"cannot resume a job that is {job.status}")
    job.status = "running"
    job.status_reason = ""
    for a in db.scalars(select(Approval).where(Approval.job_id == job.id, Approval.kind.in_(("budget", "runner")),
                                               Approval.status == "pending")):
        a.status = "approved"
        a.decided_by = actor
        a.decided_at = utcnow()
        a.note = "Resolved by resuming the job."
    log(job.id, f"Resumed by {actor}.", db=db)
    refresh_job(db, job)


def cancel(db: Session, job: Job, actor: str) -> None:
    if job.status in TERMINAL_JOB_STATES:
        raise InvalidTransition(f"job is already {job.status}")
    job.status = "cancelled"
    job.finished_at = utcnow()
    job.status_reason = f"Cancelled by {actor}."
    for t in tasks_of(db, job.id):
        if t.status in ("pending", "ready", "awaiting_approval"):
            t.status = "cancelled"
    for a in db.scalars(select(Approval).where(Approval.job_id == job.id, Approval.status == "pending")):
        a.status = "cancelled"
    log(job.id, job.status_reason, db=db)


def retry_task(db: Session, task: Task, actor: str) -> None:
    job = db.get(Job, task.job_id)
    assert job is not None
    if task.status != "failed":
        raise InvalidTransition("only failed stages can be retried")
    if job.status == "cancelled":
        raise InvalidTransition("the job was cancelled")
    task.status = "ready"
    task.attempts = 0
    task.error = ""
    task.not_before = None
    job.status = "running"
    job.finished_at = None
    job.status_reason = ""
    log(job.id, f"{task.title}: retry requested by {actor}.", task_id=task.id, db=db)


def decide(db: Session, approval: Approval, actor: str, approve: bool, note: str = "") -> None:
    if approval.status != "pending":
        raise InvalidTransition(f"approval is already {approval.status}")
    approval.status = "approved" if approve else "rejected"
    approval.decided_by = actor
    approval.decided_at = utcnow()
    approval.note = note[:2000]
    if approval.kind == "stage_gate" and approval.task_id:
        task = db.get(Task, approval.task_id)
        job = db.get(Job, approval.job_id) if approval.job_id else None
        if task is None or job is None or task.status != "awaiting_approval":
            raise InvalidTransition("the stage is no longer waiting for approval")
        if approve:
            task.status = "succeeded"
            log(job.id, f"{task.title}: approved by {actor}." + (f" Note: {note}" if note else ""), task_id=task.id, db=db)
        else:
            if task.attempts >= task.max_attempts:
                task.status = "failed"
                task.error = f"Rejected by {actor}: {note}"
                log(job.id, f"{task.title}: rejected by {actor} and no attempts remain.", task_id=task.id, level="error", db=db)
            else:
                task.status = "ready"
                task.feedback = note
                log(job.id, f"{task.title}: rejected by {actor}; the stage runs again with the feedback.", task_id=task.id,
                    level="warn", db=db)
        if job.status == "awaiting_approval":
            job.status = "running"
        refresh_job(db, job)
    elif approval.kind in ("budget", "runner") and approval.job_id:
        job = db.get(Job, approval.job_id)
        if job and job.status == "paused" and approve:
            resume(db, job, actor)
