# Engineered by uncoalesced

"""Re-reduce copies of real runs with the cordon on sys.path and render each with a frozen clock.

Run it once from a checkout of the old code and once from the new one, then compare the outputs.
Source runs are only read; each is copied into a temp dir before reducing.

usage: python scripts/reduce_compare.py <out_dir> <runs_root> <run_id>...
Writes <out_dir>/<run_id>.md, <run_id>.summary.json and <run_id>.toolcalls.jsonl.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import cordon.analysis.report as report  # noqa: E402
from cordon.analysis.dataset import load_dataset  # noqa: E402
from cordon.analysis.metrics import analyze_dataset  # noqa: E402
from cordon.wrapper.reduce import reduce_run  # noqa: E402

INPUTS = ("markers.jsonl", "procs.jsonl", "samples.jsonl", "hooks.json")


class _Frozen(datetime):
    @classmethod
    def now(cls, tz=None):  # noqa: ARG003
        return datetime(2026, 1, 1, tzinfo=UTC)


def main(argv: list[str]) -> int:
    out, root = Path(argv[0]), Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    report.datetime = _Frozen
    for run_id in argv[2:]:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "runs" / run_id
            dst.mkdir(parents=True)
            for name in INPUTS:
                if (root / run_id / name).exists():
                    shutil.copy2(root / run_id / name, dst / name)
            reduce_run(dst)
            text = report.render_report(analyze_dataset(load_dataset(dst.parent)))
            (out / f"{run_id}.md").write_text(text.replace(tmp, "<tmp>"), encoding="utf-8", newline="\n")
            summary = (dst / "summary.json").read_text(encoding="utf-8").replace(tmp.replace("\\", "\\\\"), "<tmp>")
            (out / f"{run_id}.summary.json").write_text(summary, encoding="utf-8")
            shutil.copy2(dst / "toolcalls.jsonl", out / f"{run_id}.toolcalls.jsonl")
        print(run_id, len(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
