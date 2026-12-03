# L4 gates: Rust sampler bake-off (branch feat/v2-rust-sampler)

Leaf L4 of the v2 plan. Rule from the owner: a module moves to Rust only if it runs better. Both were
benchmarked and the winner kept. This is not a rewrite.

All evidence: 2026-12-03, Windows 11, Python 3.11.9, psutil 7.2.2, rustc/cargo 1.97.1. The machine
was in normal use with about 360 processes running. Branch cut from origin/feat/v2-platforms fcd34c8.

## G1 reducer: fix the quadratic loop in Python first
CHECK: `.venv\Scripts\python.exe scripts\bench_reduce.py --n 5` before and after; `pytest tests/test_golden.py`
EXPECT: golden output byte-identical with no fixture regen; the largest golden run gets faster
EVIDENCE: commit 831a2ba.

The brief named an O(samples x calls) loop, but that loop was already fixed: per-call sample
slicing (`slice_samples`, `pre_call_level`) already used bisect. Profiling the largest run found two
other costs:
- `assign_procs` and `assign_positive` scanned every earlier call for each process, which is
  O(procs x calls). `_latest_window` now bisects to the last call that had started, then walks back
  only while an earlier window can still be open, using a prefix max of the window ends. A
  randomized test checks it against the old linear scan: 300 window sets with ties, overlaps and
  edge times.
- Each call's `samples` list went through `Sample.to_dict()`. That calls `asdict()`, which
  deep-copied every sample's `kids` map only to drop it, and took 65% of the run time. It now uses
  `vars()` and drops `kids`, so the values come out the same.

| case | samples | procs | before median ms | after median ms |
|---|---|---|---|---|
| nov15-positive-snapshot (largest) | 2476 | 1625 | 165.9 | 89.5 |
| nov03-powershell-current-config | 1603 | 1469 | 87.9 | 57.8 |
| sep03-bash-heavy | 8416 | 0 | 49.4 | 41.9 |
| nov19-window-mode | 1421 | 598 | 47.7 | 38.7 |
| sep02-delta-no-procs | 2729 | 0 | 18.3 | 14.5 |

`tests/test_golden.py`: 26 passed before and after, and no fixture was regenerated.

## G2 Rust reducer port
ABANDON: not needed. The largest golden run takes 89.5 ms after G1, far under the 1 s bar.

## G3 cordon-sampler crate
CHECK: `cd rust && cargo fmt --check && cargo clippy --all-targets --locked -- -D warnings && cargo test --locked`
EXPECT: clean, all pass
EVIDENCE: fmt-ok. Clippy reported no diagnostics with `--target x86_64-pc-windows-msvc`,
`x86_64-unknown-linux-gnu` and `aarch64-apple-darwin` (check only, no cross-link). Off Windows only
the stub `run` is used, so dead code is allowed there. cordon-hook passed 8 tests and cordon-sampler
passed 4: tree walk with the psutil recycled-ppid guard, ppid cycle, name/cmd once per new kid, and
a live Windows read of the test process and its child.

