#!/usr/bin/env bash
# Read-only inspection of the VPS before installing Hauratrons AI Lab.
# It changes nothing: no files outside deploy/, no containers, no services.
#
#   cd deploy && ./preflight.sh            # report on screen and in deploy/preflight-report.txt
#
# The report may contain addresses of this server. It is git-ignored; do not commit or publish it.

set -uo pipefail
cd "$(dirname "$0")" || exit 1

REPORT=preflight-report.txt
exec > >(tee "$REPORT") 2>&1

ok()   { printf '  [ok]   %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; WARNINGS=$((WARNINGS + 1)); }
fail() { printf '  [FAIL] %s\n' "$*"; FAILURES=$((FAILURES + 1)); }
section() { printf '\n== %s\n' "$*"; }
WARNINGS=0
FAILURES=0

if [[ -f .env ]]; then
  # shellcheck disable=SC1091
  set -a; source .env; set +a
fi
HAL_DOMAIN=${HAL_DOMAIN:-}
HAL_HOST_PORT=${HAL_HOST_PORT:-8095}
HAL_SUBNET=${HAL_SUBNET:-172.31.240.0/24}

section "System"
. /etc/os-release 2>/dev/null && echo "  OS: ${PRETTY_NAME:-unknown}"
echo "  Kernel: $(uname -r)   Arch: $(uname -m)   CPUs: $(nproc)"
free -h | sed 's/^/  /'
df -h / /var/lib/docker 2>/dev/null | sed 's/^/  /'
avail_kb=$(df -Pk /var/lib/docker 2>/dev/null | awk 'NR==2{print $4}')
[[ -z "$avail_kb" ]] && avail_kb=$(df -Pk / | awk 'NR==2{print $4}')
if (( avail_kb < 5*1024*1024 )); then warn "less than 5 GB free for Docker images and data"; else ok "disk space"; fi

section "Docker"
if ! command -v docker >/dev/null; then
  fail "docker is not installed"
else
  docker version --format '  Engine {{.Server.Version}}, API {{.Server.APIVersion}}' 2>/dev/null || fail "cannot talk to the Docker daemon (is this user in the docker group?)"
  if docker compose version >/dev/null 2>&1; then ok "$(docker compose version)"; else fail "docker compose plugin missing"; fi
  echo "  Running containers (left untouched by this installer):"
  docker ps --format '    {{.Names}}  |  {{.Image}}  |  {{.Status}}  |  {{.Ports}}' 2>/dev/null
  echo "  Compose projects:"
  docker compose ls 2>/dev/null | sed 's/^/    /'
  if docker ps -a --format '{{.Label "com.docker.compose.project"}}' 2>/dev/null | grep -qx 'hauratrons-ai-lab'; then
    warn "a hauratrons-ai-lab project already exists; install.sh will update it in place"
  fi
fi

section "Network ranges"
python3 - "$HAL_SUBNET" <<'PY' 2>/dev/null || warn "could not check subnet overlap (python3 missing?)"
import ipaddress, json, subprocess, sys
want = ipaddress.ip_network(sys.argv[1])
ids = subprocess.run(["docker", "network", "ls", "-q"], capture_output=True, text=True).stdout.split()
clash = []
for nid in ids:
    info = json.loads(subprocess.run(["docker", "network", "inspect", nid], capture_output=True, text=True).stdout or "[]")
    for net in info:
        for cfg in (net.get("IPAM") or {}).get("Config") or []:
            sub = cfg.get("Subnet")
            if sub and ipaddress.ip_network(sub, strict=False).overlaps(want) and net["Name"] != "hauratrons-ai-lab":
                clash.append(f"{net['Name']} {sub}")
routes = subprocess.run(["ip", "-4", "route"], capture_output=True, text=True).stdout.splitlines()
for r in routes:
    dst = r.split()[0]
    if dst != "default" and "/" in dst and ipaddress.ip_network(dst, strict=False).overlaps(want) and "hauratrons" not in r:
        clash.append(f"route {r}")
print(f"  [{'FAIL' if clash else 'ok'}]   HAL_SUBNET {want}" + (": overlaps " + "; ".join(clash) if clash else " is free"))
sys.exit(1 if clash else 0)
PY
[[ $? -eq 1 ]] && FAILURES=$((FAILURES + 1))

section "Ports"
listeners=$(ss -Hltn 2>/dev/null)
if grep -qE "[:.]${HAL_HOST_PORT}\b" <<<"$listeners"; then
  if docker ps --format '{{.Names}} {{.Ports}}' | grep -q "hauratrons-ai-lab.*:${HAL_HOST_PORT}->"; then ok "port ${HAL_HOST_PORT} is used by this stack already"
  else fail "port ${HAL_HOST_PORT} is already in use; choose another HAL_HOST_PORT"; fi
else
  ok "port ${HAL_HOST_PORT} is free on loopback"
fi
for p in 80 443; do
  if grep -qE "[:.]${p}\b" <<<"$listeners"; then ok "port ${p} has a listener (existing reverse proxy)"; else warn "nothing listens on port ${p}"; fi
done

section "Reverse proxy"
PROXY="unknown"
if systemctl is-active --quiet caddy 2>/dev/null; then
  PROXY="caddy-host"; ok "Caddy runs as a systemd service ($(caddy version 2>/dev/null | cut -d' ' -f1))"
  if [[ -r /etc/caddy/Caddyfile ]]; then
    echo "  Site addresses in /etc/caddy/Caddyfile:"
    grep -E '^[^#[:space:]].*\{\s*$' /etc/caddy/Caddyfile | sed 's/{\s*$//; s/^/    /'
    grep -nE '^\s*import\s' /etc/caddy/Caddyfile | sed 's/^/    import at line /'
  else
    echo "  /etc/caddy/Caddyfile is not readable without sudo (that is fine)."
  fi
elif docker ps --format '{{.Names}} {{.Image}}' | grep -qi caddy; then
  PROXY="caddy-container"
  name=$(docker ps --format '{{.Names}} {{.Image}}' | grep -i caddy | head -1 | cut -d' ' -f1)
  ok "Caddy runs in container ${name}"
  echo "  Its networks: $(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$name")"
  echo "  Use compose.proxy-network.yaml with HAL_PROXY_NETWORK set to one of these networks."
