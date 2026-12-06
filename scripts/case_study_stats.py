# Engineered by uncoalesced
"""Aggregate statistics for the Parentheses case study.

Reads a directory of Cordon run dirs, reuses cordon.analysis, and writes only counts and
distributions: docs/case-study/numbers.json plus SVG figures. No command text, path, task id
or project name is carried into any output.

    python scripts/case_study_stats.py [--runs PATH] [--out DIR] [--check]
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import Counter
from pathlib import Path

from cordon.analysis.dataset import load_dataset
from cordon.analysis.metrics import analyze_dataset

DEFAULT_RUNS = Path("runs")  # shortcut: relative default; pass --runs or set the env var for real data
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "docs" / "case-study"
ENV_RUNS = "CORDON_CASE_STUDY_RUNS"
# Tool names that are agent built-ins; anything else is bucketed so no custom name leaks.
BUILTIN_TOOLS = {
    "Bash", "PowerShell", "Read", "Edit", "Write", "MultiEdit", "Grep", "Glob", "NotebookEdit",
    "WebFetch", "WebSearch", "Task", "Agent", "TodoWrite", "Skill", "AskUserQuestion", "ExitPlanMode",
    "ToolSearch", "Monitor",
}  # fmt: skip
QUANTILES = (("p10", 0.10), ("p25", 0.25), ("p50", 0.50), ("p75", 0.75), ("p90", 0.90), ("p99", 0.99))


def quantiles(values: list[float]) -> dict[str, float | None]:
    out: dict[str, float | None] = {"min": None, "max": None, "mean": None}
    out.update({name: None for name, _ in QUANTILES})
    if not values:
        return out
    ordered = sorted(values)
    out["min"], out["max"], out["mean"] = round(ordered[0], 1), round(ordered[-1], 1), round(statistics.fmean(ordered), 1)
    for name, q in QUANTILES:
        # shortcut: nearest-rank quantile, no interpolation; fine at n of about 100, revisit for small n.
        out[name] = round(ordered[min(int(q * len(ordered)), len(ordered) - 1)], 1)
    return out


def tool_bucket(name: str) -> str:
    if name in BUILTIN_TOOLS:
        return name
    return "mcp" if name.startswith("mcp__") else "other"


def compute(root: Path) -> tuple[dict, list[float]]:
    dirs = [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
    runs = load_dataset(root)
    data = analyze_dataset(runs)
    live = [r for r in runs if r.toolcalls]
    metrics = data.runs if data.n_toolcalls else []
    calls = [c for r in live for c in r.toolcalls]

    by_tool: Counter[str] = Counter()
    for c in calls:
        by_tool[tool_bucket(c.tool_type)] += 1
    # shortcut: shell category rows come from analyze_dataset as-is (regex classifier), not re-validated by hand.
    shell = {s.tool_type: s.n_calls for s in data.bash_categories}
    shell_time = {s.tool_type: round(s.time_share, 4) for s in data.bash_categories}
    time_share: dict[str, float] = {}
    for s in data.tool_types:
        time_share[tool_bucket(s.tool_type)] = round(time_share.get(tool_bucket(s.tool_type), 0.0) + s.time_share, 4)

    peaks = [m.memory.peak_mb for m in metrics if m.memory.peak_mb]
    bases = [m.memory.baseline_mb for m in metrics if m.memory.peak_mb]
    ratios = [m.memory.peak_over_baseline_ratio for m in metrics if m.memory.peak_over_baseline_ratio]
    active_h = [m.execution.active_s / 3600 for m in metrics]
    fractions = [m.execution.tool_time_fraction for m in metrics]
    burst_runs = [m for m in metrics if m.bursts.n_burst_samples]
    retry_runs = [m for m in metrics if m.retries.n_groups]

    delta_calls = sum(1 for c in calls if c.attribution != "subtree")
    numbers = {
        "dataset": {
            "run_dirs": len(dirs),
            "runs_loaded": len(runs),
            "runs_non_empty": len(live),
            "runs_empty": data.empty_runs,
            "tool_calls": data.n_toolcalls,
            "samples": sum(len(r.samples) for r in live),
            "degraded_runs": data.degraded_runs,
            "runs_with_unique_memory": sum(1 for m in metrics if m.memory.metric == "unique"),
            "burst_threshold_mb": metrics[0].bursts.threshold_mb if metrics else 0.0,
        },
        "tool_types": {
            "calls": dict(sorted(by_tool.items())),
            "time_share": dict(sorted(time_share.items())),
            "shell_category_calls": dict(sorted(shell.items())),
            "shell_category_time_share": dict(sorted(shell_time.items())),
        },
        "memory": {
            "peak_mb": quantiles(peaks),
            "baseline_mb": quantiles(bases),
            "peak_over_baseline": quantiles(ratios),
            "mean_task_peak_avg_ratio": round(data.mean_task_peak_avg_ratio, 2),
        },
        "time": {
            "active_hours": quantiles(active_h),
            "active_hours_total": round(sum(active_h), 1),
            "mean_tool_time_fraction": round(data.mean_tool_time_fraction, 4),
            "tool_time_fraction": quantiles(fractions),
        },
        "bursts": {
            "runs_with_bursts": len(burst_runs),
            "burst_samples": sum(m.bursts.n_burst_samples for m in metrics),
            "mean_bursts_in_tools_fraction": round(data.mean_bursts_in_tools_fraction, 4),
            "max_change_rate_mb_per_s": round(data.max_change_rate_mb_per_s, 1),
        },
        "retries": {
            "runs_with_retries": len(retry_runs),
            "runs_with_retries_fraction": round(data.runs_with_retries_fraction, 4),
            "retry_groups": sum(m.retries.n_groups for m in metrics),
            "longest_group": max((m.retries.longest_group for m in metrics), default=0),
            "mean_retry_time_fraction": round(data.mean_retry_time_fraction, 4),
        },
        "attribution": {
            "subtree_calls": len(calls) - delta_calls,
            "delta_calls": delta_calls,
            "total_tool_cpu_s": round(data.total_tool_cpu_s, 1),
        },
    }
    return numbers, peaks


def _svg(title: str, rows: list[tuple[str, float]], unit: str) -> str:
    width, bar_h, left = 640, 22, 150
    top = 40
    height = top + bar_h * len(rows) + 20
    peak = max((v for _, v in rows), default=1) or 1
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" font-family="sans-serif" font-size="12">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="10" y="22" font-size="14" font-weight="bold">{title}</text>',
    ]
    for i, (label, value) in enumerate(rows):
        y = top + i * bar_h
        w = (width - left - 90) * value / peak
        out.append(f'<text x="{left - 8}" y="{y + 14}" text-anchor="end">{label}</text>')
        out.append(f'<rect x="{left}" y="{y + 2}" width="{w:.1f}" height="{bar_h - 6}" fill="#3b6ea5"/>')
        out.append(f'<text x="{left + w + 6:.1f}" y="{y + 14}">{value:g}{unit}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def write_figures(numbers: dict, peaks: list[float], figures: Path) -> None:
    figures.mkdir(parents=True, exist_ok=True)
    calls = sorted(numbers["tool_types"]["calls"].items(), key=lambda kv: -kv[1])[:10]
    (figures / "tool_calls.svg").write_text(_svg("Tool calls by tool type (top 10)", calls, ""), encoding="utf-8")
    # shortcut: histogram bins fixed at 500 MB.
    bins = Counter(int(p // 500) * 500 for p in peaks)
    rows = [(f"{b}-{b + 500} MB", float(bins[b])) for b in range(0, max(bins, default=0) + 500, 500)]
    (figures / "peak_memory.svg").write_text(_svg("Runs by peak memory", rows, " runs"), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=Path, default=Path(os.environ.get(ENV_RUNS) or DEFAULT_RUNS))
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--check", action="store_true", help="recompute and compare to the committed numbers.json")
    args = ap.parse_args(argv)

    if not args.runs.is_dir():
        print(f"runs root not found, nothing to {'check' if args.check else 'compute'}: {args.runs.name}")
        return 0
    numbers, peaks = compute(args.runs)
    text = json.dumps(numbers, indent=2, sort_keys=True) + "\n"
    target = args.out / "numbers.json"
    if args.check:
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            print("numbers.json is out of date; rerun without --check")
            return 1
        print("numbers.json matches the runs")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    write_figures(numbers, peaks, args.out / "figures")
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
