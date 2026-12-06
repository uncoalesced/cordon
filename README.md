<p align="center">
  <img src="assets/banner.svg" alt="Cordon: per-tool-call resource tracking and limits for AI coding agents" width="720">
</p>


<p align="center">
  <a href="https://github.com/uncoalesced/cordon/actions/workflows/ci.yml"><img src="https://github.com/uncoalesced/cordon/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-f5c400?style=flat-square&labelColor=0d0d10" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-f5c400?style=flat-square&labelColor=0d0d10" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/measurement-linux%20%7C%20macOS%20%7C%20windows-f5c400?style=flat-square&labelColor=0d0d10" alt="Measurement: Linux, macOS, Windows">
  <img src="https://img.shields.io/badge/limits-linux%20cgroup%20v2%20%7C%20windows%20job%20objects%20%7C%20macOS%20advisory-9a5b00?style=flat-square&labelColor=0d0d10" alt="Limits: Linux cgroup v2, Windows Job Objects, macOS advisory">
  <a href="docs/stage1-design.md"><img src="https://img.shields.io/badge/grounded%20in-AgentCgroup%20%2F%20AgentSight-0d0d10?style=flat-square&labelColor=f5c400" alt="Grounded in AgentCgroup / AgentSight"></a>
</p>


Cordon measures the memory and CPU of every tool call your AI coding agent makes, and can put a
limit on a specific command. Your agent runs `pytest` and `git status` a hundred times a session.
To the OS they are both just "a subprocess of node". One wants 500 MB, the other wants 13 MB, and no
single limit on the whole agent fits both, so Cordon looks at each call on its own. It hooks into
Claude Code, Codex CLI, Gemini CLI, Cursor and Hermes (Aider too, more coarsely), records memory and
CPU for every call, and writes a report when the session ends. `cordon control run` puts a limit on
one command, sized from what the agent says the command is about to do.

