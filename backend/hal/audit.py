"""Append-only audit trail of security-relevant actions."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .models import AuditEvent

_REDACT_KEYS = {"password", "secret", "api_key", "token", "totp", "code", "key"}


def _clean(details: dict[str, Any] | None) -> dict[str, Any]:
    if not details:
        return {}
    out: dict[str, Any] = {}
    for k, v in details.items():
        if any(part in k.lower() for part in _REDACT_KEYS):
            out[k] = "[redacted]"
        elif isinstance(v, str) and len(v) > 500:
            out[k] = v[:500] + "…"
        else:
            out[k] = v
    return out


def record(
    db: Session,
    actor: str,
    action: str,
    target: str = "",
    outcome: str = "ok",
    ip: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    db.add(AuditEvent(actor=actor, action=action, target=target, outcome=outcome, ip=ip, details=_clean(details)))
