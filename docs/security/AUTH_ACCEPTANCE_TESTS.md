# Authentication and authorisation acceptance tests

Each requirement of [ADR-0001](ADR-0001-public-private-split.md) has an acceptance test.
"Automated" tests run in CI (`cd backend && python -m pytest`). "Deployed" tests need the
real VPS and tailnet and are run by the owner or an agent with access, after approval.

## Roles and permissions

| Permission | owner | collaborator | viewer | Step-up |
|---|---|---|---|---|
| Own account, sessions, factors (`self`) | yes | yes | yes | for factor changes once one exists |
| Overview, projects, jobs, agents, artifacts, knowledge, GitHub views (read) | yes | yes | yes | |
| Create projects, start and control jobs, edit knowledge | yes | yes | | |
| Approvals list | yes | yes | | |
| Approve or reject (deployments, publication, workflow runs) | yes | | | yes |
| Job budgets, finance settings | yes | | | yes |
| Provider keys and prices | yes | | | yes |
| Agent prompts and models | yes | | | yes |
| Infrastructure devices | yes | | | yes |
| Users and roles | yes | | | yes |
| System status, live logs, executions, finance views, provider views, audit log, posture | yes | | | |
| GitHub workflow dispatch requests, artifact import | yes | | | |

The table is generated from `backend/hal/security/rbac.py`; that file wins if they differ.

## Automated (backend/tests)

| ID | Requirement | Test |
|---|---|---|
| A1 | Every API route has an explicit policy; unknown routes are denied | `test_authz.py::test_every_api_route_has_an_explicit_policy`, `::test_unknown_route_is_denied_by_default` |
| A2 | Unauthenticated requests get 401 on every non-public route | `::test_unauthenticated_requests_reach_nothing_privileged` |
| A3 | No public registration | `::test_there_is_no_public_registration` |
| A4 | Public portal credentials (cookie, bearer) open nothing | `::test_public_portal_credentials_are_meaningless_here` |
| A5 | A `customer` role, even if present in the database, is denied everywhere | `::test_customer_role_smuggled_into_the_database_is_denied_everywhere` |
| A6 | Collaborators and viewers get 403 on every privileged route | `::test_role_cannot_reach_privileged_endpoints[collaborator/viewer]` |
| A7 | Collaborators can do their own work | `::test_collaborator_can_do_its_own_work` |
| A8 | Collaborators cannot escalate | `::test_collaborator_cannot_escalate` |
| A9 | Denials are audited | `::test_denials_are_audited` |
| A10 | Sensitive routes need a step-up younger than `HAL_STEP_UP_MINUTES` | `::test_sensitive_operations_need_recent_step_up` |
| A11 | TOTP codes are single-use (sign-in and step-up) | `test_api_auth.py::test_totp_codes_are_single_use`, `test_authz.py::test_step_up_code_cannot_be_replayed` |
| A12 | Without a second factor, only enrolment is possible (any role) | `test_api_auth.py::test_first_sign_in_without_factor_only_allows_enrolment`, `test_authz.py::test_owner_without_second_factor_gets_nothing_privileged` |
| A13 | Passkey enrolment, passkey-only sign-in, passkey step-up; replayed ceremony refused | `::test_passkey_enrolment_sign_in_and_step_up` |
| A14 | Passkeys without user verification, from another origin or for another RP id are refused | `::test_passkey_without_user_verification_or_from_another_origin_is_refused` |
| A15 | Adding a second factor needs step-up | `::test_adding_a_second_factor_needs_step_up` |
| A16 | Disabling a user ends access at once | `::test_disabled_user_loses_access_immediately` |
| A17 | The last owner cannot be demoted | `::test_last_owner_cannot_be_demoted` |
| A18 | Invited users must enrol before anything else | `::test_owner_invites_collaborator_who_must_enrol` |
| A19 | Network identity alone grants nothing; bound identity is enforced on sign-in and every request | `::test_network_membership_alone_is_not_enough`, `::test_bound_tailnet_identity_is_enforced` |
| A20 | Schema v1 databases migrate; old sessions end | `::test_v1_database_is_migrated_and_old_sessions_end` |
| A21 | Tailscale policy: no Funnel, no wildcards, 443-only for people, SSH owners-only with `check`, workstation model ports only | `test_deploy_policy.py` |
| A22 | No public reverse-proxy route; API on loopback; installer refuses public routes | `test_deploy_policy.py` |
| A23 | End to end in Docker: new admin is enrolment-only until TOTP, then runs a job with approvals | CI job "Docker stack end to end" (`tests/e2e/run_e2e.py`) |

Passkey tests drive the real py_webauthn verification with a software authenticator that is
a labelled test double (`tests/softauthn.py`).

## On the deployed system (manual, after approval)

| ID | Check | Expected |
|---|---|---|
| D1 | From a phone **off** the tailnet (Tailscale app disconnected), open the AI Lab name | Name does not resolve or connection fails |
| D2 | `curl -sv https://<old public AI Lab hostname>/` from the internet, if one existed | No AI Lab response (DNS gone or 404 from another site) |
| D3 | `tailscale serve status --json` on the VPS | Port 443 proxies to `127.0.0.1:8095`; no `AllowFunnel` |
| D4 | Tailnet policy page shows the `tests` block passing | Saved without errors |
| D5 | Collaborator device: `nc -vz <node> 22` and `nc -vz <workstation> 11434` | Both refused |
| D6 | Collaborator signs in, opens Finance and Providers | Sections hidden; direct API calls answer 403 |
| D7 | Owner approves a deployment after more than 5 minutes | Step-up dialog appears; passkey or fresh code required |
| D8 | Owner phone: "Add to home screen", open offline | App shell opens; no private data shown offline |
| D9 | Another tailnet user signs in with the owner's password and code | Refused (identity binding) |
| D10 | Midnight Protocol and Plot Armor after the change | Still serving, unchanged |
