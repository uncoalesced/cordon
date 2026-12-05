# L1 gates: golden runs, run-format version, write-time redaction (branch feat/v2-golden-runs)

Leaf L1 of the v2 plan. Real Parentheses runs are frozen, redacted, as `tests/golden/<case>/`; the
reducer's output on them is the parity oracle for every later swap. summary.json now carries
`schema_version`, and command text is redacted before it reaches a run dir.

All evidence: 2026-12-02, Windows 11, Python 3.14 (.venv), branched from origin/feat/v2-platforms 425cbd6.
Commands run from the repo root with `PYTHONPATH=.`.

## G1 redactor patterns, positive and negative
CHECK: `.venv\Scripts\python.exe -m pytest -q --no-cov tests/test_redact.py`
EXPECT: all pass
EVIDENCE: `44 passed in 0.48s`. `cordon/redact.py` (stdlib only):
- Home folders become `~`. Covers `C:\Users\<name>` (a name with spaces only when a separator
  follows it), `C:/Users`, `/c/Users`, `/mnt/c/Users`, `/home/<name>`, `/Users/<name>`, and this
  machine's literal `Path.home()` in both slash styles.
- Secrets become `<redacted>`. Covers `sk-...`, `ghp_/gho_/ghu_/ghs_/ghr_`, `github_pat_`,
  `AKIA/ASIA` keys, `xox?-` (Slack), `AIza...` (Google), `Bearer x`, `Authorization: <scheme> x`,
  `--token/--password x`, and KEY=VALUE or `"key": "value"` where the key ends in
  token/secret/password/passwd/api_key/access_key/private_key/client_secret. `$VAR` references
  are kept, and so are URL credentials (`scheme://<redacted>@host`).
- Email addresses become `<email>`. `git@host:` is kept.
- These are left alone: `C:\Program Files`, `C:\Users\Public`, `react@18.3.1`, `@types/node`,
  `--max_tokens=4096`, `--tokenizer=gpt2`, `rg 'password'`, `ssh user@localhost`, plain paths.
- Redaction is idempotent; there is a test for it.

## G2 redaction applied at write time
CHECK: `.venv\Scripts\python.exe -m pytest -q --no-cov tests/test_redact.py -k written_run`
EXPECT: pass. The test drives a real run dir: SessionStart/Pre/Post through `hook.handle`, a real
child process whose argv holds a home path and `--token=...` sampled by `TreeSampler` into procs.jsonl,
`write_snapshot` with a hook command holding both, a `log_failure` into cordon.log, then `reduce_run`.
It asserts no file in the run dir contains the name, the token or the email.
EVIDENCE: `1 passed, 43 deselected in 0.87s`
Write points: `hook.build_marker` (command, cwd), `sampler` procs `cmd` (redacted before the
300-char cut), `daemon._note_origin` (agent_cmd, parent_cmd), `hookconfig.write_snapshot` (hook
commands with the same redactor as procs so HookMatcher prefixes still match, plus cwd),
`logging_setup.log_failure` (failure contexts in cordon.log). Reducer output (toolcalls `command`,
process-group labels, summary `run_dir`) is redacted too, so runs recorded before this come out clean.
Scope: plain `log.info` lines in cordon.log are not redacted. They carry run dirs and pids, not
command text.

## G3 schema_version
CHECK: `.venv\Scripts\python.exe -m pytest -q --no-cov tests/test_analysis_dataset.py -k "version or format_1"`
EXPECT: new summaries and records are 2; a summary or record without the field loads as 1
EVIDENCE: `2 passed, 9 deselected in 0.20s`
Design: `cordon.wrapper.schema.SCHEMA_VERSION = 2` is the run-format version, written to
summary.json (`ReduceResult.to_dict`) and to every toolcalls.jsonl record. Version 1 means v1 runs,
which have no field. Version 2 means command text is redacted at write time and summary.json is
versioned. `dataset.load_run` does `setdefault("schema_version", 1)` on a readable summary, and
`ToolCallRecord.from_dict` defaults a missing field to 1 (it used to default to the current version).

