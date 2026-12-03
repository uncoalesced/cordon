# Engineered by uncoalesced
"""Time reduce_run on every golden run: `python scripts/bench_reduce.py [--n 5] [--profile CASE]`.

Each case is copied to a temp dir (reduce writes its outputs there) and reduced n times; the
table shows the median and best wall time. --profile prints the top cProfile entries for one case.
"""

from __future__ import annotations

import argparse
import shutil
import statistics
import tempfile
import time
from pathlib import Path
from unittest import mock

from cordon.wrapper.reduce import reduce_run

GOLDEN = Path(__file__).resolve().parent.parent / "tests" / "golden"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--profile")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp, mock.patch("cordon.wrapper.hookconfig.collect", return_value=[]):
        if args.profile:
            import cProfile
            import pstats

            dest = Path(tmp) / args.profile
            shutil.copytree(GOLDEN / args.profile, dest, ignore=shutil.ignore_patterns("expected_*"))
            cProfile.runctx("reduce_run(dest)", globals(), {"dest": dest, "reduce_run": reduce_run}, f"{tmp}/p")
            pstats.Stats(f"{tmp}/p").sort_stats("cumulative").print_stats(15)
            return
        print("| case | samples | procs | median ms | best ms |\n|---|---|---|---|---|")
        for case in sorted(p for p in GOLDEN.iterdir() if p.is_dir()):
            dest = Path(tmp) / case.name
            shutil.copytree(case, dest, ignore=shutil.ignore_patterns("expected_*"))
            runs = []
            for _ in range(args.n):
                t0 = time.perf_counter()
                reduce_run(dest)
                runs.append((time.perf_counter() - t0) * 1000)
            n_samples = sum(1 for _ in open(dest / "samples.jsonl", encoding="utf-8")) if (dest / "samples.jsonl").exists() else 0
            procs = dest / "procs.jsonl"
            n_procs = sum(1 for _ in open(procs, encoding="utf-8")) if procs.exists() else 0
            print(f"| {case.name} | {n_samples} | {n_procs} | {statistics.median(runs):.1f} | {min(runs):.1f} |")


if __name__ == "__main__":
    main()
