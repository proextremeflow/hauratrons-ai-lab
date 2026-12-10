"""Worker side of the file-exchange protocol with the sandbox runner.

The worker never executes generated code itself. It writes a request
directory into ``/exchange/inbox`` (atomically, via rename) and waits for the
runner to publish ``/exchange/outbox/<id>/result.json``.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import get_settings

HEARTBEAT_MAX_AGE = 30.0


class RunnerUnavailable(Exception):
    pass


class ExecutionAborted(Exception):
    pass


@dataclass
class RunnerResult:
    exec_id: str
    data: dict[str, Any]
    outputs: dict[str, bytes]


def heartbeat() -> dict[str, Any] | None:
    path = get_settings().exchange_dir / "runner-heartbeat.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def readiness() -> tuple[bool, str, dict[str, Any] | None]:
    hb = heartbeat()
    if hb is None:
        return False, "The runner has not reported a heartbeat. Is the runner container running?", None
    age = time.time() - float(hb.get("ts", 0))
    if age > HEARTBEAT_MAX_AGE:
        return False, f"The runner heartbeat is {int(age)} s old.", hb
    iso = hb.get("isolation") or {}
    if not iso.get("ok"):
        problems = []
        if not iso.get("network_isolated"):
            problems.append("the runner has network access")
        if iso.get("docker_socket_present"):
            problems.append("a Docker socket is visible in the runner")
        if not iso.get("privilege_drop"):
            problems.append("the runner cannot drop privileges for executions")
        reason = "Runner isolation check failed: " + ", ".join(problems or ["unknown reason"]) + "."
        if get_settings().allow_unisolated_runner:
            return True, reason + " Allowed because HAL_ALLOW_UNISOLATED_RUNNER is set (development only).", hb
        return False, reason, hb
    return True, "Runner is isolated and ready.", hb


def submit(files: list[dict[str, str]], profile: str, timeout_s: int) -> str:
    ok, reason, _ = readiness()
    if not ok:
        raise RunnerUnavailable(reason)
    inbox = get_settings().exchange_dir / "inbox"
    exec_id = uuid.uuid4().hex
    tmp = inbox / f".tmp-{exec_id}"
    (tmp / "files").mkdir(parents=True)
    try:
        for f in files:
            target = (tmp / "files" / f["path"]).resolve()
            if (tmp / "files").resolve() not in target.parents:
                raise ValueError(f"unsafe path {f['path']!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f["content"], encoding="utf-8")
        (tmp / "request.json").write_text(json.dumps({"profile": profile, "timeout_s": timeout_s}))
        os.replace(tmp, inbox / exec_id)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return exec_id


def wait(exec_id: str, timeout_s: int, should_abort: Callable[[], bool] | None = None) -> RunnerResult:
    ex = get_settings().exchange_dir
    outbox = ex / "outbox" / exec_id
    deadline = time.monotonic() + timeout_s + 60  # runner enforces its own timeout; this is a backstop
    cancelled = False
    while time.monotonic() < deadline:
        if (outbox / "result.json").exists():
            data = json.loads((outbox / "result.json").read_text())
            outputs = {}
            for name in data.get("outputs", []):
                p = outbox / Path(name).name
                if p.is_file():
                    outputs[p.name] = p.read_bytes()
            shutil.rmtree(outbox, ignore_errors=True)
            if cancelled:
                raise ExecutionAborted("execution cancelled")
            return RunnerResult(exec_id, data, outputs)
        if not cancelled and should_abort and should_abort():
            (ex / "inbox" / f"{exec_id}.cancel").write_text("cancel")
            cancelled = True
        time.sleep(0.5)
    (ex / "inbox" / f"{exec_id}.cancel").write_text("timeout")
    raise RunnerUnavailable(f"no result from the runner for execution {exec_id}")
