"""Administrative command line (run inside the api container).

    hal-cli create-admin --username NAME        create the administrator (prompts for a password)
    hal-cli reset-password --username NAME      set a new password and end all sessions
    hal-cli disable-totp --username NAME        turn off two-factor sign-in (lost phone)
    hal-cli reset-factors --username NAME       remove TOTP and all passkeys, end sessions (lost devices)
    hal-cli create-user --username NAME --role {owner,collaborator,viewer} [--tailnet-login LOGIN]
    hal-cli set-role --username NAME --role ROLE
    hal-cli set-tailnet-login --username NAME --login LOGIN
                                                bind an account to its Tailscale login
    hal-cli generate-key                        print a new master key
    hal-cli runner-selftest                     run fixed probes through the real runner
    hal-cli provider-smoke --provider NAME --model MODEL
                                                one real, minimal call to a configured provider
    hal-cli backup                              consistent copy of the database into /data/backups

There is deliberately no web endpoint for creating the first administrator:
whoever reaches a fresh deployment first must not be able to claim it.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import string
import sys

from sqlalchemy import select

from .config import get_settings
from .db import init_db, session_scope, utcnow
from .models import AuthSession, Provider, User
from .security import crypto, passwords


def _read_password(username: str, generate: bool) -> str:
    if generate:
        alphabet = string.ascii_letters + string.digits + "-_.!@#%"
        pw = "".join(secrets.choice(alphabet) for _ in range(24))
        print(f"Generated password (shown once, store it in your password manager): {pw}")
        return pw
    while True:
        pw = getpass.getpass("New password: ")
        problems = passwords.password_problems(pw, username)
        if problems:
            print(" ".join(problems))
            continue
        if getpass.getpass("Repeat password: ") != pw:
            print("The passwords do not match.")
            continue
        return pw


def create_admin(username: str, generate: bool) -> int:
    return create_user(username, "owner", generate)


def create_user(username: str, role: str, generate: bool, tailnet_login: str = "") -> int:
    from .security import rbac

    if role not in rbac.ROLES:
        print(f"Role must be one of: {', '.join(rbac.ROLES)}")
        return 1
    init_db()
    with session_scope() as db:
        if db.scalar(select(User).where(User.username == username)):
            print(f"User {username} already exists. Use reset-password instead.")
            return 1
    pw = _read_password(username, generate)
    with session_scope() as db:
        db.add(User(username=username, password_hash=passwords.hash_password(pw), role=role,
                    tailnet_login=tailnet_login.strip().lower()))
        from . import audit

        audit.record(db, "cli", "user_create", target=username, details={"role": role})
    print(f"User {username} ({role}) created. The first sign-in only allows enrolling a passkey or an "
          "authenticator app; everything else unlocks after that.")
    return 0


def _update_user(username: str, action: str, **fields) -> int:
    init_db()
    with session_scope() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            print(f"No user {username}.")
            return 1
        for k, v in fields.items():
            setattr(user, k, v)
        for s in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id)):
            s.revoked = True
        from . import audit

        audit.record(db, "cli", action, target=username, details={k: (v if k == "role" else True) for k, v in fields.items()})
    print("Done; the user's sessions were ended.")
    return 0


def reset_factors(username: str) -> int:
    init_db()
    from sqlalchemy import delete

    from .models import WebAuthnCredential

    with session_scope() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            print(f"No user {username}.")
            return 1
        db.execute(delete(WebAuthnCredential).where(WebAuthnCredential.user_id == user.id))
    return _update_user(username, "factors_reset", totp_enabled=False, totp_secret_enc=None)


def reset_password(username: str, generate: bool) -> int:
    init_db()
    with session_scope() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            print(f"No user {username}.")
            return 1
    pw = _read_password(username, generate)
    with session_scope() as db:
        user = db.scalar(select(User).where(User.username == username))
        assert user is not None
        user.password_hash = passwords.hash_password(pw)
        user.password_changed_at = utcnow()
        user.failed_attempts = 0
        user.locked_until = None
        for s in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id)):
            s.revoked = True
        from . import audit

        audit.record(db, "cli", "password_reset", target=username)
    print("Password changed; all sessions ended.")
    return 0


def disable_totp(username: str) -> int:
    init_db()
    with session_scope() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            print(f"No user {username}.")
            return 1
        user.totp_enabled = False
        user.totp_secret_enc = None
        from . import audit

        audit.record(db, "cli", "totp_disable", target=username)
    print("Two-factor sign-in turned off. Turn it on again after signing in.")
    return 0


def runner_selftest() -> int:
    """Submit fixed probes through the real exchange and runner; exit 0 only if all expectations hold."""
    from . import runner_client

    ok, reason, hb = runner_client.readiness()
    print(f"runner readiness: {ok} - {reason}")
    print("isolation:", json.dumps((hb or {}).get("isolation", {}), indent=1))
    if not ok:
        return 2
    sample = [
        {"path": "calc/__init__.py", "content": "def add(a, b):\n    return a + b\n"},
        {"path": "tests/test_calc.py", "content": "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"},
    ]
    failing = [sample[0], {"path": "tests/test_calc.py", "content": "from calc import add\n\n\ndef test_add():\n    assert add(2, 2) == 5\n"}]
    probes = [
        ("python-test", sample, "passed"),
        ("python-test", failing, "failed"),
        ("selftest-network", sample, "passed"),  # passes only when the network is blocked
        ("python-build", sample, "passed"),
    ]
    if not os.access(get_settings().exchange_dir / "inbox", os.W_OK):
        print("The exchange volume is read-only here. Run this in the worker container: "
              "docker compose exec worker hal-cli runner-selftest")
        return 2
    all_ok = True
    for profile, files, expected in probes:
        exec_id = runner_client.submit(files, profile, 60)
        res = runner_client.wait(exec_id, 60)
        status = res.data.get("status")
        good = status == expected and (profile != "python-build" or "package.zip" in res.outputs)
        all_ok &= good
        print(f"[{'OK' if good else 'FAIL'}] {profile}: expected {expected}, got {status}; "
              f"stdout: {res.data.get('stdout', '').strip()[:160]!r}")
    print("RUNNER SELFTEST PASSED" if all_ok else "RUNNER SELFTEST FAILED")
    return 0 if all_ok else 1


def provider_smoke(name: str, model: str) -> int:
    """One real call with a tiny prompt; prints tokens and latency. Costs a fraction of a cent on paid APIs."""
    from .providers.base import ChatRequest, ProviderError
    from .providers.registry import build_adapter

    init_db()
    with session_scope() as db:
        prov = db.scalar(select(Provider).where(Provider.name == name))
        if prov is None:
            print(f"No provider named {name}.")
            return 1
        adapter = build_adapter(prov)
    try:
        res = adapter.chat(ChatRequest(system="You are a connectivity check.", user='Reply with {"status": "ok"}',
                                       model=model, max_output_tokens=64, json_mode=True))
    except ProviderError as exc:
        print(f"FAILED: {exc}")
        return 1
    finally:
        adapter.close()
    print(f"OK: model={res.model} latency={res.latency_ms}ms tokens in/out={res.input_tokens}/{res.output_tokens}")
    print(f"reply: {res.text[:200]}")
    return 0


def backup(keep: int) -> int:
    """Write a consistent SQLite snapshot (online backup API) and keep the newest `keep` copies."""
    import sqlite3

    from .config import get_settings

    s = get_settings()
    dest_dir = s.data_dir / "backups"
    dest_dir.mkdir(mode=0o700, exist_ok=True)
    dest = dest_dir / f"hal-{utcnow().strftime('%Y%m%d-%H%M%S')}.sqlite3"
    src = sqlite3.connect(f"file:{s.db_path}?mode=ro", uri=True)
    try:
        out = sqlite3.connect(dest)
        with out:
            src.backup(out)
        out.close()
    finally:
        src.close()
    dest.chmod(0o600)
    old = sorted(dest_dir.glob("hal-*.sqlite3"))[:-keep] if keep > 0 else []
    for f in old:
        f.unlink()
    print(dest)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hal-cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("create-admin", "reset-password"):
        sp = sub.add_parser(cmd)
        sp.add_argument("--username", required=True)
        sp.add_argument("--generate", action="store_true", help="generate a strong random password")
    sp = sub.add_parser("disable-totp")
    sp.add_argument("--username", required=True)
    sp = sub.add_parser("reset-factors")
    sp.add_argument("--username", required=True)
    sp = sub.add_parser("create-user")
    sp.add_argument("--username", required=True)
    sp.add_argument("--role", required=True, choices=["owner", "collaborator", "viewer"])
    sp.add_argument("--tailnet-login", default="")
    sp.add_argument("--generate", action="store_true", help="generate a strong random password")
    sp = sub.add_parser("set-role")
    sp.add_argument("--username", required=True)
    sp.add_argument("--role", required=True, choices=["owner", "collaborator", "viewer"])
    sp = sub.add_parser("set-tailnet-login")
    sp.add_argument("--username", required=True)
    sp.add_argument("--login", required=True)
    sub.add_parser("generate-key")
    sub.add_parser("runner-selftest")
    sp = sub.add_parser("provider-smoke")
    sp.add_argument("--provider", required=True)
    sp.add_argument("--model", required=True)
    sp = sub.add_parser("backup")
    sp.add_argument("--keep", type=int, default=14, help="number of snapshots to keep in /data/backups")
    args = ap.parse_args(argv)
    if args.cmd == "create-admin":
        return create_admin(args.username, args.generate)
    if args.cmd == "reset-password":
        return reset_password(args.username, args.generate)
    if args.cmd == "disable-totp":
        return disable_totp(args.username)
    if args.cmd == "reset-factors":
        return reset_factors(args.username)
    if args.cmd == "create-user":
        return create_user(args.username, args.role, args.generate, args.tailnet_login)
    if args.cmd == "set-role":
        return _update_user(args.username, "role_change", role=args.role)
    if args.cmd == "set-tailnet-login":
        return _update_user(args.username, "tailnet_login_set", tailnet_login=args.login.strip().lower())
    if args.cmd == "generate-key":
        print(crypto.generate_key())
        return 0
    if args.cmd == "runner-selftest":
        return runner_selftest()
    if args.cmd == "provider-smoke":
        return provider_smoke(args.provider, args.model)
    if args.cmd == "backup":
        return backup(args.keep)
    return 2


if __name__ == "__main__":
    sys.exit(main())