elif systemctl is-active --quiet nginx 2>/dev/null; then
  PROXY="nginx-host"; warn "nginx runs on the host; adapt the Caddy snippet (see docs/DEPLOYMENT.md)"
else
  warn "no reverse proxy detected; Midnight Protocol may be served differently, check manually"
fi
echo "  Detected: ${PROXY}"

section "Private control plane exposure (AI Lab must be tailnet-only)"
if command -v tailscale >/dev/null && tailscale status >/dev/null 2>&1; then
  if tailscale serve status --json 2>/dev/null | tr -d ' \n\t' | grep -q '"AllowFunnel":{[^}]*true'; then
    fail "Tailscale Funnel is active on this node. The AI Lab must never be published with Funnel."
  else ok "no Tailscale Funnel configuration on this node"; fi
  echo "  Serve configuration:"; tailscale serve status 2>/dev/null | sed 's/^/    /'
fi
for f in /etc/caddy/Caddyfile /etc/caddy/hauratrons-ai-lab.caddy; do
  if [[ -r "$f" ]] && grep -qE "127\.0\.0\.1:${HAL_HOST_PORT:-8095}|hauratrons-ai-lab\.caddy" "$f"; then
    warn "$f routes to the AI Lab: a public reverse-proxy route exists. Remove it only with the owner's approval (docs/security/DEPLOYMENT_TAILNET.md, migration)."
  fi
done

section "Private connectivity (home workstation)"
if command -v tailscale >/dev/null; then
  if tailscale status >/dev/null 2>&1; then ok "Tailscale is up; this node: $(tailscale ip -4 2>/dev/null | head -1)"
  else warn "Tailscale is installed but not connected"; fi
else
  warn "Tailscale is not installed; Ollama and ComfyUI on the home PC will not be reachable (cloud providers still work)"
fi

section "DNS"
if [[ -z "$HAL_DOMAIN" || "$HAL_DOMAIN" == "ailab.example.ts.net" ]]; then
  warn "HAL_DOMAIN is not set in deploy/.env yet"
elif [[ "$HAL_DOMAIN" == *.ts.net ]]; then
  ok "$HAL_DOMAIN is a tailnet name (MagicDNS); no public DNS record is needed or wanted"
else
  warn "$HAL_DOMAIN is not a *.ts.net name. A public DNS name for the AI Lab is not allowed by the architecture decision."
  resolved=$(getent ahosts "$HAL_DOMAIN" | awk '{print $1}' | sort -u | tr '\n' ' ')
  mine=$(hostname -I 2>/dev/null)
  if [[ -z "$resolved" ]]; then fail "$HAL_DOMAIN does not resolve; create an A/AAAA record to this VPS"
  else
    match=0; for a in $resolved; do [[ " $mine " == *" $a "* ]] && match=1; done
    if (( match )); then ok "$HAL_DOMAIN resolves to this server"; else warn "$HAL_DOMAIN resolves to $resolved, not to an address of this host (fine if behind a NAT/proxy)"; fi
  fi
fi

section "Result"
echo "  ${FAILURES} blocking problem(s), ${WARNINGS} warning(s). Nothing was changed."
echo "  Report saved to deploy/${REPORT} (git-ignored; it may contain server addresses)."
exit $(( FAILURES > 0 ))
