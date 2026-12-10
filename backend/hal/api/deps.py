"""Request dependencies: authentication, CSRF protection, client address."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db, session_scope, utcnow
from ..models import AuthSession, User
from ..security import crypto

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class Principal:
    user: User
    session: AuthSession
    ip: str

    @property
    def name(self) -> str:
        return self.user.username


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
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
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
