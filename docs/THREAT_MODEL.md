# Threat model

Method: STRIDE per trust boundary, scoped to v0.1. Review this document
whenever a new provider, agent capability or network path is added.

The control-plane split (public portal vs. tailnet-only AI Lab), authentication,
RBAC and step-up are modelled in detail in
[security/THREAT_MODEL_CONTROL_PLANE.md](security/THREAT_MODEL_CONTROL_PLANE.md)
under [ADR-0001](security/ADR-0001-public-private-split.md).

## Assets

| Asset | Why it matters |
| --- | --- |
| Provider API keys (OpenAI, Anthropic, Gemini) | Direct financial loss if abused |
| GitHub token | Write access to Actions on owner repositories |
| Master key | Decrypts every stored secret and TOTP seed |
| Owner account, passkeys and sessions | Full control of the lab |
| Collaborator accounts | Limited control (projects, jobs); must never reach money, secrets, approvals or accounts |
| Source code and artifacts | Owner intellectual property |
| VPS and its other services | Midnight Protocol and Plot Armor must stay available and uncompromised |
| Home workstation | Runs Ollama and ComfyUI; holds personal data |
| Signing keys and store accounts | Not held by the lab in v0.1, by design |

## Trust boundaries

1. Tailnet device → Tailscale Serve on the VPS (HTTPS, tailnet certificate) → api on
   127.0.0.1. There is no public route (ADR-0001).
2. api/worker → external provider APIs (outbound HTTPS).
3. worker → runner, through the `/exchange` volume. **Model-generated code
   crosses this boundary and is treated as hostile.**
4. VPS → home workstation over Tailscale.
5. Lab containers → host and neighbouring Compose projects.

## Threats and controls

### 1. Web interface (tailnet only)

| Threat | Control |
| --- | --- |
| Reachability | Tailnet only: least-privilege Tailscale grants (`deploy/tailscale/policy.hujson`), no Funnel, no public DNS or reverse-proxy route; optional binding of each account to its Tailscale login |
| Credential stuffing or brute force | Argon2id; per-user lockout (5 failures → 15 min); per-IP throttle; generic error messages; mandatory second factor (passkey or single-use TOTP); every attempt audited |
| Privilege misuse by a signed-in user | Server-side RBAC on every route (deny by default), step-up for money, secrets, approvals, infrastructure and accounts; denials audited |
| Session theft | `__Host-` cookie that is HttpOnly, Secure and SameSite=Strict; only the SHA-256 of the token is stored; 12 h absolute and 60 min idle expiry; sessions listed and revocable; a password change revokes other sessions |
| CSRF | Synchroniser token in the `X-CSRF-Token` header, an Origin check and SameSite=Strict |
| XSS | CSP `default-src 'self'` with no `unsafe-inline`; DOM built with `textContent` only; no `innerHTML` |
| Clickjacking | `frame-ancestors 'none'` and `X-Frame-Options: DENY` |
| Host header attacks | `TrustedHostMiddleware` limited to `HAL_DOMAIN`; forwarded headers trusted only from the proxy gateway |
| Remote shell through the UI | No such endpoint. The runner accepts only fixed profiles. GitHub dispatch goes through an approval, and protected workflows need the workflow name typed |
| Path traversal in static files or artifacts | Paths are resolved and checked against their root (tested) |
| Oversized requests | 1 MB body limit in the app middleware; Pydantic length limits |

### 2. Provider calls

| Threat | Control |
| --- | --- |
| Key disclosure to the browser | Keys are write-only in the API; responses carry only a hint; secrets are redacted in audit details |
| Key disclosure at rest | MultiFernet encryption; the master key is a 0400 Docker secret owned by uid 10001 and never in the database or Git |
| Runaway spending | Budget checks before each call (job → provider → global); paid calls are blocked until a global limit is set; a paid model without a price is refused; retry and fix-cycle limits |
| SSRF through a provider URL | Paid providers require HTTPS; Ollama and ComfyUI URLs must resolve to private, loopback or Tailscale addresses; redirects are not followed |
| Prompt injection from the directive or knowledge notes | Model output is data. It is validated against JSON schemas, and code runs only in the runner. No model output selects a command, URL or credential |
| Hallucinated market facts | The market stage is marked unverified in the UI and the prompt demands a list of assumptions |

### 3. Runner (generated code)

| Threat | Control |
| --- | --- |
| Data exfiltration | `network_mode: none`, checked by a self-check before every use |
| Container escape through Docker | No Docker socket in any lab container (asserted in CI) |
| Privilege escalation | `cap_drop: ALL` plus a minimal set needed to drop privileges; `no-new-privileges`; execution as uid 20000 with no supplementary groups; read-only root FS; `noexec`, `nosuid`, `nodev` tmpfs |
| Resource exhaustion | rlimits (CPU, 1 GB address space, file size, processes, open files); container memory 1 GB, 1.5 CPUs, 256 PIDs; timeout with process-group kill |
| Host file exfiltration through symlinks in the request | The runner copies regular files only (tested) |
| Reading other requests or results | The inbox is not readable by the sandbox uid (tested) |
| Tampered results | The runner writes results; the worker treats them as data and never executes them |

Residual risk: kernel vulnerabilities shared with the host. Mitigations are
to keep the VPS kernel patched, and later to consider gVisor (`runsc`) as
the runner's runtime (see the roadmap).

### 4. Home workstation link

| Threat | Control |
| --- | --- |
| Public exposure of Ollama or ComfyUI | Both are reached only over Tailscale; the lab refuses public URLs for these kinds; the deployment guide says not to forward ports |
| Lateral movement from the VPS to the home network | Tailscale ACLs should allow the VPS only `tcp:11434` and `tcp:8188` on the workstation (see DEPLOYMENT) |

### 5. Neighbouring services on the VPS

| Threat | Control |
| --- | --- |
| Disrupting existing stacks | A separate Compose project, network, subnet and volumes; preflight detects port and subnet conflicts; install never touches other projects and never edits the host Caddy configuration (the lab is published with Tailscale Serve only) |
| Lab compromise spreading | Containers run as non-root with read-only root FS and memory and PID limits; only one loopback port is published |

## Data protection (GDPR)

The lab is a single-user tool, so the personal data it holds is the owner's
own: username, session IPs and audit trail.

- Session and audit records hold IP addresses for security purposes, which
  is a legitimate interest under Art. 6(1)(f).
- Knowledge notes carry a warning not to store personal data or secrets.
- Prompts are sent to third-party model providers, so the owner must not put
  personal data of others into directives. Provider data-processing terms
  apply.
- Voice dictation (v0.2) uses the browser's Web Speech API. The control asks
  for on-device recognition (`processLocally`) and refuses to start when the
  browser cannot guarantee it, unless the owner ticks "Allow the browser's
  cloud speech service" on that device. With that opt-in, audio goes to the
  browser vendor's speech service (Google, in Chrome). Audio never reaches
  the lab server; only the final text is submitted with the form. The
  `Permissions-Policy` header allows the microphone for the lab's own origin
  only.

## Open items

- Add an audit-log retention policy (for example 12 months) and a purge
  command.
- Encrypt off-site backups, for example with `age`, before they leave the
  VPS.
- Passkeys (WebAuthn) are implemented; decide whether TOTP stays allowed for owners
  or becomes collaborator-only.
