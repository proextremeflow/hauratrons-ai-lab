"""End-to-end check of a running Hauratrons AI Lab installation.

Drives the public HTTP API like the web UI does: signs in, registers the scripted test double
(see scripted_ollama.py) as an Ollama provider, assigns every agent role to it, starts a job on
the Python sandbox project, approves the two gates and verifies the result: one fix cycle caused
by a real failing test in the isolated runner, a passing re-run, a build package and a release
candidate whose checksums match the downloaded files.

The model answers come from a TEST DOUBLE. This proves the platform mechanics, not any AI model.

    python run_e2e.py --base http://127.0.0.1:8095 --host ci.invalid \
        --user admin --password '...' --double-url http://scripted-double:11999
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time

import httpx


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--host", required=True, help="public host name the API expects (HAL_DOMAIN)")
    ap.add_argument("--scheme", default="https", help="scheme of HAL_PUBLIC_ORIGIN")
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--double-url", required=True)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--tailnet-login", default="",
                    help="value for the Tailscale-User-Login header (stands in for Tailscale Serve in CI)")
    a = ap.parse_args()

    origin = f"{a.scheme}://{a.host}"
    base_headers = {"Host": a.host, "Origin": origin}
    if a.tailnet_login:
        base_headers["Tailscale-User-Login"] = a.tailnet_login
    c = httpx.Client(base_url=a.base, headers=base_headers, timeout=30)

    def ok(r: httpx.Response) -> dict | list:
        if r.status_code >= 400:
            raise SystemExit(f"FAIL {r.request.method} {r.request.url.path}: {r.status_code} {r.text[:400]}")
        return r.json()

    # Cookies are Secure (__Host- prefix) because production runs behind HTTPS; carry the cookie by hand.
    r = c.post("/api/auth/login", json={"username": a.user, "password": a.password})
    data = ok(r)
    cookie = r.headers.get("set-cookie", "").split(";")[0]
    c.headers.update({"Cookie": cookie, "X-CSRF-Token": data["csrf_token"]})
    print("signed in")

    # A new account can do nothing until it enrols a second factor.
    assert data.get("enrolment_required") is True, data
    assert c.get("/api/providers").status_code == 403, "privileged endpoint reachable before MFA enrolment"
    import pyotp

    setup = ok(c.post("/api/auth/totp/setup", json={"password": a.password}))
    ok(c.post("/api/auth/totp/enable", json={"code": pyotp.TOTP(setup["secret"]).now()}))
    assert ok(c.get("/api/auth/me"))["mfa"] is True
    print("second factor enrolled; session upgraded (and freshly stepped up)")

    # unsafe request without CSRF header must be refused
    bad = httpx.post(f"{a.base}/api/projects", headers={**base_headers, "Cookie": cookie},
                     json={"name": "x", "slug": "xx", "kind": "python"})
    assert bad.status_code == 403, f"CSRF protection missing: {bad.status_code}"
    print("CSRF check refuses a request without the token")

    prov = ok(c.post("/api/providers", json={"kind": "ollama", "name": "TEST DOUBLE scripted", "base_url": a.double_url,
                                              "default_model": "scripted-test-double", "monthly_budget_usd": 0, "enabled": True}))
    prov = ok(c.post(f"/api/providers/{prov['id']}/test"))
    assert prov["last_test_ok"], prov["last_test_message"]
    print("test double reachable:", prov["last_test_message"])

    for role in ok(c.get("/api/agents")):
        ok(c.put(f"/api/agents/{role['key']}", json={"provider_id": prov["id"], "model": "scripted-test-double",
                                                     "max_output_tokens": 4000, "temperature": None,
                                                     "system_prompt": role["system_prompt"], "enabled": True}))
    project = next(p for p in ok(c.get("/api/projects")) if p["slug"] == "sandbox")
    job = ok(c.post("/api/jobs", json={"project_id": project["id"], "title": "E2E text statistics",
                                       "directive": "Build a small Python library that splits text into case-insensitive "
                                                    "words and reports counts. Standard library only, with tests.",
                                       "budget_usd": 1.0, "architecture_gate": True}))
    jid = job["id"]
    print("job", jid, "created")

    deadline = time.time() + a.timeout
    approved: set[int] = set()
    while time.time() < deadline:
        j = ok(c.get(f"/api/jobs/{jid}"))
        if j["status"] in ("completed", "failed", "cancelled"):
            break
        if j["status"] == "paused":
            raise SystemExit(f"FAIL job paused: {j['status_reason']}")
        for ap_ in j["approvals"]:
            if ap_["status"] == "pending" and ap_["kind"] == "stage_gate" and ap_["id"] not in approved:
                ok(c.post(f"/api/approvals/{ap_['id']}/approve", json={"note": "e2e"}))
                approved.add(ap_["id"])
                print("approved:", ap_["title"])
        time.sleep(2)
    j = ok(c.get(f"/api/jobs/{jid}"))
    print("final status:", j["status"], "-", j["status_reason"])
    assert j["status"] == "completed", "job did not complete"
    assert j["fix_cycles"] == 1, f"expected exactly one fix cycle, got {j['fix_cycles']}"

    tests = [e for e in j["executions"] if e["profile"] == "python-test"]
    assert [e["status"] for e in tests] == ["failed", "passed"], f"unexpected test runs: {[e['status'] for e in tests]}"
    print("isolated runner: first test run failed as scripted, fixed code passed")

    for art in j["artifacts"]:
        body = c.get(f"/api/artifacts/{art['id']}/download")
        assert body.status_code == 200, f"download {art['name']}: {body.status_code}"
        assert hashlib.sha256(body.content).hexdigest() == art["sha256"], f"checksum mismatch for {art['name']}"
    print(f"{len(j['artifacts'])} artifacts downloaded, checksums match")

    sec = c.get("/api/security/audit?limit=200")
    actions = {e["action"] for e in ok(sec)}
    for needed in ("login", "provider_create", "job_create", "approval_approve", "artifact_download"):
        assert needed in actions, f"audit log lacks {needed}"
    print("audit log records sign-in, provider, job, approvals and downloads")
    print("E2E PASSED (model answers came from the scripted test double)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
