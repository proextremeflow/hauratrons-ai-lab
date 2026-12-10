from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet


def test_secret_round_trip_and_key_rotation(env: Path) -> None:
    from hal.security import crypto

    token = crypto.encrypt("sk-test-value")
    assert "sk-test-value" not in token
    assert crypto.decrypt(token) == "sk-test-value"

    # Rotation: a new key goes on the first line, the old key stays below it.
    key_file = env / "master.key"
    old = key_file.read_text().strip()
    key_file.write_text(Fernet.generate_key().decode() + "\n" + old + "\n")
    crypto.reset_key_cache()
    assert crypto.decrypt(token) == "sk-test-value"


def test_missing_master_key_fails_closed(env: Path) -> None:
    from hal.security import crypto

    (env / "master.key").unlink()
    crypto.reset_key_cache()
    assert crypto.master_key_available() is False
    with pytest.raises(crypto.MasterKeyError):
        crypto.encrypt("x")


def test_secret_hint_reveals_little() -> None:
    from hal.security.crypto import secret_hint

    hint = secret_hint("test-key-abcdefghijklmnopqrstuvwxyz123456")
    assert "abcdefghijklmnop" not in hint
    assert len(hint) < 16


def test_password_hashing_and_policy() -> None:
    from hal.security import passwords

    h = passwords.hash_password("a sufficiently long passphrase")
    assert h.startswith("$argon2id$")
    assert passwords.verify_password(h, "a sufficiently long passphrase")
    assert not passwords.verify_password(h, "wrong")
    assert not passwords.verify_password(None, "anything")
    assert passwords.password_problems("short", "owner")
    assert passwords.password_problems("owner-owner-owner", "owner")
    assert not passwords.password_problems("a sufficiently long passphrase", "owner")


def test_totp_verification() -> None:
    import pyotp

    from hal.security import totp

    secret = totp.new_secret()
    assert totp.verify(secret, pyotp.TOTP(secret).now())
    assert not totp.verify(secret, "000000" if pyotp.TOTP(secret).now() != "000000" else "111111")
    assert not totp.verify(secret, "")
    assert "<svg" in totp.qr_svg(totp.provisioning_uri(secret, "owner"))


def test_audit_redacts_secrets(env: Path) -> None:
    from sqlalchemy import select

    from hal import audit
    from hal.db import init_db, session_scope
    from hal.models import AuditEvent

    init_db()
    with session_scope() as db:
        audit.record(db, "owner", "test", details={"api_key": "sk-123", "password": "p", "note": "kept"})
    with session_scope() as db:
        ev = db.scalars(select(AuditEvent)).one()
        assert ev.details["api_key"] != "sk-123"
        assert ev.details["password"] != "p"
        assert ev.details["note"] == "kept"
