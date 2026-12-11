"""Runtime configuration, read once from environment variables.

Every setting has a safe production default. Development conveniences
(plain-HTTP cookies, an unisolated runner) must be switched on explicitly.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    exchange_dir: Path
    web_dir: Path
    master_key_file: Path
    cookie_secure: bool
    session_ttl_hours: int
    session_idle_minutes: int
    login_max_failures: int
    login_lockout_minutes: int
    allow_unisolated_runner: bool
    worker_poll_seconds: float
    runner_timeout_seconds: int
    public_origin: str
    step_up_minutes: int = 5
    require_tailnet_identity: bool = False
    tailnet_identity_header: str = "Tailscale-User-Login"
    trusted_hosts: list[str] = field(default_factory=list)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "hal.sqlite3"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def rp_id(self) -> str:
        """WebAuthn relying party id: the host name of the public origin."""
        from urllib.parse import urlsplit

        return urlsplit(self.public_origin).hostname or "localhost"

    @property
    def cookie_name(self) -> str:
        # The __Host- prefix forces Secure, Path=/ and no Domain attribute.
        return "__Host-hal_session" if self.cookie_secure else "hal_session"


def load_settings() -> Settings:
    base = Path(__file__).resolve().parent.parent.parent
    hosts = [h.strip() for h in os.environ.get("HAL_TRUSTED_HOSTS", "").split(",") if h.strip()]
    return Settings(
        data_dir=Path(os.environ.get("HAL_DATA_DIR", "/data")),
        exchange_dir=Path(os.environ.get("HAL_EXCHANGE_DIR", "/exchange")),
        web_dir=Path(os.environ.get("HAL_WEB_DIR", str(base / "web"))),
        master_key_file=Path(os.environ.get("HAL_MASTER_KEY_FILE", "/run/secrets/hal_master_key")),
        cookie_secure=_bool("HAL_COOKIE_SECURE", True),
        session_ttl_hours=_int("HAL_SESSION_TTL_HOURS", 12),
        session_idle_minutes=_int("HAL_SESSION_IDLE_MINUTES", 60),
        login_max_failures=_int("HAL_LOGIN_MAX_FAILURES", 5),
        login_lockout_minutes=_int("HAL_LOGIN_LOCKOUT_MINUTES", 15),
        allow_unisolated_runner=_bool("HAL_ALLOW_UNISOLATED_RUNNER", False),
        worker_poll_seconds=float(os.environ.get("HAL_WORKER_POLL_SECONDS", "2")),
        runner_timeout_seconds=_int("HAL_RUNNER_TIMEOUT_SECONDS", 180),
        public_origin=os.environ.get("HAL_PUBLIC_ORIGIN", "").rstrip("/"),
        step_up_minutes=_int("HAL_STEP_UP_MINUTES", 5),
        require_tailnet_identity=_bool("HAL_REQUIRE_TAILNET_IDENTITY", False),
        tailnet_identity_header=os.environ.get("HAL_TAILNET_IDENTITY_HEADER", "Tailscale-User-Login"),
        trusted_hosts=hosts,
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reset_settings_cache() -> None:
    """Used by tests after changing environment variables."""
    global _settings
    _settings = None
