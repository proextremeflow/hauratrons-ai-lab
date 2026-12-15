# Agent execution modes

Last checked: 2026-12-11. Vendor terms change; re-check the sources below
before enabling a mode.

The lab distinguishes two very different ways of running an "agent". They
have different security, billing and licensing properties and must never be
mixed up in the UI, the cost model or the documentation.

## Mode A: API agents (implemented)

The worker calls a vendor's HTTP API with a key that the owner entered in
Agent Registry. The key is encrypted at rest (Fernet, master key held as a
Docker secret), is decrypted only inside the API and worker processes, and is
never sent to the browser, the runner or generated code.

| Provider | Adapter | Endpoint | Billing | Verified live |
| --- | --- | --- | --- | --- |
| Anthropic | `anthropic` | Messages API | Pay-as-you-go API credits from the Claude Console | No (no key available) |
| OpenAI | `openai` | Responses API | Pay-as-you-go API credits from the OpenAI Platform | No (no key available) |
| Google Gemini | `gemini` | `generateContent` | Gemini API billing (Google AI Studio / Cloud) | No (no key available) |
| Local models | `ollama` | `/api/chat` over Tailscale or loopback | Free (owner's hardware) | No (needs the Tailscale link) |

All four adapters are unit-tested against mocked HTTP responses shaped like
each vendor's documented protocol (`tests/test_providers_and_finance.py`).
That proves request shape, usage parsing and error classification, not that a
real key works. The first live call of each provider must be recorded in
`PROJECT_STATE.md`.

Paid adapters fail closed:

- a model without an owner-entered price cannot be called;
- no paid call runs while the global monthly limit is 0 (the default);
- every call is checked against the job budget, the provider's monthly limit
  and the global limit before it is sent.

## Mode B: CLI coding agents (not implemented)

Claude Code and Codex CLI are local agent programs that read and edit a
working tree and run commands. They are not API adapters and are not wired
into the lab. The roadmap (v0.3) describes the sandbox they would need. The
facts that constrain that design:

### Claude Code

- Two authentication methods: OAuth with a Claude subscription plan, or an
  Anthropic API key.
- Anthropic's terms say OAuth authentication is intended for subscribers'
  ordinary use of Claude Code and Anthropic's own applications. Developers
  building products or services, including with the Agent SDK, should use an
  API key. Third parties may not route requests through Free, Pro, Max or
  Ultra plan credentials on behalf of users, or collect or store Claude.ai
  credentials or session tokens.
- Advertised plan usage limits assume ordinary, individual use.
- **Consequence for the lab:** a Claude subscription is not an API credit
  balance. The lab must not store or replay the owner's Claude.ai OAuth
  token. If Claude Code becomes a lab agent, it runs with an Anthropic API
  key under the same budget gates as Mode A, or the owner runs it
  interactively outside the lab and the lab only tracks the resulting pull
  request.
- Source: <https://code.claude.com/docs/en/legal-and-compliance>
  ("Authentication and credential use").

### Codex CLI

- Two sign-in methods: "Sign in with ChatGPT" (uses the ChatGPT plan's
  included credits) or an API key (billed through the OpenAI Platform at
  standard API rates).
- OpenAI recommends API key authentication for programmatic Codex CLI
  workflows such as CI/CD. ChatGPT sign-in needs a browser.
- Cached credentials sit in `~/.codex/auth.json` in plaintext unless the OS
  credential store is used. OpenAI advises not to expose Codex execution in
  untrusted or public environments.
- **Consequence for the lab:** an automated Codex agent uses an OpenAI API
  key, billed and limited like Mode A. A ChatGPT subscription does not give
  API credits.
- Source: <https://learn.chatgpt.com/docs/auth> (redirect target of
  `developers.openai.com/codex/auth`).

### What the lab offers today for CLI agents

- The owner, or an interactive Claude Code / Codex session, works on a
  feature branch and opens a pull request.
- The lab's Release Center shows the pull request and its CI checks
  (read-only: no comment, approval or merge).
- This keeps the multi-agent rule: agents work in isolated branches or
  worktrees, and merging stays with the owner.

## Never

- Never give provider keys, GitHub tokens or CLI credential files to the
  runner, to generated applications or to any workspace that executes
  generated code.
- Never expose an unauthenticated endpoint that starts an agent. All job
  creation goes through the owner session (password, optional TOTP, CSRF).
- Never describe a subscription plan as API budget in Finance.
