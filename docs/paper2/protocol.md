<!-- Engineered by uncoalesced -->

# Paper 2 protocol: Code Mode versus classic tool calling

Status: pre-registration draft. No session has been recorded for this study. Everything below is
fixed before data collection; any change after the first main-run session is recorded in a dated
amendment list at the end of this file, with the reason.

## 1 Question

When a coding agent can write one program that calls several tools (Code Mode) instead of issuing
one tool call per model turn (classic tool calling), what changes in the work the agent does and in
the resources it uses, as Cordon measures them?

Definitions, taken from `gates/L2-code-mode.md` and `gates/L5-mcp.md`:

- **Classic**: every tool call is a separate top-level call. Cordon records one row per call.
- **Code Mode**: the agent makes one `REPL` call whose code calls other tools, often in parallel.
  Cordon records the REPL as a parent span and the calls its code made as children (`parent_call`
  in `toolcalls.jsonl`). The code itself is never stored, only its length and a hash. Code Mode is
  switched on with `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1` (gate L2, G7).
- **Cordon MCP query tool**: `cordon mcp` serves `list_sessions`, `session_summary`, `top_calls`
  and `query` (one read-only `SELECT`). Each declares an output schema so a Code Mode program can
  chain them (gate L5).

The task class (section 4) is built on that MCP server, so the same tools are available in both
conditions and only the way the agent may call them differs.

Known gap: gate L2 G7 records that Code Mode behaviour was read from the Claude Code binary and
from a payload fixture, and was not observed in a live session, because the live run could not
authenticate. Pilot step P0 (section 6) closes that gap before any main-run session counts.

## 2 Hypotheses

Each hypothesis is stated about the paired difference between conditions within one task prompt
(Code Mode on minus off) and is two-sided unless stated.

- **H1, fewer top-level calls.** With Code Mode on, a session has fewer top-level calls (calls
  with no `parent_call`) than the same task with it off. A top-level call is the closest
  quantity Cordon has to a model round trip. It is a proxy: Cordon records no model turns.
- **H2, hook overhead is not removed.** Inner calls fire their own hooks (gate L2, G1), so the
  total hook overhead per session and its share of active time do not differ between conditions.
  This is a hypothesis of no material difference, tested with an equivalence margin.
- **H3, shorter wall time.** Active time per session is lower with Code Mode on, because the
  program can run calls in parallel (up to 10) and skips model turns between them.
- **H4, higher peak memory.** Peak memory of the agent process tree is higher with Code Mode on,
  because parallel calls add up (gate L2, G3).
- **H5, CPU-seconds unchanged.** The CPU-seconds charged to tool calls do not differ, because the
  same work is requested.
- **Exploratory, not tested:** calls per Code Mode step (children per REPL), maximum parallelism,
  and tokens, where the agent reports them. No decision rule is attached to these.

## 3 Design

Paired, alternating, counterbalanced.

- **Unit of pairing**: one task prompt. Each prompt is run once with Code Mode on and once with it
  off, in the same fixed environment.
- **Order**: alternating by prompt and counterbalanced. Prompts are numbered 1..N. Odd prompts run
  on-then-off, even prompts run off-then-on. Pairs are run back to back, and the order of pairs
  follows a pre-drawn random permutation recorded before the first session.
- **Minimum size**: 12 prompts, so 24 sessions. Target 20 prompts. With 12 pairs, a two-sided sign
  test reaches p below 0.05 only if at least 10 pairs agree in direction, so this study can detect
  large, consistent effects only. A smaller study does not count as a test of any hypothesis.
- **Same task class** (section 4), same repository snapshot, same Cordon version, same agent
  version, same model setting, same tool allow-list, same machine, same operating system.
- **Isolation**: each session starts from a fresh clone of the fixture at one recorded commit and
  a fresh run directory. No session reads another session's output. The agent's memory and
  project-instruction files are empty or identical across all sessions.
- **Blinding**: not possible, since the person running the sessions sets the condition. The
  analysis commands in section 5 take only run directories and do not read the condition label
  until the final comparison.
- **Stopping rule**: collection stops at the target size or at 20 days from the first main-run
  session, whichever comes first. Results are not inspected before then, apart from the exclusion
  checks in section 7.

## 4 Task class

One class: answer a fixed set of questions about a fixed fixture run root by using the Cordon MCP
server. Example question shapes (the real prompts are written before data collection and stored in
the study record): the three heaviest calls by CPU, the share of sessions with a parallel step,
the median tool time per session, the number of calls per tool type.

