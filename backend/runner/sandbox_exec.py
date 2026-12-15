"""Applies resource limits to itself, then replaces itself with the target command.

Started by the runner as the unprivileged sandbox user, so untrusted code
never runs with limits applied from a multi-threaded parent (no preexec_fn).

Usage: sandbox_exec.py <cpu_s> <mem_mb> <fsize_mb> <nproc> <nofile> -- <command> [args...]
Standard library only.
"""

import os
import resource
import sys


def main() -> None:
    try:
        sep = sys.argv.index("--")
    except ValueError:
        sys.stderr.write("sandbox_exec: missing -- separator\n")
        sys.exit(126)
    cpu_s, mem_mb, fsize_mb, nproc, nofile = (int(x) for x in sys.argv[1:sep])
    cmd = sys.argv[sep + 1 :]
    if not cmd:
        sys.exit(126)
    limits = [
        (resource.RLIMIT_CPU, cpu_s),
        (resource.RLIMIT_AS, mem_mb * 1024 * 1024),
        (resource.RLIMIT_FSIZE, fsize_mb * 1024 * 1024),
        (resource.RLIMIT_NPROC, nproc),
        (resource.RLIMIT_NOFILE, nofile),
        (resource.RLIMIT_CORE, 0),
    ]
    for res, value in limits:
        resource.setrlimit(res, (value, value))
    os.umask(0o077)
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
