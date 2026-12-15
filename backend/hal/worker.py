"""Worker process: claims ready tasks and executes them one at a time."""

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import time
import traceback

from . import runner_client
from .config import get_settings
from .db import init_db, session_scope, utcnow
from .models import Heartbeat
from .security import crypto
from .workflow import engine, stages
from .workflow.pipeline import seed

_stop = False


def _handle_stop(*_: object) -> None:
    global _stop
    _stop = True


def _log(msg: str) -> None:
    sys.stdout.write(json.dumps({"ts": time.time(), "component": "worker", "msg": msg}) + "\n")
    sys.stdout.flush()


def beat(state: dict) -> None:
    ok, reason, hb = runner_client.readiness()
    with session_scope() as db:
        w = db.get(Heartbeat, "worker") or Heartbeat(component="worker")
        w.ts = utcnow()
        w.info = state
        db.merge(w)
        r = db.get(Heartbeat, "runner") or Heartbeat(component="runner")
        r.ts = utcnow()
        r.info = {"ready": ok, "reason": reason, "heartbeat": hb}
        db.merge(r)


def tick(state: dict) -> bool:
    """One scheduling round. Returns True when a task was executed."""
    with session_scope() as db:
        recovered = engine.recover_stale_leases(db)
        if recovered:
            _log(f"recovered {recovered} stale task lease(s)")
        engine.refresh_active_jobs(db)
    with session_scope() as db:
        task = engine.claim_next(db)
        task_id = task.id if task else None
        label = f"job {task.job_id} / {task.key}" if task else ""
    if task_id is None:
        return False
    state["current"] = label
    _log(f"executing {label}")
    try:
        stages.execute(task_id)
    except Exception:  # noqa: BLE001 - keep the worker alive; the stage was marked failed
        _log("unexpected error:\n" + traceback.format_exc())
    finally:
        state["current"] = ""
        state["executed"] = state.get("executed", 0) + 1
    with session_scope() as db:
        engine.refresh_active_jobs(db)
    return True


def main() -> None:
    settings = get_settings()
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    init_db()
    with session_scope() as db:
        seed(db)
    if not crypto.master_key_available():
        _log("WARNING: master key not available; providers with stored secrets cannot be used")
    state = {"pid": os.getpid(), "host": socket.gethostname(), "started": time.time(), "executed": 0, "current": ""}
    _log("worker started")
    last_beat = 0.0
    while not _stop:
        if time.time() - last_beat > 5:
            try:
                beat(state)
            except Exception:  # noqa: BLE001
                _log("heartbeat failed:\n" + traceback.format_exc())
            last_beat = time.time()
        try:
            worked = tick(state)
        except Exception:  # noqa: BLE001
            _log("scheduler error:\n" + traceback.format_exc())
            worked = False
        if not worked:
            time.sleep(settings.worker_poll_seconds)
    _log("worker stopped")


if __name__ == "__main__":
    main()