- The fixture is a run root of recorded sessions chosen before data collection (the public example
  bundle, or a synthetic root generated by a committed script), identified by a tree hash that is
  checked before every session.
- `cordon mcp --runs <fixture-root>` is configured identically in both conditions, in the project
  `.mcp.json` of the fresh clone.
- Each prompt has a reference answer computed independently with `cordon analyze --json`, so
  completion can be scored as correct, partly correct or wrong.
- The measured session records to a different run root from the fixture root, so the recorder does
  not read its own output.

Limit: queries against a small fixture are cheap, so CPU and memory will be dominated by the agent
rather than by the tools. This task class tests call structure well and resource use weakly. A
second class with heavy shell work is out of scope here and is the obvious follow-up.

## 5 Metrics and how to compute them

All metrics come from Cordon's existing run files and analysis code. Nothing here needs a new
Cordon feature. Section 8 proposes one new script for aggregation; it is not written yet.

### Collection (per session)

Run from the fresh clone of the fixture repo. `<runs>/on` and `<runs>/off` are separate run roots.

```
cordon install-hooks --target <clone> --write
cordon doctor --target <clone>

# condition ON
CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 CORDON_RUN_ROOT=<runs>/on \
  claude -p "<prompt N>" --output-format json --allowedTools "<allow-list>" --max-turns <M>

# condition OFF (variable unset)
CORDON_RUN_ROOT=<runs>/off \
  claude -p "<prompt N>" --output-format json --allowedTools "<allow-list>" --max-turns <M>

cordon finalize --run-dir <runs>/<cond>/<session-id>
```

The allow-list and `--max-turns` are identical in both conditions. In PowerShell, set the two
variables with `$env:NAME = "value"` first and clear the Code Mode one with
`Remove-Item Env:CLAUDE_CODE_EXPERIMENTAL_CODE_MODE`. Record the JSON output privately (it may hold
usage figures and the final answer) and write the exit code and the outer wall-clock time of the
`claude -p` process next to the run directory.

### Reduction (per session)

```
cordon analyze --runs <runs>/<cond>/<session-id> --json > <private-scratch>/<session-id>.json
```

`cordon analyze` accepts a single run directory. The JSON is `DatasetMetrics.to_dict()` (see
`cordon/analysis/metrics.py`). The raw JSON stays in private scratch.

