from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from hal.providers.base import ChatRequest, ProviderConfig, ProviderError

SECRET = "test-key-not-real-0123456789abcdefghijklmnopqrstuvwxyz"


# --- provider registry over the API -----------------------------------------------------------------

def test_provider_secret_is_never_returned(admin: TestClient) -> None:
    r = admin.post("/api/providers", json={"kind": "openai", "name": "OpenAI", "secret": SECRET})
    assert r.status_code == 200, r.text
    assert SECRET not in r.text
    listing = admin.get("/api/providers")
    assert SECRET not in listing.text and SECRET[-20:] not in listing.text
    p = listing.json()["providers"][0]
    assert p["has_secret"] is True and p["secret_hint"]

    from sqlalchemy import select

    from hal.db import session_scope
    from hal.models import Provider

    with session_scope() as db:
        stored = db.scalars(select(Provider)).one()
        assert SECRET not in stored.secret_enc


def test_cloud_providers_need_https_and_a_key(admin: TestClient) -> None:
    assert admin.post("/api/providers", json={"kind": "anthropic", "name": "A"}).status_code == 400
    r = admin.post("/api/providers", json={"kind": "openai", "name": "O", "secret": SECRET, "base_url": "http://api.openai.com/v1"})
    assert r.status_code == 400


@pytest.mark.parametrize("url", ["http://8.8.8.8:11434", "http://example.com:11434", "https://1.1.1.1"])
def test_private_only_providers_refuse_public_addresses(admin: TestClient, url: str) -> None:
    r = admin.post("/api/providers", json={"kind": "ollama", "name": "Ollama", "base_url": url})
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("url", ["http://100.101.102.103:11434", "http://192.168.1.20:8188", "http://127.0.0.1:11434"])
def test_private_only_providers_accept_private_addresses(admin: TestClient, url: str) -> None:
    r = admin.post("/api/providers", json={"kind": "ollama", "name": f"Ollama {url}", "base_url": url})
    assert r.status_code == 200, r.text


def test_github_allow_list_is_validated(admin: TestClient) -> None:
    bad = admin.post("/api/providers", json={"kind": "github", "name": "GH", "secret": "github_pat_x", "allowed_repos": ["not a repo"]})
    assert bad.status_code == 400
    good = admin.post("/api/providers", json={"kind": "github", "name": "GH", "secret": "github_pat_x",
                                              "allowed_repos": ["proextremeflow/plot-armor-android"]})
    assert good.status_code == 200


# --- budgets ----------------------------------------------------------------------------------------

def _job_and_provider(kind: str, budget: float = 1.0):
    from hal.db import init_db, session_scope
    from hal.models import Job, Project, Provider
    from hal.workflow.pipeline import seed

    init_db()
    with session_scope() as db:
        seed(db)
        project = db.query(Project).first()
        job = Job(project_id=project.id, title="t", directive="d" * 30, budget_usd=budget, created_by="t", options={})
        prov = Provider(kind=kind, name=kind, base_url="", enabled=True)
        db.add_all([job, prov])
        db.flush()
        return job.id, prov.id


def test_paid_calls_are_blocked_until_a_global_limit_is_set(env) -> None:
    from hal import finance
    from hal.db import session_scope
    from hal.models import Job, Provider, Setting

    jid, pid = _job_and_provider("openai")
    with session_scope() as db:
        with pytest.raises(finance.BudgetBlocked) as exc:
            finance.check_budget(db, db.get(Job, jid), db.get(Provider, pid), 0.01)
        assert exc.value.scope == "global"
        db.merge(Setting(key="global_monthly_budget_usd", value=20.0))
    with session_scope() as db:
        finance.check_budget(db, db.get(Job, jid), db.get(Provider, pid), 0.01)


def test_job_and_provider_limits(env) -> None:
    from hal import finance
    from hal.db import session_scope
    from hal.models import Job, Provider, ProviderCall, Setting

    jid, pid = _job_and_provider("anthropic", budget=0.05)
    with session_scope() as db:
        db.merge(Setting(key="global_monthly_budget_usd", value=100.0))
        with pytest.raises(finance.BudgetBlocked) as exc:
            finance.check_budget(db, db.get(Job, jid), db.get(Provider, pid), 0.06)
        assert exc.value.scope == "job"
        prov = db.get(Provider, pid)
        prov.monthly_budget_usd = 1.0
        db.add(ProviderCall(provider_id=pid, provider_name="anthropic", model="m", purpose="x", ok=True, cost_usd=0.99,
                            input_tokens=1, output_tokens=1, latency_ms=1))
    with session_scope() as db:
        with pytest.raises(finance.BudgetBlocked) as exc:
            finance.check_budget(db, db.get(Job, jid), db.get(Provider, pid), 0.02)
        assert exc.value.scope == "provider"


