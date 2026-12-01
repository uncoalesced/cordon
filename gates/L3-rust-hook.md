# L3 gates: Rust hook binary (branch feat/v2-rust-hook)

Leaf L3 of the v2 plan. `rust/cordon-hook` replaces the per-event `cordon hook` for command-transport
agents (Codex, Gemini CLI, Cursor, Hermes). SessionStart goes to `python -P -m cordon.wrapper.cli serve --ensure`,
which starts the daemon and resolves the agent pid. Every other event is one HTTP/1.0 POST to the daemon
with `X-Cordon-Protocol: 1`. If the daemon is down or the reply is not 2xx, the hook runs the Python hook
on the same stdin. The process always exits 0 and writes nothing to stdout.

Deviation from the plan: maturin `bindings = "bin"` cannot be used. maturin 1.16 fails with
"Defining scripts and working with a binary doesn't mix well", and `cordon` must stay a console script.
The wheel uses hatchling plus `hatch_build.py` instead. The hook runs `cargo build --release`, adds the
binary to the wheel's `.data/scripts`, and tags the wheel `py3-none-<platform>`. Without cargo it builds
a pure wheel, and editable installs skip the build step.

All evidence: 2026-12-02, Windows 11, Python 3.11.9, rustc/cargo 1.97.1, rebased on 562547f.

## G1 cargo test
CHECK: `cd rust && cargo test --locked`
EXPECT: all pass
EVIDENCE: `test result: ok. 8 passed; 0 failed` (args, BOM, start-event detection, quoting, mock-daemon
POST with header, 426 -> fallback, refused port < 1 s, non-HTTP reply -> fallback)

## G2 clippy + fmt
CHECK: `cargo clippy --all-targets --locked -- -D warnings && cargo fmt --check`
EXPECT: no warnings
EVIDENCE: `Finished dev profile`, no diagnostics; fmt-ok

## G3 pytest
CHECK: `.venv\Scripts\python.exe -m pytest -q --cov-fail-under=85`
EXPECT: all pass, coverage >= 85
EVIDENCE: `592 passed, 2 skipped`, `Total coverage: 90.70%`. New tests:
- tests/test_rust_hook.py: Cargo version == `__version__`; Rust START_EVENTS == `hook._START_EVENTS`;
  install command prefers the binary; `is_cordon_cmd` matches it; a python<->rust reinstall leaves one
  entry per event. With the built binary: POST reaches the daemon, fallback writes the marker when the
  daemon is down, CORDON_DISABLE and empty stdin are honoured, and a BOM is stripped.
- tests/test_daemon.py: no header -> 200, `1` -> 200, `2` -> 426 with no marker written and a warning logged.

## G4 ruff
CHECK: `ruff check cordon tests scripts hatch_build.py && ruff format --check ...`
EXPECT: clean
EVIDENCE: `All checks passed!`, `56 files already formatted`

## G5 wheel + cordon-hook smoke
CHECK: `python -m build --wheel`; `zipfile -l`; install into a fresh venv; `cordon --version`; `cordon install-hooks --agent codex`
EXPECT: binary in the scripts dir next to `cordon`, and install-hooks uses it
EVIDENCE: `cordon_cli-1.1.0-py3-none-win_amd64.whl` contains `cordon_cli-1.1.0.data/scripts/cordon-hook.exe`
(355,840 B). In the fresh venv, Scripts holds `cordon.exe`, `cordon-cli.exe` and `cordon-hook.exe`;
`cordon 1.1.0`. The codex hook command is `"...\Scripts\cordon-hook.exe" --python "...\Scripts\python.exe"`.
The release binary imports only KERNEL32/WS2_32/ntdll/dbghelp/api-ms-win-core-synch (static CRT, no VCRUNTIME140).

## G6 benchmark: keep the faster one
CHECK: `.venv\Scripts\python.exe scripts\bench_hook_rs.py --n 30`. Uses a private daemon on a free port.
Each event is a fresh process. CPU is measured by a Job Object over the hook and its children.
EXPECT: cordon-hook p50 below Python `cordon hook`
EVIDENCE (win32):

| hook | events | p50 ms | p95 ms | CPU ms/event (mean) | CPU s total |
|---|---|---|---|---|---|
| cordon-hook, daemon down (fallback) | 60 | 545.2 | 652.7 | 224.7 | 13.48 |
| python cordon hook, warm | 60 | 285.3 | 421.0 | 238.5 | 14.31 |
| cordon-hook, warm | 60 | 17.6 | 54.8 | 8.9 | 0.53 |
| python cordon hook, cold | 30 | 280.1 | 400.2 | 251.6 | 7.55 |
| cordon-hook, cold | 30 | 15.5 | 26.6 | 9.9 | 0.30 |

Verdict: keep Rust. Warm p50 is 16x faster (285 -> 17.6 ms) and CPU per event is 27x lower.
Linux and macOS numbers come from the `rust-hook` CI job (informational bench step).

Known costs:
- With the daemon down, each event costs about 260 ms more than plain Python. Windows retries a refused
  loopback connect for about 2 s, and cordon-hook caps the wait at 250 ms. This is rare in practice,
  because SessionStart's `serve --ensure` starts the daemon.
- A first run without one-session-at-a-time stalled cordon-hook cold events (p50 681 ms, p95 2 s).
  30 sessions had live sampler threads in one daemon, which starved its HTTP thread. That is a
  daemon-side scaling limit, not hook cost; follow-up for L4.

## G7 CI on 3 OSes
CHECK: `.github/workflows/ci.yml` job `rust-hook` (ubuntu/macos/windows): fmt, clippy -D warnings, cargo test,
release build, wheel build + install + smoke, `pytest tests/test_rust_hook.py tests/test_daemon.py`, bench.
PR triggers now include `feat/**`.
EVIDENCE: pending. Not pushed yet, so no CI run.

Open items (L7): the Linux wheel is tagged `linux_x86_64`, which PyPI rejects; it needs manylinux via
auditwheel or a musl build. Source-checkout installs record to the daemon's user run root instead of
`<repo>/runs` when no `--run-root` or `CORDON_RUN_ROOT` is set.
