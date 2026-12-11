# Project state

Last updated: 2026-12-11. Version 0.1.0 on `feature/mvp-vertical-slice`; command center additions on
`feature/command-center-v0.2` (stacked on it).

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

## Not implemented (by design in v0.1)

- Codex CLI and Claude Code CLI agents. See [AGENT_EXECUTION_MODES.md](AGENT_EXECUTION_MODES.md) for
  why subscriptions cannot stand in for API keys.
- Google Play publishing. `play_publisher.py` refuses to run.
- IoT device control. Inventory only.
- In-lab Android builds. Android jobs end at a planning report, and builds
  run in GitHub Actions.
- Multi-user accounts and roles. There is a single owner.

## Missing credentials and inputs from the owner

| Needed | For | Where to enter |
| --- | --- | --- |
| DNS A/AAAA record for the lab hostname | HTTPS and the login URL | DNS provider |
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
- Public panel or tailnet-only: recommended tailnet-only with Tailscale on the phone.
- DNS for `ailab.hauratrons.pl`: not checked from the build environment (DNS blocked); check with `dig` or preflight.
- Monthly budget: still unset, so paid calls stay blocked.
- Voice input: on-device recognition by default; the cloud speech service is an explicit per-device opt-in.

## Open questions

See [REQUIREMENTS.md](REQUIREMENTS.md#open-questions-for-the-owner).