def test_local_models_are_free_and_not_blocked(env) -> None:
    from hal import finance
    from hal.db import session_scope
    from hal.models import Job, Provider

    jid, pid = _job_and_provider("ollama")
    with session_scope() as db:
        price = finance.price_for(db, db.get(Provider, pid), "llama")
        assert finance.estimate(price, 10_000, 4000) == 0
        finance.check_budget(db, db.get(Job, jid), db.get(Provider, pid), 0.0)


def test_paid_model_without_price_is_refused(env) -> None:
    from hal import finance
    from hal.db import session_scope
    from hal.models import Provider

    _, pid = _job_and_provider("gemini")
    with session_scope() as db:
        with pytest.raises(finance.PriceMissing):
            finance.price_for(db, db.get(Provider, pid), "gemini-model")


# --- adapters against recorded protocol shapes (no network) ------------------------------------------

def _adapter(kind: str, handler, secret: str = "key"):
    from hal.providers.adapters import ADAPTERS

    cfg = ProviderConfig(id=1, kind=kind, name=kind, base_url="http://127.0.0.1:9" if kind == "ollama" else "",
                         secret=secret, default_model="m", settings={})
    return ADAPTERS[kind](cfg, client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_openai_responses_api() -> None:
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"id": "resp_1", "model": "gpt-x", "status": "completed",
                                         "output": [{"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text", "text": '{"a": 1}'}]}],
                                         "usage": {"input_tokens": 12, "output_tokens": 5}})

    res = _adapter("openai", handler).chat(ChatRequest(system="s", user="u", model="gpt-x"))
    assert seen["url"] == "https://api.openai.com/v1/responses"
    assert seen["auth"] == "Bearer key"
    assert seen["body"]["instructions"] == "s" and seen["body"]["store"] is False
    assert seen["body"]["text"]["format"]["type"] == "json_object"
    assert (res.text, res.input_tokens, res.output_tokens) == ('{"a": 1}', 12, 5)


def test_anthropic_messages_api() -> None:
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["headers"] = req.headers
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"id": "msg_1", "model": "claude-x", "stop_reason": "end_turn",
                                         "content": [{"type": "text", "text": "{}"}], "usage": {"input_tokens": 7, "output_tokens": 2}})

    res = _adapter("anthropic", handler).chat(ChatRequest(system="s", user="u", model="claude-x", max_output_tokens=100))
    assert seen["headers"]["x-api-key"] == "key" and seen["headers"]["anthropic-version"] == "2023-06-01"
    # The Messages API has no JSON-mode flag, so the adapter adds the instruction to the system prompt.
    assert seen["body"]["system"].startswith("s\n") and "JSON" in seen["body"]["system"]
    assert seen["body"]["max_tokens"] == 100
    assert (res.text, res.input_tokens, res.output_tokens) == ("{}", 7, 2)


def test_gemini_generate_content() -> None:
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["key"] = req.headers["x-goog-api-key"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "STOP"}],
                                         "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3}})

    res = _adapter("gemini", handler).chat(ChatRequest(system="s", user="u", model="gemini-x"))
    assert seen["url"].endswith("/v1beta/models/gemini-x:generateContent")
    assert "key=" not in seen["url"] and seen["key"] == "key"
    assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert (res.input_tokens, res.output_tokens) == (9, 3)


def test_ollama_chat() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        assert body["format"] == "json" and body["stream"] is False
        return httpx.Response(200, json={"model": "llama", "message": {"content": "{}"}, "prompt_eval_count": 4, "eval_count": 1})

    res = _adapter("ollama", handler, secret=None).chat(ChatRequest(system="s", user="u", model="llama"))
    assert (res.text, res.input_tokens, res.output_tokens) == ("{}", 4, 1)


@pytest.mark.parametrize(("status", "transient"), [(429, True), (500, True), (529, True), (400, False), (401, False)])
def test_errors_are_classified_for_retry(status: int, transient: bool) -> None:
    adapter = _adapter("openai", lambda req: httpx.Response(status, json={"error": {"message": "nope"}}))
    with pytest.raises(ProviderError) as exc:
        adapter.chat(ChatRequest(system="s", user="u", model="m"))
    assert exc.value.transient is transient
    assert "key" not in str(exc.value).lower() or "api key" in str(exc.value).lower()


def test_redirects_are_not_followed() -> None:
    adapter = _adapter("openai", lambda req: httpx.Response(302, headers={"location": "https://evil.example/"}))
    with pytest.raises(ProviderError):
        adapter.chat(ChatRequest(system="s", user="u", model="m"))
