# Claude Code instructions

Read [AGENTS.md](AGENTS.md) first. Its rules apply in full.

## Orientation

- Backend: `backend/hal/`. Start with `api/app.py` (routes and middleware),
  `worker.py` (job loop), `workflow/engine.py` and `workflow/stages.py`
  (pipeline) and `runner_client.py` (sandbox exchange).
- Runner: `backend/runner/runner.py`. It runs as a separate container with
  `network_mode: none`. Any change here is security-sensitive.
- Web client: `web/assets/js/`. Use the `add()` and `fill()` helpers from
  `dom.js`, never the native `Element.append` with arrays. Never use
  `innerHTML` or inline styles; CSP blocks them.
- Current state and open questions: `docs/PROJECT_STATE.md`.

## Commands

```bash
cd backend
python -m pytest                                   # unit, API, workflow tests
sudo -E env PYTHONPATH=$PWD python -m pytest tests/test_runner_isolation.py   # runner sandbox (root)
cd ../deploy && docker compose --env-file .env config -q                      # compose validation
```

## On the VPS

- The lab lives in its own Compose project, `hauratrons-ai-lab`. Never run
  `docker compose down`, `docker system prune` or a restart on any other
  project. Midnight Protocol and Plot Armor must keep running.
- Run `deploy/preflight.sh` before any change and read
  `deploy/preflight-report.txt`.
- The lab is tailnet-only (docs/security/ADR-0001-public-private-split.md):
  never add a public reverse-proxy route or use `tailscale funnel` for it.
  Every new API route needs an entry in `backend/hal/security/rbac.py`.
- Never print or copy `deploy/secrets/hal_master_key` anywhere.
