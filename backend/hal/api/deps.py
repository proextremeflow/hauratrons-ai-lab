"""Request dependencies: authentication, authorization (RBAC), CSRF protection, client address."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db, session_scope, utcnow
from ..models import AuthSession, User, WebAuthnCredential
from ..security import crypto, rbac

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class Principal:
    user: User
    session: AuthSession
    ip: str

    @property
    def name(self) -> str:
        return self.user.username

    @property
    def role(self) -> str:
        return self.user.role


def user_has_factor(db: Session, user: User) -> bool:
    if user.totp_enabled:
        return True
    return db.scalar(select(WebAuthnCredential.id).where(WebAuthnCredential.user_id == user.id).limit(1)) is not None


def step_up_fresh(sess: AuthSession) -> bool:
    if sess.stepped_up_at is None:
        return False
    return utcnow() - sess.stepped_up_at <= timedelta(minutes=get_settings().step_up_minutes)


def tailnet_identity_ok(request: Request, user: User | None) -> bool:
    """Defence in depth on top of the Tailscale grants: when HAL_REQUIRE_TAILNET_IDENTITY is on,
    the request must carry the identity header that Tailscale Serve sets (and strips from client
    input), and it must name the login this account is bound to. Tagged devices and requests that
    did not pass through Tailscale Serve carry no such header and are refused."""
    settings = get_settings()
    if not settings.require_tailnet_identity:
        return True
    header = request.headers.get(settings.tailnet_identity_header, "").strip().lower()
    if not header or user is None or not user.tailnet_login:
        return False
    return crypto.constant_time_equals(header, user.tailnet_login.strip().lower())


def authorize(request: Request) -> None:
    """Router-level dependency: enforce hal.security.rbac.ROUTE_POLICY before every handler.

    Uses its own short transaction, so long-lived responses (SSE) keep no database session open.
    """
    route = request.scope.get("route")
    path = getattr(route, "path", "")
    method = request.method
    perm = rbac.rule_for(method, path)
    if perm is None:
        raise HTTPException(403, "This action is not permitted.")
    if perm is rbac.Perm.PUBLIC:
        return
    with session_scope() as db:
        p = _authenticate(request, db)
        decision = rbac.decide(method=method, path=path, role=p.role, mfa_done=p.session.mfa_at is not None,
                               has_factor=user_has_factor(db, p.user), step_up_fresh=step_up_fresh(p.session))
        if not decision.allowed:
            from .. import audit

            audit.record(db, p.name, "access_denied", target=f"{method} {path}", outcome="denied", ip=p.ip,
                         details={"role": p.role, "step_up": decision.step_up})
            headers = {"X-HAL-Step-Up": "required"} if decision.step_up else None
            db.commit()
            raise HTTPException(decision.status, decision.reason, headers=headers)


def client_ip(request: Request) -> str:
    # uvicorn runs with --proxy-headers and --forwarded-allow-ips limited to the reverse proxy,
    # so request.client already reflects X-Forwarded-For only when it came from the proxy.
    return request.client.host if request.client else ""


def current_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    return _authenticate(request, db)


def stream_principal(request: Request) -> str:
    """Authentication for long-lived responses (SSE): uses its own short transaction so no
    database session or write lock stays open while the stream runs."""
    with session_scope() as db:
        return _authenticate(request, db).name


def _authenticate(request: Request, db: Session) -> Principal:
    settings = get_settings()
    token = request.cookies.get(settings.cookie_name)
    if not token:
        raise HTTPException(401, "Sign in to continue.")
    sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == crypto.token_hash(token)))
    now = utcnow()
    if (
        sess is None
        or sess.revoked
        or sess.expires_at <= now
        or sess.last_seen_at + timedelta(minutes=settings.session_idle_minutes) <= now
    ):
        raise HTTPException(401, "Your session has ended. Sign in again.")
    user = db.get(User, sess.user_id)
    if user is None or user.disabled:
        raise HTTPException(401, "Sign in to continue.")
    if not tailnet_identity_ok(request, user):
        raise HTTPException(403, "This account can be used only from its own device on the private network.")
    if request.method in UNSAFE_METHODS:
        header = request.headers.get("x-csrf-token", "")
        if not header or not crypto.constant_time_equals(header, sess.csrf_token):
            raise HTTPException(403, "Missing or invalid CSRF token. Reload the page.")
        origin = request.headers.get("origin")
        if origin and settings.public_origin and origin.rstrip("/") != settings.public_origin:
            raise HTTPException(403, "Cross-origin request refused.")
    if (now - sess.last_seen_at) > timedelta(seconds=30):
        sess.last_seen_at = now
    return Principal(user=user, session=sess, ip=client_ip(request))
