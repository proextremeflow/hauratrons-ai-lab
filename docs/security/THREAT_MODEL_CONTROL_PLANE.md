# Threat model: private control plane and public portal split

Companion to [ADR-0001](ADR-0001-public-private-split.md) and to the general
[threat model](../THREAT_MODEL.md). Method: STRIDE on the paths that the split creates.
Each control names the code or file that implements it and the test that checks it.
"Planned" means designed, not implemented.

## Actors

| Actor | Network position | Expected access |
|---|---|---|
| Anonymous internet user | Internet | Public portal only. Nothing of the AI Lab. |
| Public customer | Internet, portal account | Portal only. A portal session is meaningless to the AI Lab. |
| Collaborator | Tailnet device granted `tcp:443` | AI Lab with role `collaborator` (projects, jobs, knowledge, read views). No money, secrets, approvals, infrastructure, users, audit. |
| Viewer | Tailnet device granted `tcp:443` | Read-only views. |
| Owner | Tailnet device, SSH with `check` | Everything, with step-up for sensitive actions. |
| Compromised tailnet device | Tailnet | Network reach as granted to its user; nothing without that user's passkey or TOTP. |
| Process on the VPS | Host loopback | Can reach `127.0.0.1:8095` and forge headers; still needs a session. Residual risk below. |
| Model-generated code | Runner, no network | Nothing (see the general threat model). |

## Entry points

1. `https://<node>.<tailnet>.ts.net/` through Tailscale Serve (the only intended path).
2. `127.0.0.1:${HAL_HOST_PORT}` on the VPS (loopback).
3. `hal-cli` inside the api container (shell access to the VPS required).
4. The public portal on `hauratrons.pl`: no path to the AI Lab exists or may be added.

## STRIDE

### Spoofing

| Threat | Control | Evidence |
|---|---|---|
| Someone on the internet reaches the AI Lab | No public DNS, no reverse-proxy site, no Funnel; API bound to loopback; `install.sh` refuses `--caddy-host` and aborts if Funnel is configured | `test_deploy_policy.py` |
| A tailnet member without a grant reaches it | Grants deny by default; only the two groups get `tcp:443` | `policy.hujson` `tests` section (evaluated by Tailscale on save) |
| A granted device is enough on its own | No: sign-in plus a second factor is always required | `test_network_membership_alone_is_not_enough` |
| Stolen password | Mandatory MFA; passkey-only accounts refuse passwords; lockout and IP throttle | `test_first_sign_in_without_factor_only_allows_enrolment`, `test_passkey_enrolment_sign_in_and_step_up` |
| Replayed TOTP code | Each time step is accepted once per account (`totp_last_counter`) | `test_totp_codes_are_single_use`, `test_step_up_code_cannot_be_replayed` |
| Phished passkey assertion | WebAuthn origin and RP id checks (py_webauthn), user verification required | `test_passkey_without_user_verification_or_from_another_origin_is_refused` |
| Portal cookie or bearer token presented to the lab | Different cookie name, host and database; unknown tokens are 401 | `test_public_portal_credentials_are_meaningless_here` |
| Using one person's session from another person's device | Optional binding to the Tailscale login on every request | `test_bound_tailnet_identity_is_enforced` |
| Attacker with only the initial password enrols their own factor | Accounts are created only by an owner or `hal-cli`; the initial password is shown once to the owner; the lab is tailnet-only and identity-bound | Residual risk, see below |

### Tampering

| Threat | Control | Evidence |
|---|---|---|
| CSRF from another site | `X-CSRF-Token`, Origin check, SameSite=Strict | `test_unsafe_requests_need_csrf_token_and_same_origin` |
| Collaborator changes prompts, prices, budgets, keys or devices | RBAC permissions held by owners only | `test_role_cannot_reach_privileged_endpoints[collaborator]` |
| New endpoint added without a policy | Router-level `authorize` dependency, deny by default; test fails on any unlisted route | `test_every_api_route_has_an_explicit_policy`, `test_unknown_route_is_denied_by_default` |
| Role smuggled into the database (e.g. `customer`) | Unknown roles hold no permission | `test_customer_role_smuggled_into_the_database_is_denied_everywhere` |

### Repudiation

| Threat | Control | Evidence |
|---|---|---|
| Denied attempts go unnoticed | `access_denied` audit events with role, route and step-up flag | `test_denials_are_audited` |
| Who changed which account | `user_create`, `user_update`, `role_change`, `factors_reset`, `passkey_register`, `step_up` events | code review |

### Information disclosure

| Threat | Control | Evidence |
|---|---|---|
| Collaborator reads provider key hints, finance, logs, executions, audit | `provider.read`, `finance.read`, `ops.read`, `audit.read` are owner-only | `test_role_cannot_reach_privileged_endpoints` |
| Service worker caches private API data on a phone | `sw.js` never caches `/api/` and ignores other origins | code review (`web/sw.js`) |
| Internal details in a public repository | Placeholders only in `policy.hujson`; real logins live in the admin console or a private repository | review; repository visibility is an open owner decision |

### Denial of service

| Threat | Control |
|---|---|
| Flooding passkey challenges | Expired challenges purged; at most 200 pending; per-IP throttle on sign-in |
| Locking the owner out by demotion | The last active owner cannot be demoted or disabled (`test_last_owner_cannot_be_demoted`) |
| Lost devices | `hal-cli reset-factors` from the VPS; next sign-in is enrolment-only |

### Elevation of privilege

| Threat | Control | Evidence |
|---|---|---|
| Collaborator creates an owner account | `users.manage` is owner-only and needs step-up | `test_collaborator_cannot_escalate` |
| Session hijacked after sign-in performs a sensitive action | Step-up within 5 minutes (passkey or fresh TOTP) for money, secrets, approvals, infrastructure, accounts and factor changes | `test_sensitive_operations_need_recent_step_up`, `test_adding_a_second_factor_needs_step_up` |
| Owner without a second factor | Enrolment-only session | `test_owner_without_second_factor_gets_nothing_privileged` |
| Disabled user keeps a session | Disabled accounts are refused on every request; role changes end sessions | `test_disabled_user_loses_access_immediately` |
| Funnel turned on later by mistake | No `funnel` attribute in the policy, so the control server refuses Funnel for the node; preflight fails if Funnel is configured | `test_policy_never_enables_funnel` |

## Residual risks and assumptions

1. **Local processes on the VPS** can connect to `127.0.0.1:8095` and set the
   `Tailscale-User-Login` header themselves. Application sign-in and MFA still apply. Keep the
   VPS free of untrusted workloads; neighbour stacks are separate Compose projects. A later
   hardening step is a Unix socket or a dedicated `tailscale` sidecar network namespace.
2. **First enrolment** trusts whoever holds the initial password. Mitigations: tailnet-only,
   identity binding, one-time initial password shown only to the owner. A planned
   improvement is a single-use enrolment link that expires.
3. **Tailscale control plane and identity provider** are trusted for who is on the tailnet.
   Their compromise reduces protection to the application layer (which remains complete).
4. **Repository visibility.** This repository is public at the time of writing. It contains no
   secrets, logins or addresses, but it does document the defences.
5. **Not verified on real infrastructure.** No access to the VPS, the tailnet admin console or
   DNS was available while writing this; see the infrastructure inspection notes kept outside
   the repository.
