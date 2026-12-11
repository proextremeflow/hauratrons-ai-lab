"""Passkey (WebAuthn) registration, sign-in and step-up."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import User, WebAuthnCredential
from ..security import passkeys
from .deps import Principal, client_ip, current_principal, tailnet_identity_ok
from .routes_auth import _ip_blocked, _ip_fail, _mark_mfa, _open_session

router = APIRouter(prefix="/api")


class CeremonyIn(BaseModel):
    ceremony: str = Field(max_length=128)
    credential: dict[str, Any]
    name: str = Field(default="Passkey", max_length=64)


@router.post("/auth/passkeys/register/options")
def register_options(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    try:
        handle, options = passkeys.registration_options(db, p.user, p.session.id)
    except passkeys.CeremonyError as exc:
        raise HTTPException(429, str(exc)) from exc
    return {"ceremony": handle, "publicKey": options}


@router.post("/auth/passkeys/register/verify")
def register_verify(body: CeremonyIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, p.user.id)
    assert user is not None
    try:
        row = passkeys.verify_registration(db, user, p.session.id, body.ceremony, body.credential, body.name)
    except passkeys.CeremonyError as exc:
        audit.record(db, p.name, "passkey_register", outcome="failure", ip=p.ip)
        db.commit()
        raise HTTPException(400, str(exc)) from exc
    _mark_mfa(db, p, "hwk,user")
    db.flush()
    audit.record(db, p.name, "passkey_register", target=row.name, ip=p.ip)
    return {"ok": True, "id": row.id, "name": row.name}


@router.get("/auth/passkeys")
def list_passkeys(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(WebAuthnCredential).where(WebAuthnCredential.user_id == p.user.id).order_by(WebAuthnCredential.id))
    return [{"id": c.id, "name": c.name, "created_at": c.created_at.isoformat() + "Z",
             "last_used_at": c.last_used_at.isoformat() + "Z" if c.last_used_at else None} for c in rows]


@router.delete("/auth/passkeys/{credential_id}")
def delete_passkey(credential_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    row = db.get(WebAuthnCredential, credential_id)
    if row is None or row.user_id != p.user.id:
        raise HTTPException(404, "Passkey not found.")
    others = db.scalar(select(WebAuthnCredential.id).where(WebAuthnCredential.user_id == p.user.id,
                                                           WebAuthnCredential.id != row.id).limit(1))
    if others is None and not p.user.totp_enabled:
        raise HTTPException(400, "This is your last second factor. Add another passkey or an authenticator app first.")
    db.delete(row)
    audit.record(db, p.name, "passkey_delete", target=row.name, ip=p.ip)
    return {"ok": True}


@router.post("/auth/passkeys/login/options")
def login_options(request: Request, db: Session = Depends(get_db)) -> dict:
    if _ip_blocked(db, client_ip(request)):
        raise HTTPException(429, "Too many failed sign-in attempts from this address. Wait 15 minutes.")
    try:
        handle, options = passkeys.authentication_options(db, "login")
    except passkeys.CeremonyError as exc:
        raise HTTPException(429, str(exc)) from exc
    return {"ceremony": handle, "publicKey": options}


@router.post("/auth/passkeys/login/verify")
def login_verify(body: CeremonyIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    ip = client_ip(request)
    if _ip_blocked(db, ip):
        raise HTTPException(429, "Too many failed sign-in attempts from this address. Wait 15 minutes.")
    try:
        cred = passkeys.verify_authentication(db, "login", body.ceremony, body.credential)
        user = db.get(User, cred.user_id)
        if user is None or user.disabled or not tailnet_identity_ok(request, user):
            raise passkeys.CeremonyError("This passkey cannot sign in here.")
    except passkeys.CeremonyError as exc:
        _ip_fail(db, ip)
        audit.record(db, "passkey", "login", outcome="failure", ip=ip, details={"method": "passkey"})
        db.commit()
        raise HTTPException(401, "The passkey could not be verified.") from exc
    return _open_session(db, request, response, user, ["hwk", "user"], mfa=True)


@router.post("/auth/step-up/passkey/options")
def step_up_options(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    try:
        handle, options = passkeys.authentication_options(db, "step_up", user=p.user, session_id=p.session.id)
    except passkeys.CeremonyError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ceremony": handle, "publicKey": options}


@router.post("/auth/step-up/passkey/verify")
def step_up_verify(body: CeremonyIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    try:
        passkeys.verify_authentication(db, "step_up", body.ceremony, body.credential, session_id=p.session.id)
    except passkeys.CeremonyError as exc:
        audit.record(db, p.name, "step_up", outcome="failure", ip=p.ip, details={"method": "passkey"})
        db.commit()
        raise HTTPException(400, str(exc)) from exc
    _mark_mfa(db, p, "hwk,user")
    audit.record(db, p.name, "step_up", ip=p.ip, details={"method": "passkey"})
    return {"ok": True}
