# Deployment on the OVH VPS

This guide installs the lab next to the services already running on the VPS,
including Midnight Protocol and Plot Armor, without interrupting them. Every
step touches only the `hauratrons-ai-lab` Compose project. The one exception
is a single, validated Caddy site added to the existing reverse proxy.

> Server addresses and credentials never go into this repository. Replace the
> placeholders below on the server only.

## 0. Before you start

You need:

- SSH access to the VPS as a sudo-capable user.
- Docker Engine 24+ with the Compose v2 plugin. `preflight.sh` checks this.
- A DNS record for the lab hostname. `ailab.hauratrons.pl` is proposed; any
  hostname works.
  - `ailab.hauratrons.pl  A     <VPS IPv4>`
  - and, if the VPS has IPv6, `AAAA <VPS IPv6>`

  Create it at your DNS provider before the Caddy step, so Caddy can obtain a
  Let's Encrypt certificate. Check it with
  `dig +short ailab.hauratrons.pl`.
- About 3 GB of free disk space for images and data. Preflight checks this.

## 1. Get the code

```bash
mkdir -p ~/HAURATRONS && cd ~/HAURATRONS
git clone https://github.com/proextremeflow/hauratrons-ai-lab.git
cd hauratrons-ai-lab
git checkout feature/mvp-vertical-slice     # until the pull request is merged into main
```

If the repository is made private, clone with a read-only deploy key or a
fine-grained token instead.

## 2. Configure

```bash
cd deploy
cp .env.example .env
nano .env        # set HAL_DOMAIN=ailab.hauratrons.pl
```

Change `HAL_HOST_PORT`, `HAL_SUBNET` or `HAL_GATEWAY` only if preflight
reports a conflict.

## 3. Preflight (read-only)

```bash
./preflight.sh
less preflight-report.txt
```

Preflight changes nothing. It reports:

- OS, disk space, and Docker and Compose versions;
- running containers and Compose projects, so you can confirm Midnight
  Protocol and Plot Armor are listed and will not be touched;
- whether `HAL_HOST_PORT` is free and whether the lab subnet overlaps an
  existing network or route;
- which reverse proxy serves ports 80 and 443 (systemd Caddy, a Caddy
  container or nginx) and its configured sites;
- Tailscale status and DNS resolution of `HAL_DOMAIN`.

It exits with an error on blocking problems. Fix those before continuing.
`preflight-report.txt` is git-ignored; do not commit it.

## 4. Install

**If Caddy runs as a systemd service on the host:**

```bash
./install.sh --caddy-host
```

**If Caddy runs in a container,** or you prefer to edit the proxy yourself:

```bash
./install.sh
```

then add the printed site block to your Caddy configuration by hand (see
section 5).

`install.sh` does the following, in order:

1. Runs preflight and stops on any blocking problem.
2. Builds the two images (`app` and `runner`) for this project only.
3. Creates `deploy/secrets/hal_master_key` if it does not exist. The file is
   owned by uid 10001 with mode 0400. **Copy this key to offline storage now**
   (a password manager or an encrypted USB drive). Without it, a restored
   database cannot decrypt the stored API keys or TOTP seeds.
4. Starts `api`, `worker` and `runner` and waits for the API health check.
5. Runs `hal-cli runner-selftest` in the worker container. This executes real test runs in the runner
   and fails if the sandbox has network access, a Docker socket, or cannot
   drop privileges.
6. With `--caddy-host`, it then:
   - backs up `/etc/caddy/Caddyfile`;
   - writes `/etc/caddy/hauratrons-ai-lab.caddy` and appends one `import`
     line;
   - runs `caddy validate`, then `systemctl reload caddy`. The reload is
     graceful, so other sites keep serving;
   - if validation fails, restores the backup and reloads nothing;
   - checks `https://HAL_DOMAIN/api/health`.

The script never stops, restarts or recreates containers from other
projects.

## 5. Caddy in a container (manual)

If the existing Caddy runs as a container (for example inside the Midnight
Protocol Compose project), it cannot reach the host's `127.0.0.1:8095`.
Attach the lab API to the proxy's Docker network instead:

