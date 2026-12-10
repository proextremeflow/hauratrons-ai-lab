"""Hauratrons AI Lab sandbox runner.

Runs agent-generated code in a container that has no network interface, no
Docker socket, no application secrets and a read-only root file system. The
runner talks to the worker only through files on a shared volume:

    /exchange/inbox/<id>/request.json + files/   written by the worker
    /exchange/inbox/<id>.cancel                  cancellation marker
    /exchange/outbox/<id>/result.json [+ files]  written by the runner
    /exchange/runner-heartbeat.json              status and isolation self-check

Only fixed execution profiles exist; a request cannot name a command. Each
execution runs as a separate unprivileged user (uid 20000) with CPU, memory,
file size, process and file descriptor limits and a wall-clock timeout, in a
private directory on a size-limited tmpfs. After every run all processes of
that user are killed and the directory is deleted.

Standard library only, so the runner image carries nothing but Python and pytest.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

VERSION = "0.1.0"
EXCHANGE = Path(os.environ.get("RUNNER_EXCHANGE", "/exchange"))
SANDBOX = Path(os.environ.get("RUNNER_SANDBOX", "/sandbox"))
SANDBOX_UID = int(os.environ.get("RUNNER_SANDBOX_UID", "20000"))
SANDBOX_GID = int(os.environ.get("RUNNER_SANDBOX_GID", "20000"))
WORKER_UID = int(os.environ.get("RUNNER_WORKER_UID", "10001"))
WORKER_GID = int(os.environ.get("RUNNER_WORKER_GID", "10001"))
PYTHON = os.environ.get("RUNNER_PYTHON", sys.executable)
SANDBOX_EXEC = str(Path(__file__).with_name("sandbox_exec.py"))
MAX_TIMEOUT = int(os.environ.get("RUNNER_MAX_TIMEOUT", "300"))
MAX_FILES = 300
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_OUTPUT_CHARS = 60_000
LIMITS = {"mem_mb": 1024, "fsize_mb": 64, "nproc": 64, "nofile": 256}
ID_RE = re.compile(r"^[a-f0-9]{32}$")
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".tmp", ".report"}

PROFILES = {
    # Runs the generated test suite.
    "python-test": [PYTHON, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=.report/junit.xml"],
    # Byte-compiles every module; the runner then packages the sources.
    "python-build": [PYTHON, "-m", "compileall", "-q", "."],
    # Fixed probe used by the smoke test: tries to reach the internet from inside the sandbox.
    "selftest-network": [
        PYTHON,
        "-c",
        "import socket,sys\n"
        "try:\n socket.create_connection(('1.1.1.1',53),timeout=3); print('NETWORK REACHABLE'); sys.exit(1)\n"
        "except OSError as e:\n print('network blocked:', type(e).__name__); sys.exit(0)",
    ],
}


def log(msg: str) -> None:
    sys.stdout.write(json.dumps({"ts": time.time(), "component": "runner", "msg": msg}) + "\n")
    sys.stdout.flush()


# --- isolation self-check ----------------------------------------------------


def self_check() -> dict:
    result: dict = {"checked_at": time.time(), "runner_uid": os.getuid()}
    reachable = []
    for host, port in (("1.1.1.1", 53), ("8.8.8.8", 443)):
        try:
            with socket.create_connection((host, port), timeout=2):
                reachable.append(f"{host}:{port}")
        except OSError:
            pass
    try:
        socket.getaddrinfo("example.com", 443)
        dns = True
    except OSError:
        dns = False
    try:
        ifaces = sorted(os.listdir("/sys/class/net"))
    except OSError:
        ifaces = []
    result["network_reachable"] = reachable
    result["dns_resolves"] = dns
    result["interfaces"] = ifaces
    result["network_isolated"] = not reachable and not dns and all(i == "lo" for i in ifaces)
    result["docker_socket_present"] = any(os.path.exists(p) for p in ("/var/run/docker.sock", "/run/docker.sock"))
    try:
        with open("/usr/.hal-rw-probe", "w"):
            pass
        os.unlink("/usr/.hal-rw-probe")
        result["root_fs_read_only"] = False
    except OSError:
        result["root_fs_read_only"] = True
    try:
        out = subprocess.run(
            [PYTHON, "-c", "import os;print(os.getuid())"],
            user=SANDBOX_UID, group=SANDBOX_GID, extra_groups=[], capture_output=True, text=True, timeout=10,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"}, cwd="/",
        )
        result["privilege_drop"] = out.stdout.strip() == str(SANDBOX_UID)
    except (OSError, subprocess.SubprocessError) as exc:
        result["privilege_drop"] = False
        result["privilege_drop_error"] = type(exc).__name__
    try:
        status = Path("/proc/self/status").read_text()
        result["cap_eff"] = re.search(r"CapEff:\s*([0-9a-f]+)", status).group(1)  # type: ignore[union-attr]
    except (OSError, AttributeError):
        result["cap_eff"] = "unknown"
    result["ok"] = (
        result["network_isolated"] and not result["docker_socket_present"] and result["privilege_drop"]
    )
    return result


def write_heartbeat(state: dict) -> None:
    tmp = EXCHANGE / ".runner-heartbeat.tmp"
    tmp.write_text(json.dumps(state))
    os.chmod(tmp, 0o644)
    os.replace(tmp, EXCHANGE / "runner-heartbeat.json")


# --- helpers -------------------------------------------------------------------


def _safe_rel(path: str) -> str | None:
    p = Path(path)
    if p.is_absolute() or not path or "\\" in path:
        return None
    parts = p.parts
    if any(part in ("..", "") or part.startswith("\x00") for part in parts):
        return None
    return str(p)


def _truncate(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT_CHARS else text[:MAX_OUTPUT_CHARS] + "\n[output truncated]"


def _kill_sandbox_user() -> None:
    """Kill every process of the sandbox user (including anything that escaped the process group)."""
    try:
        subprocess.run(
            [PYTHON, "-c", "import os,signal\ntry: os.kill(-1, signal.SIGKILL)\nexcept OSError: pass"],
            user=SANDBOX_UID, group=SANDBOX_GID, extra_groups=[], timeout=10, env={"PATH": "/usr/bin:/bin"}, cwd="/",
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _copy_inputs(src: Path, dst: Path) -> None:
    count = 0
    total = 0
    for root, dirs, files in os.walk(src, followlinks=False):
        for name in files:
            full = Path(root) / name
            st = full.lstat()
            if not stat.S_ISREG(st.st_mode):
                continue
            rel = _safe_rel(str(full.relative_to(src)))
            if rel is None:
                continue
            count += 1
            total += st.st_size
            if count > MAX_FILES or total > MAX_TOTAL_BYTES:
                raise ValueError("input exceeds file count or size limits")
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(full, target, follow_symlinks=False)
    for root, dirs, files in os.walk(dst):
        os.chown(root, SANDBOX_UID, SANDBOX_GID)
        os.chmod(root, 0o700)
        for name in files:
            os.chown(Path(root) / name, SANDBOX_UID, SANDBOX_GID)
            os.chmod(Path(root) / name, 0o600)


def _junit_summary(ws: Path) -> dict:
    path = ws / ".report" / "junit.xml"
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > 5 * 1024 * 1024:
            return {}
        root = ET.fromstring(path.read_bytes())
    except (OSError, ET.ParseError):
        return {}
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    keys = ("tests", "failures", "errors", "skipped")
    summary = {k: sum(int(s.get(k, 0) or 0) for s in suites) for k in keys}
    cases = []
    for case in root.iter("testcase"):
        outcome = "passed"
        for tag in ("failure", "error", "skipped"):
            if case.find(tag) is not None:
                outcome = tag
        cases.append({"name": f"{case.get('classname', '')}::{case.get('name', '')}", "outcome": outcome})
    summary["cases"] = cases[:200]
    return summary


def _package(ws: Path, dest: Path) -> dict:
    """Zip regular files of the workspace without following symlinks."""
    manifest = []
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(ws, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_PARTS and not (Path(root) / d).is_symlink())
            for name in sorted(files):
                full = Path(root) / name
                rel = str(full.relative_to(ws))
                fd = os.open(full, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as fh:
                    if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                        continue
                    data = fh.read(MAX_TOTAL_BYTES + 1)
                if len(data) > MAX_TOTAL_BYTES:
                    raise ValueError(f"{rel} is too large to package")
                zf.writestr(zipfile.ZipInfo(rel, date_time=(2020, 1, 1, 0, 0, 0)), data)
                manifest.append({"path": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return {"files": manifest}


# --- execution -----------------------------------------------------------------


def execute(exec_id: str, request: dict, inbox_dir: Path) -> dict:
    profile = request.get("profile")
    if profile not in PROFILES:
        return {"status": "error", "error": f"unknown profile {profile!r}"}
    timeout = max(5, min(int(request.get("timeout_s", 120)), MAX_TIMEOUT))
    base = SANDBOX / exec_id
    ws = base / "ws"
    out = base / "out"
    shutil.rmtree(base, ignore_errors=True)
    out.mkdir(parents=True, mode=0o700)
    ws.mkdir(mode=0o700)
    os.chmod(base, 0o711)
    _copy_inputs(inbox_dir / "files", ws)
    for d in (ws / ".tmp", ws / ".report"):
        d.mkdir(exist_ok=True)
        os.chown(d, SANDBOX_UID, SANDBOX_GID)
        os.chmod(d, 0o700)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(ws),
        "TMPDIR": str(ws / ".tmp"),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1" if profile != "python-build" else "",
        "PYTHONHASHSEED": "0",
        "PYTHONNOUSERSITE": "1",
    }
    env = {k: v for k, v in env.items() if v}
    cmd = [PYTHON, "-I", SANDBOX_EXEC, str(timeout), str(LIMITS["mem_mb"]), str(LIMITS["fsize_mb"]),
           str(LIMITS["nproc"]), str(LIMITS["nofile"]), "--", *PROFILES[profile]]
    cancel_marker = EXCHANGE / "inbox" / f"{exec_id}.cancel"
    started = time.monotonic()
    status = "error"
    exit_code = None
    with open(out / "stdout", "wb") as so, open(out / "stderr", "wb") as se:
        proc = subprocess.Popen(
            cmd, cwd=ws, env=env, stdin=subprocess.DEVNULL, stdout=so, stderr=se,
            user=SANDBOX_UID, group=SANDBOX_GID, extra_groups=[], start_new_session=True, close_fds=True,
        )
        while True:
            try:
                exit_code = proc.wait(timeout=0.5)
                status = "passed" if exit_code == 0 else "failed"
                break
            except subprocess.TimeoutExpired:
                pass
            if time.monotonic() - started > timeout:
                status = "timeout"
            elif cancel_marker.exists():
                status = "cancelled"
            else:
                continue
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            exit_code = proc.wait()
            break
    _kill_sandbox_user()
    duration_ms = int((time.monotonic() - started) * 1000)
    stdout = _truncate((out / "stdout").read_bytes().decode("utf-8", "replace"))
    stderr = _truncate((out / "stderr").read_bytes().decode("utf-8", "replace"))
    result = {"status": status, "exit_code": exit_code, "duration_ms": duration_ms, "stdout": stdout, "stderr": stderr,
              "limits": {**LIMITS, "timeout_s": timeout}}
    if profile == "python-test":
        result["summary"] = _junit_summary(ws)
        if status == "passed" and not result["summary"].get("tests"):
            result["status"] = "failed"
            result["error"] = "no tests were collected"
    if profile == "python-build" and status == "passed":
        result["package"] = _package(ws, out / "package.zip")
        result["outputs"] = ["package.zip"]
    return result


def publish(exec_id: str, result: dict) -> None:
    base = SANDBOX / exec_id
    tmp = EXCHANGE / "outbox" / f".tmp-{exec_id}"
    final = EXCHANGE / "outbox" / exec_id
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for name in result.get("outputs", []):
        shutil.copyfile(base / "out" / name, tmp / name, follow_symlinks=False)
    result["exec_id"] = exec_id
    result["runner_version"] = VERSION
    (tmp / "result.json").write_text(json.dumps(result))
    for p in [tmp, *tmp.iterdir()]:
        os.chown(p, WORKER_UID, WORKER_GID)
        os.chmod(p, 0o750 if p.is_dir() else 0o640)
    os.replace(tmp, final)


def prepare_exchange() -> None:
    for d in (EXCHANGE / "inbox", EXCHANGE / "outbox"):
        d.mkdir(parents=True, exist_ok=True)
        os.chown(d, WORKER_UID, WORKER_GID)
        os.chmod(d, 0o750)
    os.chown(EXCHANGE, WORKER_UID, WORKER_GID)
    os.chmod(EXCHANGE, 0o750)
    SANDBOX.mkdir(parents=True, exist_ok=True)
    os.chmod(SANDBOX, 0o711)


def main() -> None:
    if os.getuid() != 0:
        log("runner must start as root inside its container to drop privileges per execution")
        sys.exit(2)
    prepare_exchange()
    check = self_check()
    log(f"self-check: {json.dumps(check)}")
    state = {"version": VERSION, "pid": os.getpid(), "busy": False, "executed": 0, "isolation": check}
    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    last_hb = 0.0
    while not stop["flag"]:
        now = time.time()
        if now - last_hb > 3:
            if now - check["checked_at"] > 300:
                check = self_check()
                state["isolation"] = check
            state["ts"] = now
            write_heartbeat(state)
            last_hb = now
        pending = sorted(
            (p for p in (EXCHANGE / "inbox").iterdir() if p.is_dir() and ID_RE.match(p.name)),
            key=lambda p: p.stat().st_mtime,
        )
        if not pending:
            time.sleep(0.5)
            continue
        inbox_dir = pending[0]
        exec_id = inbox_dir.name
        state["busy"] = True
        state["ts"] = time.time()
        write_heartbeat(state)
        try:
            request = json.loads((inbox_dir / "request.json").read_text())
            log(f"execute {exec_id} profile={request.get('profile')}")
            result = execute(exec_id, request, inbox_dir)
        except Exception as exc:  # noqa: BLE001 - every failure must produce a result file
            result = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        try:
            publish(exec_id, result)
        except Exception as exc:  # noqa: BLE001
            log(f"publish failed for {exec_id}: {exc}")
        shutil.rmtree(inbox_dir, ignore_errors=True)
        (EXCHANGE / "inbox" / f"{exec_id}.cancel").unlink(missing_ok=True)
        shutil.rmtree(SANDBOX / exec_id, ignore_errors=True)
        state["busy"] = False
        state["executed"] += 1
        log(f"done {exec_id} status={result.get('status')}")
    log("runner stopped")


if __name__ == "__main__":
    main()
