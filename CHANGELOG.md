# Changelog

## Unreleased (v2)

The version number stays 1.1.0 until the release is cut.

### Install and setup
- **`cordon install --client`** installs hooks for `claude-code`, `codex`, `gemini`, `cursor` and
  `hermes`, and the MCP server for `opencode` and `vscode`. `--client all` skips clients not found
  on your PATH, and `--dry-run` shows what would be written without writing it. The opencode and
  vscode config shapes were written from memory and not checked against a live client.
- **Claude Code plugin** (`.claude-plugin/`): a skill, the MCP server and `/cordon:report`, with a
  local marketplace manifest. `claude plugin validate .` passes; adding it from a marketplace in a
  live session has not been run.
- **Release workflow** (`.github/workflows/release.yml`) builds and smoke-tests an sdist and a
  platform wheel per OS, and drafts a GitHub Release on a `v*` tag. It has not run on GitHub yet and
  publishes nothing to PyPI. `server.json` is a draft for the MCP Registry; nothing is submitted.
- The Python package is now `cordon` (was `features`) and installs as `cordon-cli`, with the
  `cordon` and `cordon-cli` commands. Builds use hatchling. `rust/cordon-hook` and
  `rust/cordon-sampler` are compiled into the wheel when cargo is available.
- The Codex installer writes `hooks = true` under `[features]` instead of the deprecated `codex_hooks`.
- The sdist now includes the Rust sampler sources, so an sdist builds into a wheel.

### A quiet recording daemon
- **`cordon serve`** is one per-user daemon on loopback. Claude Code hooks POST events to it instead
  of starting a hook process per tool call, and it samples every live session in its own thread,
  writes `markers.jsonl` as the only writer, and writes `report.md` itself on SessionEnd.
  Measured on Windows: 3.3 ms median per tool event over http, against about 330 ms for a command hook.
- Sessions whose agent died or went idle are finalized by the daemon. It exits after an hour with
  no live agent.
- `cordon serve --ensure` is the SessionStart command: it starts the daemon if needed and registers
  the session. No console window appears on Windows.
- `--transport command` keeps one short process per event, with no listening port.
- The daemon is unauthenticated on loopback and meant for single-user machines. See SECURITY.md.
- **Native hook** (`rust/cordon-hook`): for Codex, Gemini CLI, Cursor and Hermes, `cordon hook` is
  replaced by a small binary that POSTs to the daemon and falls back to the Python hook if the
  daemon is down. Windows: 17.6 ms median against 285 ms for the Python hook.

### Reports you can trust, from a week of real use on Parentheses
- **Peer hooks no longer billed to tool calls.** Under the http transport other plugins' hooks
  start at the same instant as the call, so every call (Read and Write included) was charged
  300-500 MB of someone else's processes. Claude Code runs now use positive attribution: a call
  owns only its own tool's processes (the Bash tool's snapshot shell, the PowerShell tool's
  launcher, Grep/Glob's `rg`). Other agents keep window attribution, minus hook trees.
- **Where the rest went:** a new report section lists everything no call was charged with:
  hooks (named by plugin and script, from a `hooks.json` snapshot taken at SessionStart),
  background work a call left running, and the agent's own helpers.
- **Active time:** tool share is measured over the time the session was in use, not a resumed
  session's multi-day span. Calls that wait on you (AskUserQuestion, ExitPlanMode) are not tool time.
- **Shell categories** read past `cd`, env assignments and PowerShell variables, cover the
  PowerShell tool, and add `wait` for polling loops.
- **Failed calls paired:** `PostToolUseFailure` is now installed for Claude Code; older runs
  infer the end of a shell call whose shell ran. Calls that never ran are listed on their own.
- **Empty sessions** are marked in summary.json, hidden by `status` (`--all` shows them) and
  left out of aggregate figures; `report --last` skips them. SessionStart records `origin.json`.
- **No torn markers:** every marker append is one locked `O_APPEND` write (`cordon/lockfile.py`).
- **Code Mode:** a REPL call is recorded as a parent span with the calls its code made as children,
  and the report gains a "Code Mode steps" section. Runs without REPL calls report as before. The
  payload shape was read from the Claude Code 2.1.327 binary; it has not been captured from a
  live Code Mode session.

### Privacy
- **Write-time redaction** (`cordon/redact.py`): home folders become `~`, secrets become
  `<redacted>` and email addresses `<email>` in tool inputs, process command lines, hook commands
  and the session origin before they reach a run directory. Reducer output is redacted again, so
  older runs come out clean. summary.json carries `schema_version` 2.
