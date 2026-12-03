---
name: cordon
description: Read Cordon's per-tool-call memory and CPU records for coding agent sessions. Use when asked which tool calls were heavy, why a session was slow or used a lot of memory, or to compare sessions.
---

# Cordon

Cordon records memory and CPU for every tool call an agent makes. Each session is a run directory
under the run root (`CORDON_RUN_ROOT`, else the per-user data dir). Reduced runs hold
`summary.json` and `toolcalls.jsonl`.

## From the shell

```bash
cordon status                    # sessions, tool call counts, peak MB; --all adds empty ones
cordon report                    # report.md for the newest session with tool calls
cordon report --session <id>     # one session
cordon report --all              # one report over every session
cordon analyze --runs <dir> --json   # raw numbers across runs
```

Add `--runs <dir>` to `status` and `report` to read another run root.

## Over MCP

`cordon mcp` serves the same data over stdio. It is read-only. Register it with
`claude mcp add cordon -- cordon mcp`.

| Tool | Input | Returns (`structuredContent`) |
| --- | --- | --- |
| `list_sessions` | `limit`, `since` (ISO date) | `sessions`: id, agent, start, end, n_calls, tool_time_s, cpu_s, peak_added_mb |
| `session_summary` | `session_id` | the same totals plus `summary` (summary.json aggregates) |
| `top_calls` | `session_id` (optional), `by` = cpu, memory or wall, `limit` | `calls`: tool_type, redacted command, wall_s, added_mb, cpu_s, parent_call |
| `query` | `sql` | `columns`, `rows`, `truncated`, `row_cap` |

`list_sessions` leaves out sessions with no tool calls and live sessions that are not reduced yet.

`query` accepts one `SELECT` or `WITH` statement over two tables, `sessions` and `calls`. Times are
epoch seconds. It returns at most 500 rows and stops after 5 seconds. Writes, `PRAGMA`, `ATTACH`
and multiple statements are rejected.

`added_mb` and `cpu_s` are what the call itself added: its own processes when the run recorded
them, else its rise over the level just before it. `parent_call` links a call made inside a Code
Mode REPL to that REPL call.

Command text is always redacted. Home folders become `~`, secrets become `<redacted>`.
