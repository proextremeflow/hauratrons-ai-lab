"""Building adapters from stored provider records, and URL policy checks."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from ..models import Provider
from ..security import crypto
from .adapters import ADAPTERS, PROVIDER_KINDS
from .base import Adapter, ProviderConfig, ProviderError

_PRIVATE_NETS = [
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8", "fd00::/8", "::1/128")
]


def _is_private(addr: str) -> bool:
    ip = ipaddress.ip_address(addr)
    return any(ip in net for net in _PRIVATE_NETS)


def check_url(kind: str, url: str, *, resolve: bool = True) -> str:
    """Validate a provider base URL; returns the normalised URL or raises ValueError.

    Private-only providers (Ollama, ComfyUI) must resolve exclusively to private
    addresses such as a Tailscale (100.64.0.0/10) or WireGuard address, so a raw
    endpoint is never used across the public internet.
    """
    url = url.strip().rstrip("/")
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Use an http:// or https:// URL with a host name.")
    if parsed.username or parsed.password:
        raise ValueError("Do not put credentials in the URL; store them as the secret instead.")
    info = PROVIDER_KINDS.get(kind, {})
    if info.get("private_only"):
        host = parsed.hostname
        try:
            addrs = [host] if _literal_ip(host) else ([ai[4][0] for ai in socket.getaddrinfo(host, None)] if resolve else [])
        except socket.gaierror as exc:
            raise ValueError(f"Host name {host} does not resolve from the server.") from exc
        public = [a for a in addrs if not _is_private(a)]
        if public:
            raise ValueError(
                f"{info['label']} must be reached over the private network (Tailscale/WireGuard). "
                f"{host} resolves to a public address."
            )
    elif parsed.scheme != "https":
        raise ValueError("Cloud providers must use https.")
    return url


def _literal_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def provider_config(p: Provider) -> ProviderConfig:
    secret = crypto.decrypt(p.secret_enc) if p.secret_enc else None
    return ProviderConfig(
        id=p.id,
        kind=p.kind,
        name=p.name,
        base_url=p.base_url,
        secret=secret,
        default_model=p.default_model,
        settings=dict(p.settings or {}),
    )


def build_adapter(p: Provider) -> Adapter:
    cls = ADAPTERS.get(p.kind)
    if cls is None:
        raise ProviderError(f"provider kind {p.kind!r} has no model adapter")
    cfg = provider_config(p)
    if cls.needs_secret and not cfg.secret:
        raise ProviderError(f"{p.name}: no API key stored")
    if PROVIDER_KINDS.get(p.kind, {}).get("private_only") and cfg.base_url:
        check_url(p.kind, cfg.base_url)  # re-check at call time (DNS may have changed)
    return cls(cfg)
