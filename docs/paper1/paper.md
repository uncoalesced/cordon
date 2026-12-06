<!-- Engineered by uncoalesced -->

# Where an AI coding agent spends memory and time: a per-tool-call profile from one real workload

## Abstract

AI coding agents run many short subprocesses on a developer's machine, and the operating system sees them all as children of one large process. Whole-process numbers hide which tool call needed what. We describe Cordon, a recorder that writes lifecycle markers from agent hooks, samples the agent's process tree from a detached sampler, and joins the two afterwards to give memory and CPU per tool call. We then report a case study on one user's sessions in a training and data workflow repository, on one Windows machine: 138 session directories were loaded, 79 of them with tool calls, holding 10,375 tool calls and 2,587,392 samples over 98.3 hours of active time. Shell tools dominate: Bash made 3,499 calls and PowerShell 884, and PowerShell alone took 47.7% of working tool time. The median session peaked at 2,815.3 MB against a median baseline of 591.6 MB, and the median peak was 6.1 times the baseline. Memory bursts nearly always occurred in sessions with tool calls (78 of 79), yet on average only 38.0% of burst samples fell inside a tool call window. The study is descriptive, covers one user and one workload, and mixes two memory metrics. It supports the case for per-call recording; it does not estimate how agents behave in general.

## 1 Introduction

A coding agent such as Claude Code, Codex CLI or Gemini CLI works by calling tools: it runs a shell command, reads a file, edits a file, queries a server. Most of those calls are cheap. Some are not: a test suite or a training script can use gigabytes of memory for seconds. To the operating system both kinds of call are subprocesses of one agent, so a limit or a measurement applied to the agent as a whole cannot tell them apart.

This paper asks a narrow, empirical question: what does the resource profile of a real agent session look like when it is measured per tool call and between tool calls? We built Cordon to answer it. Cordon records memory and CPU for the agent's whole process tree at a fixed interval, records tool-call boundaries from the agent's own hooks, and attributes memory and CPU to calls afterwards. The same recorder can later enforce limits, but this paper uses only its recording side.

The contributions are:

- A measurement method that keeps the sampler out of the measured window, attributes memory to the processes a call started rather than to the whole tree, and keeps the idle stream between calls as data.
- A descriptive profile of 79 non-empty sessions from one workload: which tools are called, where tool time goes, how large peak memory is, and how much of it appears inside tool calls.
- A plain statement of what this data cannot show. The sample is small and comes from one user, one machine and one operating system.

## 2 Background and related work

**Agent workloads and benchmarks.** SWE-bench [1] collects real GitHub issues and asks a language model to produce a patch that makes the repository's tests pass. SWE-agent [2] showed that the interface between the model and the computer, the commands and feedback it is given, changes how well the agent performs. Both papers measure whether the agent succeeds. Neither is about what a run costs the machine it runs on, which is the gap this work looks at.

**Resource use of agents.** The closest prior work is AgentCgroup [3]. It studies the operating system resource use of agent tasks run on a software engineering benchmark and reports that tool calls drive memory spikes and that resource demand is hard to predict, and it builds an eBPF-based controller on that observation. Cordon shares the question but differs in setting: AgentCgroup measures containerized benchmark tasks, while Cordon records an unmodified, natively installed agent during ordinary use, and our numbers are not comparable to theirs in absolute terms.

**Observability.** AgentSight [4] connects an agent's high-level intent, visible in its model traffic, to its low-level system actions using eBPF, and observes from outside the application. Cordon takes the same view that instrumentation should sit at a stable boundary outside the agent's internals. It uses the agent's hook interface for that boundary rather than kernel tracing, which costs precision and gains portability to Windows and macOS.

**Isolation and limits.** Linux control groups version two expose memory controls that Cordon's enforcement side uses: a throttling threshold, a hard limit that can invoke the out-of-memory killer, and a peak counter [5]. Lightweight virtual machines such as Firecracker [6] isolate untrusted workloads at the machine level. Both approaches set limits per container or per machine. Per-tool-call limits require knowing what each call costs, which is what this paper starts to measure.

## 3 Method

### Hooks and markers

Cordon registers a hook with the agent for the start and end of every tool call and for session start and end. A hook does one thing: it appends a timestamped marker to a per-session file and exits. It never measures anything. Spawning a sampler inside a pre-call hook would put process startup cost inside the call being measured, so the first hook of a session starts a single detached sampler that runs for the whole session instead. The sampler stops when the session ends, when the agent exits, or after a long idle period.

### Sampler

Every quarter of a second the sampler reads memory and CPU for the agent process and all its descendants, summed, and writes one sample. It also keeps per-process readings for processes born during the session. It uses the psutil library for process access. Processes that exit mid-sample are dropped from that sample and counted, not treated as errors. Samples between tool calls are kept, because the agent's resting footprint and the split between tool time and non-tool time can only be computed from them.

Tool calls shorter than one sampling tick can fall between samples. The reducer counts these as empty windows rather than reporting zero cost.

### Pairing and attribution

