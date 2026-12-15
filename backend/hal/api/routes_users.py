"""User management for owners. There is no public registration: accounts are created here by
an owner (after step-up) or with hal-cli on the server."""

from __future__ import annotations

import re
import secrets
import string

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import AuthSession, User, WebAuthnCredential
from ..security import passwords, rbac
from .deps import Principal, current_principal

router = APIRouter(prefix="/api")
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


def _public(db: Session, u: User) -> dict:
    keys = db.scalar(select(func.count(WebAuthnCredential.id)).where(WebAuthnCredential.user_id == u.id)) or 0
    return {"id": u.id, "username": u.username, "role": u.role, "disabled": u.disabled, "totp_enabled": u.totp_enabled,
            "passkeys": keys, "tailnet_login": u.tailnet_login,
            "last_login_at": u.last_login_at.isoformat() + "Z" if u.last_login_at else None}


@router.get("/users")
def list_users(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    return [_public(db, u) for u in db.scalars(select(User).order_by(User.id))]


class UserIn(BaseModel):
    username: str = Field(max_length=64)
    role: str = Field(max_length=16)
    tailnet_login: str = Field(default="", max_length=255)


@router.post("/users")
def create_user(body: UserIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    username = body.username.strip().lower()
    if not USERNAME.match(username):
        raise HTTPException(400, "Use 3-64 lowercase letters, digits, dots, dashes or underscores.")
    if body.role not in rbac.ROLES:
        raise HTTPException(400, f"Role must be one of: {', '.join(rbac.ROLES)}.")
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(409, "That username is taken.")
    alphabet = string.ascii_letters + string.digits + "-_.!@#%"
    initial = "".join(secrets.choice(alphabet) for _ in range(24))
    user = User(username=username, password_hash=passwords.hash_password(initial), role=body.role,
                tailnet_login=body.tailnet_login.strip().lower())
    db.add(user)
    db.flush()
    audit.record(db, p.name, "user_create", target=username, ip=p.ip, details={"role": body.role})
    # Shown once. The new user must enrol a passkey or authenticator app before anything else.
    return {**_public(db, user), "initial_password": initial}


class UserUpdateIn(BaseModel):
    role: str | None = Field(default=None, max_length=16)
    disabled: bool | None = None
    tailnet_login: str | None = Field(default=None, max_length=255)


@router.put("/users/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found.")
    if body.role is not None and body.role not in rbac.ROLES:
        raise HTTPException(400, f"Role must be one of: {', '.join(rbac.ROLES)}.")
    losing_owner = user.role == "owner" and ((body.role is not None and body.role != "owner") or body.disabled)
    if losing_owner:
        owners = db.scalar(select(func.count(User.id)).where(User.role == "owner", User.disabled.is_(False))) or 0
        if owners <= 1:
            raise HTTPException(400, "The lab must keep at least one active owner.")
    changes = {}
    if body.role is not None and body.role != user.role:
        changes["role"] = [user.role, body.role]
        user.role = body.role
    if body.disabled is not None and body.disabled != user.disabled:
        changes["disabled"] = body.disabled
        user.disabled = body.disabled
    if body.tailnet_login is not None:
        changes["tailnet_login"] = True
        user.tailnet_login = body.tailnet_login.strip().lower()
    if changes:
        # Any change of privileges ends the user's sessions, so they pick up the new role at once.
        for s in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.id != p.session.id)):
            s.revoked = True
    audit.record(db, p.name, "user_update", target=user.username, ip=p.ip, details=changes)
    return _public(db, user)
