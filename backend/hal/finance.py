"""Cost calculation and budget enforcement.

Prices are entered by the administrator per provider and model (USD per one
million tokens) because vendor price lists change. A paid model without a
price cannot be used: the platform refuses to spend money it cannot count.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import utcnow
from .models import Job, ModelPrice, Provider, ProviderCall, Setting

FREE_KINDS = {"ollama", "comfyui"}
CHARS_PER_TOKEN = 3.0  # conservative (over-estimates tokens) for budget checks


class BudgetBlocked(Exception):
    def __init__(self, scope: str, message: str):
        super().__init__(message)
        self.scope = scope


class PriceMissing(Exception):
    pass


@dataclass
class Price:
    input_per_mtok: float
    output_per_mtok: float


def price_for(db: Session, provider: Provider, model: str) -> Price:
    if provider.kind in FREE_KINDS:
        return Price(0.0, 0.0)
    row = db.scalar(select(ModelPrice).where(ModelPrice.provider_id == provider.id, ModelPrice.model == model))
    if row is None:
        raise PriceMissing(
            f"No price is set for model {model!r} on provider {provider.name!r}. "
            "Add it in Finance before using this model."
        )
    return Price(row.input_per_mtok_usd, row.output_per_mtok_usd)


def cost(price: Price, input_tokens: int, output_tokens: int) -> float:
    return round(input_tokens * price.input_per_mtok / 1e6 + output_tokens * price.output_per_mtok / 1e6, 6)


def estimate(price: Price, prompt_chars: int, max_output_tokens: int) -> float:
    return cost(price, int(prompt_chars / CHARS_PER_TOKEN) + 1, max_output_tokens)


def month_start(now: datetime | None = None) -> datetime:
    now = now or utcnow()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def spent_this_month(db: Session, provider_id: int | None = None) -> float:
    q = select(func.coalesce(func.sum(ProviderCall.cost_usd), 0.0)).where(ProviderCall.ts >= month_start())
    if provider_id is not None:
        q = q.where(ProviderCall.provider_id == provider_id)
    return float(db.scalar(q) or 0.0)


def global_monthly_budget(db: Session) -> float:
    row = db.get(Setting, "global_monthly_budget_usd")
    return float(row.value) if row and row.value is not None else 0.0


def check_budget(db: Session, job: Job, provider: Provider, estimated: float) -> None:
    """Raise BudgetBlocked if the next call could exceed any limit.

    The job budget always applies. A provider limit of 0 means "no provider-specific limit".
    The global monthly limit fails closed: while it is 0 (the default), paid providers are
    blocked entirely, so no money is spent before the owner has approved a monthly budget.
    Free local providers (Ollama, ComfyUI) are not subject to the global limit.
    """
    if job.spent_usd + estimated > job.budget_usd + 1e-9:
        raise BudgetBlocked(
            "job",
            f"Job budget ${job.budget_usd:.2f} would be exceeded "
            f"(spent ${job.spent_usd:.4f}, next call up to ${estimated:.4f}).",
        )
    if provider.monthly_budget_usd > 0:
        spent = spent_this_month(db, provider.id)
        if spent + estimated > provider.monthly_budget_usd + 1e-9:
            raise BudgetBlocked(
                "provider",
                f"Monthly limit ${provider.monthly_budget_usd:.2f} for {provider.name} would be exceeded "
                f"(spent ${spent:.4f} this month).",
            )
    if provider.kind in FREE_KINDS:
        return
    limit = global_monthly_budget(db)
    if limit <= 0:
        raise BudgetBlocked(
            "global",
            "No global monthly limit is set, so paid model calls are blocked. Set the limit you approve in Finance.",
        )
    spent_all = spent_this_month(db)
    if spent_all + estimated > limit + 1e-9:
        raise BudgetBlocked(
            "global",
            f"Global monthly limit ${limit:.2f} would be exceeded (spent ${spent_all:.4f} this month).",
        )
