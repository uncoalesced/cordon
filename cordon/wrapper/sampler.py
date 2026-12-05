# Engineered by uncoalesced

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cordon import host
from cordon.redact import redact
from cordon.wrapper.logging_setup import get_logger, log_failure
from cordon.wrapper.schema import (
    DEFAULT_INTERVAL_S,
    MARKERS_FILENAME,
    PROCS_FILENAME,
    SAMPLES_FILENAME,
    JsonlWriter,
    Sample,
)

# A tool's shell can be born a moment before the sampler that its own PreToolUse hook spawned.
KID_GRACE_S = 5.0

# psutil is imported inside the functions that need it: the hook imports this module on every
# tool call, and the hook path is latency-sensitive (see D7 in the plan).

STOP_FILENAME = "STOP"
AGENT_PID_FILENAME = "agent.pid"

ENV_AGENT_PID = "CORDON_AGENT_PID"
ENV_UNIQUE_EVERY = "CORDON_UNIQUE_EVERY"
ENV_IDLE_STOP = "CORDON_IDLE_STOP_S"
DEFAULT_UNIQUE_EVERY = 4
DEFAULT_IDLE_STOP_S = 1800.0

# Executable stems (".exe" stripped) of agents that ship as their own binary.
AGENT_EXECUTABLES = ("claude", "codex", "gemini", "cursor-agent", "hermes", "aider")
# Runtimes an agent may be hosted in; on their own they are only a weak hint.
INTERPRETERS = ("node", "bun", "deno", "python")
# Substrings of an interpreter's argv that identify the agent script it is running.
AGENT_ARGV_MARKERS = (
    "claude-code",
    "@anthropic-ai",
    "@openai/codex",
    "codex",
    "@google/gemini-cli",
    "gemini-cli",
    "cursor-agent",
    "hermes",
    "aider",
)
# Kept for callers that matched on plain names before scoring existed.
AGENT_PROCESS_NAMES = {n for stem in (*AGENT_EXECUTABLES, "node", "bun") for n in (stem, f"{stem}.exe")}

SCORE_ARGV = 3
SCORE_EXECUTABLE = 2
SCORE_INTERPRETER = 1

_LINUX_COMM_LEN = 15
_BYTES_PER_MB = 1024.0 * 1024.0


