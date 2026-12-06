<!-- Engineered by uncoalesced -->

# Code Mode versus classic tool calling: what changes in a coding agent's calls and resource use

Status: skeleton. The protocol in [protocol.md](protocol.md) is fixed; no data has been collected.

## Abstract

A coding agent can call tools one at a time, one per model turn, or it can write one program that
calls several tools and run it as a single step. We study the second mode, Code Mode in Claude
Code, against classic tool calling, using Cordon to record each call and the process tree under
it. We state five hypotheses in advance: Code Mode reduces top-level calls and active time,
leaves hook overhead and tool CPU-seconds unchanged, and raises peak memory. We describe a paired,
alternating design in which each task prompt runs once in each mode, and the decision rules that
would falsify each hypothesis. Data collection has not started, so this version reports no result.

## 1 Introduction

In classic tool calling the model emits one call, waits for the result, and emits the next. Each
call is a model round trip. Code Mode replaces a run of such calls with one `REPL` call: the model
writes code, the code calls other tools, and several calls can run at once. The promise is fewer
round trips. The open question for a recorder is what that does to the machine: whether the work
is the same, whether it is faster, and whether running calls in parallel raises memory.

Cordon records both shapes. It stores the REPL as a parent span and the calls its code made as
children, so a step can be read as one unit and its calls as separate rows. This paper uses that
record to compare the two modes under a controlled task.

Contributions planned for this paper:

- A pre-registered protocol with five hypotheses and explicit falsification rules.
- A paired comparison of top-level calls, hook overhead, tool CPU-seconds, peak memory and active
  time between Code Mode on and off, on one task class.
- A statement of what the comparison cannot show.

## 2 Background

**Paper 1.** [../paper1/paper.md](../paper1/paper.md) describes the recorder: hooks write
markers, a detached sampler reads the agent's process tree every quarter second, and a reducer
joins them into per-call records with subtree attribution. This paper reuses that method and its
analysis code.

**Agent interfaces.** SWE-agent [2] showed that the interface between a model and the computer
changes how well the agent performs. Code Mode changes that interface: it adds a programmable
layer over the same tools. Prior work in this area measures success rather than the cost of a run
on the machine [1][2]; resource-focused work such as AgentCgroup [3] studies containerized
benchmark tasks and does not compare call interfaces.

**What Code Mode is in Cordon's record.** Per `gates/L2-code-mode.md`: a `REPL` call runs code
that calls other tools, up to 10 at once; inner calls fire their own hooks with their real tool
names; the REPL itself starts no process; its code is stored only as a length and a hash. These
facts come from reading the Claude Code binary and a payload fixture, not from a live capture
(gate L2, G7). The protocol includes a pilot step that checks them live.

**The Cordon MCP server.** `cordon mcp` serves four read-only tools, `list_sessions`,
`session_summary`, `top_calls` and `query`, each with an output schema so a Code Mode program can
chain them (gate L5). The task class in this study is built on it.

## 3 Method

The full method is in [protocol.md](protocol.md). In summary:

- **Design.** Paired and alternating. Each task prompt is run once with Code Mode on and once off,
  with counterbalanced order, in a fresh clone with the same agent, Cordon version, model setting,
  tool allow-list and machine. At least 12 prompts, so 24 sessions.
- **Task class.** Fixed questions about a fixed fixture run root, answered through the Cordon MCP
  server in both conditions.
- **Metrics.** Top-level calls (calls with no parent), hook overhead and its share of active time,
  tool CPU-seconds, peak memory, active time, and tokens where the agent reports them.
- **Analysis.** Per-prompt paired differences, an exact sign test, a bootstrap interval for the
  median difference, Holm correction across five hypotheses, intention to treat as primary.
- **Privacy.** Raw runs stay private. Only counts, quantiles and intervals are published.

## 4 Results

Data has not been collected. No number in this section exists yet, and none is estimated here.
The tables below are empty shells that the study will fill from the run files, in the form the
protocol fixes.

Pairs enrolled and kept.

| Item | Count |
|---|---|
| Prompts enrolled | |
| Pairs run | |
| Pairs excluded, by reason (protocol section 7) | |
| Complete pairs analysed | |
| Pairs where the on session made at least one REPL call | |

Paired difference, Code Mode on minus off, per metric.

| Metric | Median difference | Interquartile range | Pairs agreeing in direction | 95% interval (median relative difference) | Holm-adjusted p |
|---|---|---|---|---|---|
| Top-level calls (H1) | | | | | |
| Hook overhead, total (H2) | | | | | |
| Hook overhead, share of active time (H2) | | | | | |
| Active time (H3) | | | | | |
| Peak memory (H4) | | | | | |
| Tool CPU-seconds (H5) | | | | | |

Exploratory, no decision rule.

| Quantity | Median | Interquartile range | Note |
|---|---|---|---|
| Children per Code Mode step | | | On sessions with a REPL only |
| Maximum parallel children | | | On sessions with a REPL only |
| Tokens per session, on | | | Only if reported for every session |
| Tokens per session, off | | | Only if reported for every session |
| Answers scored correct, on | | | Count |
| Answers scored correct, off | | | Count |

Outcome per hypothesis (supported, falsified, or not supported by this data): to be filled after
the analysis, using the rules in protocol section 10.

## 5 Discussion

To be written after the results. Questions the discussion will have to answer, whatever the data
show:

- Whether fewer top-level calls reflect fewer model round trips, given that Cordon records none.
- Whether the memory difference comes from parallel children or from the agent itself.
- Whether any difference in active time survives the per-protocol analysis, where the agent
  actually used the REPL.
- What the findings mean for per-call limits when one step holds many calls.

## 6 Limitations

Stated now, because they follow from the design and not from the results.

- One task class, one agent, one agent version, one machine, one operating system, and a small
  number of prompts. Results will describe that case.
- The task class is query-heavy on a small fixture, so CPU and memory are dominated by the agent
  and tell us little about heavy shell work.
- Top-level call count is a proxy for model round trips. Cordon records no turns.
- Code Mode behaviour in Cordon is currently derived from the binary and a fixture, not a live
  capture; the pilot checks it.
- Hook overhead is recorded on start hooks only and is a lower bound.
- Tool CPU-seconds exclude the agent's own CPU.
- The person running the sessions knows the condition; blinding is not possible.
- The effect margins (10% and 20%) are our choices, not derived from earlier data.
- Model output varies between runs of the same prompt; with 12 or more pairs this is averaged
  over, not removed.
- Raw runs cannot be released, so the study cannot be re-run on the same data by others. The
  protocol, the analysis code and the aggregate numbers will be published.

## 7 Conclusion

To be written after the results. As of this version the study has a fixed protocol and no data.

## References

[1] C. E. Jimenez, J. Yang, A. Wettig, S. Yao, K. Pei, O. Press, K. Narasimhan. "SWE-bench: Can Language Models Resolve Real-World GitHub Issues?" ICLR 2024. arXiv:2310.06770. https://arxiv.org/abs/2310.06770

[2] J. Yang, C. E. Jimenez, A. Wettig, K. Lieret, S. Yao, K. Narasimhan, O. Press. "SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering." 2024. arXiv:2405.15793. https://arxiv.org/abs/2405.15793

[3] Y. Zheng, J. Fan, Q. Fu, Y. Yang, W. Zhang, A. Quinn. "AgentCgroup: Understanding and Controlling OS Resources of AI Agents." 2026. arXiv:2602.09345. https://arxiv.org/abs/2602.09345
