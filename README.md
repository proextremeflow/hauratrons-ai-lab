# Hauratrons AI Lab

A private web command center for orchestrating AI agents through a controlled
software production workflow. It is owned and operated by Hauratrons
Interactive Studio. It is a single-owner tool: it is not a chatbot and not a
multi-tenant service.

You sign in from a phone or desktop and submit one product directive. The lab
then takes it through requirements, analysis, creative direction,
architecture, implementation, independent review, tests in an isolated
runner, a build and a release candidate. Every model call, cost, log line,
artifact and owner decision is recorded.

> **Status: v0.1 MVP (vertical slice).** Read
> [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md) before relying on any
> feature. It records what has been verified, how it was verified, and what
> has not been tested yet.

## What works in v0.1

- Owner authentication:
  - Argon2id passwords and optional TOTP 2FA.
  - `__Host-` session cookies with CSRF protection.
  - Lockout and throttling.
  - An audit log.
- Encrypted provider credentials (Fernet, with a master key held as a Docker
  secret). Keys are never returned to the browser.
- Provider adapters for OpenAI, Anthropic, Google Gemini, Ollama, ComfyUI and
  GitHub, with connection tests, per-model prices and budget limits.
- Paid model calls fail closed until the owner sets a global monthly limit.
- A persistent job queue and worker. Jobs support:
  - stage dependencies, retries and fix cycles;
  - pause, resume and cancel;
  - owner approval gates;
  - live logs over Server-Sent Events.
- Generated code runs only in a separate runner container. The runner has no
  network, a read-only root filesystem, a per-execution unprivileged uid and
  resource limits.
- The Release Center:
  - Lists GitHub Actions workflows and runs for allow-listed repositories.
  - Imports APK artifacts.
  - Requests workflow runs only through an owner approval.
- v0.2 additions (branch `feature/command-center-v0.2`):
  - voice dictation of directives, on-device by default;
  - a cost estimate and a list of blockers before a job is queued;
  - read-only pull request and CI check status in the Release Center.
- Eleven sections: Command Center, Projects, Agent Registry, Live Operations,
  Asset Factory, Knowledge Base, Testing Center, Release Center, Finance, IoT
  Devices and Security.

## What is not in v0.1

- Codex CLI and Claude Code CLI agents. The provider APIs are supported; the
  CLI agents need their own sandbox design (see the roadmap).
- Google Play publishing. The integration is an explicit stub that refuses to
  run.
- IoT device control. The IoT section is an inventory only.
- Code generation for Android projects inside the lab. Android projects use
  GitHub Actions builds, and lab jobs for them stop at a planning report.

## Repository layout

| Path | Contents |
| --- | --- |
| `backend/hal/` | FastAPI app, worker, workflow engine, provider adapters, security |
| `backend/runner/` | Sandbox runner (separate container, no network) |
| `backend/tests/` | Unit, API, workflow, runner-isolation and end-to-end tests |
| `web/` | Browser client (plain ES modules, no build step, strict CSP) |
| `deploy/` | Dockerfiles, Compose project, Tailscale policy (grants as code), preflight, install and backup scripts |
| `docs/` | Architecture, threat model, deployment, test plan and project state |
| `.github/workflows/ci.yml` | Unit tests, static checks, and a Docker end-to-end run |

## Documentation

- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md): the owner's directive mapped to the implementation.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, data flow, workflow engine.
- [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md): assets, threats and controls.
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): installing on the VPS next to existing services.
- [docs/COST_MODEL.md](docs/COST_MODEL.md): how spending is estimated, recorded and limited.
- [docs/TEST_PLAN.md](docs/TEST_PLAN.md): test levels and how to run them.
- [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md): verification status of each feature.
- [docs/ROADMAP.md](docs/ROADMAP.md): planned work.
- [docs/AGENT_EXECUTION_MODES.md](docs/AGENT_EXECUTION_MODES.md): API agents versus Claude Code / Codex CLI, billing and licensing.
- [docs/REPOSITORY_EXPOSURE.md](docs/REPOSITORY_EXPOSURE.md): public repository review and visibility proposal.
- [docs/HANDOVER.md](docs/HANDOVER.md): instructions for the next engineer or agent.
- [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md): rules for AI coding agents working on this repository.

## Quick start (local development)

```bash
cd backend
python3.12 -m venv .venv && . .venv/bin/activate
pip install --require-hashes --no-deps -r requirements-test.lock
python -m pytest            # runner isolation tests are skipped unless run as root
```

Production deployment uses Docker Compose. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Licence

Proprietary. Copyright Hauratrons Interactive Studio. The bundled IBM Plex
fonts are licensed under the SIL Open Font License 1.1
(`web/assets/fonts/OFL-IBM-Plex.txt`).
