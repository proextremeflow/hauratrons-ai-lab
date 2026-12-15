# Test plan

## Levels

| Level | Location | Runs where | What it proves |
| --- | --- | --- | --- |
| Security primitives | `tests/test_security_primitives.py` | any | Encryption and rotation, fail-closed master key, password policy, TOTP, audit redaction |
| API and auth | `tests/test_api_auth.py` | any | 401s, cookie flags, CSRF and Origin checks, lockout, TOTP login, session revocation, security headers, path traversal |
| Providers and finance | `tests/test_providers_and_finance.py` | any | Secrets never returned; URL rules; budget order and fail-closed global limit; each adapter's request and response handling (HTTP mocked); error classification; no redirects |
| Workflow | `tests/test_workflow.py` | any | Real worker loop against a scripted provider double: gates, reject-and-rerun, pause/resume/cancel, runner-missing pause, budget pause with zero calls |
| Runner isolation | `tests/test_runner_isolation.py` | Linux as root (namespaces) | Real runner: no network or DNS, uid 20000, read-only system paths, memory limit, timeout, failing and empty test runs, path and symlink escapes |
| End to end | `tests/e2e/run_e2e.py` | a running stack | Over HTTP: login, CSRF, provider set-up, full job with one fix cycle, artifact checksums, audit trail |
| Docker stack | CI `docker-e2e` job | GitHub Actions | Images build; containers run with the intended isolation (`network none`, `cap_drop ALL`, read-only, no Docker socket); the end-to-end test passes inside Compose |
| UI | manual Playwright script | local | All 13 routes at 390 px and 1440 px without JavaScript errors; directive-to-release flow through the UI |

## Test doubles

`tests/e2e/scripted_ollama.py` is a **test double**. It speaks the Ollama
HTTP protocol and returns fixed JSON for each stage. Its first
implementation contains a deliberate bug, so that the testing stage fails,
a fix cycle runs, and the corrected code passes. It shows that the
orchestration, the runner and verification work. **It says nothing about
the quality of real model output.** Results from it are never presented as
real agent output.

## Commands

```bash
cd backend
python -m pytest                                                     # everything except runner isolation (when not root)
sudo -E env "PATH=$PATH" PYTHONPATH=$PWD python -m pytest tests/test_runner_isolation.py
python tests/e2e/scripted_ollama.py 127.0.0.1 11999 &               # test double
python tests/e2e/run_e2e.py --base http://127.0.0.1:8095 --host 127.0.0.1 --scheme http \
  --user <admin> --password <password> --double-url http://127.0.0.1:11999   # against a running stack
```

## Acceptance tests to run after deployment

These need the real environment and are owner-assisted.

1. `https://<HAL_DOMAIN>/` loads with a valid certificate; `/api/health`
   returns ok.
2. Sign in, enable TOTP, sign out, sign in with TOTP.
3. Security → Posture: every check is green.
4. Live Operations: the runner isolation checks are all green.
5. Add one real provider (Ollama over Tailscale costs nothing). Test the
   connection, then run a small directive on the Sandbox project to the
   release-candidate gate.
6. Add the GitHub token. Release Center lists the `android.yml` runs for
   Plot Armor Android. Import the `plot-armor-debug-apk` artifact.
7. Confirm that Midnight Protocol and Plot Armor still respond.
8. Run `deploy/backup.sh` and rehearse a restore on a copy.
