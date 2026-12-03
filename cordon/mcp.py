# Engineered by uncoalesced
"""`cordon mcp`: a read-only MCP server over stdio (newline-delimited JSON-RPC 2.0, stdlib only).

Dual-era: answers the legacy `initialize` handshake (2025-11-25 and 2025-06-18) and modern
per-request `_meta` versioning with `server/discover` (2026-07-28). Every tool returns
`structuredContent` matching its `outputSchema` plus the same JSON as a text block, so Code Mode
snippets can chain calls. Command text only ever leaves through cordon.redact.
"""

from __future__ import annotations

import contextlib
import json
import math
import re
import sqlite3
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from cordon import __version__
from cordon.redact import redact
from cordon.wrapper.schema import (
    CODE_MODE_TOOLS,
    INTERACTIVE_TOOLS,
    MARKERS_FILENAME,
    TOOLCALLS_FILENAME,
    ToolCallRecord,
    read_jsonl,
)

MODERN_VERSIONS = ("2026-07-28",)
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18")  # outputSchema/structuredContent arrived in 2025-06-18
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
ROW_CAP = 500
QUERY_TIMEOUT_S = 5.0
SUMMARY_FILENAME = "summary.json"
ORIGIN_FILENAME = "origin.json"
_AGENT_NAMES = re.compile(r"\b(claude|codex|gemini|cursor-agent|hermes|aider|opencode)\b", re.IGNORECASE)


class ToolError(Exception):
    """Bad arguments or a failed call: reported as a tool result with isError, not a protocol error."""


# ---- loading runs -------------------------------------------------------------------------------


