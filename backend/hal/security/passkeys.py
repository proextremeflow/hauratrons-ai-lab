"""Passkeys (WebAuthn) on top of the py_webauthn library (Duo Labs).

This module only wraps the library: option generation, challenge bookkeeping and
the verification calls. Every ceremony requires user verification (PIN,
biometrics), so a passkey sign-in counts as multi-factor on its own.
"""

from __future__ import annotations

import json
from datetime import timedelta

import webauthn
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from ..config import get_settings
from ..db import utcnow
from ..models import User, WebAuthnChallenge, WebAuthnCredential
from . import crypto

RP_NAME = "Hauratrons AI Lab"
CHALLENGE_TTL = timedelta(minutes=5)
MAX_PENDING = 200


class CeremonyError(Exception):
    """The passkey response could not be verified. The message is safe to show."""


def _user_handle(user: User) -> bytes:
    # Opaque, stable, not the username and not the database id in clear.
    return crypto.token_hash(f"hal-user-{user.id}-{user.created_at.isoformat()}").encode("ascii")[:32]


def _descriptor(c: WebAuthnCredential) -> PublicKeyCredentialDescriptor:
    transports = []
    for t in c.transports or []:
        try:
            transports.append(AuthenticatorTransport(t))
        except ValueError:
            continue
    return PublicKeyCredentialDescriptor(id=webauthn.base64url_to_bytes(c.credential_id), transports=transports or None)


def _store_challenge(db: Session, purpose: str, challenge: bytes, user_id: int | None, session_id: int | None) -> str:
    now = utcnow()
    db.execute(delete(WebAuthnChallenge).where(WebAuthnChallenge.expires_at <= now))
    pending = db.scalar(select(func.count(WebAuthnChallenge.id))) or 0
    if pending >= MAX_PENDING:
        raise CeremonyError("Too many passkey requests are pending. Wait a few minutes.")
    handle = crypto.new_token()
    db.add(WebAuthnChallenge(handle_hash=crypto.token_hash(handle), purpose=purpose,
                             challenge=bytes_to_base64url(challenge), user_id=user_id, session_id=session_id,
                             expires_at=now + CHALLENGE_TTL))
    return handle


def take_challenge(db: Session, handle: str, purpose: str) -> WebAuthnChallenge:
    """Fetch and delete a challenge: each one can be used once, for one purpose."""
    row = db.scalar(select(WebAuthnChallenge).where(WebAuthnChallenge.handle_hash == crypto.token_hash(handle or "")))
    if row is None or row.purpose != purpose or row.expires_at <= utcnow():
        raise CeremonyError("The passkey request expired. Try again.")
    db.delete(row)
    db.flush()
    return row


def registration_options(db: Session, user: User, session_id: int) -> tuple[str, dict]:
    s = get_settings()
    existing = list(db.scalars(select(WebAuthnCredential).where(WebAuthnCredential.user_id == user.id)))
    opts = webauthn.generate_registration_options(
        rp_id=s.rp_id, rp_name=RP_NAME, user_name=user.username, user_id=_user_handle(user),
        user_display_name=user.username,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[_descriptor(c) for c in existing],
    )
    handle = _store_challenge(db, "register", opts.challenge, user.id, session_id)
    return handle, json.loads(webauthn.options_to_json(opts))


def verify_registration(db: Session, user: User, session_id: int, handle: str, credential: dict, name: str) -> WebAuthnCredential:
    s = get_settings()
    ch = take_challenge(db, handle, "register")
    if ch.user_id != user.id or ch.session_id != session_id:
        raise CeremonyError("The passkey request belongs to another session. Try again.")
    try:
        v = webauthn.verify_registration_response(
            credential=credential, expected_challenge=webauthn.base64url_to_bytes(ch.challenge), expected_rp_id=s.rp_id,
            expected_origin=s.public_origin, require_user_verification=True)
    except Exception as exc:  # the library raises several exception types for malformed input
        raise CeremonyError("The passkey could not be verified.") from exc
    cred_id = bytes_to_base64url(v.credential_id)
    if db.scalar(select(WebAuthnCredential).where(WebAuthnCredential.credential_id == cred_id)):
        raise CeremonyError("This passkey is already registered.")
    transports = (credential.get("response") or {}).get("transports") or []
    row = WebAuthnCredential(user_id=user.id, credential_id=cred_id,
                             public_key=bytes_to_base64url(v.credential_public_key), sign_count=v.sign_count,
                             transports=[str(t)[:16] for t in transports][:6], name=(name or "Passkey")[:64])
    db.add(row)
    return row


def authentication_options(db: Session, purpose: str, user: User | None = None, session_id: int | None = None) -> tuple[str, dict]:
    s = get_settings()
    allow = None
    if user is not None:
        allow = [_descriptor(c) for c in db.scalars(select(WebAuthnCredential).where(WebAuthnCredential.user_id == user.id))]
        if not allow:
            raise CeremonyError("This account has no passkey yet.")
    opts = webauthn.generate_authentication_options(rp_id=s.rp_id, allow_credentials=allow,
                                                    user_verification=UserVerificationRequirement.REQUIRED)
    handle = _store_challenge(db, purpose, opts.challenge, user.id if user else None, session_id)
    return handle, json.loads(webauthn.options_to_json(opts))


def verify_authentication(db: Session, purpose: str, handle: str, credential: dict,
                          session_id: int | None = None) -> WebAuthnCredential:
    s = get_settings()
    ch = take_challenge(db, handle, purpose)
    if purpose == "step_up" and ch.session_id != session_id:
        raise CeremonyError("The passkey request belongs to another session. Try again.")
    cred_id = str(credential.get("id") or credential.get("rawId") or "")
    row = db.scalar(select(WebAuthnCredential).where(WebAuthnCredential.credential_id == cred_id))
    if row is None or (ch.user_id is not None and row.user_id != ch.user_id):
        raise CeremonyError("This passkey is not registered here.")
    try:
        v = webauthn.verify_authentication_response(
            credential=credential, expected_challenge=webauthn.base64url_to_bytes(ch.challenge), expected_rp_id=s.rp_id,
            expected_origin=s.public_origin, credential_public_key=webauthn.base64url_to_bytes(row.public_key),
            credential_current_sign_count=row.sign_count, require_user_verification=True)
    except Exception as exc:
        raise CeremonyError("The passkey could not be verified.") from exc
    row.sign_count = v.new_sign_count
    row.last_used_at = utcnow()
    return row
