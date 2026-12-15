"""Shared fixtures: every test gets its own data directory, master key and database."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ADMIN = "owner"
ADMIN_PASSWORD = "correct horse battery staple 42"
# Test-only TOTP seed for the owner account (fixtures only, never used outside tests).
ADMIN_TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


def _reset_caches() -> None:
    from hal.config import reset_settings_cache
    from hal.db import reset_engine
    from hal.security.crypto import reset_key_cache

    reset_settings_cache()
    reset_engine()
    reset_key_cache()


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    from cryptography.fernet import Fernet

    key = tmp_path / "master.key"
    key.write_text(Fernet.generate_key().decode() + "\n")
    values = {
        "HAL_DATA_DIR": str(tmp_path / "data"),
        "HAL_EXCHANGE_DIR": str(tmp_path / "exchange"),
        "HAL_MASTER_KEY_FILE": str(key),
        "HAL_COOKIE_SECURE": "false",
        "HAL_PUBLIC_ORIGIN": "http://testserver",
        "HAL_WEB_DIR": str(Path(__file__).resolve().parents[2] / "web"),
        "HAL_TRUSTED_HOSTS": "",
    }
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    (tmp_path / "data").mkdir()
    (tmp_path / "exchange").mkdir()
    _reset_caches()
    yield tmp_path
    _reset_caches()


@pytest.fixture()
def app_client(env: Path) -> Iterator[TestClient]:
    from hal.api.app import create_app
    from hal.db import session_scope
    from hal.models import User
    from hal.security import passwords

    from hal.security import crypto

    with TestClient(create_app(), base_url="http://testserver") as client:
        with session_scope() as db:
            db.add(User(username=ADMIN, password_hash=passwords.hash_password(ADMIN_PASSWORD), role="owner",
                        totp_enabled=True, totp_secret_enc=crypto.encrypt(ADMIN_TOTP_SECRET)))
        yield client


def next_code(username: str, secret: str) -> str:
    """A TOTP code the server has not seen yet for this user (codes are single-use)."""
    import time

    import pyotp

    from hal.db import session_scope
    from hal.models import User

    with session_scope() as db:
        last = db.query(User).filter(User.username == username).one().totp_last_counter
    current = int(time.time() // 30)
    counter = max(current - 1, last + 1)
    assert counter <= current + 1, "test used more than three TOTP codes in one 30-second window"
    return pyotp.TOTP(secret).generate_otp(counter)


def create_user(username: str, password: str, role: str, totp_secret: str | None = None, tailnet_login: str = "") -> None:
    from hal.db import session_scope
    from hal.models import User
    from hal.security import crypto, passwords

    with session_scope() as db:
        db.add(User(username=username, password_hash=passwords.hash_password(password), role=role,
                    totp_enabled=bool(totp_secret), totp_secret_enc=crypto.encrypt(totp_secret) if totp_secret else None,
                    tailnet_login=tailnet_login))


def sign_in(client: TestClient, username: str = ADMIN, password: str = ADMIN_PASSWORD, code: str | None = None,
            secret: str | None = None) -> TestClient:
    if code is None:
        code = next_code(username, secret or ADMIN_TOTP_SECRET) if (secret or username == ADMIN) else ""
    r = client.post("/api/auth/login", json={"username": username, "password": password, "totp_code": code},
                    headers={"Origin": "http://testserver"})
    assert r.status_code == 200, r.text
    client.headers.update({"X-CSRF-Token": r.json()["csrf_token"], "Origin": "http://testserver"})
    return client


@pytest.fixture()
def admin(app_client: TestClient) -> TestClient:
    return sign_in(app_client)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # Runner isolation tests need root and Linux namespaces; CI runs them in a separate step.
    if os.geteuid() != 0:
        skip = pytest.mark.skip(reason="needs root for namespaces and privilege drop")
        for item in items:
            if "runner_isolation" in item.nodeid:
                item.add_marker(skip)