1. Find the proxy network: `docker inspect <caddy-container> --format '{{json .NetworkSettings.Networks}}'`.
2. In `deploy/.env`:

   ```
   HAL_PROXY_NETWORK=<that network name>
   HAL_FORWARDED_ALLOW_IPS=<that network's subnet, e.g. 172.18.0.0/16>
   ```

3. Re-run `./install.sh`. It adds `compose.proxy-network.yaml`
   automatically when `HAL_PROXY_NETWORK` is set.
4. Add the site to that Caddy's Caddyfile. Use
   `deploy/caddy/hauratrons-ai-lab.caddy`, but change the upstream to
   `reverse_proxy hal-api:8000`.
5. Validate and reload only Caddy, using the commands that project uses. For
   example:

   ```bash
   docker exec <caddy> caddy validate --config /etc/caddy/Caddyfile
   docker exec <caddy> caddy reload --config /etc/caddy/Caddyfile
   ```

   `caddy reload` is graceful. Do not restart the container or the stack.

## 6. Create the administrator

```bash
cd ~/HAURATRONS/hauratrons-ai-lab/deploy
docker compose exec api hal-cli create-admin --username szymon --generate
```

`--generate` prints a strong random password once. Store it in your password
manager. Without `--generate`, the command asks for a password (at least 14
characters) without echoing it. Then:

1. Open `https://ailab.hauratrons.pl/` and sign in.
2. Go to **Security → Two-factor sign-in** and scan the QR code with an
   authenticator app. Enter a code to confirm. Do this before adding any API
   key.
3. Check **Security → Posture**. In production every check should be green.

Recovery commands, run on the VPS only:

```bash
docker compose exec api hal-cli reset-password --username szymon --generate
docker compose exec api hal-cli disable-totp --username szymon
```

## 7. Connect providers and set limits

All of this is done in the web interface. Keys are entered once and never
shown again.

1. **Finance → Global monthly limit.** Paid model calls are blocked until you
   set this. Set the amount you approve, for example the equivalent of your
   monthly budget in USD.
2. **Agent Registry → Providers and keys → Add provider**:
   - OpenAI, Anthropic, Gemini: paste an API key created for this lab only.
     Set a spending limit in each vendor's console as a second safeguard.
   - Add each model's price (USD per million input and output tokens) from
     the vendor's current price list. A paid model without a price is
     refused.
   - Press **Test connection**.
3. **Agent Registry → Agent roles**: choose the provider and model for each
   role. Roles marked "no language model" need none.
4. **GitHub (Release Center):** create a fine-grained personal access token:
   - Repository access: only `proextremeflow/plot-armor-android`, plus any
     repositories you add later.
   - Permissions: Actions **Read and write**, Contents **Read**, Metadata
     **Read**.
   - Add it as a provider of kind GitHub, with the same repositories in
     "Allowed repositories".

## 8. Home workstation over Tailscale (Ollama, ComfyUI)

Ollama and ComfyUI must never be exposed to the internet. Do not forward
router ports.

1. Install Tailscale on the VPS (`curl -fsSL https://tailscale.com/install.sh | sh`
   and `sudo tailscale up`) and on the workstation. Both join your tailnet.
2. On the workstation, make the services listen on the Tailscale address
   only:
   - Ollama: set the environment variable `OLLAMA_HOST=<workstation-tailscale-ip>:11434`
     and restart Ollama.
   - ComfyUI: start it with `--listen <workstation-tailscale-ip> --port 8188`.
   - Windows Firewall: allow inbound TCP 11434 and 8188 only from
     `100.64.0.0/10`.
3. Restrict the tailnet in the Tailscale admin console. An example ACL
   policy:

   ```json
   {
     "tagOwners": { "tag:command": ["autogroup:admin"], "tag:aicore": ["autogroup:admin"] },
     "acls": [
       { "action": "accept", "src": ["tag:command"], "dst": ["tag:aicore:11434,8188"] },
       { "action": "accept", "src": ["autogroup:member"], "dst": ["*:*"] }
     ]
   }
   ```

   Tag the VPS `tag:command` and the workstation `tag:aicore`. Narrow the
   second rule to suit your devices.
