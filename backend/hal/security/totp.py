"""Time-based one-time passwords (RFC 6238) with replay protection."""

from __future__ import annotations

import io
import time

import pyotp
import segno

ISSUER = "Hauratrons AI Lab"
STEP = 30


def new_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(secret: str, username: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=ISSUER)


def qr_svg(uri: str) -> str:
    buf = io.BytesIO()
    segno.make(uri, error="m").save(buf, kind="svg", scale=5, border=2, xmldecl=False, svgns=True, dark="#1d2a26", light="#f3f4ee")
    return buf.getvalue().decode("utf-8")


def _clean(code: str) -> str | None:
    code = (code or "").strip().replace(" ", "")
    return code if code.isdigit() and len(code) == 6 else None


def match(secret: str, code: str, last_counter: int = 0, now: float | None = None) -> int | None:
    """Return the time step the code belongs to (current one, or one step either side),
    or None. A step at or below ``last_counter`` is refused, so a code works only once."""
    code = _clean(code)
    if code is None:
        return None
    totp = pyotp.TOTP(secret)
    current = int((now if now is not None else time.time()) // STEP)
    for counter in (current - 1, current, current + 1):
        if counter > last_counter and pyotp.utils.strings_equal(totp.generate_otp(counter), code):
            return counter
    return None


def verify(secret: str, code: str) -> bool:
    """Stateless check, used only where no account exists yet to record the step."""
    return match(secret, code) is not None
