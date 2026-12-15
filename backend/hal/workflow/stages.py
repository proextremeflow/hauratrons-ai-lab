"""Stage executors run by the worker.

Every executor follows the same rule: no database transaction stays open
while waiting on a provider or the runner (SQLite allows one writer), and no
stage reports success unless the underlying operation actually succeeded.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy import select

from .. import artifacts, finance, runner_client
from ..db import session_scope, utcnow
from ..models import AgentRole, Execution, Job, KnowledgeDoc, Project, Provider, ProviderCall, Task
from ..providers.base import ChatRequest, ProviderError
from ..providers.registry import build_adapter
from ..security.crypto import MasterKeyError
from . import engine, prompts
from .schemas import OutputError, parse_stage_output


class StageError(Exception):
    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


class Interrupted(Exception):
    """The job was paused or cancelled while the stage ran."""


class Blocked(Exception):
    """The stage cannot run now (budget limit, runner not ready); the job pauses."""

    def __init__(self, message: str, kind: str = "budget"):
        super().__init__(message)
        self.kind = kind


@dataclass
class Context:
    job_id: int
    task_id: int
    key: str
    title: str
    attempts: int
    feedback: str
    directive: str
    project: dict[str, Any]
    pipeline: str
    outputs: dict[str, Any]
    knowledge: str


def load_context(task_id: int) -> Context:
    with session_scope() as db:
        task = db.get(Task, task_id)
        assert task is not None
        job = db.get(Job, task.job_id)
        assert job is not None
        project = db.get(Project, job.project_id)
        assert project is not None
        outputs = {t.key: t.output for t in engine.tasks_of(db, job.id) if t.output is not None}
        docs = db.scalars(
            select(KnowledgeDoc).where(
                KnowledgeDoc.use_in_prompts.is_(True),
                (KnowledgeDoc.project_id == project.id) | (KnowledgeDoc.project_id.is_(None)),
            ).order_by(KnowledgeDoc.project_id.is_(None), KnowledgeDoc.updated_at.desc())
        ).all()
        knowledge = "\n\n".join(f"### {d.title}\n{d.body}" for d in docs)
        return Context(
            job_id=job.id, task_id=task.id, key=task.key, title=task.title, attempts=task.attempts, feedback=task.feedback,
            directive=job.directive, pipeline=job.options.get("pipeline", "software"),
            project={"name": project.name, "kind": project.kind, "description": project.description,
                     "repository": project.github_repo},
            outputs=outputs, knowledge=knowledge,
        )


def ensure_active(job_id: int) -> None:
    with session_scope() as db:
        job = db.get(Job, job_id)
        if job is None or job.status in ("cancelled", "paused"):
            raise Interrupted(job.status if job else "deleted")


# --- language-model call with budget control -----------------------------------------


def call_agent(ctx: Context, role_key: str, stage: str, prompt_ctx: dict[str, Any]) -> dict[str, Any]:
    repair = ""
    last_error = ""
    for attempt in range(2):  # one repair round for malformed JSON within the same stage attempt
        prompt_ctx["repair"] = repair
        user_prompt = prompts.build(stage, prompt_ctx)
        with session_scope() as db:
            role = db.scalar(select(AgentRole).where(AgentRole.key == role_key))
            if role is None or not role.enabled:
                raise StageError(f"Agent role {role_key!r} is disabled or missing. Enable it in Agent Registry.")
            if role.provider_id is None:
                raise StageError(f"Agent role {role.name} has no provider assigned. Assign one in Agent Registry.")
            provider = db.get(Provider, role.provider_id)
            if provider is None or not provider.enabled:
                raise StageError(f"The provider assigned to {role.name} is disabled or deleted.")
            model = role.model or provider.default_model
            if not model:
                raise StageError(f"No model selected for {role.name} or provider {provider.name}.")
            try:
                price = finance.price_for(db, provider, model)
            except finance.PriceMissing as exc:
                raise StageError(str(exc)) from exc
            est = finance.estimate(price, len(user_prompt) + len(role.system_prompt), role.max_output_tokens)
            job = db.get(Job, ctx.job_id)
            assert job is not None
            try:
                finance.check_budget(db, job, provider, est)
            except finance.BudgetBlocked as exc:
                raise Blocked(str(exc)) from exc
            try:
                adapter = build_adapter(provider)
            except (ProviderError, MasterKeyError, ValueError) as exc:
                raise StageError(f"Cannot use provider {provider.name}: {exc}") from exc
            request = ChatRequest(system=role.system_prompt, user=user_prompt, model=model,
                                  max_output_tokens=role.max_output_tokens, temperature=role.temperature, json_mode=True)
            provider_id, provider_name, role_name = provider.id, provider.name, role.name
        engine.log(ctx.job_id, f"{ctx.title}: {role_name} calling {provider_name} / {model} "
                               f"(prompt {len(user_prompt)} chars, estimated max ${est:.4f}).", task_id=ctx.task_id)
        try:
            result = adapter.chat(request)
            error = None
        except ProviderError as exc:
            result, error = None, exc
        finally:
            adapter.close()
        with session_scope() as db:
            job = db.get(Job, ctx.job_id)
            task = db.get(Task, ctx.task_id)
            assert job is not None and task is not None
            if result is None:
                db.add(ProviderCall(provider_id=provider_id, provider_name=provider_name, model=model, job_id=job.id,
                                    task_id=task.id, purpose=stage, ok=False, error=str(error)[:2000]))
                assert error is not None
                raise StageError(str(error), transient=error.transient)
            spent = finance.cost(price, result.input_tokens, result.output_tokens)
            db.add(ProviderCall(provider_id=provider_id, provider_name=provider_name, model=result.model, job_id=job.id,
                                task_id=task.id, purpose=stage, input_tokens=result.input_tokens,
                                output_tokens=result.output_tokens, cost_usd=spent, latency_ms=result.latency_ms, ok=True))
            job.spent_usd = round(job.spent_usd + spent, 6)
            task.cost_usd = round(task.cost_usd + spent, 6)
            task.input_tokens += result.input_tokens
            task.output_tokens += result.output_tokens
            engine.log(job.id, f"{ctx.title}: reply from {result.model} in {result.latency_ms} ms, "
                               f"{result.input_tokens} in / {result.output_tokens} out tokens, ${spent:.4f}.",
                       task_id=task.id, db=db)
        try:
            return parse_stage_output(stage, result.text)
        except OutputError as exc:
            last_error = str(exc)
            truncated = result.stop_reason in {"max_output_tokens", "max_tokens", "MAX_TOKENS", "length"}
            repair = last_error + (" The reply was cut off at the output token limit; be more concise." if truncated else "")
            engine.log(ctx.job_id, f"{ctx.title}: reply rejected ({last_error}).", task_id=ctx.task_id, level="warn")
            ensure_active(ctx.job_id)
    raise StageError(f"The model did not return valid structured output: {last_error}", transient=True)


def _prompt_ctx(ctx: Context, **extra: Any) -> dict[str, Any]:
    base = {"directive": ctx.directive, "project": ctx.project, "knowledge": ctx.knowledge, "outputs": ctx.outputs,
            "feedback": ctx.feedback, "pipeline": ctx.pipeline}
    base.update(extra)
    return base


def _summary_line(stage: str, out: dict[str, Any]) -> str:
    if stage == "requirements":
        return f"{len(out['functional_requirements'])} functional requirements, {len(out['acceptance_criteria'])} acceptance criteria."
    if stage == "market_analysis":
        return f"{len(out['assumptions_to_verify'])} assumptions need verification."
    if stage == "creative_direction":
        return f"{len(out['asset_requests'])} asset request(s)."
    if stage == "architecture":
        return f"{len(out['components'])} components, {len(out['implementation_tasks'])} implementation tasks planned."
    return ""


# --- executors ---------------------------------------------------------------------------


def run_llm_stage(ctx: Context, role_key: str) -> tuple[str, dict[str, Any], str]:
    out = call_agent(ctx, role_key, ctx.key, _prompt_ctx(ctx))
    return "succeeded", out, _summary_line(ctx.key, out)


def run_assets(ctx: Context) -> tuple[str, dict[str, Any] | None, str]:
    creative = ctx.outputs.get("creative_direction") or {}
    requests = (creative.get("asset_requests") or [])[:2]
    with session_scope() as db:
        provider = db.scalar(select(Provider).where(Provider.kind == "comfyui", Provider.enabled.is_(True)))
        if provider is None:
            return "skipped", None, "No ComfyUI provider is configured, so no images were generated."
        if not isinstance((provider.settings or {}).get("workflow"), dict):
            return "skipped", None, f"Provider {provider.name} has no workflow template, so no images were generated."
        if not requests:
            return "skipped", None, "Creative direction requested no assets."
        try:
            adapter = build_adapter(provider)
        except (ProviderError, MasterKeyError, ValueError) as exc:
            raise StageError(f"Cannot use ComfyUI: {exc}") from exc
        provider_id, provider_name = provider.id, provider.name
    produced = []
    try:
        for req in requests:
            ensure_active(ctx.job_id)
            engine.log(ctx.job_id, f"Asset generation: sending {req['name']!r} to {provider_name}.", task_id=ctx.task_id)
            images = adapter.generate_images(req["prompt"])  # type: ignore[attr-defined]
            with session_scope() as db:
                db.add(ProviderCall(provider_id=provider_id, provider_name=provider_name, model="workflow", job_id=ctx.job_id,
                                    task_id=ctx.task_id, purpose="asset_generation", ok=True))
                for fname, data in images:
                    art = artifacts.store_bytes(db, data, name=f"{req['name']}-{fname}", kind="image",
                                                media_type="image/png" if fname.lower().endswith(".png") else "application/octet-stream",
                                                job_id=ctx.job_id, task_id=ctx.task_id, meta={"prompt": req["prompt"]})
                    produced.append({"name": req["name"], "artifact_id": art.id, "sha256": art.sha256})
    except ProviderError as exc:
        raise StageError(str(exc), transient=exc.transient) from exc
    finally:
        adapter.close()
    return "succeeded", {"assets": produced}, f"{len(produced)} image(s) generated."


def run_implementation(ctx: Context) -> tuple[str, dict[str, Any], str]:
    previous = (ctx.outputs.get("implementation") or {}).get("files") if ctx.feedback else None
    out = call_agent(ctx, "developer", "implementation", _prompt_ctx(ctx, previous_files=previous))
    with session_scope() as db:
        art = artifacts.store_bytes(db, artifacts.zip_files(out["files"]), name="source.zip", kind="source",
                                    media_type="application/zip", job_id=ctx.job_id, task_id=ctx.task_id,
                                    meta={"files": [f["path"] for f in out["files"]]})
        out["source_artifact_id"] = art.id
    return "succeeded", out, f"{len(out['files'])} files written ({out['summary'][:160]})."


def _same_model(role_a: str, role_b: str) -> bool:
    with session_scope() as db:
        a = db.scalar(select(AgentRole).where(AgentRole.key == role_a))
        b = db.scalar(select(AgentRole).where(AgentRole.key == role_b))
        if not a or not b:
            return False
        model = lambda r: r.model or (db.get(Provider, r.provider_id).default_model if r.provider_id else "")  # noqa: E731
        return a.provider_id == b.provider_id and model(a) == model(b)


def run_review(ctx: Context) -> tuple[str, dict[str, Any], str]:
    files = (ctx.outputs.get("implementation") or {}).get("files") or []
    if not files:
        raise StageError("No implementation files to review.")
    if _same_model("developer", "reviewer"):
        engine.log(ctx.job_id, "Review: the reviewer uses the same provider and model as the developer, so the review is "
                               "not independent. Assign a different model in Agent Registry.", task_id=ctx.task_id, level="warn")
    out = call_agent(ctx, "reviewer", "review", _prompt_ctx(ctx, files=files, feedback=""))
    blocking = [i for i in out["issues"] if i["severity"] in ("blocker", "major")]
    if out["verdict"] == "changes_required":
        feedback = "Independent review requested changes:\n" + "\n".join(
            f"- [{i['severity']}] {i['file']}: {i['description']}" for i in (blocking or out["issues"])
        )
        return "changes_required", out, feedback
    return "succeeded", out, f"Approved with {len(out['issues'])} remark(s). {out['summary'][:160]}"


def _run_in_sandbox(ctx: Context, profile: str, timeout_s: int) -> runner_client.RunnerResult:
    files = (ctx.outputs.get("implementation") or {}).get("files") or []
    if not files:
        raise StageError("No implementation files to execute.")
    try:
        exec_id = runner_client.submit(files, profile, timeout_s)
    except runner_client.RunnerUnavailable as exc:
        raise Blocked(str(exc), kind="runner") from exc
    with session_scope() as db:
        db.add(Execution(exec_uid=exec_id, job_id=ctx.job_id, task_id=ctx.task_id, profile=profile, status="running"))
    engine.log(ctx.job_id, f"{ctx.title}: submitted {len(files)} files to the isolated runner (profile {profile}, "
                           f"execution {exec_id[:8]}).", task_id=ctx.task_id)

    def aborted() -> bool:
        with session_scope() as db:
            job = db.get(Job, ctx.job_id)
            return job is None or job.status == "cancelled"

    try:
        res = runner_client.wait(exec_id, timeout_s, aborted)
    except runner_client.ExecutionAborted as exc:
        raise Interrupted("cancelled") from exc
    except runner_client.RunnerUnavailable as exc:
        raise StageError(str(exc), transient=True) from exc
    d = res.data
    with session_scope() as db:
        ex = db.scalar(select(Execution).where(Execution.exec_uid == exec_id))
        assert ex is not None
        ex.status = d.get("status", "error")
        ex.exit_code = d.get("exit_code")
        ex.duration_ms = int(d.get("duration_ms") or 0)
        ex.stdout = d.get("stdout", "")
        ex.stderr = (d.get("stderr", "") + ("\n" + d["error"] if d.get("error") else "")).strip()
        ex.summary = {k: d.get(k) for k in ("summary", "limits", "package") if d.get(k) is not None}
        ex.finished_at = utcnow()
    return res


def run_testing(ctx: Context) -> tuple[str, dict[str, Any], str]:
    res = _run_in_sandbox(ctx, "python-test", 120)
    d = res.data
    s = d.get("summary") or {}
    out = {"status": d.get("status"), "exit_code": d.get("exit_code"), "duration_ms": d.get("duration_ms"),
           "tests": s.get("tests", 0), "failures": s.get("failures", 0), "errors": s.get("errors", 0),
           "skipped": s.get("skipped", 0), "cases": s.get("cases", []), "execution": res.exec_id}
    if d.get("status") == "error":
        raise StageError(f"Runner error: {d.get('error', 'unknown')}", transient=True)
    if d.get("status") == "passed":
        return "succeeded", out, f"{out['tests']} tests passed in {out['duration_ms']} ms (isolated runner)."
    tail = (d.get("stdout", "")[-5000:] + "\n" + d.get("stderr", "")[-2000:]).strip()
    reason = d.get("error") or f"status {d.get('status')}, exit code {d.get('exit_code')}"
    return "changes_required", out, f"Automated tests failed ({reason}). Test output:\n{tail}"


def run_build(ctx: Context) -> tuple[str, dict[str, Any], str]:
    res = _run_in_sandbox(ctx, "python-build", 120)
    d = res.data
    if d.get("status") != "passed" or "package.zip" not in res.outputs:
        raise StageError(f"Build failed: {d.get('error') or d.get('stderr', '')[-1500:] or d.get('status')}")
    with session_scope() as db:
        art = artifacts.store_bytes(db, res.outputs["package.zip"], name="build-package.zip", kind="build",
                                    media_type="application/zip", job_id=ctx.job_id, task_id=ctx.task_id,
                                    meta={"manifest": d.get("package", {})})
        out = {"artifact_id": art.id, "sha256": art.sha256, "size": art.size, "files": len((d.get("package") or {}).get("files", []))}
    return "succeeded", out, f"Package built: {out['files']} files, sha256 {out['sha256'][:16]}…"


def _report_markdown(ctx: Context, title: str) -> str:
    with session_scope() as db:
        job = db.get(Job, ctx.job_id)
        assert job is not None
        tasks = engine.tasks_of(db, job.id)
        lines = [f"# {title}: {job.title}", "", f"- Job: #{job.id}", f"- Project: {ctx.project['name']}",
                 f"- Generated: {utcnow().isoformat(timespec='seconds')}Z",
                 f"- Model spend: ${job.spent_usd:.4f} of ${job.budget_usd:.2f} budget", "",
                 "## Directive", "", job.directive, "", "## Stages", ""]
        for t in tasks:
            if t.key == ctx.key:
                continue
            lines.append(f"- {t.title}: {t.status} (attempts {t.attempts}, ${t.cost_usd:.4f})")
        lines.append("")
        for t in tasks:
            if t.output and t.key not in (ctx.key, "implementation"):
                lines += [f"## {t.title}", "", "```json", json.dumps(t.output, indent=2, ensure_ascii=False)[:20000], "```", ""]
        impl = next((t for t in tasks if t.key == "implementation"), None)
        if impl and impl.output:
            lines += ["## Implementation", "", impl.output.get("summary", ""), "", "Files:", ""]
            lines += [f"- {f['path']}" for f in impl.output.get("files", [])]
            lines.append("")
        lines += ["## Status", "", "Owner approval of this stage marks the bundle as a release candidate. "
                  "Nothing has been published or deployed by the platform."]
        return "\n".join(lines)


def run_release_candidate(ctx: Context) -> tuple[str, dict[str, Any], str]:
    build = ctx.outputs.get("build") or {}
    tests = ctx.outputs.get("testing") or {}
    if not build.get("artifact_id") or tests.get("status") != "passed":
        raise StageError("A release candidate needs a passing test run and a build package.")
    report = _report_markdown(ctx, "Release candidate")
    with session_scope() as db:
        art = artifacts.store_bytes(db, report.encode("utf-8"), name="release-candidate.md", kind="report",
                                    media_type="text/markdown", job_id=ctx.job_id, task_id=ctx.task_id)
        out = {"report_artifact_id": art.id, "package_artifact_id": build["artifact_id"], "package_sha256": build.get("sha256"),
               "tests_passed": tests.get("tests")}
    return "succeeded", out, (f"Evidence bundle ready: {tests.get('tests')} passing tests, package sha256 "
                              f"{str(build.get('sha256'))[:16]}…. Approve to mark it a release candidate (no publication).")


def run_planning_report(ctx: Context) -> tuple[str, dict[str, Any], str]:
    report = _report_markdown(ctx, "Planning report")
    with session_scope() as db:
        art = artifacts.store_bytes(db, report.encode("utf-8"), name="planning-report.md", kind="report",
                                    media_type="text/markdown", job_id=ctx.job_id, task_id=ctx.task_id)
        return "succeeded", {"report_artifact_id": art.id}, "Planning report compiled. Approve to close the job."


EXECUTORS: dict[str, Callable[[Context], tuple[str, Any, str]]] = {
    "requirements": lambda c: run_llm_stage(c, "product_analyst"),
    "market_analysis": lambda c: run_llm_stage(c, "business_analyst"),
    "creative_direction": lambda c: run_llm_stage(c, "creative_director"),
    "architecture": lambda c: run_llm_stage(c, "architect"),
    "asset_generation": run_assets,
    "implementation": run_implementation,
    "review": run_review,
    "testing": run_testing,
    "build": run_build,
    "release_candidate": run_release_candidate,
    "planning_report": run_planning_report,
}


def execute(task_id: int) -> None:
    """Run one claimed task and record the outcome."""
    ctx = load_context(task_id)
    engine.log(ctx.job_id, f"{ctx.title}: started (attempt {ctx.attempts}).", task_id=task_id)
    try:
        ensure_active(ctx.job_id)
        outcome, output, summary = EXECUTORS[ctx.key](ctx)
    except Interrupted as exc:
        with session_scope() as db:
            task = db.get(Task, task_id)
            assert task is not None
            if str(exc) == "paused":
                engine.requeue(db, task)
                engine.log(ctx.job_id, f"{ctx.title}: stopped because the job is paused; it will run on resume.", task_id=task_id, db=db)
            else:
                task.status = "cancelled"
                task.lease_until = None
                engine.log(ctx.job_id, f"{ctx.title}: stopped because the job was cancelled.", task_id=task_id, db=db)
        return
    except Blocked as exc:
        with session_scope() as db:
            task = db.get(Task, task_id)
            job = db.get(Job, ctx.job_id)
            assert task is not None and job is not None
            engine.requeue(db, task)
            if job.status in engine.ACTIVE_JOB_STATES:
                engine.pause(db, job, "system", reason=str(exc))
            from ..models import Approval

            db.add(Approval(kind=exc.kind, job_id=job.id, task_id=task.id, title=f"{ctx.title} is blocked: {job.title}",
                            detail=str(exc)))
            engine.log(job.id, f"{ctx.title}: blocked - {exc} The job is paused until you act.", task_id=task_id,
                       level="warn", db=db)
        return
    except StageError as exc:
        with session_scope() as db:
            task = db.get(Task, task_id)
            assert task is not None
            engine.fail(db, task, str(exc), transient=exc.transient)
        return
    except Exception as exc:  # noqa: BLE001 - unexpected bugs must fail the stage visibly, never silently succeed
        with session_scope() as db:
            task = db.get(Task, task_id)
            assert task is not None
            engine.fail(db, task, f"Internal error: {type(exc).__name__}: {exc}", transient=False)
        raise
    with session_scope() as db:
        task = db.get(Task, task_id)
        job = db.get(Job, ctx.job_id)
        assert task is not None and job is not None
        if task.status != "running":
            return  # cancelled meanwhile
        if outcome == "skipped":
            engine.skip(db, task, summary)
        elif outcome == "changes_required":
            task.output = output
            task.status = "succeeded"
            task.finished_at = utcnow()
            task.lease_until = None
            engine.log(job.id, f"{task.title}: {summary}", task_id=task.id, level="warn", db=db)
            if not engine.reopen_for_fix(db, job, summary, task.title):
                task.status = "failed"
                task.error = "Fix-cycle limit reached. " + summary[:2000]
            engine.refresh_job(db, job)
        else:
            engine.succeed(db, task, output, summary)
