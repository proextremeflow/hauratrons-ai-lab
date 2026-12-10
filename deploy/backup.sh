#!/usr/bin/env bash
# Back up Hauratrons AI Lab: a consistent database snapshot plus all artifacts.
#
#   cd deploy && ./backup.sh [DEST_DIR]      # default DEST_DIR: ~/hauratrons-ai-lab-backups
#
# The master key (deploy/secrets/hal_master_key) is NOT included on purpose: keep it offline,
# separately from these backups. Suitable for a daily cron entry.

set -euo pipefail
cd "$(dirname "$0")"

DEST=${1:-"$HOME/hauratrons-ai-lab-backups"}
COMPOSE=(docker compose --env-file .env -f compose.yaml)
stamp=$(date +%Y%m%d-%H%M%S)
umask 077
mkdir -p "$DEST/$stamp"

snapshot=$("${COMPOSE[@]}" exec -T api hal-cli backup --keep 3 | tail -1)
"${COMPOSE[@]}" cp "api:$snapshot" "$DEST/$stamp/hal.sqlite3"
"${COMPOSE[@]}" exec -T api sh -c 'cd /data && if [ -d artifacts ]; then tar -czf - artifacts; fi' > "$DEST/$stamp/artifacts.tar.gz"
( cd "$DEST/$stamp" && sha256sum hal.sqlite3 artifacts.tar.gz > SHA256SUMS )

# keep the newest 14 backups
ls -1dt "$DEST"/*/ 2>/dev/null | tail -n +15 | xargs -r rm -rf
echo "Backup written to $DEST/$stamp"
