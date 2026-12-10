#!/usr/bin/env bash
# Install or update Hauratrons AI Lab on the VPS as its own Docker Compose project.
#
#   cd deploy
#   cp .env.example .env && nano .env        # set HAL_DOMAIN (and HAL_HOST_PORT if needed)
#   ./preflight.sh                           # read-only checks
#   ./install.sh                             # build, start, self-test
#   ./install.sh --caddy-host                # optional: also add the site to a systemd Caddy
#
# What it touches: only the hauratrons-ai-lab Compose project, its images, volumes and network,
# and deploy/secrets/. With --caddy-host it also adds one import line and one site file to
# /etc/caddy (after a backup) and reloads Caddy gracefully. It never restarts other containers.

set -euo pipefail
cd "$(dirname "$0")"

CADDY_HOST=0
for arg in "$@"; do
  case "$arg" in
    --caddy-host) CADDY_HOST=1 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

say() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[[ -f .env ]] || die "deploy/.env is missing. Copy .env.example to .env and set HAL_DOMAIN."
set -a; source .env; set +a
[[ -n "${HAL_DOMAIN:-}" && "${HAL_DOMAIN}" != "ailab.example.org" ]] || die "Set HAL_DOMAIN in deploy/.env."
HAL_HOST_PORT=${HAL_HOST_PORT:-8095}
SECRETS_DIR=${HAL_SECRETS_DIR:-./secrets}
COMPOSE=(docker compose --env-file .env -f compose.yaml)
if [[ -n "${HAL_PROXY_NETWORK:-}" ]]; then COMPOSE+=(-f compose.proxy-network.yaml); fi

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

if (( CADDY_HOST )); then
  say "Adding the site to the host Caddy"
  systemctl is-active --quiet caddy || die "--caddy-host needs Caddy running as a systemd service"
  CADDYFILE=/etc/caddy/Caddyfile
  SITE=/etc/caddy/hauratrons-ai-lab.caddy
  stamp=$(date +%Y%m%d-%H%M%S)
  sudo cp -a "$CADDYFILE" "$CADDYFILE.bak-$stamp"
  sed -e "s/ailab\.example\.org/${HAL_DOMAIN}/" -e "s/127\.0\.0\.1:8095/127.0.0.1:${HAL_HOST_PORT}/" \
    caddy/hauratrons-ai-lab.caddy | sudo tee "$SITE" >/dev/null
  sudo grep -q 'hauratrons-ai-lab.caddy' "$CADDYFILE" || echo "import $SITE" | sudo tee -a "$CADDYFILE" >/dev/null
  if sudo caddy validate --config "$CADDYFILE" --adapter caddyfile >/dev/null; then
    sudo systemctl reload caddy   # graceful: existing sites keep serving
    echo "Caddy reloaded. Backup of the previous Caddyfile: $CADDYFILE.bak-$stamp"
  else
    sudo cp -a "$CADDYFILE.bak-$stamp" "$CADDYFILE"
    sudo rm -f "$SITE"
    die "Caddy rejected the new configuration; the previous Caddyfile was restored and nothing was reloaded"
  fi
  for _ in $(seq 1 30); do
    curl -fsS "https://${HAL_DOMAIN}/api/health" >/dev/null 2>&1 && break
    sleep 3
  done
  curl -fsS "https://${HAL_DOMAIN}/api/health" && echo || echo "HTTPS is not answering yet. Check DNS and 'journalctl -u caddy'."
else
  say "Reverse proxy (manual step)"
  echo "Add this site to your reverse proxy, or rerun with --caddy-host for a systemd Caddy:"
  echo
  sed -e "s/ailab\.example\.org/${HAL_DOMAIN}/" -e "s/127\.0\.0\.1:8095/127.0.0.1:${HAL_HOST_PORT}/" caddy/hauratrons-ai-lab.caddy
fi

say "Next: create the administrator"
cat <<EOF
  cd $(pwd)
  docker compose exec api hal-cli create-admin --username YOUR_NAME
Then open https://${HAL_DOMAIN}/, sign in, and turn on two-factor sign-in under Security.
EOF