- Session ids that could point outside the runs folder (path separators, `..`, drive letters) are
  replaced by a hash.

### Limits
- **Windows Job Objects** (`cordon/control/windows_job.py`): each `control run` command runs in its
  own job, started suspended so nothing it spawns escapes. CPU weight maps to the job's
  weight-based rate control (1..9), `cpu:low` to idle priority. The kernel accounts the tree's
  committed memory; over the limit it is watched and reported, since Windows cannot throttle.
  `control run --hard` sets a hard cap (allocations past it fail) and tells the agent. Checked with
  a real 500 MB allocator on Windows 11, and by the Windows CI test job.
- `control probe` reports the `job` tier on Windows.
- An explicit `--hint` beats an inherited `AGENT_RESOURCE_HINT`. Sizes under 1 MiB (`memory:0`,
  `memory:512`) fall back to the tier. A timeout kills the whole process tree, cleanup runs on any
  exception, and a child killed by signal N returns 128+N.
- The sampler no longer fires a burst of catch-up ticks after a stall and re-tracks recycled pids.
  The Windows hard cap counts as hit only when the peak reaches the limit.

### Faster sampling and reducing
- Windows wheels ship `cordon-sampler.exe` (rust/cordon-sampler). The sampler reads the agent's
  process tree through it, 1 ms per tick instead of psutil's 12-13 ms, with identical numbers.
  When the binary is missing or fails, sampling carries on with psutil.
- `reduce` no longer scans every call for every process, and no longer deep-copies samples
  it throws away: the largest golden run reduces in 90 ms instead of 166 ms, output unchanged.

### MCP server
- **`cordon mcp`** is a read-only MCP server over stdio, with no new dependency. Tools:
  `list_sessions`, `session_summary`, `top_calls` and `query`, which runs one `SELECT` over a
  read-only SQLite export of the runs. Every tool has an output schema, so Code Mode snippets can
  chain them, and command text comes back redacted.

### Case study, paper and examples
- `docs/case-study`: Cordon on a private training and data workflow (138 runs), with every number
  regenerated from the run directories by `scripts/case_study_stats.py`.
- `docs/paper1`: the first Cordon paper, an empirical per-tool-call resource profile.
- `docs/examples/sample-run`: a pseudonymized report bundle you can read without installing anything.
- `tests/golden/`: eight pseudonymized real runs that pin the reducer's output.

### Docs and project
- README restructured; added CONTRIBUTING.md; SECURITY.md documents the loopback daemon.
- New brand assets (Sandy Brown on graphite); see `docs/design-language.md`.
- Lint (ruff) and a dependency audit run in CI.

## v1.1.0: macOS and Linux

### Reports you actually see
- Every session ends with `runs/<id>/report.md`, written by a detached `cordon finalize` on SessionEnd/Stop.
- New commands: `cordon report [--last|--session|--all]`, `cordon status [--clean]`, `cordon doctor`.
- Per-call attribution: the sampler records processes born during the session (`procs.jsonl`, per-sample `kids`), and `reduce` charges each call only for the processes it started (`own_peak_mb`, `own_avg_cpu_pct`, `own_procs`). Older runs fall back to the rise above the pre-call level (`delta_peak_mb`). Reports open with a *Heaviest tool calls* table.

### Linux
- Non-root limits: `control run` uses the user's delegated cgroup v2 subtree, then the mount root, then `systemd-run --user --scope`, then an advisory watchdog. Backends are chosen by a real create/remove probe.
- PSS from `smaps_rollup` and the agent cgroup's `memory.current` alongside RSS.
- Agent root found by command line (npm-installed Claude Code runs as `node`); never resolves to pid 0/1.
- CI runs a real-kernel limit test as a user and as root.

### macOS
- Advisory backend: nice + `taskpolicy -b` for CPU hints, phys_footprint watchdog for memory, reported as `stall_source: watchdog`.
- Memory via `proc_pid_rusage()` phys_footprint; psutil's USS walk took 15+ minutes on large processes and froze the sampler.
- User-scope runs live in `~/Library/Application Support/cordon/runs`.

### Everywhere
- `features/host.py` holds every OS difference (script paths via sysconfig, `sh -c` quoting, detaching, data dirs).
- `install-hooks --scope user`, `hook --run-root`; `--target` optional; Hermes needs no target.
- Hook ~359 ms -> ~200 ms on Windows (no heavy imports on the hot path).
- Fixes: per-run `cordon.log` never written; UTF-8 BOM on stdin; samplers leaking on pid reuse; idle stop for sessions that never send SessionEnd; report misdescribed its baseline (it is the 10th percentile).

