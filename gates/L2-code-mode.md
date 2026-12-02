# L2 gates: Code Mode measurement (branch feat/v2-code-mode)

Leaf L2 of the v2 plan. Claude Code's Code Mode replaces separate tool calls with one `REPL` call. That
call runs code the model wrote, and the code calls other tools, often in parallel. Cordon now records
the REPL as a parent span and the calls its code made as children. The report gets a "Code Mode steps"
section. Runs without REPL calls report exactly as before.

All evidence: 2026-12-02, Windows 11, Python 3.11, Claude Code 2.1.327, base 425cbd6.

## G1 What Code Mode hook payloads contain (primary source: the Claude Code 2.1.327 binary)
CHECK: `python scripts/binary_grep.py %USERPROFILE%\.local\bin\claude.exe "<term>" [before after limit]`
for each quoted term below. The term `inner-start id=${V}` hits @354039736. The source is the minified
JS bundle inside the binary. Nothing here was observed live: inner-call hooks and `$`-as-Bash are read
from code, not seen in a capture (G7).
EVIDENCE:
- Tool names: `var No="REPL",G9="Eval"`, `function Ha(o){return o===No||o===G9}`. REPL input schema:
  `{code: "JavaScript code to execute...", description?: string, timeout?: number}`.
- Hook input schema for `PreToolUse`: `{hook_event_name, tool_name, tool_input, tool_use_id, mcp_server?}`.
  `PostToolUse` adds `tool_response` and `duration_ms`. The common base adds session_id, cwd and so on.
  There is **no parent/REPL id field** (`kye()` only adds `mcp_server`).
- Inner calls: `let V=y?.toolUseID??\`${zzt}${za()}\`` with `var zzt="repl_"`, so each call from REPL code
  has its own `tool_use_id` = `repl_<id>`. With matching hooks configured (`mr(e,n)`), the call goes
  through the hooked-run path (`ja({tool,toolUseID:V,...})`, `isHookedRun:!0`). Strings on that path
  include "Blocked by PreToolUse hook", "A tool call from code is refused when a PreToolUse hook that
  matches it doesn't finish", and in `$`'s result builder "rewritten by a PostToolUse hook". So inner
  calls fire their own PreToolUse/PostToolUse with their real tool_name (Bash, Read, ...).
