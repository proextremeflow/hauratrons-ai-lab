# Deployment: AI Lab on the tailnet only

This replaces the public-hostname path of [../DEPLOYMENT.md](../DEPLOYMENT.md) sections 4, 5
and 9. Everything else there (preflight, master key, providers, backups, updates) still
applies. Decision: [ADR-0001](ADR-0001-public-private-split.md).

**Owner approval gates.** Steps marked **[APPROVAL]** change production: the VPS, the
tailnet policy or DNS. Do not run them without the owner's explicit approval in the current
conversation. Nothing in this document has been run yet.

## 0. Inspect first (read-only)

On the VPS, in `deploy/`:

```bash
./preflight.sh                 # read-only; writes deploy/preflight-report.txt
tailscale status               # is the node on the tailnet, what is its name
tailscale serve status         # what is already served on this node
tailscale serve status --json  # look for "AllowFunnel": it must be absent
docker compose ls              # the other projects (Midnight Protocol, Plot Armor) must stay as they are
```

Preflight now also reports any host Caddy site that still routes to the AI Lab, and fails if
Funnel is configured on the node. Record the findings before changing anything.

## 1. Tailnet policy (grants as code) **[APPROVAL]**

1. Open `deploy/tailscale/policy.hujson`. Replace the `example.com` logins with the real ones
   **in the admin console** (or a private GitOps repository), never in this repository.
2. Merge the groups, tagOwners, grants, ssh and tests into the tailnet policy. If the tailnet
   still has the default allow-all rule, removing it affects every device: list what else
   relies on it first.
3. Save. Tailscale runs the `tests` block and rejects the policy if an expectation fails:
   collaborators must not reach SSH or the workstation; the AI Lab node reaches only Ollama
   (11434) and ComfyUI (8188).
4. Tag the VPS node `tag:ailab` and the home PC `tag:ai-workstation`
   (`sudo tailscale up --advertise-tags=tag:ailab` on the VPS, keeping its other flags).
5. Do not add a `funnel` node attribute anywhere.

## 2. Configure the stack

```bash
cp .env.example .env
# HAL_DOMAIN=<node>.<tailnet>.ts.net   (MagicDNS name of the VPS; HTTPS certificates must be enabled in the tailnet)
# HAL_REQUIRE_TAILNET_IDENTITY=true
# HAL_STEP_UP_MINUTES=5
```

There is no `HAL_PROXY_NETWORK` any more: no reverse-proxy container may join this stack.

## 3. Install and publish on the tailnet **[APPROVAL]**

```bash
./install.sh --tailscale-serve
```

This builds and starts only the `hauratrons-ai-lab` Compose project, runs the runner
self-test, refuses to continue if Funnel is configured, and runs
`tailscale serve --bg --https=443 http://127.0.0.1:${HAL_HOST_PORT}`. It never edits the host
Caddyfile and never restarts other projects.

If port 443 of the node is already served for something else, stop and ask: `serve` replaces
the handler for that port.

## 4. Accounts

```bash
docker compose exec api hal-cli create-admin --username OWNER_NAME --generate
docker compose exec api hal-cli set-tailnet-login --username OWNER_NAME --login OWNER_TAILSCALE_LOGIN
```

Open `https://<node>.<tailnet>.ts.net/` from a tailnet device. The first sign-in allows only
enrolment: create a passkey (recommended) or set up an authenticator app. Install the app to
the home screen (PWA). Invite collaborators under Security → People (owner, step-up), give
each their Tailscale login, and pass on the one-time initial password privately.

Lost devices: `hal-cli reset-factors --username NAME` ends all sessions and removes the
account's passkeys and TOTP.

## 5. Migration from a public deployment **[APPROVAL]**

Only if the inspection in step 0 found a public route to the AI Lab:

1. Complete steps 1 to 4 and confirm that the owner can sign in over the tailnet.
2. Back up the host Caddyfile, remove the `import .../hauratrons-ai-lab.caddy` line and the
   site file, run `caddy validate`, then `systemctl reload caddy` (graceful; other sites keep
   serving). Confirm Midnight Protocol and Plot Armor still answer.
3. Remove the public DNS record for the old AI Lab hostname.
4. Upgrading the database to schema v2 happens automatically at start: existing users become
   owners and all their sessions end.

Rollback: restore the Caddyfile backup and reload; `tailscale serve --https=443 off` removes
the tailnet publication. The application rollback is in [../DEPLOYMENT.md](../DEPLOYMENT.md)
section 11.

## 6. Acceptance on the real system

Run the manual checks in [AUTH_ACCEPTANCE_TESTS.md](AUTH_ACCEPTANCE_TESTS.md), section
"On the deployed system", and record the results in `docs/PROJECT_STATE.md`.