After the session, the reducer pairs start and end markers into calls. It uses the agent's tool-call identifier when the hook payload carries one. Otherwise it derives a key from session, tool name and tool input and pairs last in, first out. Identical concurrent calls are counted as unpaired instead of guessed.

Memory and CPU are attributed to a call in one of two ways.

- **Subtree attribution.** The call is charged only for the processes it started: for the shell tools, process trees of the right kind that were born inside its time window. Hooks, helper processes and servers that start at the same moments are never charged to it. Tools that run inside the agent, such as Read and Edit, start no process and are charged zero.
- **Delta attribution.** Older runs lack per-process data. For them a call is charged the amount by which the whole tree rose above its level just before the call. This overstates a call's own cost whenever the agent itself is busy.

Calls that overlap in time are marked, and their attribution is a best guess.

### Memory metrics

Cordon can record two memory quantities. The first is resident set size summed over the tree, which counts pages shared between processes more than once. The second is a unique figure that does not: proportional set size on Linux, unique set size on macOS, and private bytes on Windows. A session uses the unique figure when the sampler recorded it for every sample, and resident set size otherwise. This matters for reading the results: in this dataset 29 of the 79 non-empty sessions use the unique figure, so the memory results mix two quantities that are not equal.

### Derived quantities

- **Baseline** is the 10th percentile of a session's samples. A median would let a session full of heavy calls raise its own baseline.
- **Burst** is a sample more than 300 MB above the session baseline.
- **Tool time** is the union of call windows, so overlapping calls are not counted twice. Calls that wait on the person, such as questions and plan approvals, are excluded. Shares are of active time.
- **Active time** is wall-clock time minus long gaps with no hook event.
- **Retry group** is three or more strictly consecutive shell calls with an identical command.
- **Shell category** is assigned by a set of regular expressions applied to each segment of a command line. The categories are filesystem, python, version control, wait, test, install, build and other. These patterns were written by hand and have not been audited against labelled data.

### Redaction and privacy

Run directories contain command lines, so Cordon redacts them at write time: home folders become a short marker, and secret-looking values and credentials in URLs are replaced, and email addresses are replaced. The case-study script reads the run directories and keeps only counts, quantiles and fractions. No command text, path, task identifier or project name is copied into the published numbers. The raw runs are private and are not released.

## 4 Case study results

### Data

The workload is a private repository for model training and data preparation, worked on mostly by AI coding agents. All sessions were recorded on one Windows machine by one user. The analysis loads 138 run directories. Of these, 79 hold at least one tool call and 59 are empty sessions that started and closed without tool use; the empty ones are excluded from every figure below. The 79 sessions hold 10,375 tool calls and 2,587,392 samples, and 98.3 hours of active time, with a median of 0.7 hours per session. No run was flagged as degraded. The numbers come from `docs/case-study/numbers.json`, generated by a script that reuses the analysis code behind `cordon report`.

### Agents mostly run shell commands

Bash made 3,499 calls and PowerShell 884, against 1,312 edits and 1,267 reads. Tools served by MCP servers made 1,070 calls. By working tool time rather than count, PowerShell took 47.7%, Bash 26.5%, and MCP tools 18% summed over all servers. The first figure shows call counts by tool type: [tool calls by tool type](../case-study/figures/tool_calls.svg).

Within shell calls, the regular-expression classifier put 2,213 calls in filesystem commands, 1,458 in Python invocations, 316 in version control, 136 in waiting, and 124 in test runs. Filesystem commands carried 67.8% of shell time, Python 15.7% and waiting 9.4%. Because the classifier is unaudited, this split is approximate.

### Most active time is outside tool calls

The mean share of active time spent inside a tool call was 27.0% per session. The remainder is the model generating, and the person reading and deciding. A recorder that only watches tool calls sees a minority of a session.

### Peak memory is large and varies between sessions

The median session peaked at 2,815.3 MB. The middle half of sessions ran from 1,995.0 MB to 5,106.7 MB, and the largest session reached 11,858.7 MB. The baseline had a median of 591.6 MB, and the median ratio of peak to baseline was 6.1; at the 90th percentile it was 15.2. The mean ratio of peak to mean memory within a session was 3.89. A session's peak is therefore usually several times its resting level, so one end-of-session number or one whole-agent limit sizes badly for most of the session. The second figure shows the distribution of peaks: [runs by peak memory](../case-study/figures/peak_memory.svg). With 79 sessions, the highest quantile is the maximum and is not an estimate of a tail.

### Memory bursts overlap tool calls, but not only tool calls

78 of the 79 sessions had at least one burst. On average 38.0% of burst samples fell inside a tool call window. The remaining burst samples occurred while no call was open. This is why Cordon reports memory that no call is charged with, and it means a per-call limit would not have covered most of the burst samples in this data. We did not investigate what the agent process was doing during those samples.

### Attribution coverage and CPU

Subtree attribution was available for 9,869 calls. 506 fell back to the delta estimate. Total CPU charged to tool calls was 19,301.5 CPU-seconds.

### No retries found

