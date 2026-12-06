# Engineered by uncoalesced

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cordon.wrapper.logging_setup import get_logger, log_failure

# Run-format version, written into summary.json and every toolcalls.jsonl record.
# 1: v1 runs (no version field; readers treat a missing one as 1).
# 2: command text (tool input, process cmdlines, hook commands, origin) is redacted at write time
#    with cordon.redact, and summary.json carries schema_version.
SCHEMA_VERSION = 2

EVENT_SESSION_START = "session_start"
EVENT_SESSION_END = "session_end"
EVENT_TOOL_START = "tool_start"
EVENT_TOOL_END = "tool_end"

MARKERS_FILENAME = "markers.jsonl"
SAMPLES_FILENAME = "samples.jsonl"
PROCS_FILENAME = "procs.jsonl"
TOOLCALLS_FILENAME = "toolcalls.jsonl"
RUN_LOG_FILENAME = "cordon.log"

# Lives here rather than in sampler.py so that the control layer and the CLI parser can read it
# without importing psutil. sampler.py re-exports it, so sampler.DEFAULT_INTERVAL_S still resolves.
DEFAULT_INTERVAL_S = 0.25

# Tools whose duration is the human's thinking time, not work the tool did.
INTERACTIVE_TOOLS = ("AskUserQuestion", "ExitPlanMode", "EnterPlanMode")

# Claude Code's Code Mode: one REPL call runs model-written code that calls other tools. Each inner
# call fires its own PreToolUse/PostToolUse with a tool_use_id of "repl_<id>" and no parent id
# (Claude Code 2.1.327; see gates/L2-code-mode.md).
CODE_MODE_TOOLS = ("REPL", "Eval")
INNER_CALL_PREFIX = "repl_"