## v1.0.0: Multi-agent

### Multi-agent hook support

- `features/wrapper/agents.py`: per-agent hook config registry. Claude Code, Codex CLI,
  Hermes Agent, Cursor CLI, and Gemini CLI each shipped their own hook system, and every one of
  them turned out to be a renamed copy of the same idea: matcher + command groups, JSON on
  stdin carrying `tool_name`/`tool_input`/`session_id`/`cwd`, exit code 2 to block. Claude Code,
  Codex, and Gemini CLI share one JSON shape byte-for-byte (only the event names differ, so
  `NESTED_EVENTS` is a dict of four-tuples over one render function); Cursor's `hooks.json` is
  flat instead of matcher-grouped, so it gets its own small render/merge pair; Hermes's
  `~/.hermes/config.yaml` is YAML, global rather than per-repo, and additive-merged rather than
  overwritten so an existing `hooks_auto_accept` or unrelated hook doesn't get clobbered.
  `ensure_codex_feature_flag` is a deliberately narrow line-based TOML patch (not a real writer)
  that only understands a single `codex_hooks` key inside `[features]`; anything more exotic
  in a real `config.toml` (inline tables, arrays of tables) needs a TOML library instead.
- `features/wrapper/hook.py`: event-name aliasing generalized from a Claude-Code-only set to
  one alias set per canonical marker (start/pre/post/end), covering all five agents' spellings.
  Field extraction gained three fallbacks the single-agent version didn't need: session identity
  checks `conversation_id` after `session_id` (Cursor's tool hooks use the former, its lifecycle
  hooks the latter); tool-call identity checks `extra.tool_call_id` after `tool_use_id` (Hermes
  nests it); and exit-status extraction now handles a JSON-encoded string result (Cursor's
  `tool_output`), an `extra` dict carrying `status`/`error_type` (Hermes), and an `error` key
  (Gemini's `AfterTool`) in addition to the original `exit_code`/`is_error` shapes.
- `features/wrapper/sampler.py`: `AGENT_PROCESS_NAMES` extended with `hermes`, `codex`,
  `cursor-agent`, `gemini`, and `aider` (plus their `.exe` variants), so `resolve_agent_root`
  can find the right process tree to sample under each agent, not just Claude Code's `claude`.
- `features/wrapper/wrap.py`: new `cordon wrap` command for agents with no
  `PreToolUse`/`PostToolUse`-shaped hook system at all. Aider is the current example: there is
  no moment between "the agent decides to act" and "the action runs" to intercept, so the only
  thing left to measure is the whole invocation. `run_wrap` spawns the given command directly,
  so it already has the exact child PID to sample and needs no process-name heuristic, unlike
  the hook-driven path. It produces the same `SessionStart`/`SessionEnd` marker pair `cordon
  reduce` already handles when a hook-based run happens to have zero paired tool calls, so
  nothing downstream needed to change to accept it; `cordon analyze`'s per-tool-call passes
  find nothing to report on a wrap-only run instead of failing on one.
- `features/wrapper/cli.py`: `install-hooks` gained `--agent` (defaulting to `claude-code`,
  so the existing single-agent invocation still works unchanged) and dispatches to `agents.py`'s
  per-shape render/merge functions; Codex also gets its `config.toml` feature-flag patch
  written alongside `hooks.json`. New `wrap` subcommand mirrors `control run`'s argv-after-`--`
  handling.
- `pyproject.toml`: added `pyyaml` as a runtime dependency, for the Hermes `config.yaml`
  merge. Round-tripping arbitrary existing YAML by hand (regex-editing it, the way the Codex
  TOML flag is handled) was judged too fragile for a file that might already carry a user's own
  hooks and settings. A real YAML load/dump fails more safely there. Version bumped to
  1.0.0.
- `tests/test_agents.py`, `tests/test_hook.py`, `tests/test_cli.py`, `tests/test_sampler.py`:
  coverage for the registry (per-agent settings paths, merge idempotency, the TOML patch's
  edge cases), the cross-agent event/field aliasing, `--agent` end-to-end installs for all five
  agents, and the new process names.
- `README.md`: restructured `## Use` into a `## Setup` section with one subsection per agent
  (Claude Code, Codex CLI, Hermes Agent, Cursor CLI, Gemini CLI, Aider), each with its exact
  install command and the trust/consent step it needs beyond that command where one exists.
