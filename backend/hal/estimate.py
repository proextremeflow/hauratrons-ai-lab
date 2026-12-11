"""Pre-submission cost estimate for a production job.

The estimate is an upper bound built from the same inputs the worker uses at
run time: each stage's assigned agent role, its provider and model, the
owner-entered price and the role's output token limit. It does not call any
provider. Prompt sizes are approximated: a stage's prompt is the directive,
the role's system prompt, a fixed template allowance and the maximum possible
output of every upstream language-model stage.

The estimate also reports, per stage, whether the stage could run right now
or would be blocked (no provider, no price, no global monthly limit), so the
owner sees problems before a job is queued rather than halfway through it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import finance
from .models import AgentRole, Provider
from .workflow.pipeline import LLM_STAGES, PIPELINES, StageDef

TEMPLATE_ALLOWANCE_CHARS = 4000


@dataclass
class StageEstimate:
    key: str
    title: str
    role: str
    uses_model: bool
    provider: str = ""
    provider_kind: str = ""
    model: str = ""
    paid: bool = False
    max_usd: float = 0.0
    runs_worst_case: int = 1
    problem: str = ""

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def _upstream(stage: StageDef, by_key: dict[str, StageDef]) -> set[str]:
    seen: set[str] = set()
    todo = list(stage.depends_on)
    while todo:
        k = todo.pop()
        if k in seen or k not in by_key:
            continue
        seen.add(k)
        todo.extend(by_key[k].depends_on)
    return seen


def estimate_job(db: Session, pipeline_name: str, directive: str, *, budget_usd: float,
                 max_task_attempts: int = 3, max_fix_cycles: int = 2) -> dict[str, Any]:
    stages = PIPELINES[pipeline_name]
    by_key = {s.key: s for s in stages}
    roles = {r.key: r for r in db.scalars(select(AgentRole))}
    out_tokens: dict[str, int] = {}
    rows: list[StageEstimate] = []
    paid_kinds_used = False

    for st in stages:
        row = StageEstimate(key=st.key, title=st.title, role=st.agent_role, uses_model=st.key in LLM_STAGES)
        rows.append(row)
        if not row.uses_model:
            continue
        role: AgentRole | None = roles.get(st.agent_role)
        if role is None or not role.enabled:
            row.problem = f"Agent role {st.agent_role} is disabled or missing."
            continue
        out_tokens[st.key] = role.max_output_tokens
        provider = db.get(Provider, role.provider_id) if role.provider_id else None
        if provider is None or not provider.enabled:
            row.problem = f"No enabled provider is assigned to {role.name}."
            continue
        row.provider, row.provider_kind = provider.name, provider.kind
        row.model = role.model or provider.default_model
        if not row.model:
            row.problem = f"No model is selected for {role.name}."
            continue
        row.paid = provider.kind not in finance.FREE_KINDS
        paid_kinds_used = paid_kinds_used or row.paid
        try:
            price = finance.price_for(db, provider, row.model)
        except finance.PriceMissing as exc:
            row.problem = str(exc)
            continue
        upstream_chars = sum(int(out_tokens.get(k, 0) * finance.CHARS_PER_TOKEN) for k in _upstream(st, by_key))
        prompt_chars = len(directive) + len(role.system_prompt) + TEMPLATE_ALLOWANCE_CHARS + upstream_chars
        one_call = finance.estimate(price, prompt_chars, role.max_output_tokens)
        # Each stage attempt may make one extra repair call for malformed JSON.
        runs = max_task_attempts * 2
        if st.key in ("implementation", "review"):
            runs *= 1 + max_fix_cycles
        row.runs_worst_case = runs
        row.max_usd = round(one_call, 6)

    single_pass = round(sum(r.max_usd for r in rows), 6)
    worst_case = round(sum(r.max_usd * r.runs_worst_case for r in rows), 6)
    global_limit = finance.global_monthly_budget(db)
    spent = finance.spent_this_month(db)
    blockers = [f"{r.title}: {r.problem}" for r in rows if r.problem]
    if paid_kinds_used and global_limit <= 0:
        blockers.append("No global monthly limit is set, so every paid model call is blocked. Set one in Finance.")
    return {
        "pipeline": pipeline_name,
        "stages": [r.as_dict() for r in rows],
        "single_pass_usd": single_pass,
        "worst_case_usd": worst_case,
        "job_budget_usd": budget_usd,
        "budget_covers_single_pass": budget_usd + 1e-9 >= single_pass,
        "global_monthly_limit_usd": global_limit,
        "spent_this_month_usd": round(spent, 6),
        "uses_paid_providers": paid_kinds_used,
        "blockers": blockers,
        "note": "Upper bound from owner-entered prices and token limits. Actual cost uses the token counts the vendor reports.",
    }