def _stem(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def _is_agent_executable(stem: str) -> bool:
    if stem in AGENT_EXECUTABLES:
        return True
    # Linux truncates /proc/<pid>/comm to 15 chars, so a long name only matches as a prefix.
    return len(stem) == _LINUX_COMM_LEN and any(a.startswith(stem) for a in AGENT_EXECUTABLES)


def _is_interpreter(stem: str) -> bool:
    return stem in INTERPRETERS or stem.startswith("python")


def agent_score(name: str, cmdline: list[str]) -> int:
    """How strongly a process looks like the agent: argv-confirmed > agent binary > runtime."""
    stems = {_stem(name)}
    if cmdline:
        # A native claude install runs as a version-named file behind a `claude` symlink, so the
        # process name is "2.0.14" while argv[0] still says claude.
        stems.add(_stem(cmdline[0]))
    if any(_is_interpreter(s) for s in stems):
        args = " ".join(cmdline[1:]).replace("\\", "/").lower()
        if any(marker in args for marker in AGENT_ARGV_MARKERS):
            return SCORE_ARGV
    if any(_is_agent_executable(s) for s in stems):
        return SCORE_EXECUTABLE
    if any(_is_interpreter(s) for s in stems):
        return SCORE_INTERPRETER
    return 0


def _default_lookup(pid: int) -> Any:
    import psutil

    return psutil.Process(pid)


def resolve_agent_root(
    start_pid: int | None = None,
    max_depth: int = 12,
    lookup: Callable[[int], Any] | None = None,
) -> int:
    import psutil

    log = get_logger("sampler")
    override = os.environ.get(ENV_AGENT_PID, "").strip()
    if override:
        try:
            return int(override)
        except ValueError:
            log.warning("bad %s=%r, resolving by ancestry", ENV_AGENT_PID, override)

    lookup = _default_lookup if lookup is None else lookup
    start_pid = os.getpid() if start_pid is None else start_pid

    try:
        current = lookup(start_pid)
    except psutil.Error:
        log_failure(log, "cannot open start process, sampling it by pid anyway", start_pid=start_pid)
        return start_pid

    best_pid, best_score, fallback = start_pid, 0, start_pid
    for _ in range(max_depth):
        try:
            parent = current.parent()
        except psutil.Error:
            break
        # Never climb to init/launchd (pid 1) or the macOS kernel (pid 0, launchd's parent):
        # sampling their tree would measure the whole machine.
        if parent is None or parent.pid <= 1:
            break
        fallback = parent.pid
        try:
            name = parent.name()
        except psutil.Error:
            name = ""
        try:
            cmdline = list(parent.cmdline())
        except psutil.Error:
            cmdline = []
        score = agent_score(name, cmdline)
        # Strictly greater: on a tie the nearest ancestor wins.
        if score > best_score:
            best_pid, best_score = parent.pid, score
            if score == SCORE_ARGV:
                break
        current = parent

    if best_score:
        log.info("resolved agent root | pid=%s score=%s", best_pid, best_score)
        return best_pid
    log.warning("no agent-like ancestor, falling back to ancestor | pid=%s", fallback)
    return fallback


def agent_pid_path(run_dir: Path) -> Path:
    return Path(run_dir) / AGENT_PID_FILENAME


def process_identity(pid: int) -> float | None:
    """create_time of a live pid, or None. (pid, create_time) survives pid recycling."""
    import psutil

    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def read_pid_file(path: Path) -> tuple[int, float | None] | None:
    try:
        parts = Path(path).read_text(encoding="utf-8").split()
        return int(parts[0]), (float(parts[1]) if len(parts) > 1 else None)
    except (OSError, ValueError, IndexError):
        return None


def write_pid_file(path: Path, pid: int) -> None:
    created = process_identity(pid)
    Path(path).write_text(f"{pid} {created}" if created is not None else str(pid), encoding="utf-8")


def identity_matches(pid: int, created: float | None) -> bool:
    actual = process_identity(pid)
    if actual is None:
        return False
    return created is None or abs(actual - created) < 0.5


def cached_agent_root(run_dir: Path, validate: bool = True) -> int:
    """Agent pid for this run: cached in agent.pid after the first hook so later hooks skip the walk.

    validate=False trusts the cache without importing psutil (~60 ms on Windows). Safe for
    PostToolUse/SessionEnd: they follow a validated SessionStart/PreToolUse of the same live agent.
    """
    path = agent_pid_path(run_dir)
    cached = read_pid_file(path)
    if cached is not None and cached[1] is not None and (not validate or identity_matches(*cached)):
        return cached[0]
    pid = resolve_agent_root()
    try:
        write_pid_file(path, pid)
    except OSError:
        log_failure(get_logger("sampler"), "could not cache agent pid", path=str(path))
    return pid


def parse_pss_kb(text: str) -> int | None:
    for line in text.splitlines():
        if line.startswith("Pss:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def unique_bytes(proc: Any, os_kind: str = host.OS, proc_root: str = "/proc") -> int:
    """Memory this process does not share: PSS on Linux, phys_footprint on macOS, private bytes on Windows."""
    if os_kind == host.LINUX:
        # smaps_rollup is one small read (kernel 4.14+); memory_full_info() parses full smaps.
        try:
            pss = parse_pss_kb(Path(proc_root, str(proc.pid), "smaps_rollup").read_text())
        except OSError:
            pss = None
        if pss is not None:
            return pss * 1024
    elif os_kind == host.DARWIN:
        # Never memory_full_info() here: its USS walk takes minutes on a large node process.
        footprint = host.darwin_footprint(proc.pid)
        if footprint is not None:
            return footprint
        # Denied (other-user/hardened process): fall through to rss so the sum stays complete.
    info = proc.memory_info()
    return getattr(info, "private", info.rss)


def exclusive_cgroup(
    root_pid: int, tree_pids: set[int], proc_root: str = "/proc", cg_root: str = "/sys/fs/cgroup"
) -> Path | None:
    """memory.current of the root's cgroup v2, if that cgroup holds nothing outside the tree."""
    try:
        lines = Path(proc_root, str(root_pid), "cgroup").read_text().splitlines()
        rel = next(line[3:] for line in lines if line.startswith("0::"))
        cg_dir = Path(cg_root) / rel.lstrip("/")
        members = {int(p) for p in (cg_dir / "cgroup.procs").read_text().split()}
    except (OSError, ValueError, StopIteration):
        return None
    current = cg_dir / "memory.current"
    if members and members <= tree_pids and current.exists():
        return current
    return None


class TreeSampler:
    def __init__(
        self,
        root_pid: int,
        interval: float = DEFAULT_INTERVAL_S,
        writer: JsonlWriter | None = None,
        unique_every: int | None = None,
        procs_writer: JsonlWriter | None = None,
        kids_since: float | None = None,
    ) -> None:
        self.root_pid = root_pid
        self.interval = max(0.01, float(interval))
        self.writer = writer
        self.unique_every = max(1, unique_every or _env_int(ENV_UNIQUE_EVERY, DEFAULT_UNIQUE_EVERY))
        self.log = get_logger("sampler")
        self.partial_samples = 0
        self.failed_samples = 0
        self.errors: Counter[str] = Counter()
        self.tick_s_total = 0.0
        self.ticks = 0
        self._procs: dict[int, Any] = {}
        self._last_unique_mb: float | None = None
        self._cgroup: Path | None = None
        self._cgroup_checked = False
        self.procs_writer = procs_writer
        # Only processes born after (roughly) this sampler started get per-process records: the
        # agent's long-lived helpers (MCP servers, language servers) predate every tool call.
        self.kids_since = time.time() - KID_GRACE_S if kids_since is None else kids_since
        self._kid_include: dict[int, bool] = {}

    def _tree(self) -> list[Any]:
        import psutil

        # ponytail: children(recursive=True) rescans the full process table each tick.
        # Costs a few ms at 250ms intervals; swap for an exec-event feed if it ever matters.
        try:
            root = psutil.Process(self.root_pid)
        except psutil.Error as exc:
            self.errors[type(exc).__name__] += 1
            return []
        try:
            return [root, *root.children(recursive=True)]
        except psutil.Error as exc:
            self.errors[type(exc).__name__] += 1
            return [root]

    def _tracked(self, proc: Any) -> Any:
        import psutil

        known = self._procs.get(proc.pid)
        if known is not None and known == proc:  # psutil compares pid + create_time: catches pid reuse
            return known
        try:
            proc.cpu_percent(None)
        except psutil.Error:
            pass
        self._procs[proc.pid] = proc
        return proc

    def _cgroup_mb(self, tree: list[Any]) -> float | None:
        if host.OS != host.LINUX:
            return None
        if not self._cgroup_checked:
            # Checked once: a cgroup shared with unrelated processes would inflate every sample.
            self._cgroup_checked = True
            self._cgroup = exclusive_cgroup(self.root_pid, {p.pid for p in tree})
            self.log.info("cgroup memory source | path=%s", self._cgroup)
        if self._cgroup is None:
            return None
        try:
            return round(int(self._cgroup.read_text().strip()) / _BYTES_PER_MB, 3)
        except (OSError, ValueError):
            self._cgroup = None
            return None

    def _is_kid(self, proc: Any) -> bool:
        """A process young enough to belong to a tool call, recorded once in procs.jsonl.

        Which call (if any) a process belongs to is decided later, in reduce.
        """
        import psutil

        known = self._kid_include.get(proc.pid)
        if known is not None:
            return known
        try:
            created = proc.create_time()
            include = created >= self.kids_since
            cmd: list[str] = []
            if include:
                # Cordon's own processes are recorded too, so reduce can drop their whole tree
                # (the hook's wrapper shell, its conhost) by the top-level command.
                cmd = proc.cmdline()
                if self.procs_writer is not None:
                    self.procs_writer.write(
                        {
                            "pid": proc.pid,
                            "ppid": proc.ppid(),
                            "created": round(created, 3),
                            "name": proc.name(),
                            "cmd": redact(" ".join(cmd))[:300],
                        }
                    )
        except psutil.Error as exc:
            self.errors[type(exc).__name__] += 1
            return False  # retried next tick
        self._kid_include[proc.pid] = include
        return include

    def sample_once(self) -> Sample:
        import psutil

        started = time.perf_counter()
        now = time.time()
        tree = self._tree()
        live_pids = {proc.pid for proc in tree}
        for pid in list(self._procs):
            if pid not in live_pids:
                del self._procs[pid]
        for pid in list(self._kid_include):
            if pid not in live_pids:
                del self._kid_include[pid]  # a recycled pid gets judged afresh

        want_unique = self.ticks % self.unique_every == 0
        mem_bytes = 0
        unique = 0
        unique_ok = want_unique
        cpu_pct = 0.0
        counted = 0
        partial = False

        kids: dict[str, list[float]] = {}
        for proc in tree:
            tracked = self._tracked(proc)
            try:
                rss = tracked.memory_info().rss
                cpu = tracked.cpu_percent(None)
                mem_bytes += rss
                cpu_pct += cpu
                counted += 1
            except psutil.Error as exc:
                self.errors[type(exc).__name__] += 1
                partial = True
                continue
            if proc.pid != self.root_pid and self._is_kid(tracked):
                kids[str(proc.pid)] = [round(rss / _BYTES_PER_MB, 1), round(cpu, 1)]
            if want_unique:
                try:
                    unique += unique_bytes(tracked)
                except psutil.Error as exc:
                    self.errors[type(exc).__name__] += 1
                    unique_ok = False

        if want_unique:
            # A partial unique sum is worse than the last good one; carry that instead.
            self._last_unique_mb = round(unique / _BYTES_PER_MB, 3) if unique_ok and counted else self._last_unique_mb

        if partial:
            self.partial_samples += 1

        sample = Sample(
            t=now,
            mem_mb=round(mem_bytes / _BYTES_PER_MB, 3),
            cpu_pct=round(cpu_pct, 2),
            n_procs=counted,
            partial=partial,
            mem_mb_unique=self._last_unique_mb,
            cg_mem_mb=self._cgroup_mb(tree) if tree else None,
            kids=kids or None,
        )
        self.ticks += 1
        self.tick_s_total += time.perf_counter() - started
        return sample

    def root_alive(self) -> bool:
        import psutil

        try:
            return psutil.Process(self.root_pid).is_running()
        except psutil.Error:
            return False

    def run(
        self,
        stop_check: Callable[[], bool] | None = None,
        max_samples: int | None = None,
        max_duration_s: float | None = None,
    ) -> int:
        self.log.info(
            "sampler starting | root_pid=%s interval=%.3fs unique_every=%s max_samples=%s max_duration=%s",
            self.root_pid,
            self.interval,
            self.unique_every,
            max_samples,
            max_duration_s,
        )

        started = time.monotonic()
        base = started  # tick schedule origin; rebased after a stall, unlike `started`
        written = 0
        tick = 0

        try:
            while True:
                if stop_check is not None and stop_check():
                    self.log.info("sampler stopping: stop condition met")
                    break
                if max_samples is not None and written >= max_samples:
                    break
                if max_duration_s is not None and (time.monotonic() - started) >= max_duration_s:
                    break
                if not self.root_alive():
                    self.log.info("sampler stopping: root pid %s exited", self.root_pid)
                    break

                try:
                    sample = self.sample_once()
                    if self.writer is None or self.writer.write(sample):
                        written += 1
                except Exception:
                    self.failed_samples += 1
                    log_failure(
                        self.log,
                        "sample tick failed, continuing",
                        root_pid=self.root_pid,
                        tick=tick,
                        tracked_pids=sorted(self._procs),
                    )

                tick += 1
                deadline = base + tick * self.interval
                remaining = deadline - time.monotonic()
                if remaining < -self.interval:
                    # A long stall (laptop sleep) must not trigger a burst of catch-up ticks.
                    base = time.monotonic() - tick * self.interval
                elif remaining > 0:
                    time.sleep(remaining)
        except KeyboardInterrupt:
            self.log.info("sampler stopping: interrupted")

        self.log.info(
            "sampler stopped | written=%s partial=%s failed=%s mean_tick_ms=%.2f errors=%s",
            written,
            self.partial_samples,
            self.failed_samples,
            (self.tick_s_total / self.ticks * 1000.0) if self.ticks else 0.0,
            dict(self.errors),
        )
        return written


ENV_SAMPLER_BIN = "CORDON_SAMPLER_BIN"
NATIVE_SAMPLER = "cordon-sampler.exe" if host.OS == host.WINDOWS else "cordon-sampler"


def native_sampler_path() -> str | None:
    """rust/cordon-sampler: $CORDON_SAMPLER_BIN, else beside this Python (wheel scripts), else PATH."""
    override = os.environ.get(ENV_SAMPLER_BIN, "").strip()
    if override:
        return override if Path(override).is_file() else None
    beside = Path(sys.executable).parent / NATIVE_SAMPLER
    return str(beside) if beside.is_file() else shutil.which(NATIVE_SAMPLER)


class NativeTreeSampler(TreeSampler):
    """TreeSampler whose tick reads the process table in cordon-sampler (one snapshot per tick).

    Same Sample, same procs.jsonl records. cpu_pct is psutil's formula on the cumulative CPU
    seconds the binary reports. Any failure of the binary (missing, exited, bad line) drops this
    sampler back to psutil for the rest of the run.
    """

    def __init__(self, binary: str, root_pid: int, **kwargs: Any) -> None:
        super().__init__(root_pid, **kwargs)
        self._last_cpu: dict[tuple[int, float], tuple[float, float]] = {}
        self._native: subprocess.Popen[bytes] | None = None
        try:
            self._native = subprocess.Popen(
                [binary, str(root_pid), repr(self.kids_since)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            log_failure(self.log, "cannot start native sampler, using psutil", binary=binary)

    def _snapshot(self) -> list[dict[str, Any]] | None:
        proc = self._native
        if proc is None or proc.stdin is None or proc.stdout is None:
            return None
        try:
            proc.stdin.write(b"\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())["procs"]
        except (OSError, ValueError, KeyError, TypeError):
            log_failure(self.log, "native sampler failed, using psutil", root_pid=self.root_pid)
            self.close()
            return None

    def close(self) -> None:
        proc, self._native = self._native, None
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def sample_once(self) -> Sample:
        started = time.perf_counter()
        now = time.time()
        rows = self._snapshot()
        if rows is None:
            return super().sample_once()
        clock = time.monotonic()

        want_unique = self.ticks % self.unique_every == 0
        mem_bytes = unique = 0
        cpu_pct = 0.0
        kids: dict[str, list[float]] = {}
        last, self._last_cpu = self._last_cpu, {}
        for row in rows:
            key = (row["pid"], row["created"])
            seen = last.get(key)
            # psutil.cpu_percent(): 0.0 the first time it sees a process.
            cpu = (row["cpu_s"] - seen[0]) / (clock - seen[1]) * 100.0 if seen and clock > seen[1] else 0.0
            cpu = max(0.0, cpu)
            self._last_cpu[key] = (row["cpu_s"], clock)
            mem_bytes += row["rss"]
            unique += row["private"]
            cpu_pct += cpu
            if row["pid"] != self.root_pid and row["created"] >= self.kids_since:
                kids[str(row["pid"])] = [round(row["rss"] / _BYTES_PER_MB, 1), round(cpu, 1)]
                # Already recorded: a fallback to psutil must not write it to procs.jsonl again.
                self._kid_include[row["pid"]] = True
                if "cmd" in row and self.procs_writer is not None:
                    self.procs_writer.write(
                        {
                            "pid": row["pid"],
                            "ppid": row["ppid"],
                            "created": round(row["created"], 3),
                            "name": row["name"],
                            "cmd": redact(" ".join(row["cmd"]))[:300],
                        }
                    )
        live = {row["pid"] for row in rows}
        self._kid_include = {pid: True for pid in self._kid_include if pid in live}
        if want_unique and rows:
            self._last_unique_mb = round(unique / _BYTES_PER_MB, 3)

        sample = Sample(
            t=now,
            mem_mb=round(mem_bytes / _BYTES_PER_MB, 3),
            cpu_pct=round(cpu_pct, 2),
            n_procs=len(rows),
            partial=False,
            mem_mb_unique=self._last_unique_mb,
            cg_mem_mb=None,  # the binary runs on Windows only, where there is no cgroup
            kids=kids or None,
        )
        self.ticks += 1
        self.tick_s_total += time.perf_counter() - started
        return sample


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def stop_file(run_dir: Path) -> Path:
    return Path(run_dir) / STOP_FILENAME


def idle_for(run_dir: Path, since: float, now: float | None = None) -> float:
    """Seconds since the last marker was written (or since `since` if none has been)."""
    now = time.time() if now is None else now
    try:
        last = (Path(run_dir) / MARKERS_FILENAME).stat().st_mtime
    except OSError:
        last = since
    return now - max(last, since)


def run_sampler(
    run_dir: Path,
    root_pid: int,
    interval: float = DEFAULT_INTERVAL_S,
    max_duration_s: float | None = None,
    stop_event: Any = None,
) -> int:
    """Sample until STOP, idle, agent exit, or (daemon threads) stop_event.set()."""
    run_dir = Path(run_dir)
    marker = stop_file(run_dir)
    idle_limit = env_float(ENV_IDLE_STOP, DEFAULT_IDLE_STOP_S)
    started = time.time()
    signalled: list[int] = []
    log = get_logger("sampler")

    if host.OS != host.WINDOWS and stop_event is None:

        def _on_signal(signum: int, _frame: Any) -> None:
            signalled.append(signum)

        for name in ("SIGTERM", "SIGHUP"):
            try:
                signal.signal(getattr(signal, name), _on_signal)
            except (AttributeError, ValueError, OSError):
                pass

    last_idle_check = [0.0]

    def should_stop() -> bool:
        if signalled:
            log.info("sampler stopping: signal %s", signalled[0])
            return True
        if stop_event is not None and stop_event.is_set():
            return True
        if marker.exists():
            return True
        now = time.monotonic()
        # Every 5 s, but at least four times per idle limit so a short limit is honoured on time.
        if now - last_idle_check[0] >= min(5.0, max(0.05, idle_limit / 4)):
            last_idle_check[0] = now
            # Catches a SessionEnd that never fired (agent killed, hook disabled mid-run).
            if idle_for(run_dir, started) > idle_limit:
                log.info("sampler stopping: no markers for over %.0fs", idle_limit)
                return True
        return False

    with JsonlWriter(run_dir / SAMPLES_FILENAME) as writer, JsonlWriter(run_dir / PROCS_FILENAME) as procs:
        # Windows only: elsewhere the binary has no reader yet (gates/L4-rust-sampler.md).
        binary = native_sampler_path() if host.OS == host.WINDOWS else None
        if binary is None:
            sampler = TreeSampler(root_pid=root_pid, interval=interval, writer=writer, procs_writer=procs)
            return sampler.run(stop_check=should_stop, max_duration_s=max_duration_s)
        native = NativeTreeSampler(binary, root_pid, interval=interval, writer=writer, procs_writer=procs)
        try:
            return native.run(stop_check=should_stop, max_duration_s=max_duration_s)
        finally:
            native.close()
