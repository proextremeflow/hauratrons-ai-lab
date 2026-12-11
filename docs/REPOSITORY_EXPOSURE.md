# Repository exposure review

Date: 2026-12-11. Scope: `proextremeflow/hauratrons-ai-lab`, all 9 commits on
`main` and `feature/mvp-vertical-slice`, plus this branch.

This is a proposal. Changing repository visibility is the owner's decision
and was not done.

## Current state (checked through the GitHub API)

| Item | Value |
| --- | --- |
| Visibility | **public** |
| Forks / stars / watchers | 0 / 0 / 0 |
| Branch protection on `main` | none |
| Licence file | none (all rights reserved by default; `pyproject.toml` says "Proprietary") |
| Issues / wiki | enabled |

## What a reader can learn today

Secrets scan of the full history (API key patterns, GitHub tokens, private
keys) and of the working tree (public IPv4 addresses, hostnames): **nothing
found**. The only addresses are private Docker subnet defaults
(`172.31.240.0/24`) and documentation ranges.

What is visible and useful to an attacker even without secrets:

- the complete authentication design (cookie names, lockout thresholds,
  CSRF scheme, TOTP handling);
- the runner sandbox design and its tests, including what it does not block;
- the deployment layout: an OVH VPS called "COMMAND", the lab listening on
  `127.0.0.1:8095` behind host Caddy, the Compose project name, and the
  proposed public hostname `ailab.hauratrons.pl`;
- the threat model, including the open items that are not yet mitigated;
- that Midnight Protocol and Plot Armor run on the same VPS.

None of this is a vulnerability by itself, and the design does not rely on
secrecy. It does lower the effort to target the specific host once the
hostname resolves.

## Proposal

1. **Make the repository private** (recommended). The lab is a single-owner
   internal tool with a proprietary licence. There is no audience that gains
   from it being public, and it documents a production host.
   - Check before switching: GitHub Actions minutes for private repositories
     are limited on the free plan, and the `docker-e2e` job builds two
     images per run. Look at the current plan's included minutes first.
2. Protect `main`: require a pull request and the `ci` checks to pass, block
   force-pushes and deletion. This matches the rule that agents never merge.
3. Disable the wiki (unused) and keep issues only if the owner uses them.
4. If the owner prefers to keep it public, then at least: remove the host
   nickname and the co-located service names from `docs/ARCHITECTURE.md` and
   `CLAUDE.md`, and keep the admin panel tailnet-only (see below).

## Network exposure of the running lab (for comparison)

The repository is less important than the running service. Recommended
default for the deployed lab:

- **Decided 2026-12-11 (ADR-0001): tailnet-only.** The panel is served only
  through Tailscale Serve on the node's `*.ts.net` name, with least-privilege
  grants (`deploy/tailscale/policy.hujson`), never Funnel and never a public
  reverse-proxy route. Tailscale runs on the owner's Android phone. Password or
  passkey plus mandatory MFA, RBAC and step-up still apply on the tailnet.

## DNS for `ailab.hauratrons.pl`

Not verified from here: the build environment's network policy blocks DNS
over HTTPS resolvers, and there is no `dig`. The owner (or `deploy/preflight.sh`
on the VPS, which already checks resolution) should run:

```bash
dig +short NS hauratrons.pl        # who serves the zone (registrar / OVH DNS?)
dig +short A ailab.hauratrons.pl   # empty until the record is created
dig +short AAAA ailab.hauratrons.pl
```

Ownership: confirm the domain is registered to the owner in the registrar's
panel. Under ADR-0001 the AI Lab gets **no** public DNS record; if
`ailab.hauratrons.pl` already exists and points at the VPS, its removal is part
of the migration in `security/DEPLOYMENT_TAILNET.md` (owner approval needed).
