# L5 gates: read-only MCP server (branch feat/v2-mcp)

Leaf L5 of the v2 plan (G13). `cordon mcp` is a stdio MCP server written on the standard library
(newline-delimited JSON-RPC 2.0, no new dependency). It has four tools: `list_sessions`,
`session_summary`, `top_calls` and `query`. Each declares `inputSchema` and `outputSchema` and returns
`structuredContent` plus the same JSON as a text block, so Code Mode snippets can chain them.
`skills/cordon/SKILL.md` covers shell use. The README has an "MCP server" section.

Protocol version: the spec's current revision is 2026-07-28. That revision drops the `initialize`
handshake for per-request `_meta` versioning and a mandatory `server/discover`. The server is
dual-era. It answers `initialize` for 2025-11-25 and 2025-06-18, the first revision with
`outputSchema`, and offers 2025-11-25 to clients asking for anything older. It also answers
`server/discover`, and it rejects an unknown `_meta` version with -32022 and the supported list.

All evidence: 2026-12-03, Windows 11, Python 3.11, base fcd34c8.

## G1 Scripted session round trip over real stdio
CHECK: `pytest tests/test_mcp.py -k "round_trip or subprocess"`. The transcript below comes from piping
newline-delimited requests into `python -m cordon.wrapper.cli mcp --runs <tmp>`, with one synthetic run
whose Bash command holds a fake GitHub token and a fake home path.
EVIDENCE: rc 0, 0 bytes on stderr, no CRLF on stdout, and `notifications/initialized` got no reply.
Excerpt (content blocks left out; tool list shortened to names):
```
{"id": 1, "result": {"resultType": "complete", "protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "cordon", "version": "1.1.0"}}}
{"id": 2, "result": {"tools": ["list_sessions", "session_summary", "top_calls", "query"]}}
{"id": 3, "result": {"structuredContent": {"sessions": [{"start": "2026-09-21T14:13:20+00:00", "end": "2026-09-21T14:15:00+00:00", "session_id": "sess-a", "agent": "claude", "n_calls": 3, "tool_time_s": 39.0, "cpu_s": 19.4, "peak_added_mb": 700.0, "attribution_mode": "positive"}]}, "isError": false}}
{"id": 4, "result": {"structuredContent": {"by": "cpu", "calls": [{"call_key": "repl_1", "tool_type": "Bash", "command": "pytest -q", "wall_s": 15.0, "added_mb": 700.0, "cpu_s": 14.25, "parent_call": "toolu_3", ...}, {"call_key": "toolu_1", "command": "curl -H 'Authorization: token <redacted>' -o ~\\out.json https://x.test GITHUB_TOKEN=<redacted>", ...}]}, "isError": false}}
{"id": 5, "result": {"structuredContent": {"columns": ["tool_type", "command"], "rows": [["Bash", "pytest -q"], ["Bash", "curl -H 'Authorization: token <redacted>' -o ~\\out.json https://x.test GITHUB_TOKEN=<redacted>"]], "truncated": false, "row_cap": 500}, "isError": false}}
{"id": "discover", "result": {"resultType": "complete", "supportedVersions": ["2026-07-28", "2025-11-25", "2025-06-18"], "capabilities": {"tools": {}}, "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "cordon", "version": "1.1.0"}}}}
```
Every tool's `structuredContent` is checked against its `outputSchema` (type, required, properties,
items) in `test_scripted_session_round_trip`.

## G2 Protocol edges
CHECK: `pytest tests/test_mcp.py -k "protocol_errors or negotiation or bad_arguments"`
EVIDENCE: unknown method -32601, unparseable line -32700, batch array -32600, unknown tool -32602,
`_meta` version 1900-01-01 -32022 with `data.supported`, and `ping` returns an empty result. Bad
arguments (`by: "disk"`, `limit: 0`, `since: "yesterday"`, `session_id: "../../etc"`, an unreduced
session) come back as tool results with `isError: true`. Session ids are looked up among the listed
runs and never joined onto the run root.

