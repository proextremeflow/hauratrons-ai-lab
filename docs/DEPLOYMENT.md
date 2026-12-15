# Deployment on the OVH VPS

This guide installs the lab next to the services already running on the VPS,
including Midnight Protocol and Plot Armor, without interrupting them. Every
step touches only the `hauratrons-ai-lab` Compose project and this node's
Tailscale Serve configuration.

> **Tailnet only (ADR-0001).** The lab has no public hostname and no public
> reverse-proxy route, and Tailscale Funnel is never used. Sections 4, 5 and 9
> below follow [security/DEPLOYMENT_TAILNET.md](security/DEPLOYMENT_TAILNET.md).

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

```bash
./install.sh --tailscale-serve
```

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
6. With `--tailscale-serve`, refuses to continue if Funnel is configured on the
   node, then publishes `127.0.0.1:${HAL_HOST_PORT}` on the tailnet with
   `tailscale serve --bg --https=443`. It never edits the host Caddyfile.

The script never stops, restarts or recreates containers from other
projects. `--caddy-host` and `HAL_PROXY_NETWORK` were removed on purpose.

## 5. Tailnet policy

Apply `deploy/tailscale/policy.hujson` (least-privilege grants, tests, no
Funnel) as described in
[security/DEPLOYMENT_TAILNET.md](security/DEPLOYMENT_TAILNET.md), step 1.

## 6. Create the administrator

```bash
cd ~/HAURATRONS/hauratrons-ai-lab/deploy
docker compose exec api hal-cli create-admin --username szymon --generate
```

`--generate` prints a strong random password once. Store it in your password
manager. Without `--generate`, the command asks for a password (at least 14
characters) without echoing it. Then:

1. Bind the account to your Tailscale login:
   `docker compose exec api hal-cli set-tailnet-login --username szymon --login <your Tailscale login>`.
2. Open `https://<node>.<tailnet>.ts.net/` from a tailnet device and sign in.
   The first sign-in only allows enrolment: create a passkey (recommended) or
   set up an authenticator app. Nothing else is reachable before that.
3. Check **Security → Posture**. In production every check should be green.

Recovery commands, run on the VPS only:

```bash
docker compose exec api hal-cli reset-password --username szymon --generate
docker compose exec api hal-cli disable-totp --username szymon
docker compose exec api hal-cli reset-factors --username szymon   # lost phone and passkeys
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

## 9. Access control

Access is tailnet-only by design: least-privilege Tailscale grants decide who
can connect, and the application decides what each person may do (passkey or
TOTP, RBAC, step-up). See [security/ADR-0001-public-private-split.md](security/ADR-0001-public-private-split.md).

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
