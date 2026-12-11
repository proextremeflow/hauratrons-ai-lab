"""Database engine and session handling (SQLite in WAL mode).

The API and the worker are separate processes that share one SQLite file on
a local Docker volume. WAL mode lets readers proceed while one writer commits;
``busy_timeout`` makes a writer wait instead of failing immediately.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def utcnow() -> datetime:
    """Naive UTC timestamp. SQLite has no time zone type, so all stored times are UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _on_connect(dbapi_conn, _record) -> None:  # pragma: no cover - exercised implicitly
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=10000")
    cur.close()


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        settings = get_settings()
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            f"sqlite:///{settings.db_path}",
            connect_args={"check_same_thread": False, "timeout": 10},
            pool_pre_ping=True,
        )
        event.listen(_engine, "connect", _on_connect)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def reset_engine() -> None:
    """Dispose the engine (tests switch data directories between runs)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def init_db() -> None:
    from . import models  # noqa: F401  (registers tables)
    from .models import Base

    engine = get_engine()
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)"))
        row = conn.execute(text("SELECT version FROM schema_version")).first()
        if row is None:
            conn.execute(text("INSERT INTO schema_version (version) VALUES (1)"))
            row = (1,)
        if row[0] < 2:
            _migrate_to_2(conn)
            conn.execute(text("UPDATE schema_version SET version = 2"))


# Columns added in schema version 2 (RBAC, MFA enforcement, step-up, tailnet identity binding).
_V2_COLUMNS = {
    "users": [
        ("role", "VARCHAR(16) NOT NULL DEFAULT 'viewer'"),
        ("disabled", "BOOLEAN NOT NULL DEFAULT 0"),
        ("totp_last_counter", "INTEGER NOT NULL DEFAULT 0"),
        ("tailnet_login", "VARCHAR(255) NOT NULL DEFAULT ''"),
    ],
    "auth_sessions": [
        ("mfa_at", "DATETIME"),
        ("stepped_up_at", "DATETIME"),
        ("amr", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ],
}


def _migrate_to_2(conn) -> None:
    """Add the v2 columns to a database created by version 1, then promote existing users.

    Version 1 had exactly one kind of account, the administrator, so every user that existed
    before this migration becomes an owner. All v1 sessions are ended so that nobody keeps a
    session that never passed the new MFA rules.
    """
    added_users_role = False
    for table, columns in _V2_COLUMNS.items():
        existing = {r[1] for r in conn.execute(text(f"PRAGMA table_info({table})"))}
        for name, ddl in columns:
            if name not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                if table == "users" and name == "role":
                    added_users_role = True
    if added_users_role:
        conn.execute(text("UPDATE users SET role = 'owner'"))
        conn.execute(text("UPDATE auth_sessions SET revoked = 1"))


@contextmanager
def session_scope() -> Iterator[Session]:
    get_engine()
    assert _SessionLocal is not None
    session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    with session_scope() as session:
        yield session
