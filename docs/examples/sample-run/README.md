# Sample run bundle

What Cordon writes for one agent session, so you can read real output without installing anything.

**Everything here is synthetic or pseudonymized.** It was derived from a recorded Windows session
whose free text (commands, folder names, file names) was replaced by stable pseudonyms before it
was ever checked in; only the shape survives (call counts, timings, memory and CPU numbers, which
shell words classify a command). Words such as `j7j8` or `q90q7j0438002.md` are pseudonyms, not
real files. Session and call ids are fixed fake values. Nothing from the author's machine, home
folder, projects or accounts is in it.

## Files

| File | What it is |
|---|---|
| `markers.jsonl` | Lifecycle events the agent hooks wrote: one `session_start`, a `tool_start` and `tool_end` per call, one `session_end`. |
| `samples.jsonl` | The sampler's polls of the agent's whole process tree, about every 250 ms. |
| `toolcalls.jsonl` | The reducer's output: one record per tool call, with the samples that fell inside its window. |
| `summary.json` | Per-session totals from the reducer. |
| `report.md` | The human-readable report `cordon finalize` writes. |

### Fields

`markers.jsonl`: `event` (`session_start`, `tool_start`, `tool_end`, `session_end`), `ts` (unix
seconds), `session_id`, `call_key` (pairs a start with its end), `tool_type` (`Bash`, ...),
`command` and `cwd` (pseudonymized), `exit_status` (`ok` on ends), `hook_overhead_ms` (time the
hook itself took), `agent_pid`.

`samples.jsonl`: `t` (unix seconds), `mem_mb` (summed RSS of the process tree), `cpu_pct` (summed
over the tree, so it can exceed 100 on several cores), `n_procs`, `partial` (the sampler could not
read every process on that poll).

`toolcalls.jsonl`: `tool_type`, `command`, `start_ts`, `end_ts`, `duration_s`; `peak_memory_mb` and
`avg_memory_mb` (whole tree during the call, mostly the agent itself); `delta_peak_mb` and
`delta_cpu_pct` (what the call added over the tree's level just before it, with `pre_call_mb`);
`own_peak_mb`, `own_procs` (set when per-process data names the call's own processes; 0 here
because this bundle has no `procs.jsonl`); `attribution` (`delta` or `own`); `concurrent_calls`
(overlap makes attribution a best guess); `samples` (the in-window samples); `schema_version`.

`summary.json`: `n_toolcalls`, `n_samples`, `span_s` (first to last sample), `active_s`,
`tool_time_s` and `tool_time_fraction` (union of call windows), `unpaired_starts` / `orphan_ends` /
`bad_markers` (damaged or missing markers), `attribution_mode`, `schema_version`.

## How it was produced and how to re-produce it

`scripts/build_example_bundle.py` builds it from `tests/golden/sep03-bash-heavy` with no input
other than the checked-in fixture: it keeps the first 12 tool calls and the samples around them,
replaces the session and call ids, runs the real reducer and report writer
(`cordon.wrapper.finalize.write_run_report`, the code behind `cordon finalize`), and passes every
file through `cordon.redact`. Regenerate with:

```
python scripts/build_example_bundle.py
```

`tests/test_example_bundle.py` rebuilds the bundle in a temp folder and fails if any file differs,
if a private string appears, or if running `redact` over a file changes it.

Known limits of the sample: the `session_end` time is invented (the real session ran far longer);
the report's "Generated" date is pinned to 2026-01-01 so the output is reproducible; the
"Comparison against the paper" table is part of the report as the project writes it, and its
verdicts on a 12-call slice mean little.