- Parallelism: `callSlots: Eo(Math.min(CLAUDE_CODE_MAX_TOOL_USE_CONCURRENCY??10,10))`, up to 10 inner
  calls at once. There is an async REPL mode ("The eval already runs in the background", "late output
  from eval #N (settled earlier)"), so inner calls can run after the REPL's own PostToolUse.
- The REPL runs in an in-process VM context (`VMContextPoisonedError`, "REPL sandbox"). The REPL call
  itself starts no process.

## G2 Hook stores code length + sha256 prefix, never the code
CHECK: `.venv\Scripts\python.exe -m pytest -q tests/test_code_mode.py -k "code_length or without_description or inner_calls_keep"`
EXPECT: pass for REPL and Eval on PreToolUse, PostToolUse and PostToolUseFailure
EVIDENCE: 8 passed. Before this change, `summarize_command` fell back to `json.dumps(tool_input)`,
which put the whole code text into `command` on every REPL marker. The fix is in `summarize_command`
(cordon/wrapper/schema.py). Both the command hook and the daemon's `build_marker` call it, so the
http, command and Rust (via daemon) transports are all covered. The format is
`<description[:200]> [code N chars, sha256 <12 hex>]`. **description is kept**: it is the model's
own 5-10 word summary of the script, comparable to the Bash `command` Cordon already stores.
`call_key` is the tool_use_id, else a sha1 of the input (a hash, not content).

## G3 Reducer: parent spans, linking, no double counting
CHECK: `.venv\Scripts\python.exe -m pytest -q tests/test_code_mode.py`
EXPECT: all pass
EVIDENCE: `22 passed`. Design (cordon/wrapper/reduce.py `link_code_mode`, `code_mode_steps`):
- A `repl_*` call is a child of the latest REPL that started before it. This holds even after that
  REPL returned (async REPL). A call with no tool_use_id (16-hex hashed key) is a child only if it
  starts inside a REPL window. Any other id (`toolu_*`) is a top-level call made alongside the REPL and
  is never adopted (test `top_level_calls_beside_a_repl`). Children get `parent_call` in toolcalls.jsonl.
- Envelope = REPL start to max(REPL end, last child end). Own time = envelope minus the **union** of
  child windows, floored at 0.
- Per-process attribution is unchanged: each process has one owner. The REPL has no fingerprint, so in
  positive mode it owns nothing and the children own their shells. Step memory and CPU are summed per
  sample over the REPL's and the children's owned pids, each counted once. Sequential children give a
  300 MB peak and parallel ones give 600 MB in the tests. Without per-process data, the step uses the
  tree's rise over the REPL's pre-call level.
- A REPL row's whole-tree delta contains its children's rise, so `added_mb/added_cpu` charge a REPL 0 in
  delta mode. REPL rows stay out of the tool-time share denominator (the report shows "holds its
  calls"). Parent-child overlaps are no longer counted as `concurrent_calls`; overlaps between children
  still are.
- Tests cover: sequential children, overlapping parallel children, a REPL with no children, a child
  that outlives the REPL plus a later async child, a top-level call next to a REPL, two REPLs, delta
  mode, summary/toolcalls keys present only with REPL calls, and the payload fixture end to end
  (tests/fixtures/l2_code_mode_payloads.jsonl).

## G4 `$` shell helper fingerprint
CHECK: binary search as in G1; `pytest -q tests/test_code_mode.py -k sequential_children`
EVIDENCE: the `$` result is built from the shell tool's result (`persistedOutputSize`, spill file,
"[retried outside the sandbox]", "Command failed with exit code", "rewritten by a PostToolUse hook").
The async REPL guards `run_in_background` for `Re`/`ht`, which resolve to `"Bash"`/`"PowerShell"`. So
`$` runs as an inner Bash (or PowerShell) tool call: it fires hooks as tool_name Bash with a `repl_`
id, and its process is that tool's own shell (shell-snapshot / launcher). The existing `Bash` and
`PowerShell` fingerprints already match, so **no new fingerprint was added**. In the test, a snapshot
shell born in a `repl_` Bash child is charged to that child (300 MB) and not to the REPL (0 procs).
ABANDON (live command line): the exact command line of a `$` shell could not be captured, because the
live run could not authenticate (G7). The claim rests on the binary, not on an observed process.

## G5 Report: "Code Mode steps" (only when REPL calls exist)
CHECK: `pytest -q tests/test_code_mode.py -k report_has_a_code_mode_section`
EVIDENCE (two parallel Bash children at 300 MB plus a Read, 10 s REPL):

| Step | Children | Max parallel | Envelope (s) | Own (s) | Added (MB) | Added CPU | CPU (s) | Tools |
|---|---|---|---|---|---|---|---|---|
| `Read the log [code 99 chars, sha256 0123456789ab]` | 3 | 3 | 10.0 | 5.0 | 600 | 37% | 3.7 | Bash 2, Read 1 |

## G6 Runs without REPL calls are byte-identical
CHECK: `pytest -q tests/test_code_mode.py -k byte_identically`. The baseline
`tests/fixtures/l2_claude_run_report_baseline.md` was rendered by base 425cbd6 and committed alone in
db6fdcb, before any code change, with a frozen clock.
EVIDENCE: pass. Real runs (`scripts/reduce_compare.py`): this copies each run's
markers/procs/samples/hooks.json from `E:\Parentheses\cordon\runs` (read-only) into a temp dir,
re-reduces it, and renders with a frozen clock:
```
git archive 425cbd6 cordon -o base.tar; tar -xf base.tar -C base425
cd base425; python <worktree>\scripts\reduce_compare.py old E:\Parentheses\cordon\runs <ids>   # base code (cwd import)
cd <worktree>; python scripts\reduce_compare.py new E:\Parentheses\cordon\runs <ids>           # this branch
Get-FileHash old\* vs new\*
```
Run ids fdd462bf-f5a4-4a30-b2f4-aae40410507a, 25ceb470-2c80-48fb-a01b-c1e0b6f654b1 and
b16b9a14-6359-40e1-9b84-e514f16cb18b: `True` for every report.md, summary.json and toolcalls.jsonl
(9/9 identical). The base tree has no `CODE_MODE` symbol, so the old side really ran the old code. No
Parentheses run contains a REPL call (grep `"tool_type": "(REPL|Eval)"|repl_` over markers: 0). The
baseline was rendered on Windows only. hookconfig.py and reduce.py have no `sys.platform`/`os.name`
branch, and the fixture's labels come from fixed strings, so the CI ubuntu/macOS jobs should match too.
That is unverified until CI runs.

## G7 Live verification with CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1
ABANDON: `claude -p` could not authenticate from this agent's shell. Tried: (1) the inherited env, which
returned `"result":"Not logged in · Please run /login"`. This session's auth comes from its desktop
host, which a child `claude -p` cannot use. (2) With CLAUDE*/ANTHROPIC* env removed, which returned
`Login expired · Run /login to sign in again`. Signing in is the user's action. Fallback: the
binary-derived payload fixture (G1, G3). Scratch repo with Cordon hooks (command transport, this
worktree's code) plus a raw-payload dump hook:
`%TEMP%\claude\d7893cec4246344d\1876cb4c-e6f4-4559-9a5e-53b5d709d7a0\scratchpad\cm1`. To rerun after `/login`:
```
$env:PYTHONPATH="<worktree>"; $env:CORDON_RUN_ROOT="<scratchpad>\runs"; $env:CLAUDE_CODE_EXPERIMENTAL_CODE_MODE="1"
cd <scratchpad>\cm1; claude -p "Use your REPL tool once: in a single REPL call, run 'git log --oneline' and 'git status --short' through the shell helper, and read one.txt and two.txt, in parallel where you can. Then reply with one line summarising. Do not edit files." --allowedTools "REPL,Bash,Read,Glob,Grep" --max-turns 6
cordon reduce --run-dir <scratchpad>\runs\<session>; cordon report ...
```
Raw payloads land in `<scratchpad>\payloads1.jsonl`. They would confirm G1's `repl_` ids and G4's shell
command line.

## G8 Full suite, lint, format
CHECK: `.venv\Scripts\python.exe -m pytest -q`; `ruff check .`; `ruff format --check .`
EVIDENCE: `615 passed, 5 skipped`, coverage 91%; `All checks passed!`; `78 files already formatted`.
`test_doctor_*` passed here; GATES.md notes they can fail locally when cordon.exe is missing.

## Known limits
- A pid recycled between two calls of one step keeps only one birth time in the step's union (code comment).
- `hook.main` logs the first 500 chars of stdin when the payload **is not valid JSON**. A malformed REPL
  payload could put code text in cordon.log. Valid payloads never reach a log with their input
  (the daemon logs no bodies).
- The Code Mode steps table shows the 25 heaviest steps by CPU, then "N more step(s) not shown".
- Inner calls whose PostToolUse never fires would show as unpaired starts. Per G1 they do fire.
