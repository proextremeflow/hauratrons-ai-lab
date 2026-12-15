"""Static checks on the deployment files: the AI Lab stays tailnet-only.

These guard the architecture decision (docs/security/ADR-0001-public-private-split.md):
no Funnel, no public reverse-proxy route, least-privilege Tailscale grants, and a
loopback-only port binding for the API container.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"


def load_hujson(text: str) -> dict:
    """Minimal HuJSON reader: drops // and /* */ comments outside strings and trailing commas."""
    out, i, in_str = [], 0, False
    while i < len(text):
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\":
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            i = text.find("\n", i)
            i = len(text) if i == -1 else i
            continue
        elif text.startswith("/*", i):
            i = text.index("*/", i) + 2
            continue
        else:
            out.append(c)
        i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def policy() -> dict:
    return load_hujson((DEPLOY / "tailscale" / "policy.hujson").read_text())


def test_policy_never_enables_funnel() -> None:
    p = policy()
    for entry in p.get("nodeAttrs", []):
        assert "funnel" not in entry.get("attr", []), entry


def test_policy_has_no_wildcards() -> None:
    p = policy()
    for g in p["grants"]:
        assert "*" not in g["src"] and "*" not in g["dst"], g
        assert "*" not in g.get("ip", []) and not any(x.endswith(":*") for x in g.get("ip", [])), g
    for r in p.get("ssh", []):
        assert "*" not in r["src"] and "*" not in r["dst"], r


def test_people_reach_the_ai_lab_only_over_https_and_owners_only_get_ssh() -> None:
    p = policy()
    to_lab = [g for g in p["grants"] if "tag:ailab" in g["dst"]]
    for g in to_lab:
        if g["src"] == ["group:ailab-owners"]:
            assert set(g["ip"]) <= {"tcp:443", "tcp:22"}, g
        else:
            assert g["ip"] == ["tcp:443"], g
    ssh = p.get("ssh", [])
    assert all(r["src"] == ["group:ailab-owners"] and r["action"] == "check" for r in ssh), ssh
    assert all("app" not in g for g in to_lab), "no app capabilities are granted to the AI Lab node"


def test_ai_lab_reaches_workstation_only_on_model_ports() -> None:
    p = policy()
    out = [g for g in p["grants"] if "tag:ailab" in g["src"]]
    assert out and all(set(g["ip"]) <= {"tcp:11434", "tcp:8188"} for g in out), out


def test_policy_tests_cover_collaborator_denials() -> None:
    p = policy()
    collab = [t for t in p["tests"] if t["src"].startswith("collaborator")]
    assert collab and "tag:ailab:22" in collab[0]["deny"] and "tag:ai-workstation:11434" in collab[0]["deny"]


def test_no_public_reverse_proxy_route_or_funnel_in_deploy_files() -> None:
    assert not (DEPLOY / "caddy").exists() or not any((DEPLOY / "caddy").iterdir())
    assert not (DEPLOY / "compose.proxy-network.yaml").exists()
    for f in DEPLOY.rglob("*"):
        if not f.is_file() or f.suffix in {".png"}:
            continue
        text = f.read_text(errors="ignore")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith("//"):
                continue
            assert not re.search(r"tailscale\s+funnel\s+(--bg|\d|on|http)", stripped), (f, line)
            assert "reverse_proxy" not in stripped, (f, line)


def test_api_port_is_bound_to_loopback_only() -> None:
    compose = (DEPLOY / "compose.yaml").read_text()
    ports = re.findall(r'^\s*-\s*"([^"]+:\d+)"\s*$', compose, flags=re.M)
    assert ports, "expected a published port for the api service"
    for p in ports:
        assert p.startswith("127.0.0.1:"), p
    assert 'HAL_REQUIRE_TAILNET_IDENTITY: "${HAL_REQUIRE_TAILNET_IDENTITY:-true}"' in compose


def test_install_script_refuses_public_routes() -> None:
    install = (DEPLOY / "install.sh").read_text()
    assert "--caddy-host) echo" in install and "exit 2" in install
    assert "AllowFunnel" in install and "funnel_active && die" in install
