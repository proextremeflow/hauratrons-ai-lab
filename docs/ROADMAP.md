# Roadmap

Ordered by value to the owner. No item here is approved spending. Items that
add cost or touch production need owner approval first.

## v0.2: go live safely

- Deploy to the VPS and complete the post-deployment acceptance tests in
  TEST_PLAN.
- First real provider run. Ollama over Tailscale is free; then one paid
  provider under a small limit.
- Live GitHub test with Plot Armor Android: list runs and import the debug
  APK.
- Rehearse a backup restore, and add encrypted off-site backups (`age`).
- Add an audit-log retention policy and a purge command.

## v0.3: real agents

- **Codex CLI and Claude Code CLI as agents.** Run each CLI in a dedicated
  agent container:
  - no Docker socket and no host mounts;
  - egress allow-listed to the vendor API only, through an egress proxy;
  - a per-job ephemeral workspace;
  - the API key injected for one job only.

  The CLI's output becomes a patch that goes through the existing review,
  runner tests and gates. Use the vendors' official non-interactive modes.
- Multi-task implementation: loop over all planned tasks with per-task
  review and tests.
- Allow-listed dependency installation for the runner, from a local wheel
  cache that the worker prepares; the runner still has no network.
- gVisor (`runsc`) as the runner runtime, for stronger kernel isolation.

## v0.4: Android and release

- Branch and pull-request creation from lab jobs for GitHub projects. A pull
  request, never a merge.
- Google Play Developer API: upload to the internal testing track only.
  - The service account has release-manager rights on one app.
  - Every upload is an owner approval with the app name typed.
  - Signing stays with Play App Signing, so the lab never holds an upload
    key.
- Release notes and changelog generation as a stage.

## Later

- PostgreSQL and several workers.
- Passkeys (WebAuthn) as the second factor.
- Tailnet-only access mode with a DNS-01 certificate.
- IoT Devices: read-only telemetry over the tailnet first. Actuation only
  behind physical safeguards and per-command approval.
- A Knowledge Manager role that keeps project documentation in sync with a
  local model.