@dataclass
class Sample:
    t: float
    mem_mb: float
    cpu_pct: float
    n_procs: int = 0
    partial: bool = False
    # Optional, absent in older runs. mem_mb_unique: PSS (Linux) / USS (macOS) / private bytes
    # (Windows) summed over the tree, so shared pages are not double-counted like RSS.
    # cg_mem_mb: the agent's own cgroup memory.current (Linux, only when the cgroup is exclusive).
    mem_mb_unique: float | None = None
    cg_mem_mb: float | None = None
    # kids: {"<pid>": [rss_mb, cpu_pct]} for descendants born during the session (see procs.jsonl
    # for who they are). Lets reduce charge a tool call only for the processes it started.
    kids: dict[str, list[float]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Sample:
        unique = raw.get("mem_mb_unique")
        cgroup = raw.get("cg_mem_mb")
        return cls(
            t=float(raw["t"]),
            mem_mb=float(raw["mem_mb"]),
            cpu_pct=float(raw["cpu_pct"]),
            n_procs=int(raw.get("n_procs", 0)),
            partial=bool(raw.get("partial", False)),
            mem_mb_unique=None if unique is None else float(unique),
            cg_mem_mb=None if cgroup is None else float(cgroup),
            kids=raw.get("kids") if isinstance(raw.get("kids"), dict) else None,
        )


@dataclass
class Marker:
    event: str
    ts: float
    session_id: str = ""
    call_key: str = ""
    tool_type: str = ""
    command: str = ""
    cwd: str = ""
    exit_status: str = ""
    hook_overhead_ms: float = 0.0
    agent_pid: int = 0
    # When the agent spawned this hook (its wrapper shell's start time). On a tool_end marker that
    # is the moment the tool finished, before Cordon's own startup latency; reduce uses it to keep
    # post-hook processes out of the call.
    spawn_ts: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Marker:
        return cls(
            event=str(raw["event"]),
            ts=float(raw["ts"]),
            session_id=str(raw.get("session_id", "")),
            call_key=str(raw.get("call_key", "")),
            tool_type=str(raw.get("tool_type", "")),
            command=str(raw.get("command", "")),
            cwd=str(raw.get("cwd", "")),
            exit_status=str(raw.get("exit_status", "")),
            hook_overhead_ms=float(raw.get("hook_overhead_ms", 0.0)),
            agent_pid=int(raw.get("agent_pid", 0)),
            spawn_ts=float(raw.get("spawn_ts", 0.0)),
        )


@dataclass
class ToolCallRecord:
    task_id: str
    tool_type: str
    command: str
    start_ts: float
    end_ts: float
    peak_memory_mb: float
    avg_memory_mb: float
    avg_cpu_pct: float
    samples: list[dict[str, Any]] = field(default_factory=list)
    call_key: str = ""
    duration_s: float = 0.0
    n_samples: int = 0
    exit_status: str = ""
    hook_overhead_ms: float = 0.0
    schema_version: int = SCHEMA_VERSION
    # Samples cover the whole agent tree, which is already large while the agent works, so the
    # call's own cost is what it adds on top of the level just before it started.
    pre_call_mb: float = 0.0
    delta_peak_mb: float = 0.0
    pre_call_cpu_pct: float = 0.0
    delta_cpu_pct: float = 0.0
    # Other tool calls overlapping this one; >0 means the delta is shared, not this call's alone.
    concurrent_calls: int = 0
    # Subtree attribution: only the processes this call started (born in its window). "subtree"
    # when the run recorded per-process data, else "delta" (fall back to delta_peak_mb).
    own_peak_mb: float = 0.0
    own_avg_cpu_pct: float = 0.0
    own_procs: int = 0
    attribution: str = "delta"
    # Code Mode: call_key of the REPL call this call ran inside. Written only when set, so
    # toolcalls.jsonl of runs without REPL calls is unchanged.
    parent_call: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if not self.parent_call:
            del payload["parent_call"]
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ToolCallRecord:
        return cls(
            task_id=str(raw.get("task_id", "")),
            tool_type=str(raw.get("tool_type", "")),
            command=str(raw.get("command", "")),
            start_ts=float(raw["start_ts"]),
            end_ts=float(raw["end_ts"]),
            peak_memory_mb=float(raw.get("peak_memory_mb", 0.0)),
            avg_memory_mb=float(raw.get("avg_memory_mb", 0.0)),
            avg_cpu_pct=float(raw.get("avg_cpu_pct", 0.0)),
            samples=list(raw.get("samples") or []),
            call_key=str(raw.get("call_key", "")),
            duration_s=float(raw.get("duration_s", 0.0)),
            n_samples=int(raw.get("n_samples", 0)),
            exit_status=str(raw.get("exit_status", "")),
            hook_overhead_ms=float(raw.get("hook_overhead_ms", 0.0)),
            schema_version=int(raw.get("schema_version", 1)),
            pre_call_mb=float(raw.get("pre_call_mb", 0.0)),
            delta_peak_mb=float(raw.get("delta_peak_mb", 0.0)),
            pre_call_cpu_pct=float(raw.get("pre_call_cpu_pct", 0.0)),
            delta_cpu_pct=float(raw.get("delta_cpu_pct", 0.0)),
            concurrent_calls=int(raw.get("concurrent_calls", 0)),
            own_peak_mb=float(raw.get("own_peak_mb", 0.0)),
            own_avg_cpu_pct=float(raw.get("own_avg_cpu_pct", 0.0)),
            own_procs=int(raw.get("own_procs", 0)),
            attribution=str(raw.get("attribution", "delta")),
            parent_call=str(raw.get("parent_call", "")),
        )


_CORDON_CMD = re.compile(
    r"(?:features|cordon)\.wrapper\.cli|cordon-(?:hook|sampler)\b|cordon(?:-cli)?(?:\.exe)?['\"]?\s+(?:hook|sample|finalize|serve)\b",
    re.IGNORECASE,
)


def is_cordon_cmd(cmd: str) -> bool:
    """Cordon's own hook/sampler/finalize, however the agent wrapped it (`bash -c "...cordon.exe" hook`)."""
    return bool(_CORDON_CMD.search(cmd))


def call_key_for(session_id: str, tool_name: str, tool_input: Any, tool_use_id: str = "") -> str:
    if tool_use_id:
        return tool_use_id
    try:
        payload = json.dumps(tool_input, sort_keys=True, default=repr)
    except (TypeError, ValueError):
        payload = repr(tool_input)
    digest = hashlib.sha1(f"{session_id}\x00{tool_name}\x00{payload}".encode())
    return digest.hexdigest()[:16]


def summarize_code(tool_input: dict[str, Any]) -> str:
    """A REPL call's command: its description plus the code's size and hash, never the code."""
    code = tool_input.get("code")
    code = code if isinstance(code, str) else ""
    digest = hashlib.sha256(code.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    stamp = f"[code {len(code)} chars, sha256 {digest}]"
    description = tool_input.get("description")
    return f"{description[:200]} {stamp}" if isinstance(description, str) and description else stamp


def summarize_command(tool_name: str, tool_input: Any, limit: int = 2000) -> str:
    if tool_name in CODE_MODE_TOOLS and isinstance(tool_input, dict):
        return summarize_code(tool_input)
    if isinstance(tool_input, dict):
        for key in ("command", "file_path", "pattern", "path", "prompt", "url"):
            value = tool_input.get(key)
            if isinstance(value, str) and value:
                return value[:limit]
        try:
            return json.dumps(tool_input, sort_keys=True, default=repr)[:limit]
        except (TypeError, ValueError):
            return repr(tool_input)[:limit]
    return str(tool_input)[:limit]


class JsonlWriter:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a", encoding="utf-8", newline="\n")
        self._log = get_logger("jsonl")

    def write(self, obj: Any) -> bool:
        payload = obj.to_dict() if hasattr(obj, "to_dict") else obj
        try:
            self._handle.write(json.dumps(payload, default=repr) + "\n")
            self._handle.flush()
            return True
        except (OSError, TypeError, ValueError):
            log_failure(self._log, "jsonl write failed", path=str(self.path), payload=payload)
            return False

    def close(self) -> None:
        try:
            self._handle.close()
        except OSError:
            log_failure(self._log, "jsonl close failed", path=str(self.path))

    def __enter__(self) -> JsonlWriter:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def append_jsonl(path: Path, obj: Any) -> bool:
    """Append one record as a whole line, safe against other processes appending at once."""
    from cordon.lockfile import append_line

    payload = obj.to_dict() if hasattr(obj, "to_dict") else obj
    try:
        append_line(Path(path), json.dumps(payload, default=repr))
        return True
    except (OSError, TypeError, ValueError):
        log_failure(get_logger("jsonl"), "jsonl append failed", path=str(path), payload=payload)
        return False


def read_jsonl(path: Path, quiet: bool = False) -> Iterator[dict[str, Any]]:
    """quiet: a missing file is expected (optional files such as procs.jsonl in older runs)."""
    log = get_logger("jsonl")
    path = Path(path)
    if not path.exists():
        if not quiet:
            log.warning("jsonl file missing, yielding nothing | path=%s", path)
        return
    # errors="replace": one undecodable byte in a line must not stop the whole file from loading.
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for lineno, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                log_failure(log, "skipping unparseable jsonl line", path=str(path), lineno=lineno, line=line[:200])