## G3 Write SQL rejected, three layers
CHECK: `pytest tests/test_mcp.py -k "sql or authorizer"`
1. The statement must start with SELECT or WITH.
2. `sqlite3` refuses a second statement.
3. A sqlite authorizer allows only SELECT, READ, FUNCTION and RECURSIVE. The export is opened through
   a `file:...?mode=ro` URI and rebuilt into a fresh temp dir for each query.

EVIDENCE (subprocess transcript):
```
INSERT INTO calls ...                        -> isError: "only a single SELECT or WITH statement is allowed"
DROP TABLE calls                             -> isError: "only a single SELECT or WITH statement is allowed"
ATTACH DATABASE 'file:evil.db?mode=rwc' ...  -> isError: "only a single SELECT or WITH statement is allowed"
PRAGMA table_info(calls)                     -> isError: "only a single SELECT or WITH statement is allowed"
SELECT 1; SELECT 2                           -> isError: "query rejected: You can only execute one statement at a time."
WITH x AS (SELECT 1) DELETE FROM calls       -> isError: "query rejected: not authorized"
```
The tests also reject `SELECT 1; DROP TABLE calls`, `WITH ... INSERT`, a leading comment before
DELETE, and an empty string. `SELECT 1;` and `SELECT 1; -- comment` are allowed. The authorizer
returns DENY for INSERT, ATTACH and PRAGMA when called directly.

## G4 Row cap and runaway queries
CHECK: `pytest tests/test_mcp.py -k "row_cap or runaway or json_safe"`
EVIDENCE: an unbounded recursive CTE returns 500 rows with `truncated: true` and `row_cap: 500`. An
unbounded `count(*)` is interrupted by the progress handler (5 s, set to 0.2 s in the test).
`x'00ff'` comes back as `"00ff"` and `1e999` comes back as `null`, so the reply stays valid JSON.

## G5 Injection-style queries cannot return raw secrets
CHECK: `pytest tests/test_mcp.py -k injection`
EVIDENCE: the seeded run stores the token and the home path raw in toolcalls.jsonl and summary.json,
the way a run from before redaction would. Command text passes through `cordon.redact` when the export
is built, so the export file's bytes contain neither the token nor the user name. `SELECT command`,
`group_concat`, `hex(command)`/`unicode(substr(...))`, `LIKE '%ghp_%'` and `sqlite_master` were run,
plus `top_calls` and `session_summary`, whose process group labels are scrubbed too. The serialized
replies contain neither the token, its hex form, nor the user name. `<redacted>` and `~` do appear.
`pragma_database_list` and `pragma_table_list`, which would expose the export's temp path, fail with
"not authorized" (they reach the authorizer as PRAGMA). Every string cell also goes through `redact`.

## G6 A real run root (78 sessions with calls, 10,365 calls)
CHECK: all four tools against a private run root, with only counts and timings recorded here.
`pytest tests/test_mcp.py -k "surrogates or cached"`
EVIDENCE: before the fix, `query` failed with -32603 UnicodeEncodeError. The traceback showed sqlite3
could not encode a lone surrogate (U+DC8D) in a recorded command, which came from undecodable bytes
escaped in the agent's JSON. Fixes:
- `_clean`: every string leaving `cordon/mcp.py` is redacted and made valid UTF-8, with `?` in place
  of anything unencodable.
- `read_jsonl` opens with `errors="replace"`, so a raw invalid byte no longer stops a whole file from
  loading.
- A regression test covers a run with both a lone surrogate and raw invalid bytes, through all four
  tools.

Parsing that root takes about 3 s, so sessions and the SQLite export are now cached, keyed on the name,
mtime and size of every run file (a 0.04 s stat walk). A changed run triggers a rebuild, and a test
covers that. Timings: first `query` 3.19 s, then `query`, `list_sessions`, `session_summary` and
`top_calls` (cpu, memory, wall) each 0.03-0.04 s, all with `isError: false`. The coordinator's stdio
repro now returns `[[10365]]`.

## G7 Suite and lint
CHECK: `.venv\Scripts\python.exe -m pytest -q`; `ruff check .`; `ruff format --check .`
EVIDENCE: 724 passed, 5 skipped (test_mcp.py: 31 passed), total coverage 91%, cordon/mcp.py 95%.
`All checks passed!`, `87 files already formatted`. test_doctor passed on this box.
