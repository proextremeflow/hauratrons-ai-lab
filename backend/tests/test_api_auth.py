from __future__ import annotations

import pyotp
from fastapi.testclient import TestClient

from .conftest import ADMIN, ADMIN_PASSWORD, ADMIN_TOTP_SECRET, create_user, next_code, sign_in


def test_everything_needs_a_session(app_client: TestClient) -> None:
    for path in ("/api/overview", "/api/providers", "/api/jobs", "/api/security/audit", "/api/artifacts"):
        assert app_client.get(path).status_code == 401, path
    assert app_client.get("/api/health").status_code == 200


def test_sign_in_sets_hardened_cookie_and_csrf(app_client: TestClient) -> None:
    r = app_client.post("/api/auth/login", json={"username": ADMIN, "password": ADMIN_PASSWORD,
                                                  "totp_code": next_code(ADMIN, ADMIN_TOTP_SECRET)},
                        headers={"Origin": "http://testserver"})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert r.json()["csrf_token"]
    me = app_client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["username"] == ADMIN


def test_unsafe_requests_need_csrf_token_and_same_origin(admin: TestClient) -> None:
    body = {"name": "Demo", "slug": "demo", "kind": "python"}
    no_token = admin.post("/api/projects", json=body, headers={"X-CSRF-Token": ""})
    assert no_token.status_code == 403
    wrong_origin = admin.post("/api/projects", json=body, headers={"Origin": "https://evil.example"})
    assert wrong_origin.status_code == 403
    assert admin.post("/api/projects", json=body).status_code == 200


def test_failed_sign_ins_lock_the_account(app_client: TestClient) -> None:
    for _ in range(5):
        r = app_client.post("/api/auth/login", json={"username": ADMIN, "password": "wrong password"},
                            headers={"Origin": "http://testserver"})
        assert r.status_code == 401
        assert "not correct" in r.json()["detail"]
    locked = app_client.post("/api/auth/login", json={"username": ADMIN, "password": ADMIN_PASSWORD},
                             headers={"Origin": "http://testserver"})
    assert locked.status_code == 429


def test_unknown_user_gets_the_same_answer(app_client: TestClient) -> None:
    r = app_client.post("/api/auth/login", json={"username": "nobody", "password": "whatever it is"},
                        headers={"Origin": "http://testserver"})
    assert r.status_code == 401
    assert r.json()["detail"] == "The username, password or code is not correct."


def test_failures_are_audited(admin: TestClient, app_client: TestClient) -> None:
    app_client.post("/api/auth/login", json={"username": ADMIN, "password": "nope"})
    events = admin.get("/api/security/audit").json()
    outcomes = {(e["action"], e["outcome"]) for e in events}
    assert ("login", "failure") in outcomes and ("login", "ok") in outcomes


def test_first_sign_in_without_factor_only_allows_enrolment(app_client: TestClient) -> None:
    create_user("newcomer", "newcomer passphrase 2026", "collaborator")
    sign_in(app_client, "newcomer", "newcomer passphrase 2026")
    me = app_client.get("/api/auth/me").json()
    assert me["enrolment_required"] is True and me["mfa"] is False
    assert app_client.get("/api/jobs").status_code == 403
    setup = app_client.post("/api/auth/totp/setup", json={"password": "newcomer passphrase 2026"})
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    assert setup.json()["qr_svg"].startswith("<svg")
    assert app_client.post("/api/auth/totp/enable", json={"code": "123"}).status_code == 400
    assert app_client.post("/api/auth/totp/enable", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    assert app_client.get("/api/auth/me").json()["mfa"] is True
    assert app_client.get("/api/jobs").status_code == 200

    app_client.post("/api/auth/logout")
    app_client.headers.pop("X-CSRF-Token", None)
    no_code = app_client.post("/api/auth/login", json={"username": "newcomer", "password": "newcomer passphrase 2026"})
    assert no_code.status_code == 401 and "6-digit" in no_code.json()["detail"]
    sign_in(app_client, "newcomer", "newcomer passphrase 2026", secret=secret)
    assert app_client.get("/api/auth/me").json()["totp_enabled"] is True


def test_totp_codes_are_single_use(app_client: TestClient) -> None:
    code = next_code(ADMIN, ADMIN_TOTP_SECRET)
    body = {"username": ADMIN, "password": ADMIN_PASSWORD, "totp_code": code}
    assert app_client.post("/api/auth/login", json=body).status_code == 200
    assert app_client.post("/api/auth/login", json=body).status_code == 401


def test_password_change_revokes_other_sessions(admin: TestClient, env) -> None:
    from hal.api.app import create_app

    with TestClient(create_app(), base_url="http://testserver") as other:
        sign_in(other)
        assert other.get("/api/auth/me").status_code == 200
        r = admin.post("/api/auth/password", json={"current_password": ADMIN_PASSWORD,
                                                   "new_password": "another long passphrase 2026"})
        assert r.status_code == 200, r.text
        assert other.get("/api/auth/me").status_code == 401
    assert admin.get("/api/auth/me").status_code == 200


def test_security_headers(app_client: TestClient) -> None:
    for path in ("/", "/api/health"):
        r = app_client.get(path)
        csp = r.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp
        assert r.headers["x-content-type-options"] == "nosniff"
    assert app_client.get("/api/health").headers["cache-control"].startswith("no-store")


def test_static_files_cannot_escape_web_root(app_client: TestClient) -> None:
    for path in ("/assets/../../backend/hal/config.py", "/%2e%2e/%2e%2e/etc/passwd", "/assets/%2e%2e/%2e%2e/%2e%2e/etc/passwd"):
        r = app_client.get(path)
        assert "root:" not in r.text and "def load_settings" not in r.text