| Metric | Source | Definition |
|---|---|---|
| Top-level calls | `toolcalls.jsonl` in the run directory | Count of records with no `parent_call` key. REPL rows count once. This is the H1 quantity. |
| Total calls | `n_toolcalls` in the analyze JSON | All records, children included. |
| Calls per step | `code_mode_steps[].children` in the analyze JSON | Children per REPL step; also `max_parallel`. Defined only when Code Mode is on and a REPL was called. Exploratory. |
| Hook overhead | `toolcalls.jsonl` field `hook_overhead_ms` | Sum over all records, in seconds. Share = sum divided by `runs[0].execution.active_s`. Recorded only on start markers (time from the hook process's start to its marker write), so end hooks are not included and the figure is a lower bound. |
| Wall time | `runs[0].execution.active_s` and `span_s` | Active time (long idle gaps removed) is the H3 quantity. Span and the outer process time are reported beside it. |
| CPU-seconds | `total_tool_cpu_s` in the analyze JSON | CPU-seconds charged to tool calls. REPL rows are charged zero so children are not counted twice. Whole-tree CPU-seconds (the agent as well) is not in Cordon's output today; see section 8. |
| Peak memory | `runs[0].memory.peak_mb` | Peak of the session's whole agent tree. `runs[0].memory.metric` records whether it is the unique figure or summed resident size; all sessions must use the same metric (section 7). |
| Tokens | `claude -p` JSON output, if it reports usage | Input and output token totals per session, copied as two integers. Cordon records no tokens. Exploratory; reported only if available for every session in both conditions. |
| Correctness | study record | Correct, partly correct or wrong, against the reference answer. |

### Statistics

- Primary analysis is intention to treat: every complete pair counts, whether or not the agent
  actually called the REPL in the on session.
- Secondary, per protocol: only pairs where the on session made at least one REPL call.
- For each metric, the paired difference (on minus off) per prompt; report the median, the
  interquartile range, the count of pairs that agree in direction, a two-sided exact sign test,
  and a percentile bootstrap 95% interval (10,000 resamples, fixed seed) for the median difference.
- H2 and H5 use an equivalence margin: the bootstrap interval of the median relative difference
  must lie inside plus or minus 10%. H1, H3 and H4 use a minimum effect of 20% (relative median
  difference). Both margins are chosen by us before data collection and are not derived from prior
  data; they should be read as such.
- Five hypotheses are tested, so the sign-test p-values are reported with a Holm correction.
- Ratios for memory and CPU are computed per pair on the same prompt, never as a ratio of group
  medians.

## 6 Pilot (does not count toward the main run)

- **P0, live check**: one on session. Confirm in `markers.jsonl` that inner calls carry ids with
  the `repl_` prefix and their own tool names, that `parent_call` is set in `toolcalls.jsonl`, and
  that the report has a "Code Mode steps" section (`cordon report --session <id>`). This closes the
  live-verification gap in gate L2 G7. If it fails, stop and amend this protocol.
- **P1, off baseline**: one off session. Confirm no REPL record and that `claude -p` accepts the
  same allow-list with Code Mode off.
- **P2, harness**: confirm the usage fields exist in the JSON output (decides whether tokens are
  reported), and confirm the fixture hash check and the reference answers.

Pilot sessions use prompts that are not in the main set.

## 7 Exclusion rules

Applied before any comparison, using only conditions that do not depend on the metric values of
the hypotheses. Every exclusion is counted and reported by reason.

1. A session flagged `degraded` in the analyze JSON, or with an unreduced run directory.
2. An empty session (no tool call).
3. An off session that contains any REPL or Eval record. The pair is excluded and the leak is
   reported.
4. A session that did not finish: nonzero exit code, `--max-turns` reached, a rate-limit or
   authentication error, a host sleep or a machine reboot during the session.
5. A session whose agent version, Cordon version, model setting, allow-list or fixture hash
   differs from the pinned values.
6. A session where the memory metric differs from the rest of the study (unique versus resident
   size).
7. A session with an answer scored wrong. Correctness is reported for both conditions; wrong
   sessions are excluded from the resource comparison only, and the number excluded per condition
   is reported, because a condition that fails more often would otherwise look cheaper.
8. If one member of a pair is excluded, the whole pair is excluded.

If fewer than 12 complete pairs remain, the study reports itself as underpowered and tests no
hypothesis.

## 8 Proposed new script (not written)

`scripts/paper2_stats.py`, modelled on `scripts/case_study_stats.py`: take two run roots (on, off)
and a pairing file mapping each session to a prompt number, reuse `cordon.analysis`, apply the
exclusions in section 7, compute the metrics in section 5 including the two that Cordon does not
print today (top-level call count and hook-overhead share) and whole-tree CPU-seconds from
`samples.jsonl`, and write only counts, quantiles, paired-difference summaries and intervals to a
`numbers.json`, with no command text, path, task id or prompt text. A test like
`tests/test_paper1.py` would check that every number in `paper.md` appears in that file.

## 9 Privacy

- Raw run directories, the JSON output of `claude -p`, and the per-session analyze JSON stay
  private and are never committed or released.
- Published output is aggregate: counts, medians, quantiles, intervals, p-values and the number of
  exclusions by reason. No per-session row, command text, path, home folder, task identifier,
  machine name, or person's name is published.
- Cordon redacts command lines at write time; the aggregation script must not undo that, and its
  output is scanned for the same private strings that `tests/test_paper1.py` scans for.
- The prompts and the fixture may be published only if the fixture is synthetic or already public.
  Prompt text is not published otherwise.

## 10 What would falsify each hypothesis

Each rule applies to the primary (intention to treat) analysis on the complete pairs that survive
section 7.

- **H1 is falsified** if the bootstrap interval for the median relative difference in top-level
  calls includes 0 or lies above 0, or if fewer than 20% fewer calls is the point estimate.
- **H2 is falsified** if the interval for the median relative difference in total hook overhead,
  or in its share of active time, extends outside plus or minus 10%.
- **H3 is falsified** if the interval for the median relative difference in active time includes 0
  or lies above 0, or the point estimate is a reduction of less than 20%.
- **H4 is falsified** if the interval for the median relative difference in peak memory includes 0
  or lies below 0, or the point estimate is an increase of less than 20%.
- **H5 is falsified** if the interval for the median relative difference in tool CPU-seconds
  extends outside plus or minus 10%.
- Any hypothesis is reported as **not supported by this data**, rather than falsified, when the
  sign test and the interval disagree, or when the per-protocol analysis disagrees with the
  intention-to-treat one.

A hypothesis surviving this test supports it for this task class, this agent version and this
machine only.

## Amendments

None.
