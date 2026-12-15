# Architecture

## Context

```
 Phone / desktop on the tailnet (PWA)
        │ HTTPS, tailnet only (Tailscale Serve, *.ts.net certificate)
        ▼
 ┌──────────────────────── OVH VPS ("COMMAND") ────────────────────────┐
 │ tailscaled ──► 127.0.0.1:8095 ──► api (FastAPI, uid 10001, RBAC)   │
 │                                │                                    │
 │                          SQLite /data (WAL)                         │
 │                                │                                    │
 │                              worker (uid 10001) ──► provider APIs   │
 │                                │   ▲                (HTTPS egress)  │
 │                      /exchange │   │ results                        │
 │                                ▼   │                                │
 │                              runner (network_mode: none)            │
 │                                                                     │
 │ Existing projects (Midnight Protocol, Plot Armor) are untouched.    │
 └──────────────────────────────┬──────────────────────────────────────┘
                                │ Tailscale (private)
                                ▼
                    Home workstation ("AI CORE")
                    Ollama :11434, ComfyUI :8188
```

The lab is one Docker Compose project, `hauratrons-ai-lab`, with its own
network, volumes and secret. It is published only on the tailnet with
Tailscale Serve; it has no public reverse-proxy route and never uses Funnel
([ADR-0001](security/ADR-0001-public-private-split.md)). It publishes only one
port, bound to loopback. Every API route passes the RBAC policy in
`hal/security/rbac.py` (deny by default, mandatory MFA, step-up for sensitive
actions).

## Components

| Component | Runs as | Network | Responsibility |
| --- | --- | --- | --- |
| `api` | uid 10001, read-only root FS | lab bridge, port 8095 on 127.0.0.1 | HTTP API, static web client, auth, SSE log streams |
| `worker` | uid 10001, read-only root FS | lab bridge, egress to the internet and the tailnet | Job loop, model calls, GitHub calls, artifact storage |
| `runner` | root with a minimal capability set, drops to uid 20000 per execution | **none** | Runs generated code with fixed profiles |

The api and worker share one image (`Dockerfile.app`) and the `/data`
volume. The runner has a separate image (`Dockerfile.runner`) and shares
only the `/exchange` volume with the worker. It never sees `/data`, the
master key or provider credentials.

## Data model

SQLite runs in WAL mode through SQLAlchemy 2.x and is stored in the
`hauratrons-ai-lab-data` volume. Main tables:

- Identity and security: `users`, `auth_sessions` (only token hashes are
  stored), `login_throttle`, `audit_events`.
- Configuration:
  - `settings`, including the global monthly limit;
  - `providers`, which hold encrypted secrets;
  - `model_prices`;
  - `agent_roles`, which assign a provider, model, prompt and output limit to
    each role.
- Production:
  - `projects`, `jobs`, `tasks` (one row per stage) and `log_entries`;
  - `provider_calls`, which hold tokens, cost and latency for every call;
  - `artifacts`, `executions` and `approvals`.
- Other sections: `knowledge_docs` and `devices`.
- Health: `heartbeats`, for the worker and the runner.

Artifacts are stored as files under `/data/artifacts/job-<id>/`, each with
a random prefix. The database records the SHA-256 hash, size and media type.
They are served only through authenticated download, preview and image
endpoints, which refuse any path outside the artifacts root.

## Workflow engine

There is no LangGraph or Celery. The engine is a small, database-backed
state machine (`hal/workflow/engine.py`), which suits a single-owner workload
and keeps every state transition inspectable.

### Pipelines

Defined in `hal/workflow/pipeline.py`.

`software` is used for Python projects. Its stages, in order:

1. requirements
2. market analysis
3. creative direction
4. architecture (optional owner gate)
5. asset generation (skipped when ComfyUI is not configured)
6. implementation
7. independent review
8. automated testing (runner)
9. build (runner)
10. release candidate (owner gate, always)

`planning` is used for Android and generic projects. It runs the first five
stages and ends with a planning report (owner gate). Android code is built by
GitHub Actions through the Release Center rather than generated in the lab.

### Mechanics

- The worker leases one runnable task at a time. A task is runnable when its
  dependencies have succeeded or been skipped. The lease lasts 20 minutes, so
  a crashed worker's task can be picked up again.
- Transient provider errors (timeouts, 429, 5xx, 529) are retried up to the
  job's `max_task_attempts` (default 3). Permanent errors fail the task.
