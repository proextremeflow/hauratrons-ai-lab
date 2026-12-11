"""Authorization acceptance tests (docs/security/AUTH_ACCEPTANCE_TESTS.md).

They prove that unauthenticated requests, public portal customers, unauthorized
collaborators and viewers cannot reach privileged endpoints, that sensitive
operations need step-up, and that network identity alone grants nothing.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from .conftest import ADMIN, ADMIN_TOTP_SECRET, create_user, next_code, sign_in
from .softauthn import SoftAuthenticator

COLLAB, COLLAB_PW, COLLAB_TOTP = "collab", "collaborator passphrase 2026", "KRUGS4ZANFZSAYJAONSWG4TFOQQQ===="
VIEWER, VIEWER_PW, VIEWER_TOTP = "viewer", "viewer passphrase 2026 ok", "MFRGGZDFMZTWQ2LKNNWG23TPOBYXE==="
FILL = {"model:path": "m", "decision": "approve", "owner": "o", "repo": "r"}


def _api_routes(app) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    def walk(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                if r.path.startswith("/api/"):
                    out.extend((m, r.path) for m in r.methods)
            elif hasattr(r, "original_router"):
                walk(r.original_router.routes)
            elif hasattr(r, "routes"):
                walk(r.routes)

    walk(app.routes)
    return sorted(set(out))


def _url(path: str) -> str:
    return re.sub(r"\{([^}]+)\}", lambda m: FILL.get(m.group(1), "1"), path)


def _call(client: TestClient, method: str, path: str, **kw):
    return client.request(method, _url(path), json={} if method != "GET" else None, **kw)


@pytest.fixture()
def routes(app_client: TestClient) -> list[tuple[str, str]]:
    return _api_routes(app_client.app)


def _privileged(role: str) -> list[tuple[str, str]]:
    from hal.security import rbac

    return [k for k, perm in rbac.ROUTE_POLICY.items()
            if perm is not rbac.Perm.PUBLIC and not rbac.role_allows(role, perm) and k[0] != "HEAD"]


# --- policy coverage --------------------------------------------------------


def test_every_api_route_has_an_explicit_policy(routes) -> None:
    from hal.security import rbac

    missing = [r for r in routes if r not in rbac.ROUTE_POLICY and r != ("GET", "/api/health")]
    assert not missing, f"routes without an RBAC policy entry: {missing}"
    stale = [k for k in rbac.ROUTE_POLICY if k not in routes and k != ("GET", "/api/health")]
    assert not stale, f"policy entries for routes that do not exist: {stale}"


def test_unknown_route_is_denied_by_default() -> None:
    from hal.security import rbac

    d = rbac.decide(method="POST", path="/api/new-thing", role="owner", mfa_done=True, has_factor=True, step_up_fresh=True)
    assert not d.allowed and d.status == 403


def test_only_known_roles_have_permissions() -> None:
    from hal.security import rbac

    assert set(rbac.ROLE_PERMS) == {"owner", "collaborator", "viewer"}
    assert rbac.ROLE_PERMS["viewer"] < rbac.ROLE_PERMS["collaborator"] < rbac.ROLE_PERMS["owner"]
    for role in ("customer", "admin", "", "OWNER"):
        assert not rbac.role_allows(role, rbac.Perm.SELF_ENROLL)


# --- unauthenticated ----------------------------------------------------------


def test_unauthenticated_requests_reach_nothing_privileged(app_client: TestClient, routes) -> None:
    from hal.security import rbac

    for method, path in routes:
        if rbac.rule_for(method, path) is rbac.Perm.PUBLIC:
            continue
        r = _call(app_client, method, path)
        assert r.status_code == 401, (method, path, r.status_code)


def test_there_is_no_public_registration(app_client: TestClient) -> None:
    for path in ("/api/auth/register", "/api/auth/signup", "/api/users/register"):
        assert app_client.post(path, json={"username": "x", "password": "y" * 20}).status_code in (404, 405)
    assert app_client.post("/api/users", json={"username": "intruder", "role": "owner"}).status_code == 401


# --- public portal customers ----------------------------------------------------


def test_public_portal_credentials_are_meaningless_here(app_client: TestClient, routes) -> None:
    """A customer of the public portal has no account in the lab's separate database. Whatever
    the portal issues (its session cookie, a bearer token) must not open anything here."""
    from hal.security import rbac

    portal = {"Authorization": "Bearer portal-customer-token", "Cookie": "__Host-hauratrons_portal=customer-session"}
    for method, path in routes:
        if rbac.rule_for(method, path) is rbac.Perm.PUBLIC:
            continue
        assert _call(app_client, method, path, headers=portal).status_code == 401, (method, path)


def test_customer_role_smuggled_into_the_database_is_denied_everywhere(app_client: TestClient, routes) -> None:
    from hal.security import rbac

    create_user("customer1", "customer passphrase 2026", "customer", totp_secret=COLLAB_TOTP)
    sign_in(app_client, "customer1", "customer passphrase 2026", secret=COLLAB_TOTP)
    for method, path in routes:
        if rbac.rule_for(method, path) is rbac.Perm.PUBLIC:
            continue
        r = _call(app_client, method, path)
        assert r.status_code == 403, (method, path, r.status_code)


# --- collaborators and viewers ---------------------------------------------------


@pytest.mark.parametrize("role,user,pw,secret", [("collaborator", COLLAB, COLLAB_PW, COLLAB_TOTP),
                                                 ("viewer", VIEWER, VIEWER_PW, VIEWER_TOTP)])
def test_role_cannot_reach_privileged_endpoints(app_client: TestClient, role, user, pw, secret) -> None:
    create_user(user, pw, role, totp_secret=secret)
    sign_in(app_client, user, pw, secret=secret)
    denied = _privileged(role)
    assert denied, "expected privileged routes for this role"
    for method, path in denied:
        r = _call(app_client, method, path)
        assert r.status_code == 403, (role, method, path, r.status_code)
        assert "role" in r.json()["detail"].lower()


def test_collaborator_can_do_its_own_work(app_client: TestClient) -> None:
    create_user(COLLAB, COLLAB_PW, "collaborator", totp_secret=COLLAB_TOTP)
    sign_in(app_client, COLLAB, COLLAB_PW, secret=COLLAB_TOTP)
    for path in ("/api/overview", "/api/projects", "/api/jobs", "/api/knowledge", "/api/agents", "/api/approvals"):
        assert app_client.get(path).status_code == 200, path
    r = app_client.post("/api/projects", json={"name": "Demo", "slug": "demo", "kind": "python"})
    assert r.status_code == 200, r.text


def test_collaborator_cannot_escalate(app_client: TestClient) -> None:
    create_user(COLLAB, COLLAB_PW, "collaborator", totp_secret=COLLAB_TOTP)
    sign_in(app_client, COLLAB, COLLAB_PW, secret=COLLAB_TOTP)
    assert app_client.post("/api/users", json={"username": "evil", "role": "owner"}).status_code == 403
    assert app_client.put("/api/users/2", json={"role": "owner"}).status_code == 403
    assert app_client.get("/api/security/audit").status_code == 403
    assert app_client.post("/api/approvals/1/approve", json={}).status_code == 403
    assert app_client.put("/api/finance/settings", json={}).status_code == 403
    assert app_client.post("/api/providers", json={}).status_code == 403
    assert app_client.get("/api/auth/me").json()["role"] == "collaborator"


def test_denials_are_audited(admin: TestClient, env) -> None:
    from hal.api.app import create_app

    create_user(COLLAB, COLLAB_PW, "collaborator", totp_secret=COLLAB_TOTP)
    with TestClient(create_app(), base_url="http://testserver") as other:
        sign_in(other, COLLAB, COLLAB_PW, secret=COLLAB_TOTP)
        other.get("/api/providers")
    events = admin.get("/api/security/audit").json()
    assert any(e["action"] == "access_denied" and e["actor"] == COLLAB and "providers" in e["target"] for e in events)


# --- MFA and step-up -------------------------------------------------------------


def _expire_step_up(username: str) -> None:
    from hal.db import session_scope, utcnow
    from hal.models import AuthSession, User

    with session_scope() as db:
        uid = db.query(User).filter(User.username == username).one().id
        for s in db.query(AuthSession).filter(AuthSession.user_id == uid):
            s.stepped_up_at = utcnow() - timedelta(hours=1)


SENSITIVE = [("PUT", "/api/finance/settings"), ("POST", "/api/providers"), ("POST", "/api/approvals/{approval_id}/{decision}"),
             ("PUT", "/api/agents/{key}"), ("POST", "/api/devices"), ("POST", "/api/users"),
             ("POST", "/api/jobs/{job_id}/budget")]


def test_sensitive_operations_need_recent_step_up(admin: TestClient) -> None:
    _expire_step_up(ADMIN)
    for method, path in SENSITIVE:
        r = _call(admin, method, path)
        assert r.status_code == 403 and r.headers.get("x-hal-step-up") == "required", (method, path, r.status_code)
    # ordinary owner reads keep working without step-up
    assert admin.get("/api/overview").status_code == 200
    assert admin.post("/api/auth/step-up", json={"code": "000000"}).status_code == 400
    assert admin.post("/api/auth/step-up", json={"code": next_code(ADMIN, ADMIN_TOTP_SECRET)}).status_code == 200
    for method, path in SENSITIVE:
        r = _call(admin, method, path)
        assert r.headers.get("x-hal-step-up") is None and r.status_code != 401, (method, path, r.status_code)


def test_step_up_code_cannot_be_replayed(admin: TestClient) -> None:
    code = next_code(ADMIN, ADMIN_TOTP_SECRET)
    assert admin.post("/api/auth/step-up", json={"code": code}).status_code == 200
    assert admin.post("/api/auth/step-up", json={"code": code}).status_code == 400


def test_owner_without_second_factor_gets_nothing_privileged(app_client: TestClient) -> None:
    create_user("owner2", "second owner passphrase", "owner")
    sign_in(app_client, "owner2", "second owner passphrase")
    for method, path in _privileged("viewer") + [("GET", "/api/overview")]:
        r = _call(app_client, method, path)
        assert r.status_code == 403, (method, path, r.status_code)
    assert app_client.get("/api/auth/me").json()["enrolment_required"] is True


def test_disabled_user_loses_access_immediately(admin: TestClient, env) -> None:
    from hal.api.app import create_app

    create_user(COLLAB, COLLAB_PW, "collaborator", totp_secret=COLLAB_TOTP)
    with TestClient(create_app(), base_url="http://testserver") as other:
        sign_in(other, COLLAB, COLLAB_PW, secret=COLLAB_TOTP)
        uid = next(u["id"] for u in admin.get("/api/users").json() if u["username"] == COLLAB)
        assert admin.put(f"/api/users/{uid}", json={"disabled": True}).status_code == 200
        assert other.get("/api/jobs").status_code == 401
        r = other.post("/api/auth/login", json={"username": COLLAB, "password": COLLAB_PW,
                                                "totp_code": next_code(COLLAB, COLLAB_TOTP)})
        assert r.status_code == 401


def test_last_owner_cannot_be_demoted(admin: TestClient) -> None:
    me = next(u for u in admin.get("/api/users").json() if u["username"] == ADMIN)
    assert admin.put(f"/api/users/{me['id']}", json={"role": "viewer"}).status_code == 400


def test_owner_invites_collaborator_who_must_enrol(admin: TestClient, env) -> None:
    from hal.api.app import create_app

    r = admin.post("/api/users", json={"username": "artist", "role": "collaborator"})
    assert r.status_code == 200, r.text
    initial = r.json()["initial_password"]
    with TestClient(create_app(), base_url="http://testserver") as other:
        sign_in(other, "artist", initial)
        assert other.get("/api/auth/me").json()["enrolment_required"] is True
        assert other.get("/api/projects").status_code == 403


# --- tailnet identity ------------------------------------------------------------


def test_network_membership_alone_is_not_enough(app_client: TestClient) -> None:
    """Even with the Tailscale identity header present, no session means no access."""
    r = app_client.get("/api/overview", headers={"Tailscale-User-Login": "owner@example.com"})
    assert r.status_code == 401


def test_bound_tailnet_identity_is_enforced(env, monkeypatch) -> None:
    from hal.api.app import create_app
    from hal.config import reset_settings_cache

    monkeypatch.setenv("HAL_REQUIRE_TAILNET_IDENTITY", "true")
    reset_settings_cache()
    with TestClient(create_app(), base_url="http://testserver") as c:
        create_user(COLLAB, COLLAB_PW, "collaborator", totp_secret=COLLAB_TOTP, tailnet_login="collab@example.com")
        body = {"username": COLLAB, "password": COLLAB_PW}
        # No header (request did not come through Tailscale Serve, or from a tagged device): refused.
        r = c.post("/api/auth/login", json={**body, "totp_code": next_code(COLLAB, COLLAB_TOTP)})
        assert r.status_code == 401
        # Someone else's tailnet device: refused.
        r = c.post("/api/auth/login", json={**body, "totp_code": next_code(COLLAB, COLLAB_TOTP)},
                   headers={"Tailscale-User-Login": "other@example.com"})
        assert r.status_code == 401
        good = {"Tailscale-User-Login": "collab@example.com", "Origin": "http://testserver"}
        r = c.post("/api/auth/login", json={**body, "totp_code": next_code(COLLAB, COLLAB_TOTP)}, headers=good)
        assert r.status_code == 200, r.text
        assert c.get("/api/jobs", headers=good).status_code == 200
        # The session cookie used from a different tailnet identity is refused.
        assert c.get("/api/jobs", headers={"Tailscale-User-Login": "other@example.com"}).status_code == 403
        assert c.get("/api/jobs").status_code == 403


# --- passkeys (WebAuthn via py_webauthn, driven by a test-double authenticator) ----


def _register(client: TestClient, auth: SoftAuthenticator):
    o = client.post("/api/auth/passkeys/register/options").json()
    assert o["publicKey"]["authenticatorSelection"]["userVerification"] == "required"
    return client.post("/api/auth/passkeys/register/verify",
                       json={"ceremony": o["ceremony"], "credential": auth.create(o["publicKey"]), "name": "Phone"})


def test_passkey_enrolment_sign_in_and_step_up(app_client: TestClient, env) -> None:
    from hal.api.app import create_app

    create_user("pk", "passkey user passphrase", "owner")
    sign_in(app_client, "pk", "passkey user passphrase")
    auth = SoftAuthenticator("testserver", "http://testserver")
    r = _register(app_client, auth)
    assert r.status_code == 200, r.text
    assert app_client.get("/api/auth/me").json()["mfa"] is True

    with TestClient(create_app(), base_url="http://testserver") as c:
        # password alone no longer opens a session
        r = c.post("/api/auth/login", json={"username": "pk", "password": "passkey user passphrase"})
        assert r.status_code == 401
        o = c.post("/api/auth/passkeys/login/options").json()
        r = c.post("/api/auth/passkeys/login/verify", json={"ceremony": o["ceremony"], "credential": auth.get(o["publicKey"])})
        assert r.status_code == 200, r.text
        c.headers.update({"X-CSRF-Token": r.json()["csrf_token"], "Origin": "http://testserver"})
        assert c.get("/api/overview").status_code == 200
        # replaying the same ceremony fails
        r2 = c.post("/api/auth/passkeys/login/verify", json={"ceremony": o["ceremony"], "credential": auth.get(o["publicKey"])})
        assert r2.status_code == 401

        _expire_step_up("pk")
        assert c.put("/api/finance/settings", json={}).headers.get("x-hal-step-up") == "required"
        o = c.post("/api/auth/step-up/passkey/options").json()
        r = c.post("/api/auth/step-up/passkey/verify", json={"ceremony": o["ceremony"], "credential": auth.get(o["publicKey"])})
        assert r.status_code == 200, r.text
        assert c.put("/api/finance/settings", json={}).headers.get("x-hal-step-up") is None


def test_passkey_without_user_verification_or_from_another_origin_is_refused(app_client: TestClient) -> None:
    create_user("pk2", "passkey user passphrase", "owner")
    sign_in(app_client, "pk2", "passkey user passphrase")
    no_uv = SoftAuthenticator("testserver", "http://testserver", user_verification=False)
    assert _register(app_client, no_uv).status_code == 400
    phished = SoftAuthenticator("testserver", "https://hauratrons-login.example")
    assert _register(app_client, phished).status_code == 400
    wrong_rp = SoftAuthenticator("evil.example", "http://testserver")
    assert _register(app_client, wrong_rp).status_code == 400


def test_adding_a_second_factor_needs_step_up(admin: TestClient) -> None:
    _expire_step_up(ADMIN)
    r = admin.post("/api/auth/passkeys/register/options")
    assert r.status_code == 403 and r.headers.get("x-hal-step-up") == "required"


# --- migration -------------------------------------------------------------------


def test_v1_database_is_migrated_and_old_sessions_end(env) -> None:
    import sqlite3

    from hal.db import init_db, reset_engine

    db_path = env / "data" / "hal.sqlite3"
    con = sqlite3.connect(db_path)
    con.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE, password_hash VARCHAR(255),
          totp_secret_enc TEXT, totp_enabled BOOLEAN, failed_attempts INTEGER, locked_until DATETIME,
          created_at DATETIME, last_login_at DATETIME, password_changed_at DATETIME);
        CREATE TABLE auth_sessions (id INTEGER PRIMARY KEY, token_hash VARCHAR(64) UNIQUE, user_id INTEGER,
          csrf_token VARCHAR(64), created_at DATETIME, last_seen_at DATETIME, expires_at DATETIME, ip VARCHAR(64),
          user_agent VARCHAR(255), revoked BOOLEAN);
        CREATE TABLE schema_version (version INTEGER NOT NULL);
        INSERT INTO schema_version VALUES (1);
        INSERT INTO users (id, username, password_hash, totp_enabled, failed_attempts, created_at, password_changed_at)
          VALUES (1, 'legacy', 'x', 0, 0, '2026-01-01', '2026-01-01');
        INSERT INTO auth_sessions (id, token_hash, user_id, csrf_token, created_at, last_seen_at, expires_at, ip, user_agent, revoked)
          VALUES (1, 'h', 1, 'c', '2026-01-01', '2026-01-01', '2099-01-01', '', '', 0);
    """)
    con.commit()
    con.close()
    reset_engine()
    init_db()
    con = sqlite3.connect(db_path)
    assert con.execute("SELECT role FROM users WHERE id = 1").fetchone()[0] == "owner"
    assert con.execute("SELECT revoked FROM auth_sessions WHERE id = 1").fetchone()[0] == 1
    assert con.execute("SELECT version FROM schema_version").fetchone()[0] == 2
    con.close()