def _clean(text: str) -> str:
    """Redacted, and valid UTF-8: recorded commands can carry lone surrogates (undecodable bytes
    escaped by the agent's JSON), which sqlite3 and the UTF-8 stdout cannot encode."""
    return redact(text).encode("utf-8", "replace").decode("utf-8")


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return _clean(value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds") if ts else None


def _added_mb(c: ToolCallRecord) -> float:
    # Same rule as analysis.metrics.added_mb/added_cpu (not imported: that module is heavy).
    if c.attribution == "subtree":
        return c.own_peak_mb
    return 0.0 if c.tool_type in CODE_MODE_TOOLS else c.delta_peak_mb


def _added_cpu(c: ToolCallRecord) -> float:
    if c.attribution == "subtree":
        return c.own_avg_cpu_pct
    return 0.0 if c.tool_type in CODE_MODE_TOOLS else c.delta_cpu_pct


def _call_row(session_id: str, c: ToolCallRecord) -> dict[str, Any]:
    row = _scrub(
        {
            "session_id": session_id,
            "call_key": c.call_key,
            "tool_type": c.tool_type,
            "command": c.command,
            "start_ts": c.start_ts,
            "end_ts": c.end_ts,
            "wall_s": round(c.duration_s, 3),
            "added_mb": round(_added_mb(c), 1),
            "added_cpu_pct": round(_added_cpu(c), 1),
            "cpu_s": round(_added_cpu(c) / 100.0 * c.duration_s, 2),
            "exit_status": c.exit_status,
            "attribution": c.attribution,
            "parent_call": c.parent_call or None,
        }
    )
    row["command"] = row["command"][:500]
    return row


def _agent(run_dir: Path) -> str | None:
    try:
        origin = json.loads((run_dir / ORIGIN_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    match = _AGENT_NAMES.search(str(origin.get("agent_cmd", "")) if isinstance(origin, dict) else "")
    return match.group(1).lower() if match else None


_RUN_FILES = (TOOLCALLS_FILENAME, SUMMARY_FILENAME, MARKERS_FILENAME, ORIGIN_FILENAME)
_cache: dict[str, Any] = {}  # sig, sessions, export: cleared whenever the run files change
_cache_dir: dict[str, Any] = {}  # tmp (the export dir, lives as long as the server), n


def _signature(root: Path) -> tuple[Any, ...]:
    """Name, mtime and size of every file the loader reads: a cheap stat walk that changes
    whenever a run is reduced, finalized or appended to."""
    stamps = []
    for run_dir in sorted(root.iterdir()) if root.is_dir() else ():
        for name in _RUN_FILES:
            try:
                st = (run_dir / name).stat()
            except OSError:
                continue
            stamps.append((run_dir.name, name, st.st_mtime_ns, st.st_size))
    return (str(root), *stamps)


def load_sessions(root: Path) -> list[dict[str, Any]]:
    """Reduced runs under root, oldest first. Each: id, agent, times, totals, summary, call rows.
    Parsed once per change of the run files (a real root of ~140 runs takes ~3 s to parse)."""
    root = Path(root)
    sig = _signature(root)
    if _cache.get("sig") != sig:
        if "export" in _cache:
            with contextlib.suppress(OSError):
                _cache["export"].unlink()
        _cache.clear()
        _cache.update(sig=sig, sessions=_read_sessions(root))
    return _cache["sessions"]


def _export_path(root: Path) -> Path:
    """The SQLite export for the current run files, rebuilt only when they change. Each build gets
    a new file name, so a rebuild never touches a file a reader may still hold open (Windows)."""
    sessions = load_sessions(root)
    if "export" not in _cache:
        if "tmp" not in _cache_dir:
            _cache_dir["tmp"] = tempfile.TemporaryDirectory(prefix="cordon-mcp-", ignore_cleanup_errors=True)
        _cache_dir["n"] = _cache_dir.get("n", 0) + 1
        path = Path(_cache_dir["tmp"].name) / f"runs-{_cache_dir['n']}.sqlite"
        export_db(root, path, sessions)
        _cache["export"] = path
    return _cache["export"]


def _read_sessions(root: Path) -> list[dict[str, Any]]:
    sessions = []
    if not root.is_dir():
        return []
    for run_dir in root.iterdir():
        if not (run_dir / TOOLCALLS_FILENAME).is_file():
            continue  # not reduced yet (live session); `cordon report` reduces it
        calls = []
        for raw in read_jsonl(run_dir / TOOLCALLS_FILENAME, quiet=True):
            try:
                calls.append(ToolCallRecord.from_dict(raw))
            except (KeyError, TypeError, ValueError):
                continue
        try:
            summary = json.loads((run_dir / SUMMARY_FILENAME).read_text(encoding="utf-8"))
            summary = summary if isinstance(summary, dict) else {}
        except (OSError, ValueError):
            summary = {}
        stamps = [float(m["ts"]) for m in read_jsonl(run_dir / MARKERS_FILENAME, quiet=True) if "ts" in m]
        stamps += [t for c in calls for t in (c.start_ts, c.end_ts)]
        counted = [c for c in calls if c.tool_type not in INTERACTIVE_TOOLS]
        rows = [_call_row(run_dir.name, c) for c in calls]
        sessions.append(
            {
                "session_id": run_dir.name,
                "agent": _agent(run_dir),
                "start_ts": min(stamps) if stamps else None,
                "end_ts": max(stamps) if stamps else None,
                "n_calls": len(calls),
                "tool_time_s": round(float(summary.get("tool_time_s") or sum(c.duration_s for c in calls)), 3),
                "cpu_s": round(sum(_added_cpu(c) / 100.0 * c.duration_s for c in counted), 1),
                "peak_added_mb": round(max((_added_mb(c) for c in counted), default=0.0), 1),
                "attribution_mode": _clean(str(summary.get("attribution_mode", ""))),
                "summary": summary,
                "calls": rows,
            }
        )
    return sorted(sessions, key=lambda s: (s["start_ts"] or 0.0, s["session_id"]))


def _session_row(s: dict[str, Any]) -> dict[str, Any]:
    keys = ("session_id", "agent", "n_calls", "tool_time_s", "cpu_s", "peak_added_mb", "attribution_mode")
    return {"start": _iso(s["start_ts"]), "end": _iso(s["end_ts"]), **{k: s[k] for k in keys}}


def _find(root: Path, session_id: Any) -> dict[str, Any]:
    # Looked up among listed runs, never joined onto the root: no path traversal.
    for s in load_sessions(root):
        if s["session_id"] == session_id:
            return s
    raise ToolError(f"no reduced session {session_id!r}; list_sessions shows the ids")


# ---- tools ------------------------------------------------------------------------------------


def tool_list_sessions(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    limit = _int_arg(args, "limit", 20, 1, 1000)
    since = args.get("since")
    cutoff = None
    if since is not None:
        try:
            parsed = datetime.fromisoformat(str(since))
        except ValueError as exc:
            raise ToolError(f"since must be an ISO 8601 date or datetime, got {since!r}") from exc
        cutoff = (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()
    picked = [s for s in load_sessions(root) if s["n_calls"] and (cutoff is None or (s["start_ts"] or 0) >= cutoff)]
    return {"sessions": [_session_row(s) for s in reversed(picked)][:limit]}


def tool_session_summary(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    s = _find(root, args.get("session_id"))
    summary = {k: v for k, v in s["summary"].items() if k != "run_dir"}
    return {**_session_row(s), "summary": _scrub(summary)}


_SORT = {"cpu": "cpu_s", "memory": "added_mb", "wall": "wall_s"}


def tool_top_calls(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    by = args.get("by", "cpu")
    if by not in _SORT:
        raise ToolError(f"by must be one of {sorted(_SORT)}, got {by!r}")
    limit = _int_arg(args, "limit", 10, 1, 200)
    sessions = [_find(root, args["session_id"])] if args.get("session_id") is not None else load_sessions(root)
    rows = [r for s in sessions for r in s["calls"] if r["tool_type"] not in INTERACTIVE_TOOLS]
    rows.sort(key=lambda r: r[_SORT[by]], reverse=True)
    return {"by": by, "calls": rows[:limit]}


def _int_arg(args: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = args.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ToolError(f"{name} must be an integer from {low} to {high}, got {value!r}")
    return value


# ---- query: read-only SQLite export ------------------------------------------------------------

_SESSION_COLUMNS = (
    "session_id",
    "agent",
    "start_ts",
    "end_ts",
    "n_calls",
    "tool_time_s",
    "cpu_s",
    "peak_added_mb",
    "attribution_mode",
)
_CALL_COLUMNS = tuple(_call_row("", ToolCallRecord("", "", "", 0.0, 0.0, 0.0, 0.0, 0.0)))
_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def export_db(root: Path, path: Path, sessions: list[dict[str, Any]] | None = None) -> None:
    """Write sessions and calls tables. Only redacted command text goes in."""
    sessions = load_sessions(root) if sessions is None else sessions
    conn = sqlite3.connect(path)
    try:
        conn.execute(f"CREATE TABLE sessions ({', '.join(_SESSION_COLUMNS)})")
        conn.execute(f"CREATE TABLE calls ({', '.join(_CALL_COLUMNS)})")
        for s in sessions:
            conn.execute(
                f"INSERT INTO sessions VALUES ({', '.join('?' * len(_SESSION_COLUMNS))})", [s[k] for k in _SESSION_COLUMNS]
            )
            conn.executemany(
                f"INSERT INTO calls VALUES ({', '.join('?' * len(_CALL_COLUMNS))})",
                [[r[k] for k in _CALL_COLUMNS] for r in s["calls"]],
            )
        conn.commit()
    finally:
        conn.close()


def _authorize(action: int, *_: Any) -> int:
    # Allowlist: anything but reading (INSERT, DELETE inside WITH, PRAGMA, ATTACH, ...) is denied
    # at prepare time, on top of the read-only open.
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def _json_cell(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, str):
        return _clean(value)  # second line of defense for any function that yields a path
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def check_sql(sql: Any) -> str:
    if not isinstance(sql, str) or not sql.strip():
        raise ToolError("sql must be a non-empty string")
    text = sql.strip()
    if not re.match(r"(?is)(select|with)\b", text):
        raise ToolError("only a single SELECT or WITH statement is allowed")
    return text


def tool_query(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    sql = check_sql(args.get("sql"))
    path = _export_path(root)
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        conn.set_authorizer(_authorize)
        deadline = time.monotonic() + QUERY_TIMEOUT_S
        conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
        try:
            # sqlite3 itself refuses a second statement ("You can only execute one statement at a time").
            cursor = conn.execute(sql)
            rows = cursor.fetchmany(ROW_CAP + 1)
        except (sqlite3.Error, sqlite3.Warning) as exc:
            raise ToolError(f"query rejected: {exc}") from exc
        columns = [d[0] for d in cursor.description or ()]
    finally:
        conn.close()
    return {
        "columns": columns,
        "rows": [[_json_cell(v) for v in row] for row in rows[:ROW_CAP]],
        "truncated": len(rows) > ROW_CAP,
        "row_cap": ROW_CAP,
    }


# ---- schemas ------------------------------------------------------------------------------------

_NUM = {"type": "number"}
_STR_OR_NULL = {"type": ["string", "null"]}
_NUM_OR_NULL = {"type": ["number", "null"]}
_SESSION_PROPS = {
    "session_id": {"type": "string"},
    "agent": _STR_OR_NULL,
    "start": _STR_OR_NULL,
    "end": _STR_OR_NULL,
    "n_calls": {"type": "integer"},
    "tool_time_s": _NUM,
    "cpu_s": _NUM,
    "peak_added_mb": _NUM,
    "attribution_mode": {"type": "string"},
}
_SESSION_SCHEMA = {"type": "object", "properties": _SESSION_PROPS, "required": list(_SESSION_PROPS)}
_CALL_PROPS = {
    "session_id": {"type": "string"},
    "call_key": {"type": "string"},
    "tool_type": {"type": "string"},
    "command": {"type": "string", "description": "redacted, at most 500 chars"},
    "start_ts": _NUM,
    "end_ts": _NUM,
    "wall_s": _NUM,
    "added_mb": {**_NUM, "description": "memory the call's own processes (or its rise) added"},
    "added_cpu_pct": _NUM,
    "cpu_s": _NUM,
    "exit_status": {"type": "string"},
    "attribution": {"type": "string"},
    "parent_call": {**_STR_OR_NULL, "description": "call_key of the Code Mode REPL call this ran inside"},
}
_SESSION_ID = {"type": "string", "description": "a session_id from list_sessions"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_sessions",
        "title": "List recorded sessions",
        "description": "Recorded agent sessions that made tool calls, newest first, with totals. "
        "Sessions with no tool calls and live sessions not reduced yet are left out.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 20},
                "since": {"type": "string", "description": "ISO 8601 date or datetime (UTC if no offset)"},
            },
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {"sessions": {"type": "array", "items": _SESSION_SCHEMA}},
            "required": ["sessions"],
        },
    },
    {
        "name": "session_summary",
        "title": "Session summary",
        "description": "Totals plus the reducer's summary.json aggregates for one session (process groups, "
        "unpaired calls, Code Mode steps). Strings are redacted.",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": _SESSION_ID},
            "required": ["session_id"],
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {**_SESSION_PROPS, "summary": {"type": "object"}},
            "required": [*_SESSION_PROPS, "summary"],
        },
    },
    {
        "name": "top_calls",
        "title": "Heaviest tool calls",
        "description": "The heaviest tool calls by CPU-seconds, added memory or wall time, in one session or "
        "across all. Command text is redacted.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": _SESSION_ID,
                "by": {"type": "string", "enum": sorted(_SORT), "default": "cpu"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 10},
            },
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "by": {"type": "string"},
                "calls": {"type": "array", "items": {"type": "object", "properties": _CALL_PROPS, "required": list(_CALL_PROPS)}},
            },
            "required": ["by", "calls"],
        },
    },
    {
        "name": "query",
        "title": "SQL over recorded runs",
        "description": "Run one read-only SELECT/WITH statement over a SQLite export with tables "
        f"sessions({', '.join(_SESSION_COLUMNS)}) and calls({', '.join(_CALL_COLUMNS)}). "
        f"Times are epoch seconds. At most {ROW_CAP} rows; command text is redacted.",
        "inputSchema": {
            "type": "object",
            "properties": {"sql": {"type": "string"}},
            "required": ["sql"],
            "additionalProperties": False,
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "columns": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "array"}},
                "truncated": {"type": "boolean"},
                "row_cap": {"type": "integer"},
            },
            "required": ["columns", "rows", "truncated", "row_cap"],
        },
    },
]
_HANDLERS = {
    "list_sessions": tool_list_sessions,
    "session_summary": tool_session_summary,
    "top_calls": tool_top_calls,
    "query": tool_query,
}