- A failed review or failed tests start a **fix cycle**: implementation runs
  again with the findings, up to `max_fix_cycles` (default 2). After that the
  job fails. It never reports success it did not achieve.
- Gated stages create an `approvals` row and wait. Rejecting with feedback
  re-runs the stage with the feedback added to the prompt.
- Pause, resume and cancel are honoured between stages. Cancel is final.
- If the runner is unavailable or its isolation self-check fails, the job
  pauses with a `runner` approval. It does not skip the tests.
- Knowledge Base notes marked "use in prompts" are added to the prompts of
  the requirements, creative, architecture and implementation stages,
  limited to 8000 characters. Project notes come first, then the newest.

### Structured output

Language-model stages ask for JSON (native JSON mode where the provider
offers it). The JSON is validated against the schemas in
`hal/workflow/schemas.py`. Output that is invalid or truncated counts as a
retryable failure; it is never patched up silently.

## Provider adapters

`hal/providers/adapters.py` talks to each vendor's official HTTP API with
`httpx`. Redirects are disabled and timeouts are explicit.

| Kind | Endpoint | Auth | Notes |
| --- | --- | --- | --- |
| `openai` | Responses API | Bearer key | JSON mode via `text.format` |
| `anthropic` | Messages API | `x-api-key` | JSON instruction appended to the system prompt |
| `gemini` | `generateContent` | `x-goog-api-key` header (never in the URL) | `responseMimeType: application/json` |
| `ollama` | `/api/chat`, `/api/tags` | none (private network only) | free; URL must be private, loopback or Tailscale |
| `comfyui` | `/prompt`, `/history`, `/view` | none (private network only) | owner-supplied API-format workflow JSON |
| `github` | REST v2022-11-28 | fine-grained PAT | allow-listed repositories only |

Secrets are encrypted with MultiFernet. The master key is read from the
Docker secret `/run/secrets/hal_master_key`, and the key can be rotated.
The API only ever returns a hint made of the last four characters, such as `…9xQ2`.

## Runner protocol

1. The worker writes `inbox/.tmp-<id>/files/…` and `request.json` (profile
   and timeout), then renames the directory atomically to `inbox/<id>`.
2. The runner validates the request:
   - only regular files, with symlinks and special files skipped;
   - at most 300 files and 8 MB in total;
   - a known profile;
   - an id matching `^[a-f0-9]{32}$`.
3. It copies the files into a fresh directory on the `/sandbox` tmpfs
   (`noexec`, `nosuid`, `nodev`) and runs the profile through
   `sandbox_exec.py`. That script applies the rlimits (CPU time equal to the
   timeout, 1 GB address space, 64 MB file size, 64 processes, 256 open
   files, no core dumps) and umask 077, then drops to uid/gid 20000 with no
   supplementary groups. The runner kills the process group on timeout.
4. It writes `outbox/<id>/result.json` and hands ownership to the worker
   uid. The result holds status, exit code, stdout, stderr, duration and
   limits, plus the JUnit summary for tests or `package.zip` for builds. A
   test run that collects no tests counts as failed.
5. Every few seconds it writes a heartbeat containing an isolation
   self-check:
   - no network interfaces except loopback;
   - DNS and outbound TCP to public addresses fail;
   - the Docker socket is absent;
   - dropping to the sandbox uid works.

   It also records whether the root filesystem is read-only and the
   effective capabilities. The worker refuses to submit work when the
   heartbeat is older than 30 seconds or the self-check failed.

The profiles are fixed: `python-test` (pytest), `python-build` (compileall
and packaging with checksums) and `selftest-network`. The web interface can
never submit a command line.

## Web client

The web client is plain ES modules served by the api container, with no
build step and no third-party origins. The CSP is `default-src 'self'`: no
inline scripts or styles, so dynamic styling goes through CSSOM.

The visual language is a process "mimic board" from industrial control
rooms. The job pipeline is drawn as connected stage tiles with status lamps,
set in IBM Plex Sans Condensed with Plex Mono for logs. The layout responds
from 360 px phones to desktop.

Live logs use Server-Sent Events (`/api/jobs/{id}/stream` and
`/api/logs/stream`). Whether Tailscale Serve forwards them without buffering
has not been checked yet (see `docs/security/AUTH_ACCEPTANCE_TESTS.md`, deployed checks).
