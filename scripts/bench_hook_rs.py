# Engineered by uncoalesced
"""Python `cordon hook` vs native `cordon-hook`, one fresh process per event, as an agent pays it.

Rows (same payload fixtures as bench_hook.py, a private daemon on a free port):
  cold  - a new session's first PreToolUse (run dir, agent pid, sampler start)
  warm  - PreToolUse + PostToolUse pairs in a session that already exists
  down  - cordon-hook warm with no daemon listening: connect refused, Python fallback
CPU is user+system time of the hook and everything it waits on: a Job Object on Windows,
RUSAGE_CHILDREN on POSIX.

Usage: python scripts/bench_hook_rs.py [--n 30] [--cordon PATH] [--cordon-hook PATH]   (prints a markdown table)
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_hook import _payload  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"


def _payload_for(event: str, session: str) -> bytes:
    body = json.loads(_payload(event))
    body["session_id"] = session
    return json.dumps(body).encode()


class _Runner:
    """Run one command to completion; return (wall ms, cpu ms) including the processes it waits on."""

    def __init__(self) -> None:
        if WINDOWS:
            import ctypes

            from cordon.control.windows_job import CREATE_SUSPENDED, Win32Jobs

            class Accounting(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
                _fields_ = [
                    ("TotalUserTime", ctypes.c_int64),
                    ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64),
                    ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", ctypes.c_uint32),
                    ("TotalProcesses", ctypes.c_uint32),
                    ("ActiveProcesses", ctypes.c_uint32),
                    ("TotalTerminatedProcesses", ctypes.c_uint32),
                ]

            self.api, self.suspended, self.accounting = Win32Jobs(), CREATE_SUSPENDED, Accounting

    def __call__(self, command: list[str], stdin: bytes, env: dict[str, str]) -> tuple[float, float]:
        if WINDOWS:
            job = self.api.create_job()
            try:
                t0 = time.perf_counter()
                proc = subprocess.Popen(
                    command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env=env, creationflags=self.suspended,
                )  # fmt: skip
                self.api.assign_and_resume(job, proc.pid)
                proc.communicate(stdin)
                wall = (time.perf_counter() - t0) * 1000
                info = self.accounting()
                self.api.query_info(job, 1, info)  # JobObjectBasicAccountingInformation
                return wall, (info.TotalUserTime + info.TotalKernelTime) / 1e4  # 100 ns -> ms
            finally:
                self.api.close(job)
        import resource

        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.perf_counter()
        subprocess.run(command, input=stdin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        wall = (time.perf_counter() - t0) * 1000
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        return wall, ((after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)) * 1000


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_daemon(port: int, data: Path, env: dict[str, str]) -> subprocess.Popen:
    from cordon.wrapper import daemon

    # Its own data dir, so the owner's daemon.json/daemon.log are never touched.
    denv = dict(env, LOCALAPPDATA=str(data), XDG_DATA_HOME=str(data), HOME=str(data), USERPROFILE=str(data))
    proc = subprocess.Popen(
        [sys.executable, "-m", "cordon.wrapper.cli", "serve", "--port", str(port), "--run-root", str(data / "runs")],
        env=denv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )  # fmt: skip
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if daemon.health(port, timeout=0.3) is not None:
            return proc
        time.sleep(0.1)
    proc.kill()
    _, err = proc.communicate()
    # daemon.log sits under the per-OS user data dir, wherever that lands inside `data`.
    logs = "".join(f.read_text(errors="replace") for f in data.rglob("daemon.log"))
    detail = err.decode(errors="replace") + logs
    raise SystemExit(f"bench daemon did not come up (exit {proc.returncode})\n{detail}")


def _pct(values: list[float], q: int) -> float:
    return statistics.quantiles(values, n=100, method="inclusive")[q - 1] if len(values) > 1 else values[0]


def main(argv: list[str] | None = None) -> int:
    from cordon import host

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=30, help="events per row (warm rows: n Pre + n Post)")
    ap.add_argument("--cordon", default=str(host.venv_script("cordon")))
    exe = "cordon-hook.exe" if WINDOWS else "cordon-hook"
    ap.add_argument("--cordon-hook", default=str(ROOT / "rust" / "target" / "release" / exe))
    args = ap.parse_args(argv)

    run = _Runner()
    rows: list[tuple[str, list[tuple[float, float]]]] = []
    with tempfile.TemporaryDirectory(prefix="cordon-bench-rs-", ignore_cleanup_errors=True) as tmp:
        root, port = Path(tmp), _free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith("CORDON_")}
        # Both hooks treat the bench as the agent: no ancestry walk, same sampler work per session.
        env.update(CORDON_PORT=str(port), CORDON_AGENT_PID=str(os.getpid()))
        runs = root / "runs"
        python = [args.cordon, "hook", "--run-root", str(runs)]
        native = [args.cordon_hook, "--python", sys.executable, "--run-root", str(runs)]

        def end(command: list[str], sessions: list[str]) -> None:
            # Stop each row's samplers before the next row, so no row runs against leftover load.
            for session in sessions:
                run(command, _payload_for("SessionEnd", session), env)
            time.sleep(1.0)

        def cold(command: list[str], tag: str) -> list[tuple[float, float]]:
            sessions = [f"{tag}-cold-{i}" for i in range(args.n)]
            out = []
            for session in sessions:  # one live session at a time, as one agent starting up
                out.append(run(command, _payload_for("PreToolUse", session), env))
                end(command, [session])
            return out

        def warm(command: list[str], session: str) -> list[tuple[float, float]]:
            run(command, _payload_for("PreToolUse", session), env)  # session exists before timing
            run(command, _payload_for("PostToolUse", session), env)
            out = []
            for _ in range(args.n):
                out.append(run(command, _payload_for("PreToolUse", session), env))
                out.append(run(command, _payload_for("PostToolUse", session), env))
            end(command, [session])
            return out

        rows.append(("cordon-hook, daemon down (fallback)", warm(native, "rs-down")))
        daemon = _start_daemon(port, root / "data", env)
        try:
            rows.append(("python cordon hook, warm", warm(python, "py-warm")))
            rows.append(("cordon-hook, warm", warm(native, "rs-warm")))
            rows.append(("python cordon hook, cold", cold(python, "py")))
            rows.append(("cordon-hook, cold", cold(native, "rs")))
        finally:
            time.sleep(1.0)
            daemon.kill()
            daemon.wait()

    lines = ["| hook | events | p50 ms | p95 ms | CPU ms/event (mean) | CPU s total |", "|---|---|---|---|---|---|"]
    for name, samples in rows:
        wall = [w for w, _ in samples]
        cpu = [c for _, c in samples]
        lines.append(
            f"| {name} | {len(samples)} | {_pct(wall, 50):.1f} | {_pct(wall, 95):.1f} "
            f"| {statistics.fmean(cpu):.1f} | {sum(cpu) / 1000:.2f} |"
        )
    print(f"{sys.platform} python {sys.version.split()[0]}")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