# ---- JSON-RPC ---------------------------------------------------------------------------------


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def _call_tool(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if name not in _HANDLERS:
        raise RpcError(-32602, f"Unknown tool: {name}")
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        raise RpcError(-32602, "arguments must be an object")
    try:
        result = _HANDLERS[name](root, args)
    except ToolError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(result)}], "structuredContent": result, "isError": False}


def _server_info() -> dict[str, str]:
    return {"name": "cordon", "version": __version__}


def dispatch(root: Path, method: str, params: dict[str, Any]) -> dict[str, Any]:
    requested = (params.get("_meta") or {}).get(VERSION_KEY) if isinstance(params.get("_meta"), dict) else None
    if requested is not None and requested not in MODERN_VERSIONS + LEGACY_VERSIONS:
        raise RpcError(
            -32022, "Unsupported protocol version", {"supported": [*MODERN_VERSIONS, *LEGACY_VERSIONS], "requested": requested}
        )
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {
            "protocolVersion": asked if asked in LEGACY_VERSIONS else LEGACY_VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": _server_info(),
        }
    if method == "server/discover":
        return {
            "supportedVersions": [*MODERN_VERSIONS, *LEGACY_VERSIONS],
            "capabilities": {"tools": {}},
            "_meta": {"io.modelcontextprotocol/serverInfo": _server_info()},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        return _call_tool(root, params)
    raise RpcError(-32601, f"Method not found: {method}")


def handle(root: Path, message: Any) -> dict[str, Any] | None:
    """One parsed message in, one response (or None for a notification) out."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return {
            "jsonrpc": "2.0",
            "id": message.get("id") if isinstance(message, dict) else None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }
    if "id" not in message:
        return None  # notification (notifications/initialized, cancelled, ...): never answered
    params = message.get("params") or {}
    try:
        if not isinstance(params, dict):
            raise RpcError(-32602, "params must be an object")
        # resultType is required by 2026-07-28 and ignored by legacy clients.
        result = {"resultType": "complete", **dispatch(root, message["method"], params)}
        return {"jsonrpc": "2.0", "id": message["id"], "result": result}
    except RpcError as exc:
        error = {"code": exc.code, "message": exc.message}
        if exc.data is not None:
            error["data"] = exc.data
        return {"jsonrpc": "2.0", "id": message["id"], "error": error}
    except Exception as exc:  # never take the server down over one request
        return {
            "jsonrpc": "2.0",
            "id": message["id"],
            "error": {"code": -32603, "message": f"Internal error: {type(exc).__name__}"},
        }


def serve(root: Path, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """Read one JSON-RPC message per line until EOF. Bytes in and out: text-mode stdout on Windows
    would write CRLF and the console code page."""
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line.decode("utf-8"))
        except ValueError:
            response: dict[str, Any] | None = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            response = handle(root, message)
        if response is not None:
            try:
                out = json.dumps(response, ensure_ascii=False, allow_nan=False)
            except ValueError:  # NaN/inf in a summary would be invalid JSON on the wire
                out = json.dumps(
                    {"jsonrpc": "2.0", "id": response.get("id"), "error": {"code": -32603, "message": "Internal error"}}
                )
            stdout.write(out.encode("utf-8") + b"\n")
            stdout.flush()
    return 0
