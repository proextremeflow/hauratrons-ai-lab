# Handover

For the next engineer or AI agent. That includes Claude Code running on the
VPS (`~/.npm-global/bin/claude`, tmux session `ai-lab`).

## Where things stand

- Branch `feature/mvp-vertical-slice` holds the complete v0.1 vertical
  slice. A pull request into `main` is open for owner review. **Do not merge
  it yourself.**
- What is verified and what is not: [PROJECT_STATE.md](PROJECT_STATE.md).
- Rules: [../AGENTS.md](../AGENTS.md).

## Next actions, in order

1. Check that CI on the pull request is still green (all three jobs passed
   on 2026-12-10). If it fails, fix it on the branch and do not deploy.
2. With the owner's go-ahead, deploy following [DEPLOYMENT.md](DEPLOYMENT.md):
   1. `cd ~/HAURATRONS && git clone … && cd hauratrons-ai-lab && git checkout feature/mvp-vertical-slice`
   2. `cd deploy && cp .env.example .env`, then set `HAL_DOMAIN`.
   3. Run `./preflight.sh` and **show the owner the summary** of
      `preflight-report.txt` before going on. Never paste the report into
      Git or into a public place.
   4. Run `./install.sh --tailscale-serve` after the owner approved it
      (tailnet-only, see `security/DEPLOYMENT_TAILNET.md`).
   5. The owner creates the admin account himself
      (`docker compose exec api hal-cli create-admin --username … --generate`),
      so the password is never in an agent transcript.
3. Run the post-deployment acceptance tests (TEST_PLAN), then update
   PROJECT_STATE with the results.
4. Continue with ROADMAP v0.2.

## Things that must not happen

- Restarting, recreating or pruning containers that do not belong to the
  `hauratrons-ai-lab` project.
- Editing the Midnight Protocol or Plot Armor Caddy sites.
- Committing `.env`, `deploy/secrets/`, `preflight-report.txt`, database
  files or any IP address.
- Exposing ports 11434 or 8188 anywhere except the tailnet.
- Calling paid APIs, dispatching release, signing or publishing workflows,
  or raising budgets without the owner's explicit approval.

## Useful commands (on the VPS, in `deploy/`)

```bash
docker compose ps
docker compose logs -f --tail 100 api worker runner
docker compose exec worker hal-cli runner-selftest   # the worker owns the exchange volume
docker compose exec api hal-cli provider-smoke --provider <name> --model <model>   # one real call, costs money for paid providers
./backup.sh
```
