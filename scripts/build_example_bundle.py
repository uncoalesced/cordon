# Engineered by uncoalesced
"""Regenerate docs/examples/sample-run/ deterministically from tests/golden/sep03-bash-heavy.

Usage: python scripts/build_example_bundle.py [OUT_DIR]   (default docs/examples/sample-run)

Takes the first CALLS tool calls of the pseudonymized golden run, trims samples to that window,
swaps the real session and call ids for fixed fake ones, runs the project's own reducer and report
writer (`write_run_report`, what `cordon finalize` runs), and passes every file through
cordon.redact. The directory name is part of report.md's title, so OUT_DIR must be `sample-run`.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from cordon.redact import redact  # noqa: E402
from cordon.wrapper.finalize import write_run_report  # noqa: E402

SOURCE = REPO / "tests" / "golden" / "sep03-bash-heavy"
DEFAULT_OUT = REPO / "docs" / "examples" / "sample-run"
CALLS = 12
SESSION_ID = "00000000-0000-4000-8000-000000000001"
# shortcut: render_report stamps datetime.now(); the stamp is pinned here after the fact instead of
# injecting a clock into the report code. Upgrade if render_report grows a `now` parameter.
STAMP = re.compile(r"^Generated \d{4}-\d\d-\d\d \d\d:\d\d UTC", re.M)
FIXED_STAMP = "Generated 2026-01-01 00:00 UTC"
FILES = ("summary.json", "markers.jsonl", "toolcalls.jsonl", "samples.jsonl", "report.md")


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)


def build(out: Path) -> None:
    markers = _rows(SOURCE / "markers.jsonl")
    start = next(m for m in markers if m["event"] == "session_start")
    first_keys = []
    for m in markers:
        if m["event"] == "tool_start" and m["call_key"] not in first_keys:
            first_keys.append(m["call_key"])
    keep = set(first_keys[:CALLS])
    ids = {k: f"toolu_sample{i:04d}" for i, k in enumerate(first_keys[:CALLS], 1)}
    body = [m for m in markers if m["call_key"] in keep]
    # shortcut: a calls still running at the cut-off has no tool_end; reduce reports it as unpaired.
    # That is real behaviour and kept, since the golden run itself has two such calls.
    end_ts = max(m["ts"] for m in body) + 1.5
    # shortcut: session_end ts is invented (the real one is ~70 min later); revisit if the sampler
    # ever stops at session end and a gap in samples would look odd.
    end = {**next(m for m in markers if m["event"] == "session_end"), "ts": round(end_ts, 4)}
    kept = [start, *body, end]
    for m in kept:
        m["session_id"] = SESSION_ID
        m["call_key"] = ids.get(m["call_key"], m["call_key"])
    samples = [s for s in _rows(SOURCE / "samples.jsonl") if start["ts"] - 0.5 <= s["t"] <= end_ts]

    with tempfile.TemporaryDirectory() as tmp:
        run = Path(tmp) / "sample-run"
        run.mkdir()
        (run / "markers.jsonl").write_text(_jsonl(kept), encoding="utf-8", newline="\n")
        (run / "samples.jsonl").write_text(_jsonl(samples), encoding="utf-8", newline="\n")
        with mock.patch("cordon.wrapper.hookconfig.collect", return_value=[]):
            write_run_report(run)
        summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
        summary.pop("run_dir")  # absolute path of the scratch dir
        (run / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        out.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            text = redact((run / name).read_text(encoding="utf-8"))
            text = STAMP.sub(FIXED_STAMP, text)
            (out / name).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT)