It's grounded in two papers, [AgentCgroup](https://arxiv.org/abs/2602.09345) and
[AgentSight](https://arxiv.org/abs/2508.02736), and every report checks its numbers against them.
Everything stays on your machine. See [Privacy and data handling](#privacy-and-data-handling).

## Install in 60 seconds

```bash
pipx install git+https://github.com/uncoalesced/cordon
cordon install --client claude-code --scope user    # Claude Code, every repo
cordon doctor                                       # is it actually working?
```

Use your agent the way you normally do. After a session:

```bash
cordon report --last
```

Other agents: `cordon install --client all --dry-run` shows what would be written for every client
it finds on your PATH, and `cordon install --client all` writes it. Without `--scope user`, the
install goes into the current repo. Per-agent steps are under [Setting up each agent](#setting-up-each-agent).

`pipx` puts one `cordon` on your PATH and sidesteps the "externally-managed-environment" error
Debian, Ubuntu and Homebrew Python throw at a plain `pip install`. Working on Cordon itself: see
[CONTRIBUTING.md](CONTRIBUTING.md).

Runs go to the repo's `runs/` for a project-scope install, and to your data dir for `pipx` or
`--scope user`: `~/.local/share/cordon/runs` on Linux (respects `XDG_DATA_HOME`),
`~/Library/Application Support/cordon/runs` on macOS, `%LOCALAPPDATA%\cordon\runs` on Windows.

Cordon is not on PyPI yet. See [docs/listings.md](docs/listings.md) for what is and is not published.

## What you get

A `report.md` per session. A complete, synthetic one is in
[docs/examples/sample-run](docs/examples/sample-run), with the raw files it was built from.

The table you'll look at first is *Heaviest tool calls*. Here's the top of a real one from a
model-training repo. These sessions were recorded before per-process tracking existed, so they
use the fallback: how far the whole tree rose above where it sat just before the call.

| Added (MB) | Measured as | Duration (s) | Tool | Command |
|---|---|---|---|---|
| 1834 | rise over 615 MB | 10.6 | Bash | `python -u train.py --preset parentheses-0.9-300k...` |
| 1684 | rise over 1431 MB | 12.3 | Bash | `python scripts/mqar_eval.py --parity-check` |
| 1528 | rise over 1385 MB | 20.2 | Bash | `python -m model.backbone; python -m model.selective...` |

New sessions say `own N proc(s)` there instead, and that's the number to trust.

"Added" means memory from the processes that call started, and nothing else. Claude Code itself
sits around 1.5 GB while it works, so a naive "peak memory during the call" makes a `sed -n 1,50p`
look like it ate 2 GB. Cordon records every process born during the session and charges each call
only for its own: the shell, the `python train.py`, the `rg` behind a Grep. A Read or Edit runs
inside the agent and starts nothing, so it costs 0, which is the honest answer.

Below that you get per-tool and per-command-category breakdowns, retry loops (the same failing
command three or more times in a row), how much of the session was tool time versus thinking time,
a "where the rest went" section for hooks and background work no call owns, and a comparison against
the papers' numbers.

`cordon status` lists every recorded session with its duration, tool call count, peak memory,
whether it has a report, and whether its sampler is still running. `cordon status --clean` stops
samplers whose agent has gone away.

## Limits, per OS

Installing the hooks doesn't limit anything. They only measure. Limits are opt-in, one command at
a time:

```bash
cordon control probe                                  # what can this machine enforce?
cordon control run --hint memory:high -- pytest tests/
```

What you get depends on the machine. `probe` actually creates and removes a test cgroup before it
claims anything, so it won't tell you a backend works when it doesn't.

| Host | Backend | What it does |
|---|---|---|
| Linux, normal user, systemd | `cgroup2`, under your own `user@UID.service` | real `memory.high` throttling and `cpu.weight`, kernel stall time (PSI) |
| Linux, root or writable cgroupfs | `cgroup2`, at the mount root | the same |
| Linux, only `systemctl --user` works | `systemd-run --user --scope` | the same limits, applied by systemd |
| Linux without usable cgroups (WSL1, proot, locked-down containers) | `advisory` | `nice` for CPU, a memory watchdog that warns |
| macOS | `advisory` | `nice`, plus `taskpolicy -b` for low-priority work, and a memory watchdog |
| Windows | `jobobject`, one Job Object per command | CPU weight and priority enforced; the whole tree's memory counted by the kernel and watched; `--hard` caps it |

Verification status: the Windows row was exercised on a real Windows 11 machine and by the Windows
CI test job. The Linux and macOS rows were developed on Windows against fakes; their real-kernel
check is the `Linux enforcement e2e` and `macOS advisory e2e` CI jobs.

Windows can't throttle memory the way `memory.high` does: a job can only refuse allocations. So by
default a Windows job *watches* memory (kernel-accounted peak, time over the limit, the same agent
note) and lets the command finish. `cordon control run --hard ...` sets a real cap instead:
allocations past the limit fail and most programs exit with an out-of-memory error. The command
starts suspended and joins its job before it runs, so nothing it spawns escapes. `cpu:low` runs at
idle priority.

Hints set the size. `AGENT_RESOURCE_HINT=memory:high` (or `--hint`) picks a tier:

| Tier | Share of RAM | On 16 GB | `cpu.weight` |
|---|---|---|---|
| `low` | 2.5% | 410 MB | 25 |
| `medium` (default) | 10% | 1.6 GB | 100 |
| `high` | 35% | 5.7 GB | 400 |
| `max` | unlimited | n/a | 1000 |

Cordon only ever sets `memory.high`, never `memory.max`. Going over throttles the command, it
doesn't kill it, because an OOM kill throws away whatever the agent had built up. When a limit
actually bites (memory stall above 200 ms or 5% of the call's runtime, whichever is bigger), the
agent gets a note on stderr:

> `[cordon]` This tool call was resource-limited. It peaked at 1842.0 MB against a memory:medium
> limit of 1638.4 MB. It stalled 1.50s (54% of its 2.8s runtime) waiting on memory. Consider
> narrowing the scope of this command. If it genuinely needs more, set
> `AGENT_RESOURCE_HINT=memory:high` before retrying.

From the third warning on the same command, the note also says that retrying it unchanged
probably won't help.

On macOS and cgroup-less Linux there's no kernel throttle to lean on, so the watchdog can only
tell you the command spent N seconds over its limit. The JSON labels that number
`stall_source: watchdog`, so it never gets mistaken for real stall time. I'd rather be clear that
this is soft than pretend it's a hard limit.

What's still missing on Linux: the throttle decision happens in a userspace loop measured in tens
of milliseconds, against bursts that last a second or two. Moving it into the kernel needs
`sched_ext` (Linux 6.12+) for CPU and the `memcg_bpf_ops` patch series for memory, which isn't
upstream. `probe` reports both, and neither is faked. I also left out an automatic freeze loop on
purpose. A userspace loop that watches pressure and decides when to freeze is just a slower
`oomd`.

## Setting up each agent

All five agents shipped a hook system, and all five are basically the same idea with different
names: a matcher, a command, JSON on stdin. `cordon hook` speaks all of them. `cordon install
--client <name>` is the short form; `cordon install-hooks --agent <name>` is the same install with
`--write` to actually write it (without `--write` it previews the merged settings file).

Only Claude Code has been run live against these installs. For the rest, the tests check the files
Cordon writes, not that the agent then fires the hooks. Check that yours does, with `cordon doctor`
and a short session, before trusting the numbers.

**Claude Code**

```bash
cordon install-hooks --target path/to/repo --write   # one repo
cordon install-hooks --scope user --write            # every repo (~/.claude/settings.json)
```

**Codex CLI**

```bash
cordon install-hooks --target path/to/repo --agent codex --write
```

This writes `.codex/hooks.json` and sets `hooks = true` under `[features]` in
`.codex/config.toml`, replacing the old `codex_hooks` alias if it's there. Current Codex has hooks
on by default; versions that predate the `hooks` key only read `codex_hooks`. Run `/hooks` inside
Codex once to trust it.

**Hermes Agent** (unverified: not run against a live Hermes)

```bash
cordon install-hooks --agent hermes --write
```

Hermes only reads `~/.hermes/config.yaml` (or `CORDON_HERMES_HOME`), so there's no `--target`.
Run `hermes hooks` once to trust the hook, unless you've set `hooks_auto_accept: true`.

**Cursor** (unverified: not run against a live Cursor)

If you've installed the Claude Code hooks, Cursor can reuse them: turn on *Settings > Rules,
Skills, Subagents > Include third-party Plugins, Skills, and other configs*. Otherwise:

```bash
cordon install-hooks --target path/to/repo --agent cursor --write
```

**Gemini CLI**

```bash
cordon install-hooks --target path/to/repo --agent gemini --write
```

Hooks are on by default from v0.26.0. Since 18 June 2026, Gemini CLI only works with paid API
keys or Code Assist Standard/Enterprise licenses, and other users were moved to Antigravity CLI
(`agy`), so check which one you actually have.

**Aider, or anything without hooks**

```bash
cordon wrap -- aider --message "fix the failing test"
```

Cordon starts the agent itself and samples it for the whole run. You get one session-level
record instead of a per-call breakdown, and `reduce` will say `n_toolcalls: 0`. That's expected.

On Linux and macOS, `--scope user` single-quotes the hook command for `sh -c`, so install paths
with spaces or a `$` in them work.

## MCP server and Claude Code plugin

`cordon mcp` is a read-only MCP server over stdio. It lets an agent ask about its own recorded
sessions. Tools: `list_sessions`, `session_summary`, `top_calls` (by `cpu`, `memory` or `wall`)
and `query`, which runs one `SELECT` over a read-only SQLite export of the runs. Every tool has an
output schema, so Code Mode snippets can chain them. Command text comes back redacted.

```bash
claude mcp add cordon -- cordon mcp
```

Or in an `mcp.json` / `.mcp.json`:

```json
{ "mcpServers": { "cordon": { "command": "cordon", "args": ["mcp"] } } }
```

It reads the same run root as `cordon report`. Pass `--runs <dir>` or set `CORDON_RUN_ROOT` to
point it somewhere else.

`cordon install --client all` also covers OpenCode and VS Code, which get the MCP server only
(`opencode.json`, `.vscode/mcp.json`); Cordon does not record hooks there yet, and those two config
shapes are unverified against the live clients.

In Claude Code, the plugin adds the skill, the MCP server and `/cordon:report`:

```
/plugin marketplace add uncoalesced/cordon
/plugin install cordon --marketplace uncoalesced/cordon
```

The plugin passes `claude plugin validate .`, but adding it from the marketplace in a live session
has not been run. It needs `cordon` on your PATH (the `pipx` install above) and does not install
hooks by itself: run `cordon install --client claude-code` once.

<!-- mcp-name: io.github.uncoalesced/cordon -->

## Case study and paper

- [Case study](docs/case-study/README.md): Cordon on a private model-training and data workflow,
  138 recorded sessions. Every number in it is regenerated from the run directories.
- [Paper 1](docs/paper1/paper.md): the empirical per-tool-call resource profile behind it.
- [Sample run](docs/examples/sample-run): one pseudonymized session, as Cordon writes it.

## Privacy and data handling

- **Nothing leaves your machine.** Cordon makes no network requests to anything but its own
  loopback daemon, and has no telemetry, account or cloud service.
- **What is recorded**, per session, under the run directory: tool names, one line of each call's
  input (the command, file path, search pattern or URL, or the `prompt` field of a call that has
  one, cut at 2000 characters; for a Code Mode REPL call only the description, size and hash,
  never the code), working directories, timestamps and durations, whether the call succeeded,
  and memory and CPU samples of the agent's process tree with the command lines of processes born
  during the session. It does not record your conversation, model output, file contents or tool
  results.
- **Redaction at write time.** Home folders become `~`, secrets (API keys, tokens, `password=` style
  values, credentials in URLs) become `<redacted>` and email addresses become `<email>` before
  anything is written (`cordon/redact.py`). The patterns are heuristics: a secret in an unusual
  shape can get through, so read a report before you share it.
- **Where it stays.** In the run root named above, as plain JSON, Markdown and JSONL files. Delete a
  session by deleting its folder. `CORDON_DISABLE=1` turns recording off.
- **Sharing.** Run directories are meant to be shareable for bug reports, but check them first. The
  repo's own fixtures and the sample run are pseudonymized.
- **Terms.** Cordon is MIT-licensed software provided as is, without warranty. See [LICENSE](LICENSE).

## Security

The default http transport sends events to `cordon serve`, a daemon on loopback (127.0.0.1) with
**no authentication**: any process on the machine, including other users', can post events to it and
write into your run directories. It is meant for single-user machines. On a shared multi-user host,
install with `--transport command`, which runs one short-lived process per event and opens no port:

```bash
cordon install-hooks --agent claude-code --transport command --write
```

To report a vulnerability, see [SECURITY.md](SECURITY.md). To contribute, see
[CONTRIBUTING.md](CONTRIBUTING.md).

## How it works

Each agent fires an event before and after every tool call. Cordon's hook writes a timestamped
marker and exits. It never measures anything itself: spawning a process inside the hook would land
right in the window being measured. Instead, the first hook of a session starts one background
sampler.

The sampler walks up from the hook to find the agent. It scores the ancestors, so
`node .../@anthropic-ai/claude-code/cli.js` beats a random `node` MCP server sitting in between.
It never climbs as far as init or launchd. If the guess is wrong, `CORDON_AGENT_PID` overrides it.
Every 250 ms it reads memory and CPU for the agent's whole process tree, plus per-process numbers
for anything born during the session. The interval is short because the bursts worth catching
last a second or two. Between calls is data too: the agent's resting memory and the split
between thinking time and tool time both come from sampling between calls.

Memory gets measured three ways. There's RSS summed over the tree. There's a "unique" figure that
doesn't double-count shared pages, refreshed once a second: PSS from `/proc/<pid>/smaps_rollup` on
Linux, unique set size on macOS, private bytes on Windows. And on Linux, when the agent already
has a cgroup to itself, the kernel's own `memory.current`.

When a session ends (or a turn ends, for Claude Code's `Stop`), a detached `cordon finalize`
pairs the markers into calls, slices the samples per call, and writes `report.md`. The sampler
stops on session end, when the agent exits, or after `CORDON_IDLE_STOP_S` (default 1800) seconds
with no new markers, so a crashed agent doesn't leave one running forever.

A few decisions worth knowing about:

- Pairing uses the agent's tool-call ID when there is one. When there isn't, it falls back to
  session + tool + input, matched last-in-first-out. Two identical concurrent calls get counted
  as unpaired rather than guessed at.
- Baseline memory is the 10th percentile of the session's samples. A median would let a session
  full of heavy calls drag its own baseline up.
- A retry loop is three or more identical calls in a row, which is the paper's definition. It
  misses `pytest`, Edit, `pytest`, Edit. `retry_profile(ignore_tools=...)` relaxes it.
- When two calls overlap, a new process goes to whichever started most recently, and both calls
  get marked *shared* in the report.

Under the default http transport, events go to `cordon serve`, the loopback daemon described under
[Security](#security).

Every hook exits 0 no matter what goes wrong inside it. Failures go to `runs/<id>/cordon.log`,
`sampler.stderr` or `finalize.stderr`. A broken measurement must never break the agent.

The cost: one sampler tick took a median 6.82 ms against a live 10-11 process Claude Code tree on
my machine, about 2.7% of one core. Each hook call adds about 0.2 s to its tool call on Windows,
which is mostly Python starting up. Measure it yourself before trusting a big batch, and set
`CORDON_DISABLE=1` when you're not looking at the data.

## The lower-level commands

```bash
cordon report --session <id>     # a specific session
cordon report --all              # one report across every session
cordon reduce --run-dir runs/<id>
cordon analyze --runs runs --out findings.md   # --json for raw numbers
cordon control contend --out contention.md     # guarded vs unguarded under CPU contention
```

## Layout

```
assets/             logo, banner, social preview (see docs/design-language.md)
cordon/mcp.py       `cordon mcp`: stdio MCP server over recorded runs
cordon/host.py      the one place Linux, macOS and Windows differ: paths, quoting, detaching, data dirs
cordon/wrapper/     hooks, sampler, reducer, daemon, finalize/report/status, doctor, agent registry, wrap
cordon/analysis/    the analysis passes and the report
cordon/control/     probe, hints, cgroup / systemd-run / advisory / Job Object backends, guarded runner
rust/               cordon-hook and cordon-sampler, compiled into the wheel when cargo is available
scripts/            e2e_control.py, the real-kernel limit check CI runs on Linux and macOS, and other tools
docs/               design notes, case study, paper, sample run
tests/              pytest suite and golden runs
```

## License

MIT. See [LICENSE](LICENSE).