4. In the lab, add an Ollama provider with URL
   `http://<workstation-tailscale-ip>:11434`. Add a ComfyUI provider in the
   same way, with your API-format workflow JSON. The lab refuses public
   addresses for these kinds.

The worker container reaches the tailnet through the host's `tailscale0`
interface, using Docker's outbound NAT. This path has not been tested on
the VPS yet; see `docs/PROJECT_STATE.md`.

## 9. Restricting access (optional)

The panel is protected by a password, TOTP and lockout. To reduce exposure
further:

- **IP allow-list:** uncomment the `remote_ip` matcher in the Caddy site and
  list addresses you trust.
- **Tailnet only:** point `HAL_DOMAIN` at the VPS's Tailscale address in
  Tailscale DNS (split DNS), and use a DNS-01 certificate challenge, because
  Let's Encrypt cannot reach a private address. This is more secure but
  harder to set up. It is planned in the roadmap.

## 10. Backups

```bash
cd ~/HAURATRONS/hauratrons-ai-lab/deploy
./backup.sh                      # writes ~/hauratrons-ai-lab-backups/<timestamp>/
crontab -e                       # e.g. 30 3 * * * /home/ubuntu/HAURATRONS/hauratrons-ai-lab/deploy/backup.sh
```

Each backup holds:

- a consistent SQLite snapshot (online backup API);
- the artifacts as a tarball;
- `SHA256SUMS`.

Fourteen backups are kept. The master key is never included. Encrypt backups
before copying them off the VPS.

To restore (not yet rehearsed; see `docs/PROJECT_STATE.md`):

```bash
cd ~/HAURATRONS/hauratrons-ai-lab/deploy
docker compose stop api worker
B=~/hauratrons-ai-lab-backups/<timestamp>
(cd "$B" && sha256sum -c SHA256SUMS)
docker run --rm --user 0 --network none --entrypoint sh \
  -v hauratrons-ai-lab-data:/data -v "$B":/backup:ro hauratrons-ai-lab-app:local -c \
  'cp /backup/hal.sqlite3 /data/hal.sqlite3 && rm -f /data/hal.sqlite3-wal /data/hal.sqlite3-shm &&
   tar -xzf /backup/artifacts.tar.gz -C /data && chown -R 10001:10001 /data'
docker compose up -d
```

The master key in `deploy/secrets/hal_master_key` must be the one that was in
use when the backup was taken.

## 11. Updates, rollback, removal

- **Update:** `git pull`, then `./install.sh`. Images are rebuilt, and the
  data volume and master key are kept.
- **Rollback:** `git checkout <previous commit>`, then `./install.sh`.
- **Stop the lab only:** `docker compose stop`, run in `deploy/`.
- **Remove the lab:** first remove the Caddy site (see below), then
  `docker compose down`. Volumes are kept; add `-v` only if you really want
  to delete all lab data.
- **Remove the Caddy site:**
  1. Delete the `import /etc/caddy/hauratrons-ai-lab.caddy` line and the
     site file.
  2. Run `sudo caddy validate --config /etc/caddy/Caddyfile`.
  3. Run `sudo systemctl reload caddy`.

Never run `docker compose down`, `docker system prune` or a restart outside
`deploy/` of this project.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `install.sh` stops at preflight | `./preflight.sh` shows the blocking line |
| API not healthy | `docker compose logs api` |
| Jobs pause with "runner unavailable" | `docker compose logs runner`; Live Operations shows the isolation checks |
| HTTPS not answering | DNS record; `journalctl -u caddy` (or the Caddy container logs) |
| 400 "Invalid host header" | `HAL_DOMAIN` in `.env` must equal the hostname in the browser |
| Provider test fails with "private address required" | Ollama and ComfyUI URLs must be Tailscale, LAN or loopback addresses |
| "No global monthly limit is set" | Set the limit in Finance |
