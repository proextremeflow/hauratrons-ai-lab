# Requirements

Source: the owner's directive "HAURATRONS AI LAB — Central Web Command
Center" and the Notion page "HAURATRONS AI LAB – Autonomous Production
Infrastructure". Each requirement lists its v0.1 status. "Verified" means
that an automated or manual test exercised it; see
[PROJECT_STATE.md](PROJECT_STATE.md) for how.

Status values:

- **Done**: implemented and verified.
- **Partial**: implemented with known gaps.
- **Stub**: an explicit placeholder that refuses to run.
- **Planned**: not started.

## R1 Purpose

| ID | Requirement | Status |
| --- | --- | --- |
| R1.1 | Sign in from Android phone and desktop | Done (responsive UI tested at 390 px and 1440 px in Chromium; not yet on a physical phone) |
| R1.2 | Submit one comprehensive product directive and start a controlled workflow | Done |
| R1.3 | Not a chatbot: an engineering control center | Done (pipeline, gates, logs, artifacts) |

## R2 Infrastructure

| ID | Requirement | Status |
| --- | --- | --- |
| R2.1 | Inspect the VPS before changes | Done as `deploy/preflight.sh` (read-only); **not yet run on the VPS** |
| R2.2 | Preserve Midnight Protocol and Plot Armor | Partial: the design isolates the lab and preflight detects conflicts; not yet exercised on the VPS |
| R2.3 | Separate Compose project, isolated services, persistent storage | Done (project `hauratrons-ai-lab`, own network and volumes); built and run in CI |
| R2.4 | Dedicated HTTPS hostname through the existing reverse proxy | Partial: Caddy site and installer written; not yet deployed |

## R3 AI integrations

| ID | Requirement | Status |
| --- | --- | --- |
| R3.1 | Provider-independent adapters | Done |
| R3.2 | OpenAI API | Partial: adapter tested against recorded protocol responses; no live call yet (no key) |
| R3.3 | Anthropic API | Partial: same as R3.2 |
| R3.4 | Google Gemini API | Partial: same as R3.2 |
| R3.5 | Ollama (local) | Partial: protocol exercised end to end against a scripted test double; no real Ollama yet |
| R3.6 | ComfyUI (remote asset generation) | Partial: adapter written; no live ComfyUI test |
| R3.7 | Codex CLI and Claude Code CLI | Planned (see the roadmap) |
| R3.8 | Admin UI for credentials, connectivity tests and spending limits | Done |
| R3.9 | Credentials never reach the browser | Done (tested) |

## R4 Interface sections

Command Center, Projects, Agent Registry, Live Operations, Asset Factory,
Knowledge Base, Testing Center, Release Center, Finance, IoT Devices and
Security: **Done**, all eleven present and rendered without errors.

The IoT section is an inventory only, and the Asset Factory depends on
ComfyUI.

## R5 Workflow

| ID | Requirement | Status |
| --- | --- | --- |
| R5.1 | Stages from directive to release candidate | Done |
| R5.2 | Persistent queue, live logs, agent status, dependencies | Done |
| R5.3 | Cost tracking, budget and retry limits | Done |
| R5.4 | Pause, resume, cancel and human approval gates | Done |
| R5.5 | Artifact management | Done |
| R5.6 | GitHub integration | Partial: workflows, runs, artifact import and approved dispatch implemented and unit-tested; no live call yet (no token) |
| R5.7 | Code runs only in isolated, restricted workspaces | Done (runner isolation tests) |

## R6 First vertical slice

| ID | Requirement | Status |
| --- | --- | --- |
| R6.1 | Admin authentication | Done |
| R6.2 | Directive submission and persistent job | Done |
| R6.3 | Real communication with at least one AI provider | **Open**: the full pipeline was exercised with a scripted Ollama-protocol test double. A call to a real model requires the owner's key or Ollama over Tailscale |
| R6.4 | Structured task generation | Done (schema-validated JSON) |
| R6.5 | A small coding task in an isolated workspace | Done |
| R6.6 | Automated verification | Done (pytest in the runner; failing code triggers a fix cycle) |
| R6.7 | Display of the artifact and logs | Done |
| R6.8 | Never simulate successful execution | Done: no code path marks a stage successful without a real result |

## R7 Android

| ID | Requirement | Status |
| --- | --- | --- |
| R7.1 | Plot Armor Android as the first reference project | Done (seeded project) |
| R7.2 | GitHub Actions builds and APK retrieval | Partial: implemented; untested against the live repository |
| R7.3 | Prepare Google Play Developer API | Stub (requirements documented in the UI) |
| R7.4 | Publication, production deployment and signing need explicit owner approval | Done: dispatch always needs approval; protected workflows need the name typed; the lab holds no signing keys |

## R8 Security

| ID | Requirement | Status |
| --- | --- | --- |
| R8.1 | Secure authentication | Done |
| R8.2 | HTTPS | Partial: by Caddy at deployment |
| R8.3 | Least-privilege credentials | Done (fine-grained PAT and repository allow-list documented and enforced) |
| R8.4 | Execution isolation | Done |
| R8.5 | Encrypted secret storage | Done |
| R8.6 | Audit logs | Done |
| R8.7 | No unrestricted shell from the web | Done |
| R8.8 | Docker socket never exposed | Done (asserted in CI) |
| R8.9 | Ollama and ComfyUI never public | Done (enforced by URL checks; documented network setup) |
| R8.10 | Private connectivity between the VPS and the workstation | Partial: Tailscale design documented; not set up yet |

## R9 Deployment and reporting

| ID | Requirement | Status |
| --- | --- | --- |
| R9.1 | Deploy the MVP to the VPS without interruption | **Blocked**: the build environment cannot reach the VPS. The owner runs `install.sh` (see DEPLOYMENT) |
| R9.2 | Working login URL | Blocked by R9.1 and the DNS record |
| R9.3 | Report missing credentials and blocked integrations precisely | Done (PROJECT_STATE) |

## Open questions for the owner

1. Final hostname: `ailab.hauratrons.pl` is proposed.
2. Is the VPS Caddy a systemd service or a container? Preflight will tell,
   but it decides between `--caddy-host` and the manual path.
3. Should the panel be public (password, TOTP, lockout) or tailnet-only?
4. Monthly budget: 500 PLN was proposed in Notion but not approved. The lab
   blocks paid calls until a limit is set.
5. Repository visibility: the repository is **public**, while the Notion
   plan intended private. No secrets are committed, but code and
   documentation are visible. Changing visibility is the owner's decision.