The retry profile found no retry groups in this data: no group of three or more identical consecutive shell commands. The rule is strict, and it misses a failing test that alternates with an edit. This study therefore says nothing about the cost of retrying.

## 5 Discussion

**What enforcement could do.** The data supports the premise of per-call limits but does not test them. Peaks several times above baseline mean a single limit on the agent is either too tight for the heavy calls or too loose to catch anything. A limit chosen per call can differ by call type. Cordon's enforcement side applies a throttling threshold rather than a hard limit on Linux, so a call that exceeds it slows down instead of being killed and the agent keeps its work. On Windows, enforcement is weaker: a job object can refuse allocations but cannot throttle them. We did not run limits on this workload, so we cannot say how many calls would have been slowed or what the agent would have done about it.

**Bursts outside tool calls.** Since a majority of burst samples fell outside tool call windows, a harness that only guards tool calls leaves most burst samples unguarded in this data. Harness designers who want a memory guarantee need to account for the agent process itself, and for helper processes that the agent runs outside the tool interface.

**Implications for harness designers.**

- Report resource use per call. A harness that does so makes expensive calls visible to the model and the user.
- Distinguish a call's own processes from the agent's. Without that, a trivial call looks as expensive as the agent.
- Expose a resource hint in the tool interface only if the model can judge it. A coarse ordinal tier is easier for a model to choose than a number.
- Record between calls. Over most of active time no tool call is open.

## 6 Limitations and threats to validity

- **One user, one machine, one operating system, one workload.** Every session was recorded on one Windows machine by one person working in one training and data repository. The distributions describe that case. Linux and macOS have different runtimes and shells, and other codebases will call different tools.
- **Small sample.** 79 non-empty sessions are enough to show spread, not to state a rate for agent sessions in general. Quantiles are nearest-rank over 79 values.
- **Mixed memory metrics.** 29 of the 79 sessions use a unique-memory figure and the rest use summed resident set size. The two quantities differ, so the memory results combine incompatible values. We did not split the results by metric.
- **Unaudited shell categories.** The category split comes from regular expressions that were not checked against labelled commands. Misclassification could move counts and time shares between categories.
- **Retry rule is strict.** No retries were found, but the rule requires consecutive identical calls and would miss alternating patterns. The absence of retries is not evidence that retries are rare.
- **Sampling.** Tool calls shorter than one sampling interval can fall between samples. Samples are not perfectly evenly spaced in time, and the largest observed rate of memory change in the data (35,347.4 MB/s) is a sampling-gap artifact, not an allocation speed. We do not use it.
- **Attribution.** 506 calls used the older delta estimate, which overstates a call's own cost. Overlapping calls are attributed on a best-guess basis.
- **Descriptive, after the fact.** The runs were read after they were recorded. No limits were applied, so the study does not test whether enforcement would have changed any outcome.
- **Recorder effects.** The sampler and hooks add load to the machine they measure. We report that cost as measured in design notes, not re-measured for this dataset.
- **Private data.** The raw runs cannot be released, so the case study cannot be independently re-run. The statistics script and a reproducibility check are published, and a small example bundle of the recorder's output is included in the repository.

## 7 Conclusion

Measured per tool call, 79 real agent sessions in one workload spent most of their tool time in shell commands and most of their active time outside tool calls. Peak memory was several times the resting level, and most burst samples fell outside any open tool call. These results suggest that recording per call and between calls gives information that a whole-agent measurement hides. They do not establish how common these patterns are. Replication on other machines, operating systems and workloads, an audited shell classifier, and results split by memory metric are the obvious next steps.

## References

[1] C. E. Jimenez, J. Yang, A. Wettig, S. Yao, K. Pei, O. Press, K. Narasimhan. "SWE-bench: Can Language Models Resolve Real-World GitHub Issues?" ICLR 2024. arXiv:2310.06770. https://arxiv.org/abs/2310.06770

[2] J. Yang, C. E. Jimenez, A. Wettig, K. Lieret, S. Yao, K. Narasimhan, O. Press. "SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering." 2024. arXiv:2405.15793. https://arxiv.org/abs/2405.15793

[3] Y. Zheng, J. Fan, Q. Fu, Y. Yang, W. Zhang, A. Quinn. "AgentCgroup: Understanding and Controlling OS Resources of AI Agents." 2026. arXiv:2602.09345. https://arxiv.org/abs/2602.09345

[4] Y. Zheng, Y. Hu, T. Yu, A. Quinn. "AgentSight: System-Level Observability for AI Agents Using eBPF." 2025. arXiv:2508.02736. https://arxiv.org/abs/2508.02736

[5] The Linux kernel documentation. "Control Group v2." https://docs.kernel.org/admin-guide/cgroup-v2.html

[6] A. Agache, M. Brooker, A. Florescu, A. Iordache, A. Liguori, R. Neugebauer, P. Piwonka, D.-M. Popa. "Firecracker: Lightweight Virtualization for Serverless Applications." NSDI 2020. https://www.usenix.org/conference/nsdi20/presentation/agache
