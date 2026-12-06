<!-- Engineered by uncoalesced -->

# Contributing to Cordon

Thanks for helping. Cordon records what AI coding agents do to a machine, so its own footprint has
to stay small and its data has to stay private. Most of the rules below come from that.

## Set up

Python 3.11 or newer.

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"                 # Linux, macOS
py -3 -m venv .venv; .venv\Scripts\python.exe -m pip install -e ".[dev]"    # Windows
```

The editable install skips the Rust build. The native hook and sampler (`rust/`) need cargo and are
only needed to work on those crates: `cd rust && cargo test --locked`.

## Check your change

```bash
python -m pytest                    # the suite, with coverage
python -m pytest --no-cov -q        # faster, no coverage
ruff check .
ruff format --check .
```

CI runs the suite on Linux, macOS and Windows, with `--cov-fail-under=85`, plus `ruff check` and
`ruff format --check`. Line length is 130. Use `-m "not integration"` to skip the tests that start
real sampler and hook processes. `test_doctor_*` needs `cordon` on your PATH (the `pip install -e`
above puts it in the venv's `Scripts` or `bin`).

Add a test with every behavior change. The suite lives in `tests/`; `tests/golden/` holds recorded
runs that pin the reducer's output.

## Project rules

1. **Provenance tag.** Every Python file starts with `# Engineered by uncoalesced` within its first
   three lines (`tests/test_watermark.py` fails otherwise). Markdown files carry
   `<!-- Engineered by uncoalesced -->`.
2. **Hook latency.** The hook is called twice per tool call and its time lands inside the window
   being measured. Do not import anything heavy (`psutil`, `yaml`, `cordon.analysis`,
   `cordon.control`) before the hook's fast exit path. Check with `python -X importtime` and
   `scripts/bench_hook.py`. A hook must exit 0 whatever goes wrong inside it.
3. **Atomic marker appends.** `markers.jsonl` is written by the hook and the daemon at the same time.
   Append only through `cordon/lockfile.py` (one locked `O_APPEND` write per line), never through a
   buffered file handle.
4. **Cross-platform paths and processes.** Use `pathlib.Path`. Keep every OS difference in
   `cordon/host.py`. Quote paths safely for both `sh` and PowerShell. Guard against pid reuse
   before you attribute anything to a process.
5. **No private data in the repo.** No home paths, user names, host names, tokens or real project
   names in code, docs, fixtures, tests or example output. Use `~` for a home folder.
   Fixtures come from `scripts/build_golden.py` and `scripts/build_example_bundle.py`, which
   pseudonymize free text. `tests/test_golden.py`, `tests/test_example_bundle.py` and
   `tests/test_readme_commands.py` fail on private strings.
6. **Say what you did not verify.** If you could not run something on a platform or agent, the docs
   and the PR say so.

## Branches and pull requests

- Work on a branch named `feat/<topic>` (or `fix/<topic>`, `docs/<topic>`) cut from `main`.
- `main` is protected: changes land through a pull request, the required CI checks must pass, and
  nobody force-pushes it.
- Keep commits small and focused, each with a message that says what changed and why.
- Describe what you ran and on which OS in the pull request.

## Golden fixtures

`tests/golden/<case>/` holds frozen runs and the reducer's expected output. If the reducer's output
should change on purpose, regenerate them and review the diff before committing:

```bash
CORDON_REGEN_GOLDEN=1 python -m pytest tests/test_golden.py     # PowerShell: $env:CORDON_REGEN_GOLDEN=1
```

Do this only with a reason you can state in the commit message. A fixture diff you cannot explain is
a bug, not something to regenerate away. The sample run in `docs/examples/sample-run` is rebuilt with
`python scripts/build_example_bundle.py`.

## Reporting problems

Bugs and ideas go in GitHub issues. Security problems do not: see [SECURITY.md](SECURITY.md).
