"""v0.2 command center additions: GitHub PR/CI views, pre-submission cost estimates, voice input policy."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from hal.github_client import GitHubClient, GitHubConfig, checks_verdict
from hal.providers.base import ProviderError

SECRET = "test-key-not-real-0123456789abcdefghijklmnopqrstuvwxyz"
SHA = "a" * 40
LLM_ROLES = ("product_analyst", "business_analyst", "creative_director", "architect", "developer", "reviewer")


# --- GitHub pull requests and checks (test double: httpx.MockTransport) ----------------------


def _fake_github(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    assert request.method == "GET", "the lab must never write to pull requests"
    if path == "/repos/o/r/pulls":
        assert request.url.params["state"] == "open"
        return httpx.Response(200, json=[{"number": 7, "title": "Feature", "state": "open", "draft": True, "merged_at": None,
                                          "head": {"ref": "feat", "sha": SHA}, "base": {"ref": "main"},
                                          "user": {"login": "someone"}, "updated_at": "2026-12-11T10:00:00Z",
                                          "html_url": "https://github.com/o/r/pull/7"}])
    if path == "/repos/o/r/pulls/7":
        return httpx.Response(200, json={"number": 7, "title": "Feature", "state": "open", "draft": True, "merged": False,
                                         "mergeable_state": "clean", "head": {"sha": SHA}, "html_url": "u"})
    if path == f"/repos/o/r/commits/{SHA}/check-runs":
        return httpx.Response(200, json={"check_runs": [
            {"name": "unit", "status": "completed", "conclusion": "success", "html_url": "x", "app": {"slug": "github-actions"}},
            {"name": "e2e", "status": "in_progress", "conclusion": None, "html_url": "y", "app": {"slug": "github-actions"}},
        ]})
    if path == f"/repos/o/r/commits/{SHA}/status":
        return httpx.Response(200, json={"statuses": [{"context": "legacy", "state": "success", "target_url": "z"}]})
    return httpx.Response(404, json={"message": "Not Found"})


def _gh(allowed: list[str] | None = None) -> GitHubClient:
    return GitHubClient(GitHubConfig(token="t", allowed_repos=allowed if allowed is not None else ["o/r"]),
                        client=httpx.Client(transport=httpx.MockTransport(_fake_github)))


def test_pull_requests_are_listed_read_only() -> None:
    prs = _gh().pulls("o/r")
    assert prs == [{"number": 7, "title": "Feature", "state": "open", "draft": True, "merged": False, "head": "feat",
                    "base": "main", "sha": SHA[:12], "author": "someone", "updated_at": "2026-12-11T10:00:00Z",
                    "html_url": "https://github.com/o/r/pull/7"}]


def test_pull_checks_combine_check_runs_and_statuses() -> None:
    out = _gh().pull_checks("o/r", 7)
    assert [c["name"] for c in out["checks"]] == ["unit", "e2e", "legacy"]
    assert out["verdict"] == "pending"
    assert out["sha"] == SHA[:12]


def test_github_reads_respect_the_allow_list() -> None:
    with pytest.raises(ProviderError):
        _gh(allowed=["o/other"]).pulls("o/r")
    with pytest.raises(ProviderError):
        _gh().pulls("o/r", state="merged")


@pytest.mark.parametrize("checks,verdict", [
    ([], "none"),
    ([{"status": "completed", "conclusion": "success"}, {"status": "completed", "conclusion": "skipped"}], "passing"),
    ([{"status": "completed", "conclusion": "failure"}, {"status": "queued", "conclusion": None}], "failing"),
    ([{"status": "queued", "conclusion": None}], "pending"),
])
def test_checks_verdict(checks: list, verdict: str) -> None:
    assert checks_verdict(checks) == verdict


def test_github_routes_need_a_session(app_client: TestClient) -> None:
    assert app_client.get("/api/github/repos/o/r/pulls").status_code == 401
    assert app_client.get("/api/github/repos/o/r/pulls/1/checks").status_code == 401


def test_github_routes_need_a_configured_provider(admin: TestClient) -> None:
    r = admin.get("/api/github/repos/o/r/pulls")
    assert r.status_code == 409


# --- cost estimate before a job is created -----------------------------------------------------


def _project_id(admin: TestClient, slug: str = "sandbox") -> int:
    return next(p["id"] for p in admin.get("/api/projects").json() if p["slug"] == slug)


def _assign_all(admin: TestClient, provider_id: int, model: str) -> None:
    for key in LLM_ROLES:
        r = admin.put(f"/api/agents/{key}", json={"provider_id": provider_id, "model": model, "max_output_tokens": 2000,
                                                   "system_prompt": "You are a test role."})
        assert r.status_code == 200, r.text


def test_estimate_lists_blockers_when_nothing_is_configured(admin: TestClient) -> None:
    r = admin.post("/api/jobs/estimate", json={"project_id": _project_id(admin), "directive": "Build a thing."})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pipeline"] == "software"
    assert body["single_pass_usd"] == 0
    assert any("No enabled provider" in b for b in body["blockers"])


def test_estimate_for_paid_provider_fails_closed_until_limit_is_set(admin: TestClient) -> None:
    prov = admin.post("/api/providers", json={"kind": "anthropic", "name": "Anthropic", "secret": SECRET}).json()
    _assign_all(admin, prov["id"], "test-model")
    body = admin.post("/api/jobs/estimate", json={"project_id": _project_id(admin), "directive": "x" * 3000}).json()
    assert any("No price" in b for b in body["blockers"])

    assert admin.put(f"/api/providers/{prov['id']}/prices",
                     json={"model": "test-model", "input_per_mtok_usd": 3.0, "output_per_mtok_usd": 15.0}).status_code == 200
    body = admin.post("/api/jobs/estimate", json={"project_id": _project_id(admin), "directive": "x" * 3000,
                                                  "budget_usd": 0.10}).json()
    assert body["uses_paid_providers"] is True
    assert any("global monthly limit" in b for b in body["blockers"])
    assert body["single_pass_usd"] > 0
    assert body["worst_case_usd"] > body["single_pass_usd"]
    assert body["budget_covers_single_pass"] is False

    assert admin.put("/api/finance/settings", json={"global_monthly_budget_usd": 25}).status_code == 200
    body = admin.post("/api/jobs/estimate", json={"project_id": _project_id(admin), "directive": "x" * 3000,
                                                  "budget_usd": 10}).json()
    assert body["blockers"] == []
    assert body["budget_covers_single_pass"] is True
    # Later stages carry upstream output, so they are estimated higher than the first stage.
    stages = {s["key"]: s for s in body["stages"]}
    assert stages["implementation"]["max_usd"] > stages["requirements"]["max_usd"]
    assert stages["testing"]["uses_model"] is False and stages["testing"]["max_usd"] == 0


def test_estimate_for_local_models_is_free(admin: TestClient) -> None:
    prov = admin.post("/api/providers", json={"kind": "ollama", "name": "Ollama", "base_url": "http://100.101.102.103:11434"}).json()
    _assign_all(admin, prov["id"], "qwen")
    body = admin.post("/api/jobs/estimate", json={"project_id": _project_id(admin), "directive": "Build a thing."}).json()
    assert body["uses_paid_providers"] is False
    assert body["worst_case_usd"] == 0
    assert body["blockers"] == []


def test_estimate_makes_no_provider_calls(admin: TestClient) -> None:
    from sqlalchemy import func, select

    from hal.db import session_scope
    from hal.models import Job, ProviderCall

    admin.post("/api/jobs/estimate", json={"project_id": _project_id(admin), "directive": "Build a thing."})
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(ProviderCall)) == 0
        assert db.scalar(select(func.count()).select_from(Job)) == 0


# --- voice input policy --------------------------------------------------------------------------


def test_microphone_is_allowed_only_for_this_origin(app_client: TestClient) -> None:
    policy = app_client.get("/api/health").headers["Permissions-Policy"]
    assert "microphone=(self)" in policy
    assert "camera=()" in policy and "geolocation=()" in policy
    csp = app_client.get("/api/health").headers["Content-Security-Policy"]
    assert "connect-src 'self'" in csp
