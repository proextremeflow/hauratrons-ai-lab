# Project state

Last updated: 2026-12-11. Version 0.1.0 on `feature/mvp-vertical-slice`; command center additions on
`feature/command-center-v0.2` (stacked on it); tailnet-only control plane, RBAC, passkeys and step-up on
`feature/tailnet-auth-rbac` (stacked on v0.2, ADR-0001).

## Verification table

"Verified" means it was executed and observed, never merely written.

| Area | Status | How it was verified |
| --- | --- | --- |
| Backend unit, API and workflow tests | Verified | `pytest`: 50 passed (Python 3.12, Linux), runner isolation included; green locally and in CI. Re-run independently on 2026-12-11 (Python 3.13, as root): 50 passed, 8 of them runner isolation; CI run 48654180218 succeeded on the same head commit `f6490f2` |
| v0.2: pull requests and CI checks (Release Center) | Verified with a **test double** | `tests/test_command_center.py`: GitHub REST responses from `httpx.MockTransport`; asserts GET-only, allow-list, verdict logic, auth required. Not run against live GitHub |
| v0.2: cost estimate before job creation | Verified | `tests/test_command_center.py`: blockers without providers, missing price, global limit 0; estimates rise with upstream context; local models free; no provider call and no job created. Shown in the UI (Chromium, 390 px and 1440 px) |
| v0.2: voice dictation | **Partly verified** | Control renders in desktop Chromium with no JavaScript errors; `Permissions-Policy` allows the microphone for this origin only (test). Not tested with a real microphone or on an Android phone |
| Runner isolation | Verified locally and in CI | The real runner ran under Linux namespaces (`unshare -n -m`, read-only root mounts) as root. Generated code ran as uid 20000. Network, DNS, `/etc` writes and reading the inbox all failed. A 3 GB allocation raised `MemoryError`. The timeout killed the process. Symlinks in a request were not followed |
| Full pipeline, directive to release candidate | Verified with a **test double** | A scripted Ollama-protocol double supplied model output. Buggy code failed in the runner, the fix cycle ran, and the fixed code passed 3/3 tests. Build and RC gate completed, through both the UI and the HTTP end-to-end script |
| Web UI | Verified locally | Chromium (Playwright) loaded all 13 routes at 390 px and 1440 px with no JavaScript errors. Login, provider set-up, directive submission and both approvals were done through the UI |
| Docker images and Compose runtime | Verified in CI | GitHub Actions job `docker-e2e` on PR #1. Both images built and the stack became healthy. `runner-selftest` passed inside the runner container: network blocked, privileges dropped, root FS read-only. `docker inspect` showed `none true [ALL]` and no Docker socket. The HTTP end-to-end test passed against the Compose stack (test double for model answers) |
| Real AI provider calls (OpenAI, Anthropic, Gemini) | **Not verified** | No API keys were available. Adapters are tested against mocked HTTP responses that follow each vendor's documented protocol |
| Real Ollama and ComfyUI | **Not verified** | They need the Tailscale link to the home workstation |
| GitHub Actions integration | **Not verified live** | No valid GitHub token here. Client logic is covered by code review only; no unit tests hit GitHub |
| VPS deployment | **Not done** | The VPS is unreachable from the build environment (SSH and HTTPS blocked by its network policy). The owner runs `deploy/install.sh` |
| `preflight.sh`, `install.sh`, `backup.sh` | Partially verified | `shellcheck` is clean and `backup` was tested through `hal-cli backup` locally. The scripts have not run on the VPS |
| Backup restore | **Not verified** | Steps documented in DEPLOYMENT. Rehearse after deployment |
| Physical Android phone | **Not verified** | Only the Chromium mobile viewport was tested |
| ADR-0001: RBAC, mandatory MFA, step-up, no public registration | Verified (automated) | 2026-12-11, Python 3.13 as root: `pytest` 97 passed, including `tests/test_authz.py` (25 acceptance tests A1-A20 in `docs/security/AUTH_ACCEPTANCE_TESTS.md`) |
| ADR-0001: passkeys (WebAuthn) | Verified with a **test double** authenticator | Real py_webauthn 3.0.1 verification driven by `tests/softauthn.py` (labelled test double): enrolment, passkey-only sign-in, step-up, replay, missing user verification, wrong origin and RP id. **Not tried with a real phone or security key** |
| ADR-0001: tailnet-only deployment files | Verified statically | `tests/test_deploy_policy.py` (no Funnel, no wildcards, 443-only grants, loopback port, installer refuses public routes); `shellcheck`; `docker compose config`. **Not run on the VPS or the tailnet**; the policy `tests` block has not been evaluated by Tailscale |
| ADR-0001: web UI (passkey sign-in, enrolment screen, step-up dialog, People panel, PWA) | **Not verified in a browser** | JavaScript syntax checked with `node --check` only; no browser was available in this session |

## Not implemented (by design in v0.1)

- Codex CLI and Claude Code CLI agents. See [AGENT_EXECUTION_MODES.md](AGENT_EXECUTION_MODES.md) for
  why subscriptions cannot stand in for API keys.
- Google Play publishing. `play_publisher.py` refuses to run.
- IoT device control. Inventory only.
- In-lab Android builds. Android jobs end at a planning report, and builds
  run in GitHub Actions.
- Collaborator accounts exist (owner, collaborator, viewer) but there is no per-project
  scoping yet: a collaborator sees all projects and can control any job.

## Missing credentials and inputs from the owner

| Needed | For | Where to enter |
| --- | --- | --- |
| Tailnet HTTPS certificates enabled, node tagged `tag:ailab`, policy merged | Tailnet-only HTTPS (ADR-0001) | Tailscale admin console; `docs/security/DEPLOYMENT_TAILNET.md` |
| Global monthly limit | Any paid model call | Finance |
| OpenAI, Anthropic and/or Gemini API keys, with prices | Real agents | Agent Registry → Providers and keys |
| Tailscale on the VPS and the workstation | Ollama and ComfyUI | See DEPLOYMENT §8 |
| GitHub fine-grained PAT (Actions read/write, Contents read, Metadata read, Pull requests read, Checks read, Commit statuses read; only the repositories the lab should see) | Release Center | Agent Registry → Providers and keys |
| ComfyUI API-format workflow JSON | Asset Factory | ComfyUI provider settings |
| Google Play service account | Future Play integration | Not used in v0.1 |

## Known limitations

- SQLite with a single worker. This is enough for one owner; PostgreSQL is
  on the roadmap.
- The implementation stage writes Python standard-library code only. The
  runner has pytest but no other third-party packages and no network to
  install them.
- Market analysis is model opinion without live data. The UI labels it
  unverified.
- Each job implements only the first planned task.

## Owner decisions recorded on 2026-12-11 (pending)

- Repository visibility: proposal in [REPOSITORY_EXPOSURE.md](REPOSITORY_EXPOSURE.md) (recommended: private, protect `main`).
- Public panel or tailnet-only: **decided by the owner on 2026-12-11: tailnet-only** (ADR-0001).
- DNS for `ailab.hauratrons.pl`: not checked from the build environment (DNS blocked). Under ADR-0001 no public record is wanted; an existing one is removed during the approved migration.
- Whether TOTP stays allowed for owners once passkeys work on the phone (passkey-only would be stronger).
- Whether collaborators get per-project scoping before the first one is invited.
- Monthly budget: still unset, so paid calls stay blocked.
- Voice input: on-device recognition by default; the cloud speech service is an explicit per-device opt-in.

## Open questions

See [REQUIREMENTS.md](REQUIREMENTS.md#open-questions-for-the-owner).
