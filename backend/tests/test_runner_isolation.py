"""The isolated runner, started for real in its own network and mount namespaces.

Needs root (CI runs it with sudo). Generated test files probe the sandbox from the inside: if any
restriction is missing, the submitted tests fail and so does this test.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

RUNNER_SRC = Path(__file__).resolve().parents[1] / "runner"


def _mount_points_to_protect() -> list[str]:
    """Mount points that hold the paths the probes try to write (root plus any separate mounts)."""
    targets = []
    for path in ("/", "/etc", "/root", "/opt", "/usr", "/var", "/home"):
        p = Path(path)
        while not os.path.ismount(p):
            p = p.parent
        if str(p) not in targets:
            targets.append(str(p))
    return targets


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory):
    if os.geteuid() != 0 or not shutil.which("unshare"):
        pytest.skip("needs root and unshare")
    base = Path(tempfile.mkdtemp(prefix="hal-runner-"))
    base.chmod(0o711)  # the sandbox user must be able to traverse to its workspace
    exchange, sandbox, code = base / "exchange", base / "sandbox", base / "code"
    # Like /opt/runner in the image: the sandbox uid must be able to read sandbox_exec.py, and a
    # checkout under a private home directory (mode 0750 on CI runners) is not traversable for it.
    code.mkdir(mode=0o755)
    for name in ("runner.py", "sandbox_exec.py"):
        shutil.copyfile(RUNNER_SRC / name, code / name)
        (code / name).chmod(0o644)
    runner_py = code / "runner.py"
    env = dict(os.environ, RUNNER_EXCHANGE=str(exchange), RUNNER_SANDBOX=str(sandbox), RUNNER_WORKER_UID="0",
               RUNNER_WORKER_GID="0", RUNNER_PYTHON=sys.executable)
    # Reproduce the container's view: a new network namespace (loopback only) and a private mount
    # namespace with a fresh /sys, an empty /run (no host Docker socket) and a read-only root
    # filesystem (compose: read_only: true). Only the test's own directory stays writable, like the
    # container's /exchange volume and /sandbox tmpfs. Host directory permissions differ between
    # machines (GitHub runners have world-writable paths), so the test must not depend on them.
    ro = " && ".join(f"mount -o remount,bind,ro {d}" for d in _mount_points_to_protect())
    cmd = ["unshare", "-n", "-m", "--propagation", "private", "sh", "-c",
           f"mount -t sysfs sysfs /sys && mount -t tmpfs -o size=1m tmpfs /run && "
           f"mount --bind {base} {base} && {ro} && exec {sys.executable} -I {runner_py}"]
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    deadline = time.time() + 20
    while not (exchange / "runner-heartbeat.json").exists():
        if time.time() > deadline or proc.poll() is not None:
            out = proc.stdout.read().decode() if proc.poll() is not None else ""
            pytest.fail(f"runner did not start: {out}")
        time.sleep(0.2)
    yield exchange
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture()
def client(runner: Path, env, monkeypatch: pytest.MonkeyPatch):
    from hal import runner_client
    from hal.config import reset_settings_cache

    monkeypatch.setenv("HAL_EXCHANGE_DIR", str(runner))
    reset_settings_cache()
    ok, reason, hb = runner_client.readiness()
    assert ok, reason
    return runner_client


def _run(client, files: dict[str, str], profile: str = "python-test", timeout: int = 60) -> dict:
    exec_id = client.submit([{"path": p, "content": c} for p, c in files.items()], profile, timeout)
    return client.wait(exec_id, timeout).data


def test_self_check_reports_isolation(client) -> None:
    iso = client.heartbeat()["isolation"]
    assert iso["network_isolated"] is True
    assert iso["docker_socket_present"] is False
    assert iso["privilege_drop"] is True


def test_generated_code_is_confined(client, runner: Path) -> None:
    probe = f'''
import os, socket, pytest

def test_runs_unprivileged():
    assert os.getuid() == 20000 and os.getgid() == 20000
    assert os.getgroups() == []

def test_no_network():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 53), timeout=3)
    with pytest.raises(OSError):
        socket.getaddrinfo("example.com", 443)

def test_cannot_read_the_exchange():
    with pytest.raises(PermissionError):
        os.listdir({str(runner / "inbox")!r})

def test_cannot_write_outside_the_workspace():
    for path in ("/etc/hal-probe", "/root/hal-probe", "/opt/hal-probe", "/usr/hal-probe"):
        with pytest.raises(OSError):
            open(path, "w")

def test_memory_is_limited():
    with pytest.raises(MemoryError):
        bytearray(3 * 1024 * 1024 * 1024)
'''
    d = _run(client, {"probe/__init__.py": "", "tests/test_probe.py": probe})
    assert d["status"] == "passed", d.get("stdout", "") + d.get("stderr", "")
    assert d["summary"]["tests"] == 5


def test_wall_clock_timeout_kills_the_run(client) -> None:
    started = time.time()
    d = _run(client, {"tests/test_sleep.py": "import time\n\ndef test_sleep():\n    time.sleep(120)\n"}, timeout=5)
    assert d["status"] == "timeout"
    assert time.time() - started < 40


def test_failing_tests_are_reported_as_failed(client) -> None:
    d = _run(client, {"tests/test_fail.py": "def test_fail():\n    assert 1 == 2\n"})
    assert d["status"] == "failed"
    assert d["summary"]["failures"] == 1


def test_no_tests_is_not_a_pass(client) -> None:
    d = _run(client, {"tests/test_empty.py": "# no tests here\n"})
    assert d["status"] == "failed"


def test_unknown_profile_is_refused(client) -> None:
    d = _run(client, {"x.py": "print(1)"}, profile="shell")
    assert d["status"] == "error"


def test_paths_cannot_escape_the_workspace(client, runner: Path) -> None:
    with pytest.raises(ValueError):
        client.submit([{"path": "../escape.py", "content": "x = 1"}], "python-test", 30)
    assert not [p for p in (runner / "inbox").iterdir() if p.name.startswith(".tmp-")]


def test_symlinks_in_a_request_are_not_followed(client, runner: Path) -> None:
    """Even a request written directly into the inbox cannot smuggle host files into the sandbox."""
    import json
    import uuid

    exec_id = uuid.uuid4().hex
    tmp = runner / "inbox" / f".tmp-{exec_id}"
    (tmp / "files" / "tests").mkdir(parents=True)
    (tmp / "files" / "secret.txt").symlink_to("/etc/shadow")
    (tmp / "files" / "tests" / "test_leak.py").write_text(
        "import os\n\ndef test_symlink_not_copied():\n    assert not os.path.exists('secret.txt')\n")
    (tmp / "request.json").write_text(json.dumps({"profile": "python-test", "timeout_s": 30}))
    os.replace(tmp, runner / "inbox" / exec_id)
    d = client.wait(exec_id, 30).data
    assert d["status"] in ("passed", "error"), d
    assert "root:" not in d.get("stdout", "")
