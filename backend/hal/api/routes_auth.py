"""Authentication, account security, sessions and audit log."""

from __future__ import annotations

import os
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, runner_client
from ..config import get_settings
from ..db import get_db, utcnow
from ..models import AuditEvent, AuthSession, LoginThrottle, Provider, User
from ..security import crypto, passwords, totp
from .deps import Principal, client_ip, current_principal

router = APIRouter(prefix="/api")

IP_WINDOW = timedelta(minutes=15)
IP_MAX_FAILURES = 20


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    totp_code: str = Field(default="", max_length=12)


def _ip_blocked(db: Session, ip: str) -> bool:
    row = db.get(LoginThrottle, ip)
    if row is None:
        return False
    if utcnow() - row.window_start > IP_WINDOW:
        row.failures = 0
        row.window_start = utcnow()
        return False
    return row.failures >= IP_MAX_FAILURES


def _ip_fail(db: Session, ip: str) -> None:
    row = db.get(LoginThrottle, ip)
    if row is None:
        db.add(LoginThrottle(ip=ip, failures=1, window_start=utcnow()))
    else:
        if utcnow() - row.window_start > IP_WINDOW:
            row.failures = 0
            row.window_start = utcnow()
        row.failures += 1


def _set_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        s.cookie_name, token, max_age=s.session_ttl_hours * 3600, httponly=True, secure=s.cookie_secure,
        samesite="strict", path="/",
    )


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    s = get_settings()
    ip = client_ip(request)
    generic = HTTPException(401, "The username, password or code is not correct.")
    if _ip_blocked(db, ip):
        audit.record(db, body.username[:64], "login", outcome="blocked", ip=ip, details={"reason": "ip throttle"})
        db.commit()
        raise HTTPException(429, "Too many failed sign-in attempts from this address. Wait 15 minutes.")
    user = db.scalar(select(User).where(User.username == body.username.strip()))
    now = utcnow()
    if user and user.locked_until and user.locked_until > now:
        passwords.verify_password(None, body.password)  # keep timing uniform
        _ip_fail(db, ip)
        audit.record(db, user.username, "login", outcome="locked", ip=ip)
        db.commit()
        raise HTTPException(429, "This account is temporarily locked after failed attempts. Wait and try again.")
    ok = passwords.verify_password(user.password_hash if user else None, body.password)
    if ok and user and user.totp_enabled:
        secret = crypto.decrypt(user.totp_secret_enc or "")
        ok = totp.verify(secret, body.totp_code)
        if not ok and not body.totp_code:
            _ip_fail(db, ip)
            db.commit()
            raise HTTPException(401, "Enter the 6-digit code from your authenticator app.")
    if not ok or user is None:
        _ip_fail(db, ip)
        if user:
            user.failed_attempts += 1
            if user.failed_attempts >= s.login_max_failures:
                user.locked_until = now + timedelta(minutes=s.login_lockout_minutes)
                user.failed_attempts = 0
        audit.record(db, body.username[:64], "login", outcome="failure", ip=ip)
        db.commit()
        raise generic
    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(body.password)
    token = crypto.new_token()
    csrf = crypto.new_token(24)
    db.add(AuthSession(
        token_hash=crypto.token_hash(token), user_id=user.id, csrf_token=csrf, expires_at=now + timedelta(hours=s.session_ttl_hours),
        last_seen_at=now, ip=ip, user_agent=request.headers.get("user-agent", "")[:255],
    ))
    audit.record(db, user.username, "login", ip=ip)
    _set_cookie(response, token)
    return {"username": user.username, "csrf_token": csrf, "totp_enabled": user.totp_enabled}


@router.post("/auth/logout")
def logout(response: Response, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    sess = db.get(AuthSession, p.session.id)
    if sess:
        sess.revoked = True
    audit.record(db, p.name, "logout", ip=p.ip)
    response.delete_cookie(get_settings().cookie_name, path="/", secure=get_settings().cookie_secure, httponly=True, samesite="strict")
    return {"ok": True}


@router.get("/auth/me")
def me(p: Principal = Depends(current_principal)) -> dict:
    return {"username": p.name, "csrf_token": p.session.csrf_token, "totp_enabled": p.user.totp_enabled,
            "session_expires_at": p.session.expires_at.isoformat() + "Z"}


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


@router.post("/auth/password")
def change_password(body: PasswordIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, p.user.id)
    assert user is not None
    if not passwords.verify_password(user.password_hash, body.current_password):
        audit.record(db, p.name, "password_change", outcome="failure", ip=p.ip)
        db.commit()
        raise HTTPException(400, "The current password is not correct.")
    problems = passwords.password_problems(body.new_password, user.username)
    if problems:
        raise HTTPException(400, " ".join(problems))
    user.password_hash = passwords.hash_password(body.new_password)
    user.password_changed_at = utcnow()
    for s in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.id != p.session.id)):
        s.revoked = True
    audit.record(db, p.name, "password_change", ip=p.ip, details={"other_sessions_revoked": True})
    return {"ok": True}


class TotpSetupIn(BaseModel):
    password: str = Field(max_length=256)