## G4 golden fixtures reproduce exactly
CHECK: `.venv\Scripts\python.exe -m pytest -q --no-cov tests/test_golden.py`
EXPECT: every case re-reduces to its expected_summary.json / expected_toolcalls.json with exact
equality, floats included. No tolerance is needed because the reducer is deterministic. The
oracle-sensitivity test, which widens the pre-call window, must see a difference. Every case
also passes the in-test privacy check.
EVIDENCE: `26 passed in 2.71s` (1 count + 8 parity + 1 sensitivity + 8 pseudonymized-text + 8 privacy)
Normalisation: summary `run_dir` is dropped, and each call's `samples` list is stored as the
sha256 of its canonical JSON (`n_samples` is kept). `hookconfig.collect` is pinned to `[]`, so
runs without hooks.json do not read the test machine's Claude config.
Regenerate: `CORDON_REGEN_GOLDEN=1 pytest tests/test_golden.py`.

| case | source run | why | bytes |
|---|---|---|---|
| sep02-delta-overlap | 12061bc1 | Sep, delta mode, 17 calls, 7 overlapping, 1 orphan end, 16.6 h span (resumed) | 96,173 |
| sep02-delta-no-procs | 90460bc8 | Sep, oldest format: no procs.jsonl, no hooks.json, 25 calls | 272,848 |
| sep03-bash-heavy | df82f034 | Sep, 63 Bash calls, 6 overlapping | 862,798 |
| sep04-empty | 02f5adbf | Sep, empty startup->end session, 1 sample | 942 |
| nov03-powershell-current-config | 6a849455 | Nov, positive attribution, PowerShell, no snapshot, 7 unpaired | 1,141,537 |
| nov15-positive-snapshot | 20a64cd6 | Nov, positive attribution with hooks.json, 9 overlapping | 1,524,314 |
| nov19-window-mode | 2722897b | Nov, window attribution with hooks.json | 726,369 |
| nov-empty-snapshot | 1db11c5e | Nov, empty session with procs + hooks.json | 49,432 |
| **total** | | | **4,674,413** |

.gitignore ignores `*.jsonl`; `!tests/golden/**/*.jsonl` un-ignores the fixture inputs.

## G5 fixtures show the shape only and stay faithful to the untouched runs
CHECK: `.venv\Scripts\python.exe scripts/build_golden.py <runs dir> sep02-delta-overlap=12061bc1 sep02-delta-no-procs=90460bc8 sep03-bash-heavy=df82f034 sep04-empty=02f5adbf nov03-powershell-current-config=6a849455 nov15-positive-snapshot=20a64cd6 nov19-window-mode=2722897b nov-empty-snapshot=1db11c5e`
EXPECT: `identical` for every case. The script reduces the untouched source run and the
pseudonymized fixture with the same reducer and the same `collect` pin. It then applies the
fixture's pseudonymizer to the source's two text outputs (call `command`, process-group `label`).
Every other field must be equal as-is: all numbers, `kind`, `attribution`, `attribution_mode`,
`hooks_from`, tool types, exit statuses and counts.
EVIDENCE (no fixture was dropped):
```
sep02-delta-overlap: identical calls=17 samples=835 size=93K
sep02-delta-no-procs: identical calls=25 samples=2729 size=266K
sep03-bash-heavy: identical calls=63 samples=8416 size=842K
sep04-empty: identical calls=0 samples=1 size=0K
nov03-powershell-current-config: identical calls=13 samples=1603 size=1114K
nov15-positive-snapshot: identical calls=18 samples=2476 size=1488K
nov19-window-mode: identical calls=6 samples=1421 size=709K
nov-empty-snapshot: identical calls=0 samples=28 size=48K
```

**Pseudonymized fields:** marker `command` and `cwd`; process `cmd` and `name`; and in hooks.json
every hook's `command`, `source` and `event`, plus `cwd`. The expected files' call `command` and
process-group `label` follow from these.

**Kept verbatim:**
- Every non-text field: timestamps, pids, ppids, samples, `call_key`, `session_id`, `tool_type`,
  `exit_status`. Their values are ""/ok/success only.
- Inside the text fields: separators, punctuation, flags, words of 1-2 characters, all-digit words,
  and the `KEEP` list in scripts/build_golden.py. That list holds the words the reducer's
  classification reads:
  - `is_cordon_cmd`: cordon, features, wrapper, cli, hook, sample, finalize, serve.
  - The tool fingerprints: shell-snapshots, SNAPSHOT_FILE, shopt -u extglob, __claudeCodeScript,
    CLAUDE_CODE_SHELL_LAUNCHER, rg, exe.
  - The shell wrapper: bash, sh, zsh, cmd, powershell, pwsh, -c, /d /s /c, -Command.
  - `HOOK_PATH_RE`: hook, hooks. `_AGENT_INTERNAL`: -lc echo $PATH.
  - `exe_label`'s interpreter list, and the plugin and hook-script label regexes.
  - The literal words reduce writes into labels: plugin, sharing, one, launcher, tool, no, call,
    and the tool names Bash, Grep and Glob.

