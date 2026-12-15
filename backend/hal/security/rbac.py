"""Server-side role-based access control for every API route.

The policy is a single table, ``ROUTE_POLICY``, keyed by HTTP method and route
template. ``hal.api.deps.authorize`` runs before every route handler of the
included routers and enforces it:

* a route that is missing from the table is refused (deny by default), and a
  unit test fails when a new route is added without a policy entry;
* the session's role must hold the route's permission;
* every permission except ``SELF_ENROLL`` needs a session that passed MFA
  (TOTP or a user-verified passkey);
* permissions in ``STEP_UP`` additionally need a step-up within the last
  ``HAL_STEP_UP_MINUTES`` minutes.

Network membership (being on the tailnet) never grants anything here.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Perm(str, Enum):
    PUBLIC = "public"  # no session needed (health, sign-in ceremonies)
    SELF_ENROLL = "self.enroll"  # own account basics and first-factor enrolment; no MFA needed yet
    SELF = "self"  # own sessions, password, factors
    OVERVIEW_READ = "overview.read"
    OPS_READ = "ops.read"  # system status, live logs, runner executions
    PROJECT_READ = "project.read"
    PROJECT_WRITE = "project.write"
    JOB_READ = "job.read"
    JOB_RUN = "job.run"  # create, estimate, pause, resume, cancel, retry
    JOB_BUDGET = "job.budget"
    AGENT_READ = "agent.read"
    AGENT_WRITE = "agent.write"
    PROVIDER_READ = "provider.read"
    PROVIDER_WRITE = "provider.write"  # API keys, prices
    FINANCE_READ = "finance.read"
    FINANCE_WRITE = "finance.write"
    APPROVAL_READ = "approval.read"
    APPROVAL_DECIDE = "approval.decide"  # deployment and publication approvals
    ARTIFACT_READ = "artifact.read"
    KNOWLEDGE_READ = "knowledge.read"
    KNOWLEDGE_WRITE = "knowledge.write"
    DEVICE_READ = "device.read"
    DEVICE_WRITE = "device.write"  # infrastructure endpoints (Ollama, ComfyUI hosts)
    GITHUB_READ = "github.read"
    GITHUB_WRITE = "github.write"  # request workflow dispatches (each still needs an approval), import artifacts
    AUDIT_READ = "audit.read"
    SECURITY_POSTURE = "security.posture"
    USERS_MANAGE = "users.manage"


ROLES = ("owner", "collaborator", "viewer")

_VIEWER = {
    Perm.SELF_ENROLL, Perm.SELF, Perm.OVERVIEW_READ, Perm.PROJECT_READ, Perm.JOB_READ, Perm.AGENT_READ,
    Perm.ARTIFACT_READ, Perm.KNOWLEDGE_READ, Perm.GITHUB_READ,
}
_COLLABORATOR = _VIEWER | {Perm.PROJECT_WRITE, Perm.JOB_RUN, Perm.KNOWLEDGE_WRITE, Perm.APPROVAL_READ}
ROLE_PERMS: dict[str, frozenset[Perm]] = {
    "owner": frozenset(p for p in Perm if p is not Perm.PUBLIC),
    "collaborator": frozenset(_COLLABORATOR),
    "viewer": frozenset(_VIEWER),
}

# Sensitive operations: money, secrets, infrastructure, deployments, accounts.
STEP_UP: frozenset[Perm] = frozenset({
    Perm.JOB_BUDGET, Perm.AGENT_WRITE, Perm.PROVIDER_WRITE, Perm.FINANCE_WRITE, Perm.APPROVAL_DECIDE,
    Perm.DEVICE_WRITE, Perm.USERS_MANAGE,
})

# Routes on their own because step-up is needed only once a user already has a factor
# (adding a second passkey, replacing TOTP); during first enrolment it is not.
ENROLMENT_ROUTES: frozenset[tuple[str, str]] = frozenset({
    ("POST", "/api/auth/totp/setup"),
    ("POST", "/api/auth/totp/enable"),
    ("POST", "/api/auth/passkeys/register/options"),
    ("POST", "/api/auth/passkeys/register/verify"),
})

# Own-account routes that change factors or end other sessions once MFA exists: step-up.
SELF_STEP_UP_ROUTES: frozenset[tuple[str, str]] = frozenset({
    ("POST", "/api/auth/totp/disable"),
    ("DELETE", "/api/auth/passkeys/{credential_id}"),
})

ROUTE_POLICY: dict[tuple[str, str], Perm] = {
    # authentication
    ("GET", "/api/health"): Perm.PUBLIC,
    ("POST", "/api/auth/login"): Perm.PUBLIC,
    ("POST", "/api/auth/passkeys/login/options"): Perm.PUBLIC,
    ("POST", "/api/auth/passkeys/login/verify"): Perm.PUBLIC,
    ("POST", "/api/auth/logout"): Perm.SELF_ENROLL,
    ("GET", "/api/auth/me"): Perm.SELF_ENROLL,
    ("POST", "/api/auth/totp/setup"): Perm.SELF_ENROLL,
    ("POST", "/api/auth/totp/enable"): Perm.SELF_ENROLL,
    ("POST", "/api/auth/passkeys/register/options"): Perm.SELF_ENROLL,
    ("POST", "/api/auth/passkeys/register/verify"): Perm.SELF_ENROLL,
    ("POST", "/api/auth/password"): Perm.SELF,
    ("POST", "/api/auth/totp/disable"): Perm.SELF,
    ("GET", "/api/auth/passkeys"): Perm.SELF,
    ("DELETE", "/api/auth/passkeys/{credential_id}"): Perm.SELF,
    ("POST", "/api/auth/step-up"): Perm.SELF,
    ("POST", "/api/auth/step-up/passkey/options"): Perm.SELF,
    ("POST", "/api/auth/step-up/passkey/verify"): Perm.SELF,
    ("GET", "/api/security/sessions"): Perm.SELF,
    ("DELETE", "/api/security/sessions/{session_id}"): Perm.SELF,
    ("GET", "/api/security/audit"): Perm.AUDIT_READ,
    ("GET", "/api/security/posture"): Perm.SECURITY_POSTURE,
    # user management (owner only, step-up)
    ("GET", "/api/users"): Perm.USERS_MANAGE,
    ("POST", "/api/users"): Perm.USERS_MANAGE,
    ("PUT", "/api/users/{user_id}"): Perm.USERS_MANAGE,
    # overview and operations
    ("GET", "/api/system/status"): Perm.OPS_READ,
    ("GET", "/api/overview"): Perm.OVERVIEW_READ,
    ("GET", "/api/logs/stream"): Perm.OPS_READ,
    ("GET", "/api/logs/recent"): Perm.OPS_READ,
    ("GET", "/api/executions"): Perm.OPS_READ,
    ("GET", "/api/executions/{execution_id}"): Perm.OPS_READ,
    # providers and money
    ("GET", "/api/providers"): Perm.PROVIDER_READ,
    ("POST", "/api/providers"): Perm.PROVIDER_WRITE,
    ("PUT", "/api/providers/{provider_id}"): Perm.PROVIDER_WRITE,
    ("DELETE", "/api/providers/{provider_id}"): Perm.PROVIDER_WRITE,
    ("POST", "/api/providers/{provider_id}/test"): Perm.PROVIDER_WRITE,
    ("PUT", "/api/providers/{provider_id}/prices"): Perm.PROVIDER_WRITE,
    ("DELETE", "/api/providers/{provider_id}/prices/{model:path}"): Perm.PROVIDER_WRITE,
    ("GET", "/api/finance/summary"): Perm.FINANCE_READ,
    ("PUT", "/api/finance/settings"): Perm.FINANCE_WRITE,
    # agents
    ("GET", "/api/agents"): Perm.AGENT_READ,
    ("PUT", "/api/agents/{key}"): Perm.AGENT_WRITE,
    # projects and jobs
    ("GET", "/api/projects"): Perm.PROJECT_READ,
    ("POST", "/api/projects"): Perm.PROJECT_WRITE,
    ("POST", "/api/jobs"): Perm.JOB_RUN,
    ("POST", "/api/jobs/estimate"): Perm.JOB_RUN,
    ("GET", "/api/jobs"): Perm.JOB_READ,
    ("GET", "/api/jobs/{job_id}"): Perm.JOB_READ,
    ("POST", "/api/jobs/{job_id}/pause"): Perm.JOB_RUN,
    ("POST", "/api/jobs/{job_id}/resume"): Perm.JOB_RUN,
    ("POST", "/api/jobs/{job_id}/cancel"): Perm.JOB_RUN,
    ("POST", "/api/jobs/{job_id}/budget"): Perm.JOB_BUDGET,
    ("POST", "/api/tasks/{task_id}/retry"): Perm.JOB_RUN,
    ("GET", "/api/jobs/{job_id}/logs"): Perm.JOB_READ,
    ("GET", "/api/jobs/{job_id}/stream"): Perm.JOB_READ,
    # approvals (deployment, publication)
    ("GET", "/api/approvals"): Perm.APPROVAL_READ,
    ("POST", "/api/approvals/{approval_id}/{decision}"): Perm.APPROVAL_DECIDE,
    # artifacts
    ("GET", "/api/artifacts"): Perm.ARTIFACT_READ,
    ("GET", "/api/artifacts/{artifact_id}/download"): Perm.ARTIFACT_READ,
    ("GET", "/api/artifacts/{artifact_id}/image"): Perm.ARTIFACT_READ,
    ("GET", "/api/artifacts/{artifact_id}/preview"): Perm.ARTIFACT_READ,
    # knowledge base
    ("GET", "/api/knowledge"): Perm.KNOWLEDGE_READ,
    ("POST", "/api/knowledge"): Perm.KNOWLEDGE_WRITE,
    ("PUT", "/api/knowledge/{doc_id}"): Perm.KNOWLEDGE_WRITE,
    ("DELETE", "/api/knowledge/{doc_id}"): Perm.KNOWLEDGE_WRITE,
    # infrastructure devices
    ("GET", "/api/devices"): Perm.DEVICE_READ,
    ("POST", "/api/devices"): Perm.DEVICE_WRITE,
    ("PUT", "/api/devices/{device_id}"): Perm.DEVICE_WRITE,
    ("DELETE", "/api/devices/{device_id}"): Perm.DEVICE_WRITE,
    # GitHub (read-only views)
    ("GET", "/api/github/status"): Perm.GITHUB_READ,
    ("GET", "/api/github/repos/{owner}/{repo}/workflows"): Perm.GITHUB_READ,
    ("GET", "/api/github/repos/{owner}/{repo}/runs"): Perm.GITHUB_READ,
    ("GET", "/api/github/repos/{owner}/{repo}/pulls"): Perm.GITHUB_READ,
    ("GET", "/api/github/repos/{owner}/{repo}/pulls/{number}/checks"): Perm.GITHUB_READ,
    ("GET", "/api/github/repos/{owner}/{repo}/runs/{run_id}/artifacts"): Perm.GITHUB_READ,
    ("POST", "/api/github/repos/{owner}/{repo}/artifacts/{artifact_id}/import"): Perm.GITHUB_WRITE,
    ("POST", "/api/github/repos/{owner}/{repo}/workflows/{workflow_id}/dispatch"): Perm.GITHUB_WRITE,
    # release dashboard
    ("GET", "/api/releases"): Perm.PROJECT_READ,
}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    status: int = 200
    reason: str = ""
    step_up: bool = False


def rule_for(method: str, path: str) -> Perm | None:
    method = "GET" if method == "HEAD" else method
    return ROUTE_POLICY.get((method, path))


def role_allows(role: str, perm: Perm) -> bool:
    return perm in ROLE_PERMS.get(role, frozenset())


def decide(*, method: str, path: str, role: str, mfa_done: bool, has_factor: bool, step_up_fresh: bool) -> Decision:
    """Pure authorization decision for an authenticated session (unit-testable)."""
    method = "GET" if method == "HEAD" else method
    perm = rule_for(method, path)
    if perm is None:
        return Decision(False, 403, "This action is not permitted.")
    if perm is Perm.PUBLIC:
        return Decision(True)
    if not role_allows(role, perm):
        return Decision(False, 403, "Your role does not allow this action.")
    if not mfa_done and perm is not Perm.SELF_ENROLL:
        return Decision(False, 403, "Set up a passkey or an authenticator app before using the lab.")
    key = (method, path)
    needs_step_up = (
        perm in STEP_UP
        or key in SELF_STEP_UP_ROUTES
        or (key in ENROLMENT_ROUTES and has_factor)
    )
    if needs_step_up and not step_up_fresh:
        return Decision(False, 403, "Confirm it is you: verify with your passkey or a fresh authenticator code.",
                        step_up=True)
    return Decision(True)
