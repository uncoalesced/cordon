# Changelog

## Unreleased (v2)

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

### Windows limits
- New `jobobject` backend (`cordon/control/windows_job.py`): each `control run` command runs in
  its own Job Object, started suspended so nothing it spawns escapes. CPU weight maps to the
  job's weight-based rate control (1..9), `cpu:low` to idle priority. The kernel accounts the
  tree's committed memory; over the limit it is watched and reported, since Windows cannot
  throttle. `control run --hard` sets a hard cap (allocations past it fail) and tells the agent.
- `control probe` reports the `job` tier on Windows.

### Faster sampling and reducing
- Windows wheels ship `cordon-sampler.exe` (rust/cordon-sampler). The sampler reads the agent's
  process tree through it, 1 ms per tick instead of psutil's 12-13 ms, with identical numbers.
  When the binary is missing or fails, sampling carries on with psutil.
- `reduce` no longer scans every call for every process, and no longer deep-copies samples
  it throws away: the largest golden run reduces in 90 ms instead of 166 ms, output unchanged.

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