The reducer has no `classify_bash`. Classification is `classify_tops` with the regexes above.

**Placeholder scheme:** every other word of 3+ characters becomes a pseudonym of the same length,
spelled only from `j`, `q` and `0-9`, so no keep word can ever be produced. Character i is a sha256
of (case name, the word's first i+1 characters). That makes the mapping stable within a run, so
equal strings stay equal. It is also prefix-preserving: a cmdline the sampler cut at 300 characters
still prefix-matches its full hook command, which is why `HookMatcher` parity holds. A placeholder
such as `<path1>` would break that prefix match. Example output: `"~\\667751q23\\91293\\...\\jq9.md"`.

## G6 privacy gate (zero hits)
CHECK: `bash scripts/scan_golden.sh`. Names are read from `$USERNAME`/`$COMPUTERNAME`, so none are
written in the repo, and the output masks them. The content needles are matched case-insensitively.
None of the case names contains one.
EXPECT: every count 0, exit 0
EVIDENCE:
```
name 'J***': 0
name 'A***': 0
name 'J***': 0
8.3 short name 'J***~': 0
email: 0
drive path with a real first component: 0
unix home path: 0
Users\<name>: 0
token-like: 0
content 'Phile': 0
content 'Heafod': 0
content 'google drive': 0
content 'AppData': 0
content 'Temp(\\\\|/)claude': 0
content 'parentheses': 0
content 'from model import': 0
content 'checkpoint': 0
total hits: 0
fixture bytes: 4674413
exit=0
```
Positive control: the same script on an unredacted copy of 6a849455 (markers + procs) reports
`total hits: 4078`, including drive paths 1090, AppData 75, Temp\claude 6, parentheses 136 and
checkpoint 8. It exits 1, so the scan does catch leaks.
The drive-path rule flags a drive path whose first component holds any letter other than j or q.
Pseudonyms never do, so any real directory name is caught.
CI runs the test versions of this check:
- `tests/test_golden.py::test_golden_run_text_is_pseudonymized`: every 3+ character word in
  every free-text field, inputs and expected outputs alike, is a keep word or a pseudonym.
- `::test_golden_run_holds_nothing_personal`: redact(text) == text, no user or host name from the
  environment, no unix home paths.

## G7 repo-wide personal-data grep
CHECK: `git grep -inE "${USERNAME%% *}|${USERNAME##* }|$(echo ${USERNAME// /} | cut -c1-6)|Users\\\\[A-Z]"` (the user's first name, last name and 8.3 short-name stem come from the environment, so this file does not spell them)
EXPECT: no personal hits outside tests/golden
EVIDENCE: these were fixed in this branch:
- gates/L7.md:35: the run root `C:\Users\<name>\...` is now `~\...`.
- docs/stage2-host-audit.md: a hostname built from the user's first name is now `host2` (7 lines),
  and an ssh-key comment `<user>@<host>` is now `user@host`.

Hits left, all fictional or system paths:
- `cordon/redact.py:23`: `C:\Users\bob`, a comment example.
- `gates/L1-golden.md:23`: `C:\Users\Public`.
- `tests/test_redact.py`: `C:\Users\Ada Lovelace`, `ADALOV~1`, `ada`, `Public`. These are the
  redactor test inputs.

The name-only grep (the same command without the `Users` term) now finds nothing.

## G8 full suite and lint
CHECK: `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\ruff.exe check .`; `.venv\Scripts\ruff.exe format --check .`
EXPECT: all pass, clean
EVIDENCE: `666 passed, 5 skipped in 28.75s`, total coverage 91%; `All checks passed!`; `78 files already formatted`

## Not covered
ABANDON: a golden case with an inferred `no end event` call. None of the runs small enough for
the size budget infers one under the current reducer (every candidate's 0 was checked).
Unit tests in test_reduce.py still cover inference.
ABANDON: an October run. Every October run is >= 2.7 MB of samples, and trimming samples would
change n_samples and span_s, so trimming cannot keep the output identical. September and November
cover the format change (delta -> window -> positive, no snapshot -> snapshot).
