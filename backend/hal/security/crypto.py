"""Encryption of stored secrets (provider API keys, TOTP seeds).

Secrets are encrypted with Fernet (AES-128-CBC + HMAC-SHA256) under a master
key that lives outside the database: a Docker secret file readable only by
the API and worker containers. A database dump alone does not reveal any
credential. The key file may hold several keys, one per line; the first one
encrypts, all of them decrypt, which allows key rotation.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from ..config import get_settings


class MasterKeyError(RuntimeError):
    pass


def generate_key() -> str:
    return Fernet.generate_key().decode("ascii")


@lru_cache(maxsize=1)
def _fernet() -> MultiFernet:
    path: Path = get_settings().master_key_file
    try:
        raw = path.read_text(encoding="ascii")
    except FileNotFoundError as exc:
        raise MasterKeyError(f"master key file not found: {path}") from exc
    except PermissionError as exc:
        raise MasterKeyError(f"master key file not readable: {path}") from exc
    keys = [line.strip() for line in raw.splitlines() if line.strip() and not line.startswith("#")]
    if not keys:
        raise MasterKeyError("master key file is empty")
    try:
        return MultiFernet([Fernet(k.encode("ascii")) for k in keys])
    except (ValueError, TypeError) as exc:
        raise MasterKeyError("master key file contains an invalid key") from exc


def master_key_available() -> bool:
    try:
        _fernet()
        return True
    except MasterKeyError:
        return False


def reset_key_cache() -> None:
    _fernet.cache_clear()


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise MasterKeyError("stored secret cannot be decrypted with the current master key") from exc


def secret_hint(value: str) -> str:
    """Last four characters only, for recognising which key is stored."""
    value = value.strip()
    return f"…{value[-4:]}" if len(value) >= 8 else "set"


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