`rust/cordon-sampler` reads one tick per stdin line and answers with one JSON line holding the root
and its descendants: pid, ppid, created, rss, private, and cpu_s. It sends name and cmd once per new
kid. Python keeps the schedule, stop logic, cpu% (psutil's formula on cumulative CPU seconds),
redaction and procs.jsonl.

It uses the same Windows calls as psutil: `GetProcessTimes`, and `GetProcessMemoryInfo` for
WorkingSetSize and PrivateUsage. `created` uses psutil's integer conversion, so it is bit-identical.
Argv is split with `CommandLineToArgvW`, as psutil splits it. The only dependency is serde_json.
sysinfo was tried and dropped: it rounds start time to whole seconds and CPU time to ms, and reduce
needs birth times to the ms.

The parent map is incremental. psutil rebuilds it from a Toolhelp snapshot every tick. On this box,
`psutil._ppid_map()` alone took 11.4 ms. The first Rust version used one NtQuerySystemInformation
call per tick, which cost 6.4 ms of kernel time per tick. Its result was p50 6.26 ms against Python's
11.17 ms with an 82-process tree; that version was rejected for the one below. The current version
runs EnumProcesses each tick (0.07 ms), opens only the pids it has not seen before, and keeps the
handles open. An open handle also stops Windows from recycling that pid while it is cached.

## G4 bake-off (a): faster per tick on a live tree
CHECK: `.venv\Scripts\python.exe scripts\bench_sampler_rs.py --kids 30 --ticks 300 --rounds 3` (and `--kids 50 --ticks 200`)
EXPECT: Rust p50 and CPU per tick below Python's
EVIDENCE: rounds alternate Python and Rust. Each round uses a fresh sampler doing `sample_once()`
every 50 ms, with unique memory every 4th tick and procs.jsonl written for every process (worst case).
CPU is this thread's `thread_time` plus the Rust child's CPU.

41-process tree (30 kids, 10 grandchildren), 300 ticks x 3 rounds:

| sampler | p50 ms/tick | p95 ms/tick | CPU ms/tick | CPU s / 300 ticks |
|---|---|---|---|---|
| python (median of rounds) | 12.46 | 13.86 | 13.65 | 4.094 |
| rust (median of rounds) | 0.99 | 1.65 | 1.09 | 0.328 |

68-process tree (50 kids, 17 grandchildren), 200 ticks x 3 rounds:

| sampler | p50 ms/tick | p95 ms/tick | CPU ms/tick | CPU s / 200 ticks |
|---|---|---|---|---|
| python (median of rounds) | 12.74 | 15.22 | 16.09 | 3.219 |
| rust (median of rounds) | 1.19 | 1.49 | 1.17 | 0.234 |

Churn, the shape of real tool calls: the root ran `cmd /c exit` back to back for 6 s and spawned
361 children. The test sampled every 20 ms for 308 ticks, and 254 of those ticks saw a live kid.
Rust p50 was 0.68 ms and p95 0.97 ms. The binary's handle count went 342 / 348 / 337
(first / max / last), so it stayed flat: an exited process leaves EnumProcesses, and its cached
handle is closed on the next tick. After the churn the sample held only the root (n_procs 1, no
kids), which matches psutil. `test_short_lived_kids_neither_leak_handles_nor_linger` asserts all of
this.

Rust is 11-13x faster per tick at p50 and uses 12-14x less CPU. At the default 250 ms interval, that
cuts the sampler's cost from about 5% of a core to 0.4% per session. A fresh-venv wheel install
logged `mean_tick_ms=0.76` from `run_sampler`.

## G5 bake-off (b): samples match psutil
CHECK: same script, accuracy section. Each of 20 checks reads the tree with psutil, then the binary,
then psutil again.
EXPECT: identical pid sets; rss and private within 1% of the psutil band; created within 1 ms; CPU
seconds within one 15.625 ms scheduler tick of the band
EVIDENCE: `{"pid_mismatch": 0, "rss_err_pct": 0.0, "private_err_pct": 0.0, "created_err_ms": 0.0, "cpu_err_ms": 0.0}`.
Every value fell inside the psutil band. `created_err_ms` was 0.002 before switching to psutil's
integer conversion, and 0.0 after. `tests/test_sampler_native.py::test_native_sample_matches_psutil`
compares a TreeSampler and a NativeTreeSampler on one live tree: same n_procs, same kids keys,
mem_mb and mem_mb_unique within 5% (taken moments apart), and identical procs.jsonl records (pid,
ppid, created, name, cmd).

## G6 bake-off (c): reducer output unchanged
CHECK: `pytest tests/test_golden.py`
EXPECT: 26 passed, no regen
EVIDENCE: 26 passed. The reducer reads samples.jsonl and procs.jsonl, whose schema did not change.
`is_cordon_cmd` also matches `cordon-sampler`, so reduce drops the binary as Cordon's own
wherever it shows up in a tree. No golden run contains that string.

## G7 wired in with psutil fallback
CHECK: `pytest tests/test_sampler_native.py tests/test_sampler.py`
EXPECT: all pass
EVIDENCE: 54 passed.
- On Windows, `run_sampler` uses `NativeTreeSampler` when `native_sampler_path()` finds the binary:
  `$CORDON_SAMPLER_BIN`, then beside `sys.executable` (the wheel's Scripts), then PATH.
- If the binary is missing, fails to start, exits, or sends a bad line, the sampler logs it and
  uses `TreeSampler` (psutil) for the rest of the run. Processes already recorded are not written
  to procs.jsonl again. Tests cover a missing binary and one that exits at once.
- The wheel (`python -m build --wheel`) contains `cordon_cli-1.1.0.data/scripts/cordon-sampler.exe`
  (310,272 B) beside `cordon-hook.exe`. In a fresh venv, `native_sampler_path()` resolves to
  `Scripts\cordon-sampler.exe`.

## G8 full suite, lint
CHECK: `.venv\Scripts\python.exe -m pytest -q`; `ruff check .`; `ruff format --check .`
EXPECT: all pass, clean
EVIDENCE: `706 passed, 2 skipped`, total coverage 91%. The test_doctor tests passed on this machine.
Ruff printed `All checks passed!` and `87 files already formatted`.

## G9 CI
CHECK: `.github/workflows/ci.yml` job `rust-hook` (ubuntu/macos/windows). Its workspace-wide cargo
fmt, clippy and test now cover cordon-sampler. On Windows the wheel smoke checks
`cordon-sampler.exe` is in Scripts. `tests/test_sampler_native.py` runs against the built binary,
and an informational sampler bake-off step runs on Windows.
EVIDENCE: pending. The branch has not been pushed, so CI has not run.

Platform status, stated plainly:
- Windows: measured on this machine (above).
- Linux and macOS: no reader yet. The binary exits 2 there, the wheel does not ship it, and
  `run_sampler` stays on psutil. The crate must still compile and pass clippy and tests there; the
  CI job checks that, but it has not run yet.
- A Linux port (/proc stat + smaps_rollup PSS) and a macOS port (proc_pidinfo + proc_pid_rusage
  phys_footprint) would each need their own bake-off. psutil on Linux builds the tree from /proc
  with no Toolhelp-style snapshot, so the gap may be smaller there.
