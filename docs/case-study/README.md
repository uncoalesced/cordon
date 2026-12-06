<!-- Engineered by uncoalesced -->

# Case study: Cordon on a training and data workflow

Every number in this page is read from [numbers.json](numbers.json), which
`scripts/case_study_stats.py` regenerates from the raw run directories.
`tests/test_case_study.py` fails if a number here is missing from that file.

## What was measured

Parentheses is a private repository for model training and data preparation. Most of the work in
it was done by AI coding agents, and Cordon recorded those sessions: one directory per session,
holding a memory and CPU sample stream for the whole agent process tree, plus one record per
tool call.

The analysis reuses `cordon.analysis`, the same code behind `cordon report`. The script keeps
counts, quantiles and fractions only. No command text, path, task id or project name is copied
out of the runs.

## The data

- 138 run directories were loaded. 79 contain at least one tool call; 59 are empty sessions
  (started and closed with no tool use) and are left out of every average below.
- Together the non-empty runs hold 10,375 tool calls and 2,587,392 samples.
- 98.3 hours of active session time, with a median of 0.7 hours per session.
- Memory is private (unique) bytes in 29 of the 79 runs and RSS in the rest. The two are not the
  same quantity, so the memory figures below mix them.

## Findings

**The agent mostly runs shell commands.** Bash made 3,499 calls and PowerShell 884, against
1,312 edits and 1,267 reads. Tools that came from MCP servers made 1,070 calls. By time rather
than count, PowerShell took 47.7% of working tool time, Bash 26.5%, and MCP tools 18% (summed
over every MCP server). Tool time is the union of call windows, so overlapping calls are not
counted twice.

**Within shell commands, file inspection dominates.** The category
classifier is a set of regular expressions, so treat the split as approximate. It put 2,213
shell calls in filesystem commands, 1,458 in Python invocations, 316 in version control, 136 in
waiting for something else to finish, and 124 in test runs. Filesystem commands carried 67.8%
of shell time and Python 15.7%. Waiting was 9.4% of shell time.

**Most active time is outside tool calls.** The mean share of active time spent
inside a tool call was 27.0% per session. The rest is the model thinking, writing, and waiting
on the person.

**Peak memory is large and varies a lot between sessions.** The median session peaked at 2,815.3
MB. The middle half ran from 1,995.0 MB to 5,106.7 MB, and the largest was 11,858.7 MB. The
baseline, taken as the 10th percentile of samples in a session, had a median of 591.6 MB. The
median ratio of peak to baseline was 6.1, and the 90th percentile was 15.2. A session's peak is
therefore usually several times its quiet level, which is the case for recording per tool call
instead of reading one number at the end.

**Memory bursts nearly always overlap tool calls.** A burst here means a sample more than 300 MB
above the session baseline. 78 of the 79 sessions had at least one. On average 38.0% of burst
samples fell inside a tool call window. The rest came while no call was open, which is why Cordon
also reports memory that no call is charged with.

**Per-process attribution was available for most calls.** 9,869 calls were charged only for
the processes they started. 506 fell back to the older rise-above-the-pre-call-level estimate.
Total CPU charged to tool calls was 19,301.5 CPU-seconds.

**No retry loops were found.** The retry profile looks for the same shell command repeated three
or more times in a row. It found none in this data, so this study says nothing about retry cost.

## Limits

- Small sample. 79 sessions with tool calls is enough to see a spread, not to state a rate for
  agent sessions in general.
- One user, one repository, one machine, one operating system (Windows). Memory on Linux or
  macOS, where the runtime and shell differ, may look different.
- The workload is training and data preparation. Sessions that are mostly Python and
  filesystem work are not typical of every codebase.
- Mixed memory metrics, described above, and a regex shell classifier.
- The peak and baseline quantiles are nearest-rank over 79 values, so the top quantile is the
  maximum. Read it as the largest value seen, not an estimate of a tail.
- Samples are not perfectly even in time, so the largest observed change rate in the data (35,347.4
  MB/s) is a sampling gap artifact, not a real allocation speed. It is not used above.
- The runs were read after the fact and the analysis is descriptive. It does not test whether
  Cordon's limits would have changed anything.

## Figures

- [Tool calls by tool type](figures/tool_calls.svg)
- [Runs by peak memory](figures/peak_memory.svg)

## Reproduce

Point `--runs` at a directory of Cordon run directories (or set `CORDON_CASE_STUDY_RUNS`):

    python scripts/case_study_stats.py --runs <runs dir>
    python scripts/case_study_stats.py --check --runs <runs dir>

The Parentheses runs are private, so the raw data is not in this repository. `--check` exits
successfully without comparing when the runs directory is absent.
