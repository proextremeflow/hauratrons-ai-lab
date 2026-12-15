# ADR-0001: Public portal and private AI Lab control plane are separate systems

- Status: accepted by the owner on 2026-12-11; implementation in progress (this branch)
- Scope: Hauratrons AI Lab (this repository) and its relation to the public studio portal

## Context

The studio runs two kinds of web software:

1. **The public portal** (`hauratrons.pl`): catalog, games, downloads, customer and
   collaborator accounts, and later SaaS services with per-customer AI workspaces. It is on
   the internet by design.
2. **The AI Lab**: the owner's control plane. It orchestrates agents, holds provider API
   keys, spends money, talks to GitHub, approves deployments, monitors infrastructure and
   keeps the audit log. Until now it was designed to be served on a public hostname behind
   the host Caddy, protected by a password, optional TOTP and lockout.

A compromise of the AI Lab means spending, source code changes, deployments and secrets.
A compromise of the portal must never lead there.

## Decision

The two are separate systems with nothing shared at runtime.

| | Public portal | Private AI Lab |
|---|---|---|
| Network | Public HTTPS | Tailnet only, through Tailscale Serve (HTTPS, tailnet certificate) |
| Public route | Yes | **None.** No public reverse-proxy site, no public DNS name, never Tailscale Funnel |
| Who | Customers, collaborators, visitors | Owner and invited collaborators |
| Registration | Real accounts and account management | **None.** Accounts come from an owner or `hal-cli` |
| Authentication | Its own identity system | Own sign-in: passkeys (WebAuthn, py_webauthn) or password + TOTP; MFA is mandatory |
| Authorisation | Roles customer / collaborator, tenant isolation | Server-side RBAC: owner / collaborator / viewer, deny by default |
| Sensitive actions | Not available at all | Step-up: fresh passkey or TOTP within `HAL_STEP_UP_MINUTES` (default 5) |
| Data | Its own database | Its own SQLite database on its own Docker volume |
| Secrets | Its own | Its own master key (Docker secret), provider keys encrypted at rest |
| Cookies | Its own, its own host | `__Host-hal_session` on the tailnet host only; a portal cookie is never valid here |
| Containers / identity | Its own Compose project and service accounts | Compose project `hauratrons-ai-lab`, uid 10001, runner with no network |

Further rules:

- **Network membership is not authorisation.** The Tailscale grants decide who can open a
  connection to port 443 of the AI Lab node. Inside, every request still needs a valid
  session, a completed second factor and a role that holds the route's permission.
- **Least-privilege Tailscale grants as code** (`deploy/tailscale/policy.hujson`): owners and
  collaborators reach the node on `tcp:443` only; only owners get SSH, with Tailscale SSH
  `check`; the node reaches the workstation only on Ollama and ComfyUI ports; no wildcards;
  no `funnel` node attribute.
- **Identity binding (defence in depth).** With `HAL_REQUIRE_TAILNET_IDENTITY=true`, every
  sign-in and request must carry the `Tailscale-User-Login` header that Tailscale Serve sets
  (and strips from client input), and it must match the login the account is bound to. Tagged
  devices carry no such header and are refused.
- **The portal never administers infrastructure.** It holds no studio credentials, cannot
  start agents and has no route to the AI Lab. The portal's planned "Mission Control" owner
  area is superseded by this decision: the owner panel lives in the AI Lab.
- **Customer AI workspaces** (future SaaS) belong to the portal side, with tenant isolation
  designed there; they never run inside the AI Lab's runner or share its provider keys.

## Consequences

- The AI Lab is reachable only from devices on the tailnet with the right grant: the owner's
  phone needs the Tailscale app. This is intended.
- The previous public deployment path (`install.sh --caddy-host`, `deploy/caddy/`,
  `compose.proxy-network.yaml`) is removed. If a public route to the AI Lab already exists on
  the VPS, removing it is a production change and needs the owner's approval
  ([DEPLOYMENT_TAILNET.md](DEPLOYMENT_TAILNET.md), "Migration").
- Every existing account becomes `owner` on upgrade (schema v2) and every old session ends;
  the next sign-in only allows enrolling a passkey or TOTP until one exists.
- New API routes must be added to `hal/security/rbac.py`; a test fails otherwise, and an
  unlisted route answers 403.

## Alternatives considered

- **Public AI Lab with strong auth only** (the previous design). Rejected: one bug in sign-in
  or session handling would expose the control plane to the whole internet.
- **Owner panel inside the public portal.** Rejected: it would put studio credentials and
  agent execution behind an internet-facing app that also serves anonymous visitors.
- **Tailscale identity headers as the only authentication.** Rejected: the owner asked for
  application-level authentication, and a header is only as trustworthy as every process that
  can reach the loopback port.

## Verification

See [AUTH_ACCEPTANCE_TESTS.md](AUTH_ACCEPTANCE_TESTS.md). The automated part runs in
`backend/tests/test_authz.py` and `backend/tests/test_deploy_policy.py`. Nothing in this ADR
has been applied to the VPS or the tailnet yet.
