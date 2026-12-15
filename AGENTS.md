# Rules for AI coding agents

These rules apply to every AI agent working on this repository: Codex,
Claude Code, Gemini or the lab's own agents. They come from the owner's
standing instructions. Where a rule and a request conflict, stop and ask the
owner.

## Workflow

- Work on a feature branch. Never commit directly to `main`.
- Open a pull request. Never merge, force-push or rewrite published history.
- Do not deploy, publish, sign, change prices or spend money without the
  owner's explicit approval in the current conversation.
- Do not create repositories or change repository visibility.
- Write code, comments, commit messages and technical documentation in
  English. Talk to the owner in Polish.
- Record unclear requirements as open questions in
  `docs/PROJECT_STATE.md`. Do not guess silently.

## Honesty

- Never describe untested functionality as working. Update the verification
  table in `docs/PROJECT_STATE.md` with what you actually ran and how.
- Never simulate a successful agent execution, test run or build. A stage
  that cannot run must fail or pause with a clear reason.
- Test doubles are allowed only in tests and must be labelled as test doubles.

## Security

- Never commit secrets, API keys, passwords, `.env` files, master keys,
  database files or server IP addresses. CI scans for these.
- Never expose the Docker socket to the runner or any agent workspace.
- Never add an endpoint that runs arbitrary shell commands from the web
  interface. The runner executes fixed profiles only.
- Ollama and ComfyUI must stay reachable only over private addresses
  (Tailscale or loopback). Do not publish their ports.
- Keep the Content Security Policy strict: no inline scripts or styles, no
  third-party origins.
- Pin dependencies with hashes (`uv pip compile --generate-hashes`) and pin
  GitHub Actions by commit SHA.

## Quality bar

- Run `python -m pytest` in `backend/` before every commit. Run the runner
  isolation tests as root when you touch `backend/runner/` or
  `hal/runner_client.py`.
- Run `node --check` on changed JavaScript and `shellcheck` on changed shell
  scripts.
- Follow current EU requirements that apply to the change (GDPR data
  minimisation, Cyber Resilience Act secure-by-default expectations).
  Prefer the more secure default when in doubt.
- Documentation is part of the change. Update the affected file in `docs/`.
