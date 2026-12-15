"""Provider-independent adapter contract.

Each adapter talks to one vendor over its official HTTP API. Adapters never
log or return credentials, and they report token usage exactly as the vendor
returns it so that cost tracking does not depend on estimates.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import httpx

CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 240.0


class ProviderError(Exception):
    """A provider call failed.

    ``transient`` marks failures worth retrying (rate limits, overload,
    network errors). Authentication and validation errors are permanent.
    """

    def __init__(self, message: str, *, transient: bool = False, status: int | None = None):
        super().__init__(message)
        self.transient = transient
        self.status = status


@dataclass
class ChatRequest:
    system: str
    user: str
    model: str
    max_output_tokens: int = 4000
    temperature: float | None = None
    json_mode: bool = True


@dataclass
class ChatResult:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    response_id: str = ""
    stop_reason: str = ""


@dataclass
class TestResult:
    ok: bool
    message: str
    models: list[str] = field(default_factory=list)


@dataclass
class ProviderConfig:
    """Decrypted configuration handed to an adapter inside the worker or API process."""

    id: int
    kind: str
    name: str
    base_url: str
    secret: str | None
    default_model: str
    settings: dict[str, Any]


class Adapter:
    kind: str = ""
    default_base_url: str = ""
    needs_secret: bool = True
    supports_chat: bool = True

    def __init__(self, cfg: ProviderConfig, client: httpx.Client | None = None):
        self.cfg = cfg
        self.base_url = (cfg.base_url or self.default_base_url).rstrip("/")
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
            follow_redirects=False,
            headers={"User-Agent": "hauratrons-ai-lab/0.1"},
        )

    # -- helpers -----------------------------------------------------------

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            resp = self._client.request(method, url, **kwargs)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"{self.kind}: request timed out", transient=True) from exc
        except httpx.TransportError as exc:
            raise ProviderError(f"{self.kind}: network error ({type(exc).__name__})", transient=True) from exc
        if resp.status_code >= 400:
            raise ProviderError(
                f"{self.kind}: HTTP {resp.status_code}: {_error_text(resp)}",
                transient=resp.status_code in (408, 409, 425, 429, 500, 502, 503, 504, 529),
                status=resp.status_code,
            )
        return resp

    def _json(self, resp: httpx.Response) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(f"{self.kind}: response is not JSON") from exc
        if not isinstance(data, dict):
            raise ProviderError(f"{self.kind}: unexpected response shape")
        return data

    def _require_secret(self) -> str:
        if not self.cfg.secret:
            raise ProviderError(f"{self.kind}: no API key configured")
        return self.cfg.secret

    # -- contract ----------------------------------------------------------

    def test(self) -> TestResult:
        raise NotImplementedError

    def chat(self, req: ChatRequest) -> ChatResult:
        raise NotImplementedError

    def close(self) -> None:
        self._client.close()


def _error_text(resp: httpx.Response) -> str:
    """Short, credential-free error description from a vendor error body."""
    try:
        data = resp.json()
    except ValueError:
        return resp.text[:200].replace("\n", " ")
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("type") or err)[:300]
        if isinstance(err, str):
            return err[:300]
        if "message" in data:
            return str(data["message"])[:300]
    return str(data)[:300]


class Stopwatch:
    def __init__(self) -> None:
        self.start = time.monotonic()

    @property
    def ms(self) -> int:
        return int((time.monotonic() - self.start) * 1000)
