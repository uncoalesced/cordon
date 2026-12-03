# Engineered by uncoalesced
"""cordon mcp: JSON-RPC round trips, output schemas, read-only SQL, redaction."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from cordon import mcp

# Built at runtime so no token-shaped literal sits in the repo.
FAKE_TOKEN = "ghp_" + "Zq7x" * 9
FAKE_USER = "alicefake"
SECRET_CMD = (
    f"curl -H 'Authorization: token {FAKE_TOKEN}' -o C:\\Users\\{FAKE_USER}\\out.json https://x.test GITHUB_TOKEN={FAKE_TOKEN}"
)


def _call(task: str, key: str, tool: str, command: str, start: float, dur: float, mb: float, cpu: float, **extra: Any):
    return {
        "task_id": task,
        "tool_type": tool,
        "command": command,
        "start_ts": start,
        "end_ts": start + dur,
        "duration_s": dur,
        "peak_memory_mb": 900.0,
        "avg_memory_mb": 800.0,
        "avg_cpu_pct": 50.0,
        "call_key": key,
        "exit_status": "ok",
        "attribution": "subtree",
        "own_peak_mb": mb,
        "own_avg_cpu_pct": cpu,
        **extra,
    }


def _write_run(root: Path, sid: str, t0: float, calls: list[dict[str, Any]], agent_cmd: str = "claude --resume") -> None:
    run = root / sid
    run.mkdir(parents=True)
    # Written raw, as a run from before redaction existed would be: the server must scrub it.
    (run / "toolcalls.jsonl").write_text("".join(json.dumps(c) + "\n" for c in calls), encoding="utf-8")
    markers = [{"event": "session_start", "ts": t0}, {"event": "session_end", "ts": t0 + 100}]
    (run / "markers.jsonl").write_text("".join(json.dumps(m) + "\n" for m in markers), encoding="utf-8")
    summary = {
        "task_id": sid,
        "n_toolcalls": len(calls),
        "tool_time_s": sum(c["duration_s"] for c in calls),
        "attribution_mode": "positive",
        "run_dir": f"C:\\Users\\{FAKE_USER}\\runs\\{sid}",
        "process_groups": [{"kind": "other", "label": f"cmd {SECRET_CMD}", "peak_mb": 10.0, "cpu_s": 1.0, "procs": 1}],
    }
    (run / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    (run / "origin.json").write_text(json.dumps({"agent_cmd": agent_cmd, "parent_cmd": ""}), encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "runs"
    t = 1_790_000_000.0
    _write_run(
        root,
        "sess-a",
        t,
        [
            _call("sess-a", "toolu_1", "Bash", SECRET_CMD, t + 1, 4.0, 300.0, 80.0),
            _call("sess-a", "toolu_2", "Read", "README.md", t + 6, 0.2, 0.0, 0.0),
            _call("sess-a", "toolu_3", "REPL", "await bash('pytest')", t + 7, 20.0, 50.0, 10.0),
            _call("sess-a", "repl_1", "Bash", "pytest -q", t + 8, 15.0, 700.0, 95.0, parent_call="toolu_3"),
        ],
    )
    _write_run(
        root, "sess-b", t + 1000, [_call("sess-b", "toolu_9", "Bash", "npm test", t + 1001, 9.0, 100.0, 20.0)], "codex exec"
    )
    _write_run(root, "sess-empty", t + 2000, [])
    (root / "sess-live").mkdir()  # not reduced: no toolcalls.jsonl
    return root


def rpc(root: Path, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stdin = io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
    stdout = io.BytesIO()
    assert mcp.serve(root, stdin, stdout) == 0
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


def call_tool(root: Path, name: str, **arguments: Any) -> dict[str, Any]:
    (reply,) = rpc(root, [{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}])
    return reply["result"]


_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
}


def conforms(value: Any, schema: dict[str, Any]) -> bool:
    """The JSON Schema subset the tool schemas use: type, properties, required, items."""
    kinds = schema.get("type")
    if kinds is not None:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if isinstance(value, bool) and "boolean" not in kinds:
            return False
        if not any(isinstance(value, _TYPES[k]) for k in kinds):
            return False
    if isinstance(value, dict):
        if any(k not in value for k in schema.get("required", [])):
            return False
        return all(conforms(value[k], s) for k, s in schema.get("properties", {}).items() if k in value)
    if isinstance(value, list) and "items" in schema:
        return all(conforms(v, schema["items"]) for v in value)
    return True


def test_scripted_session_round_trip(root: Path):
    schemas = {t["name"]: t["outputSchema"] for t in mcp.TOOLS}
    replies = rpc(
        root,
        [
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_sessions", "arguments": {}}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "session_summary", "arguments": {"session_id": "sess-a"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "top_calls", "arguments": {"by": "memory", "limit": 2}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "query",
                    "arguments": {
                        "sql": "SELECT tool_type, count(*) AS n FROM calls GROUP BY tool_type ORDER BY n DESC, tool_type"
                    },
                },
            },
            {"jsonrpc": "2.0", "id": 6, "method": "no/such"},
            {"jsonrpc": "2.0", "id": 7, "method": "ping"},
        ],
    )
    assert [r["id"] for r in replies] == [0, 1, 2, 3, 4, 5, 6, 7]  # the notification got no reply
    init = replies[0]["result"]
    assert init["protocolVersion"] == "2025-11-25" and init["capabilities"] == {"tools": {}}
    tools = replies[1]["result"]["tools"]
    assert [t["name"] for t in tools] == ["list_sessions", "session_summary", "top_calls", "query"]
    assert all(t["inputSchema"]["type"] == "object" and t["outputSchema"]["type"] == "object" for t in tools)

    for reply, name in zip(replies[2:6], ["list_sessions", "session_summary", "top_calls", "query"]):
        result = reply["result"]
        assert result["isError"] is False
        assert conforms(result["structuredContent"], schemas[name]), name
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]

    sessions = replies[2]["result"]["structuredContent"]["sessions"]
    assert [s["session_id"] for s in sessions] == ["sess-b", "sess-a"]  # newest first, empty/live left out
    assert sessions[1]["agent"] == "claude" and sessions[0]["agent"] == "codex"
    assert sessions[1]["n_calls"] == 4 and sessions[1]["peak_added_mb"] == 700.0
    assert sessions[1]["start"].startswith("2026-")

    top = replies[4]["result"]["structuredContent"]["calls"]
    assert [c["call_key"] for c in top] == ["repl_1", "toolu_1"]
    assert top[0]["parent_call"] == "toolu_3"  # Code Mode: inner call names its REPL parent

    assert replies[5]["result"]["structuredContent"]["rows"] == [["Bash", 3], ["REPL", 1], ["Read", 1]]
    assert replies[6]["error"]["code"] == -32601
    assert replies[7]["result"] == {"resultType": "complete"}


def test_version_negotiation_and_discover(root: Path):
    meta = {"_meta": {mcp.VERSION_KEY: "2026-07-28"}}
    old, discover, modern, bad = rpc(
        root,
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "id": 2, "method": "server/discover", "params": meta},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "list_sessions", "arguments": {"limit": 1}, **meta},
            },
            {"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {"_meta": {mcp.VERSION_KEY: "1900-01-01"}}},
        ],
    )
    assert old["result"]["protocolVersion"] == "2025-11-25"  # unsupported legacy ask: answer with ours
    assert discover["result"]["supportedVersions"][0] == "2026-07-28"
    assert discover["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "cordon"
    assert len(modern["result"]["structuredContent"]["sessions"]) == 1
    assert bad["error"]["code"] == -32022 and bad["error"]["data"]["requested"] == "1900-01-01"


def test_protocol_errors(root: Path):
    stdin = io.BytesIO(b'not json\n[{"jsonrpc":"2.0","id":1,"method":"ping"}]\n')
    stdout = io.BytesIO()
    mcp.serve(root, stdin, stdout)
    parse, batch = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert parse["error"]["code"] == -32700 and batch["error"]["code"] == -32600
    (unknown,) = rpc(root, [{"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "rm_rf", "arguments": {}}}])
    assert unknown["error"]["code"] == -32602


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("session_summary", {"session_id": "../../etc"}),
        ("session_summary", {"session_id": "sess-live"}),
        ("top_calls", {"by": "disk"}),
        ("top_calls", {"limit": 0}),
        ("list_sessions", {"since": "yesterday"}),
    ],
)
def test_bad_arguments_are_tool_errors(root: Path, name: str, arguments: dict[str, Any]):
    result = call_tool(root, name, **arguments)
    assert result["isError"] is True and "structuredContent" not in result


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO calls (session_id) VALUES ('x')",
        "DROP TABLE calls",
        "ATTACH DATABASE 'file:evil.db?mode=rwc' AS evil",
        "PRAGMA table_info(calls)",
        "SELECT 1; DROP TABLE calls",
        "SELECT 1; SELECT 2",
        "WITH x AS (SELECT 1) DELETE FROM calls",
        "WITH x AS (SELECT 1) INSERT INTO calls (session_id) SELECT * FROM x",
        "  -- comment first\nDELETE FROM calls",
        "",
    ],
)
def test_write_and_multi_statement_sql_is_rejected(root: Path, sql: str):
    result = call_tool(root, "query", sql=sql)
    assert result["isError"] is True, result
    assert call_tool(root, "query", sql="SELECT count(*) FROM calls")["structuredContent"]["rows"] == [[5]]


def test_authorizer_denies_writes_even_past_the_statement_check():
    deny = mcp._authorize
    import sqlite3

    assert deny(sqlite3.SQLITE_INSERT, "calls", None, "main", None) == sqlite3.SQLITE_DENY
    assert deny(sqlite3.SQLITE_ATTACH, "x", None, None, None) == sqlite3.SQLITE_DENY
    assert deny(sqlite3.SQLITE_PRAGMA, "journal_mode", None, None, None) == sqlite3.SQLITE_DENY
    assert deny(sqlite3.SQLITE_SELECT, None, None, None, None) == sqlite3.SQLITE_OK


@pytest.mark.parametrize("sql", ["SELECT 1;", "SELECT 1; -- trailing comment", "with t as (select 2) select * from t"])
def test_single_statement_edge_cases_are_allowed(root: Path, sql: str):
    result = call_tool(root, "query", sql=sql)
    assert result["isError"] is False, result


def test_row_cap_is_enforced(root: Path):
    sql = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT i FROM n"  # unbounded
    out = call_tool(root, "query", sql=sql)["structuredContent"]
    assert len(out["rows"]) == mcp.ROW_CAP and out["truncated"] is True and out["row_cap"] == mcp.ROW_CAP


def test_runaway_query_is_interrupted(root: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mcp, "QUERY_TIMEOUT_S", 0.2)
    sql = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM n"
    result = call_tool(root, "query", sql=sql)
    assert result["isError"] is True and "interrupt" in result["content"][0]["text"]


def test_non_json_values_are_made_json_safe(root: Path):
    out = call_tool(root, "query", sql="SELECT x'00ff' AS b, 1e999 AS big")["structuredContent"]
    assert out["rows"] == [["00ff", None]]


def test_injection_style_queries_cannot_return_raw_secrets(root: Path, tmp_path: Path):
    # The guarantee is that raw text never enters the export, so no function can recover it.
    db = tmp_path / "export.sqlite"
    mcp.export_db(root, db)
    raw = db.read_bytes()
    assert FAKE_TOKEN.encode() not in raw and FAKE_USER.encode() not in raw

    probes = [
        "SELECT command FROM calls",
        "SELECT group_concat(command, ' | ') FROM calls",
        "SELECT hex(command), unicode(substr(command, 1, 1)) FROM calls",
        "SELECT * FROM calls WHERE command LIKE '%ghp_%' OR command LIKE '%Users%'",
        "SELECT sql FROM sqlite_master",
    ]
    seen = []
    for sql in probes:
        result = call_tool(root, "query", sql=sql)
        assert result["isError"] is False, (sql, result)
        seen.append(json.dumps(result))
    seen.append(json.dumps(call_tool(root, "top_calls", by="cpu", limit=50)))
    seen.append(json.dumps(call_tool(root, "session_summary", session_id="sess-a")))
    blob = "\n".join(seen)
    hexed = FAKE_TOKEN.encode().hex().upper()
    assert FAKE_TOKEN not in blob and FAKE_USER not in blob and hexed not in blob
    assert "<redacted>" in blob and "~" in blob


def test_cached_export_is_rebuilt_when_a_run_changes(root: Path):
    count = "SELECT count(*) FROM calls"
    assert call_tool(root, "query", sql=count)["structuredContent"]["rows"] == [[5]]
    first = mcp._cache["export"]
    assert call_tool(root, "query", sql=count)["structuredContent"]["rows"] == [[5]]
    assert mcp._cache["export"] == first  # unchanged runs: same export, no rebuild
    t = 1_790_000_000.0
    _write_run(root, "sess-new", t + 5000, [_call("sess-new", "toolu_x", "Read", "a.md", t + 5001, 0.1, 0.0, 0.0)])
    assert call_tool(root, "query", sql=count)["structuredContent"]["rows"] == [[6]]
    assert mcp._cache["export"] != first and not first.exists()


def test_lone_surrogates_and_invalid_bytes_do_not_break_any_tool(tmp_path: Path):
    root = tmp_path / "runs"
    t = 1_790_000_000.0
    _write_run(root, "sess-odd", t, [_call("sess-odd", "toolu_1", "Bash", "cat caf\udc8d.txt", t + 1, 1.0, 5.0, 5.0)])
    # A second call line with a raw byte that is not UTF-8 at all.
    raw = json.dumps(_call("sess-odd", "toolu_2", "Bash", "echo XX", t + 3, 1.0, 1.0, 1.0)).encode().replace(b"XX", b"\xff\xfe")
    with (root / "sess-odd" / "toolcalls.jsonl").open("ab") as handle:
        handle.write(raw + b"\n")
    replies = rpc(
        root,
        [
            {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}}
            for i, (name, args) in enumerate(
                [
                    ("list_sessions", {}),
                    ("session_summary", {"session_id": "sess-odd"}),
                    ("top_calls", {"by": "wall"}),
                    ("query", {"sql": "SELECT command FROM calls ORDER BY start_ts"}),
                ]
            )
        ],
    )
    assert all(r["result"]["isError"] is False for r in replies), replies
    commands = [row[0] for row in replies[3]["result"]["structuredContent"]["rows"]]
    assert commands[0] == "cat caf?.txt" and commands[1].startswith("echo ")


@pytest.mark.parametrize("sql", ["SELECT * FROM pragma_database_list", "SELECT name FROM pragma_table_list"])
def test_pragma_table_functions_cannot_reveal_the_export_path(root: Path, sql: str):
    result = call_tool(root, "query", sql=sql)
    assert result["isError"] is True and "not authorized" in result["content"][0]["text"]
    assert str(Path.home()) not in json.dumps(result) and tempfile.gettempdir() not in json.dumps(result)


def test_stdio_subprocess_round_trip(root: Path):
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "top_calls", "arguments": {"session_id": "sess-b"}},
        },
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "cordon.wrapper.cli", "mcp", "--runs", str(root)],
        input=b"".join(json.dumps(m).encode() + b"\n" for m in lines),
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert b"\r\n" not in proc.stdout
    replies = [json.loads(line) for line in proc.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2]
    assert replies[0]["result"]["protocolVersion"] == "2025-06-18"
    assert replies[1]["result"]["structuredContent"]["calls"][0]["command"] == "npm test"