@router.post("/auth/totp/setup")
def totp_setup(body: TotpSetupIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, p.user.id)
    assert user is not None
    if not passwords.verify_password(user.password_hash, body.password):
        raise HTTPException(400, "The password is not correct.")
    if user.totp_enabled:
        raise HTTPException(400, "Two-factor sign-in is already on. Turn it off first to enrol a new device.")
    secret = totp.new_secret()
    user.totp_secret_enc = crypto.encrypt(secret)
    uri = totp.provisioning_uri(secret, user.username)
    audit.record(db, p.name, "totp_setup_started", ip=p.ip)
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": totp.qr_svg(uri)}


class TotpCodeIn(BaseModel):
    code: str = Field(max_length=12)
    password: str = Field(default="", max_length=256)


@router.post("/auth/totp/enable")
def totp_enable(body: TotpCodeIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, p.user.id)
    assert user is not None
    if not user.totp_secret_enc or not totp.verify(crypto.decrypt(user.totp_secret_enc), body.code):
        audit.record(db, p.name, "totp_enable", outcome="failure", ip=p.ip)
        db.commit()
        raise HTTPException(400, "That code is not valid. Check the time on your phone and try the current code.")
    user.totp_enabled = True
    audit.record(db, p.name, "totp_enable", ip=p.ip)
    return {"ok": True}


@router.post("/auth/totp/disable")
def totp_disable(body: TotpCodeIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, p.user.id)
    assert user is not None
    if not passwords.verify_password(user.password_hash, body.password) or not user.totp_secret_enc or not totp.verify(
        crypto.decrypt(user.totp_secret_enc), body.code
    ):
        audit.record(db, p.name, "totp_disable", outcome="failure", ip=p.ip)
        db.commit()
        raise HTTPException(400, "The password or code is not correct.")
    user.totp_enabled = False
    user.totp_secret_enc = None
    audit.record(db, p.name, "totp_disable", ip=p.ip)
    return {"ok": True}


@router.get("/security/sessions")
def sessions(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    now = utcnow()
    rows = db.scalars(select(AuthSession).where(AuthSession.user_id == p.user.id, AuthSession.revoked.is_(False),
                                                AuthSession.expires_at > now).order_by(AuthSession.last_seen_at.desc()))
    return [{"id": s.id, "created_at": s.created_at.isoformat() + "Z", "last_seen_at": s.last_seen_at.isoformat() + "Z",
             "ip": s.ip, "user_agent": s.user_agent, "current": s.id == p.session.id} for s in rows]


@router.delete("/security/sessions/{session_id}")
def revoke_session(session_id: int, p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    s = db.get(AuthSession, session_id)
    if s is None or s.user_id != p.user.id:
        raise HTTPException(404, "Session not found.")
    s.revoked = True
    audit.record(db, p.name, "session_revoke", target=str(session_id), ip=p.ip)
    return {"ok": True}


@router.get("/security/audit")
def audit_log(limit: int = 100, before: int | None = None, p: Principal = Depends(current_principal),
              db: Session = Depends(get_db)) -> list[dict]:
    q = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(min(max(limit, 1), 500))
    if before:
        q = q.where(AuditEvent.id < before)
    return [{"id": e.id, "ts": e.ts.isoformat() + "Z", "actor": e.actor, "action": e.action, "target": e.target,
             "outcome": e.outcome, "ip": e.ip, "details": e.details} for e in db.scalars(q)]


@router.get("/security/posture")
def posture(p: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> list[dict]:
    s = get_settings()
    ok, reason, hb = runner_client.readiness()
    iso = (hb or {}).get("isolation") or {}
    secrets_stored = len([x for x in db.scalars(select(Provider)) if x.secret_enc])
    checks = [
        ("Session cookies are HTTPS-only", s.cookie_secure, "Set HAL_COOKIE_SECURE=true (default) behind HTTPS."),
        ("Public origin is configured", bool(s.public_origin.startswith("https://")), "Set HAL_PUBLIC_ORIGIN to the https:// URL."),
        ("Master key for secret encryption is loaded", crypto.master_key_available(), "Mount the hal_master_key Docker secret."),
        ("API process runs without root", os.getuid() != 0, "Run the api container as user 10001."),
        ("No Docker socket in the API container", not os.path.exists("/var/run/docker.sock"), "Remove the socket mount."),
        ("Two-factor sign-in is on for this account", p.user.totp_enabled, "Turn it on below."),
        ("Runner has no network", bool(iso.get("network_isolated")), "Run the runner with network_mode: none."),
        ("Runner sees no Docker socket", iso.get("docker_socket_present") is False, "Remove any socket mount from the runner."),
        ("Runner drops privileges per execution", bool(iso.get("privilege_drop")), "Check cap_add SETUID/SETGID on the runner."),
        ("Runner root file system is read-only", bool(iso.get("root_fs_read_only")), "Set read_only: true on the runner."),
    ]
    out = [{"check": c, "ok": bool(v), "fix": "" if v else f} for c, v, f in checks]
    out.append({"check": f"Encrypted provider secrets stored: {secrets_stored}", "ok": True, "fix": ""})
    out.append({"check": f"Runner readiness: {reason}", "ok": ok, "fix": "" if ok else "See Live Operations."})
    return out
