#!/usr/bin/env bash
# Install or update Hauratrons AI Lab on the VPS as its own Docker Compose project.
#
#   cd deploy
#   cp .env.example .env && nano .env        # set HAL_DOMAIN to the node's tailnet name (*.ts.net)
#   ./preflight.sh                           # read-only checks
#   ./install.sh                             # build, start, self-test
#   ./install.sh --tailscale-serve           # publish on the tailnet only (tailscale serve, HTTPS 443)
#
# The AI Lab is a private control plane: it is reachable only on the tailnet through Tailscale
# Serve. There is deliberately no option for a public reverse-proxy route, and this script refuses
# to continue if Tailscale Funnel is active on this node (docs/security/DEPLOYMENT_TAILNET.md).
# What it touches: only the hauratrons-ai-lab Compose project, its images, volumes and network,
# deploy/secrets/ and, with --tailscale-serve, this node's Serve configuration for port 443.
# It never restarts other containers and never edits the host Caddyfile.

set -euo pipefail
cd "$(dirname "$0")"

TS_SERVE=0
for arg in "$@"; do
  case "$arg" in
    --tailscale-serve) TS_SERVE=1 ;;
    --caddy-host) echo "--caddy-host was removed: the AI Lab must not have a public reverse-proxy route." >&2; exit 2 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

say() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[[ -f .env ]] || die "deploy/.env is missing. Copy .env.example to .env and set HAL_DOMAIN."
set -a; source .env; set +a
[[ -n "${HAL_DOMAIN:-}" && "${HAL_DOMAIN}" != "ailab.example.ts.net" ]] || die "Set HAL_DOMAIN in deploy/.env."
HAL_HOST_PORT=${HAL_HOST_PORT:-8095}
SECRETS_DIR=${HAL_SECRETS_DIR:-./secrets}
COMPOSE=(docker compose --env-file .env -f compose.yaml)
[[ -z "${HAL_PROXY_NETWORK:-}" ]] || die "HAL_PROXY_NETWORK is no longer supported: no reverse-proxy container may reach the AI Lab."

say "Preflight"
./preflight.sh >/dev/null || die "preflight.sh reported a blocking problem. Run ./preflight.sh to see it."
echo "ok"

say "Building images (this project only)"
"${COMPOSE[@]}" build --pull

say "Master key for secret encryption"
mkdir -p "$SECRETS_DIR"
chmod 0700 "$SECRETS_DIR"
KEY_FILE="$SECRETS_DIR/hal_master_key"
if [[ -s "$KEY_FILE" ]] || sudo test -s "$KEY_FILE"; then
  echo "Existing key kept: $KEY_FILE"
else
  umask 077
  docker run --rm --network none "${HAL_IMAGE_APP:-hauratrons-ai-lab-app:local}" hal-cli generate-key > "$KEY_FILE.tmp"
  [[ -s "$KEY_FILE.tmp" ]] || die "key generation failed"
  mv "$KEY_FILE.tmp" "$KEY_FILE"
  echo "New key written to $KEY_FILE. Copy it to offline storage now: without it, stored API keys"
  echo "and two-factor enrolments cannot be decrypted after a restore."
fi
# The api and worker run as uid 10001 and must be the only ones able to read the key.
sudo chown 10001:10001 "$KEY_FILE"
sudo chmod 0400 "$KEY_FILE"

say "Starting the stack"
"${COMPOSE[@]}" up -d

say "Waiting for the API to become healthy"
for _ in $(seq 1 60); do
  state=$("${COMPOSE[@]}" ps --format '{{.Service}} {{.Health}}' api 2>/dev/null | awk '{print $2}')
  [[ "$state" == "healthy" ]] && break
  sleep 2
done
[[ "$state" == "healthy" ]] || { "${COMPOSE[@]}" logs --tail 50 api; die "the API did not become healthy"; }
curl -fsS "http://127.0.0.1:${HAL_HOST_PORT}/api/health" -H "Host: ${HAL_DOMAIN}" && echo

say "Runner isolation self-test (real executions in the runner container)"
sleep 5
"${COMPOSE[@]}" exec -T worker hal-cli runner-selftest || die "the runner self-test failed; jobs will not execute code until it passes"

funnel_active() {
  # Any Funnel configuration on this node is treated as a public exposure.
  tailscale serve status --json 2>/dev/null | tr -d ' \n\t' | grep -q '"AllowFunnel":{[^}]*true'
}

if (( TS_SERVE )); then
  say "Publishing on the tailnet with Tailscale Serve (never Funnel)"
  command -v tailscale >/dev/null || die "tailscale is not installed on this host"
  tailscale status >/dev/null 2>&1 || die "tailscale is not connected"
  funnel_active && die "Tailscale Funnel is active on this node. Turn it off first (tailscale funnel reset); the AI Lab must never be public."
  [[ "$HAL_DOMAIN" == *.ts.net ]] || die "HAL_DOMAIN must be this node's tailnet name (*.ts.net) for Tailscale Serve HTTPS"
  sudo tailscale serve --bg --https=443 "http://127.0.0.1:${HAL_HOST_PORT}"
  tailscale serve status
  funnel_active && { sudo tailscale serve --https=443 off; die "Funnel turned on unexpectedly; Serve was switched off again"; }
  echo "Reachable only from tailnet devices that the policy grants (deploy/tailscale/policy.hujson)."
else
  say "Tailnet publication (manual step)"
  echo "Run again with --tailscale-serve, or run on this host:"
  echo "  sudo tailscale serve --bg --https=443 http://127.0.0.1:${HAL_HOST_PORT}"
  echo "Never use 'tailscale funnel' and never add a public reverse-proxy site for the AI Lab."
fi

say "Next: create the administrator"
cat <<EOF
  cd $(pwd)
  docker compose exec api hal-cli create-admin --username YOUR_NAME
  docker compose exec api hal-cli set-tailnet-login --username YOUR_NAME --login YOUR_TAILSCALE_LOGIN
Then open https://${HAL_DOMAIN}/ from a tailnet device, sign in and create a passkey. Nothing else
is reachable until a passkey or an authenticator app is enrolled.
EOF
