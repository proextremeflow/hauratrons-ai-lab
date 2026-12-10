"""Workflow engine driven by the real worker loop, with the scripted test double as the model.

Without an isolated runner the platform must stop before executing generated code and ask the
owner, instead of skipping or faking the test stage.
"""

from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from .e2e import scripted_ollama


@pytest.fixture()
def double_url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), scripted_ollama.Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _configure(admin: TestClient, url: str) -> int:
    prov = admin.post("/api/providers", json={"kind": "ollama", "name": "TEST DOUBLE", "base_url": url}).json()
    assert admin.post(f"/api/providers/{prov['id']}/test").json()["last_test_ok"]
    for role in admin.get("/api/agents").json():
        r = admin.put(f"/api/agents/{role['key']}", json={"provider_id": prov["id"], "model": scripted_ollama.MODEL,
                                                         "system_prompt": role["system_prompt"]})
        assert r.status_code == 200
    project = next(p for p in admin.get("/api/projects").json() if p["slug"] == "sandbox")
    job = admin.post("/api/jobs", json={"project_id": project["id"], "title": "Text statistics",
                                        "directive": "Build a small Python library for word statistics, with tests.",
                                        "budget_usd": 1.0, "architecture_gate": True})
    assert job.status_code == 200, job.text
    return job.json()["id"]


def _run_worker(max_ticks: int = 40) -> None:
    from hal import worker

    state: dict = {}
    for _ in range(max_ticks):
        if not worker.tick(state):
            break


def test_job_stops_for_owner_without_isolated_runner(admin: TestClient, double_url: str) -> None:
    jid = _configure(admin, double_url)
    _run_worker()
    job = admin.get(f"/api/jobs/{jid}").json()
    assert job["status"] == "awaiting_approval"
    gate = next(a for a in job["approvals"] if a["status"] == "pending")
    assert gate["kind"] == "stage_gate" and "architecture" in gate["title"].lower()
    by_key = {t["key"]: t for t in job["tasks"]}
    assert by_key["requirements"]["status"] == "succeeded"
    assert by_key["asset_generation"]["status"] == "skipped"  # no ComfyUI configured: recorded, not faked
    assert by_key["implementation"]["status"] == "pending"

    # reject with feedback: the architecture stage runs again with the owner's note
    r = admin.post(f"/api/approvals/{gate['id']}/reject", json={"note": "Keep it to one module."})
    assert r.status_code == 200
    _run_worker()
    job = admin.get(f"/api/jobs/{jid}").json()
    arch = next(t for t in job["tasks"] if t["key"] == "architecture")
    assert "Keep it to one module." in (arch["feedback"] or "")
    gate = next(a for a in job["approvals"] if a["status"] == "pending")
    admin.post(f"/api/approvals/{gate['id']}/approve", json={})
    _run_worker()

    job = admin.get(f"/api/jobs/{jid}").json()
    by_key = {t["key"]: t for t in job["tasks"]}
    assert by_key["implementation"]["status"] == "succeeded"
    assert by_key["review"]["status"] == "succeeded"
    # no runner heartbeat: the test stage must not pass, and the owner is asked
    assert by_key["testing"]["status"] != "succeeded"
    assert job["status"] == "paused"
    pending = [a for a in job["approvals"] if a["status"] == "pending"]
    assert pending and pending[0]["kind"] == "runner"
    assert not job["executions"] or all(e["status"] != "passed" for e in job["executions"])
    assert any(a["name"] == "source.zip" for a in job["artifacts"])


def test_pause_resume_and_cancel(admin: TestClient, double_url: str) -> None:
    jid = _configure(admin, double_url)
    assert admin.post(f"/api/jobs/{jid}/pause").json()["status"] == "paused"
    _run_worker()
    job = admin.get(f"/api/jobs/{jid}").json()
    assert all(t["status"] in ("pending", "ready") for t in job["tasks"]), "a paused job must not run stages"
    assert admin.post(f"/api/jobs/{jid}/resume").json()["status"] in ("queued", "running")
    assert admin.post(f"/api/jobs/{jid}/cancel").json()["status"] == "cancelled"
    _run_worker()
    job = admin.get(f"/api/jobs/{jid}").json()
    assert all(t["status"] in ("cancelled", "pending", "ready", "skipped") for t in job["tasks"])
    assert admin.post(f"/api/jobs/{jid}/resume").status_code == 409


def test_paid_provider_without_limit_pauses_the_job(admin: TestClient) -> None:
    prov = admin.post("/api/providers", json={"kind": "openai", "name": "OpenAI", "secret": "sk-test-x"}).json()
    admin.put(f"/api/providers/{prov['id']}/prices", json={"model": "gpt-test", "input_per_mtok_usd": 1, "output_per_mtok_usd": 2})
    for role in admin.get("/api/agents").json():
        admin.put(f"/api/agents/{role['key']}", json={"provider_id": prov["id"], "model": "gpt-test", "system_prompt": role["system_prompt"]})
    project = next(p for p in admin.get("/api/projects").json() if p["slug"] == "sandbox")
    jid = admin.post("/api/jobs", json={"project_id": project["id"], "title": "Blocked job",
                                        "directive": "Anything at all, long enough to be accepted.", "budget_usd": 1.0}).json()["id"]
    _run_worker(5)
    job = admin.get(f"/api/jobs/{jid}").json()
    assert job["status"] == "paused"
    assert "global monthly limit" in job["status_reason"].lower()
    assert job["calls"] == []  # nothing was sent to the provider
