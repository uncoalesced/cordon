# Engineered by uncoalesced

from __future__ import annotations

import json
from pathlib import Path

from cordon.wrapper.reduce import (
    SUMMARY_FILENAME,
    pair_markers,
    reduce_run,
    slice_samples,
)
from cordon.wrapper.schema import (
    EVENT_TOOL_END,
    EVENT_TOOL_START,
    MARKERS_FILENAME,
    SAMPLES_FILENAME,
    TOOLCALLS_FILENAME,
    JsonlWriter,
    Marker,
    Sample,
    read_jsonl,
)


def _markers(run_dir: Path, markers: list[Marker]) -> None:
    with JsonlWriter(run_dir / MARKERS_FILENAME) as writer:
        for marker in markers:
            writer.write(marker)


def _samples(run_dir: Path, samples: list[Sample]) -> None:
    with JsonlWriter(run_dir / SAMPLES_FILENAME) as writer:
        for sample in samples:
            writer.write(sample)


def _start(ts: float, key: str = "k1", tool: str = "Bash", command: str = "pytest") -> Marker:
    return Marker(event=EVENT_TOOL_START, ts=ts, session_id="sess", call_key=key, tool_type=tool, command=command)


def _end(ts: float, key: str = "k1", status: str = "0") -> Marker:
    return Marker(event=EVENT_TOOL_END, ts=ts, session_id="sess", call_key=key, exit_status=status)


def test_pair_markers_matches_by_key():
    pairs, unpaired, orphans = pair_markers([_start(1.0, "a"), _start(2.0, "b"), _end(3.0, "b"), _end(4.0, "a")])
    assert [(s.ts, e.ts) for s, e in pairs] == [(1.0, 4.0), (2.0, 3.0)]
    assert unpaired == 0 and orphans == 0


def test_pair_markers_is_lifo_for_repeated_identical_calls():
    pairs, unpaired, orphans = pair_markers([_start(1.0), _start(2.0), _end(3.0)])
    assert pairs[0][0].ts == 2.0
    assert unpaired == 1 and orphans == 0


def test_pair_markers_counts_orphan_ends():
    _, unpaired, orphans = pair_markers([_end(1.0, "ghost")])
    assert unpaired == 0 and orphans == 1


def test_slice_samples_is_inclusive_on_both_bounds():
    samples = [Sample(t=float(i), mem_mb=1.0, cpu_pct=0.0) for i in range(10)]
    times = [s.t for s in samples]
    assert [s.t for s in slice_samples(samples, times, 2.0, 4.0)] == [2.0, 3.0, 4.0]
    assert slice_samples(samples, times, 20.0, 30.0) == []


def test_reduce_run_produces_spec_shaped_records(run_dir: Path):
    _markers(run_dir, [_start(100.0), _end(103.0)])
    _samples(
        run_dir,
        [
            Sample(t=99.0, mem_mb=180.0, cpu_pct=2.0),
            Sample(t=100.5, mem_mb=200.0, cpu_pct=10.0),
            Sample(t=101.5, mem_mb=800.0, cpu_pct=90.0),
            Sample(t=102.5, mem_mb=400.0, cpu_pct=50.0),
            Sample(t=110.0, mem_mb=185.0, cpu_pct=1.0),
        ],
    )

    result = reduce_run(run_dir, task_id="task-1")

    assert result.n_toolcalls == 1
    record = result.records[0]
    assert record.task_id == "task-1"
    assert record.tool_type == "Bash"
    assert record.peak_memory_mb == 800.0
    assert record.avg_memory_mb == 466.667
    assert record.avg_cpu_pct == 50.0
    assert record.n_samples == 3
    assert record.duration_s == 3.0
    assert record.exit_status == "0"
    assert [s["t"] for s in record.samples] == [100.5, 101.5, 102.5]


def test_reduce_run_writes_output_files(run_dir: Path):
    _markers(run_dir, [_start(1.0), _end(2.0)])
    _samples(run_dir, [Sample(t=1.5, mem_mb=100.0, cpu_pct=5.0)])

    reduce_run(run_dir)

    rows = list(read_jsonl(run_dir / TOOLCALLS_FILENAME))
    assert len(rows) == 1 and rows[0]["peak_memory_mb"] == 100.0

    summary = json.loads((run_dir / SUMMARY_FILENAME).read_text(encoding="utf-8"))
    assert summary["n_toolcalls"] == 1
    assert summary["task_id"] == "sess"


def test_reduce_run_is_idempotent(run_dir: Path):
    _markers(run_dir, [_start(1.0), _end(2.0)])
    _samples(run_dir, [Sample(t=1.5, mem_mb=100.0, cpu_pct=5.0)])
    reduce_run(run_dir)
    reduce_run(run_dir)
    assert len(list(read_jsonl(run_dir / TOOLCALLS_FILENAME))) == 1


def test_reduce_run_counts_windows_too_short_to_sample(run_dir: Path):
    _markers(run_dir, [_start(1.0), _end(1.1)])
    _samples(run_dir, [Sample(t=0.5, mem_mb=100.0, cpu_pct=5.0), Sample(t=2.0, mem_mb=100.0, cpu_pct=5.0)])

    result = reduce_run(run_dir)

    assert result.empty_windows == 1
    assert result.records[0].n_samples == 0
    assert result.records[0].peak_memory_mb == 0.0


def test_reduce_run_reports_tool_time_fraction_over_the_union(run_dir: Path):
    _markers(run_dir, [_start(0.0, "a"), _start(1.0, "b"), _end(3.0, "b"), _end(2.0, "a")])
    _samples(run_dir, [Sample(t=0.0, mem_mb=1.0, cpu_pct=0.0), Sample(t=6.0, mem_mb=1.0, cpu_pct=0.0)])

    summary = reduce_run(run_dir).to_dict()

    assert summary["span_s"] == 6.0
    assert summary["tool_time_s"] == 3.0
    # Share is over active time (hook events 0..3 s), not the sampler's 6 s span.
    assert summary["active_s"] == 3.0
    assert summary["tool_time_fraction"] == 1.0


def test_reduce_run_survives_malformed_lines(run_dir: Path):
    (run_dir / MARKERS_FILENAME).write_text(
        '{"event": "tool_start"}\n' + json.dumps(_start(1.0).to_dict()) + "\n" + json.dumps(_end(2.0).to_dict()) + "\n",
        encoding="utf-8",
    )
    _samples(run_dir, [Sample(t=1.5, mem_mb=50.0, cpu_pct=1.0)])

    result = reduce_run(run_dir)

    assert result.bad_markers == 1
    assert result.n_toolcalls == 1


def test_reduce_run_on_empty_dir_returns_zeroes(run_dir: Path):
    result = reduce_run(run_dir)
    assert result.n_toolcalls == 0
    assert result.n_samples == 0
    assert result.to_dict()["tool_time_fraction"] == 0.0


def test_call_is_charged_only_for_what_it_adds_above_the_pre_call_level(run_dir: Path):
    # Agent tree already at 1500 MB; a cheap `sed` adds nothing, a training run adds 1000 MB.
    _samples(
        run_dir,
        [Sample(t=t / 4, mem_mb=1500.0, cpu_pct=20.0) for t in range(0, 8)]
        + [Sample(t=2.0, mem_mb=1510.0, cpu_pct=25.0), Sample(t=2.25, mem_mb=1505.0, cpu_pct=20.0)]
        + [Sample(t=t / 4, mem_mb=1500.0, cpu_pct=20.0) for t in range(10, 16)]
        + [Sample(t=4.0, mem_mb=2500.0, cpu_pct=120.0), Sample(t=4.25, mem_mb=2400.0, cpu_pct=100.0)],
    )
    _markers(
        run_dir,
        [_start(2.0, "a", command="sed -n 1p x"), _end(2.3, "a"), _start(4.0, "b", command="python train.py"), _end(4.3, "b")],
    )
    sed, train = reduce_run(run_dir).records
    assert sed.pre_call_mb == 1500.0 and sed.delta_peak_mb == 10.0
    assert train.delta_peak_mb == 1000.0
    assert train.delta_cpu_pct == 90.0  # mean 110 over the window minus 20 before
    assert sed.concurrent_calls == train.concurrent_calls == 0


def test_first_call_with_no_prior_sample_uses_its_own_first_sample(run_dir: Path):
    _samples(run_dir, [Sample(t=1.0, mem_mb=800.0, cpu_pct=5.0), Sample(t=1.25, mem_mb=900.0, cpu_pct=5.0)])
    _markers(run_dir, [_start(1.0), _end(1.3)])
    (record,) = reduce_run(run_dir).records
    assert record.pre_call_mb == 800.0 and record.delta_peak_mb == 100.0


def test_overlapping_calls_are_marked_shared():
    from cordon.wrapper.reduce import count_overlaps

    assert count_overlaps([(0.0, 5.0), (1.0, 2.0), (3.0, 4.0), (6.0, 7.0)]) == [2, 1, 1, 0]
    assert count_overlaps([(0.0, 1.0), (1.0, 2.0)]) == [0, 0]  # touching is not overlapping
    assert count_overlaps([]) == []


def test_heaviest_calls_skip_interactive_tools_and_rank_by_delta(make_call):
    from cordon.analysis.metrics import heaviest_calls

    calls = [make_call(command="sed"), make_call(command="train"), make_call(command="plan", tool_type="ExitPlanMode")]
    calls[0].delta_peak_mb, calls[1].delta_peak_mb, calls[2].delta_peak_mb = 5.0, 900.0, 5000.0
    assert [c.command for c in heaviest_calls(calls)] == ["train", "sed"]


def test_assign_procs_gives_each_process_to_the_call_that_started_it():
    from cordon.wrapper.reduce import assign_procs

    windows = [(10.0, 20.0), (12.0, 13.0), (30.0, 31.0)]
    procs = [
        {"pid": 1, "created": 10.2},
        {"pid": 2, "created": 12.5},
        {"pid": 3, "created": 15.0},
        {"pid": 4, "created": 25.0},
        {"pid": 5, "created": 30.02},
    ]
    owned = assign_procs(windows, procs)
    assert owned == [{1: 10.2, 3: 15.0}, {2: 12.5}, {5: 30.02}]  # 4 was born between calls


def test_windows_close_at_our_post_hook_when_markers_lack_spawn_ts():
    from cordon.wrapper.reduce import close_at_post_hook

    procs = [
        {"pid": 1, "ppid": 0, "created": 9.9, "cmd": 'bash -c "/v/cordon" hook'},  # our pre hook
        {"pid": 2, "ppid": 0, "created": 13.0, "cmd": 'bash -c "/v/cordon" hook'},  # our post hook
        {"pid": 3, "ppid": 2, "created": 13.2, "cmd": "conhost"},  # its child, not a top
    ]
    assert close_at_post_hook([(10.0, 14.0), (20.0, 21.0)], procs) == [(10.0, 13.0), (20.0, 21.0)]
    assert close_at_post_hook([(10.0, 12.5)], procs) == [(10.0, 12.5)]  # earlier spawn_ts wins


def test_assign_procs_keeps_hook_trees_and_cordon_out_of_the_call():
    from cordon.wrapper.reduce import assign_procs

    # Tool window: start marker at 10.0, post-hooks spawned at 14.0 (tool finished).
    windows = [(10.0, 14.0)]

    def p(pid, ppid, created, cmd="x"):
        return {"pid": pid, "ppid": ppid, "created": created, "cmd": cmd}

    procs = [
        p(100, 1, 9.8, "bash -c node pre-hook.js"),  # pre-hook, spawned before the start marker
        p(101, 100, 11.0, "node pre-hook.js"),  # ...still busy inside the window: its tree
        p(200, 1, 10.6, "powershell -EncodedCommand AAA"),  # the tool itself
        p(201, 200, 11.5, "python train.py"),  # what the tool ran
        p(300, 1, 14.0, 'bash -c "C:/v/cordon.exe" hook'),  # our own post hook
        p(301, 1, 14.0, "bash -c node post-hook.js"),  # someone else's post hook
        p(400, 1, 12.0, 'bash -c "C:/v/cordon.exe" hook'),  # a cordon hook inside the window
        p(401, 400, 12.1, "conhost 0x4"),  # ...and its child
        p(100, 1, 13.0, "python other.py"),  # pid 100 recycled: not pre-hook's tree
    ]
    (owned,) = assign_procs(windows, procs)
    assert owned == {200: 10.6, 201: 11.5, 100: 13.0}


def test_subtree_attribution_ignores_the_agents_own_memory(run_dir: Path):
    # Agent tree sits at 1500 MB and wobbles by 300 MB; the tool's own child peaks at 900 MB.
    samples = [Sample(t=t, mem_mb=1500.0 + (300.0 if t % 1 else 0.0), cpu_pct=20.0) for t in (1.0, 1.5)]
    samples += [
        Sample(t=t, mem_mb=2400.0, cpu_pct=120.0, kids={"77": [m, 100.0], "5": [50.0, 1.0]})
        for t, m in ((2.0, 600.0), (2.5, 900.0))
    ]
    samples += [Sample(t=3.0, mem_mb=1800.0, cpu_pct=20.0), Sample(t=3.5, mem_mb=1800.0, cpu_pct=20.0)]
    _samples(run_dir, samples)
    with JsonlWriter(run_dir / "procs.jsonl") as writer:
        writer.write({"pid": 77, "created": 2.0})  # born in the first call
        writer.write({"pid": 5, "created": 0.1})  # long-lived, predates every call
    _markers(
        run_dir,
        [
            _start(1.9, "a", command="python train.py"),
            _end(2.6, "a"),
            _start(3.0, "b", tool="Read", command="x.py"),
            _end(3.4, "b"),
        ],
    )
    train, read = reduce_run(run_dir).records
    assert train.attribution == read.attribution == "subtree"
    assert train.own_peak_mb == 900.0 and train.own_procs == 1 and train.own_avg_cpu_pct == 100.0
    assert read.own_peak_mb == 0.0 and read.own_procs == 0  # in-process tool started nothing


def test_runs_without_process_data_keep_delta_attribution(run_dir: Path):
    _samples(run_dir, [Sample(t=1.0, mem_mb=100.0, cpu_pct=1.0), Sample(t=2.0, mem_mb=300.0, cpu_pct=1.0)])
    _markers(run_dir, [_start(1.5), _end(2.1)])
    (record,) = reduce_run(run_dir).records
    assert record.attribution == "delta" and record.delta_peak_mb == 200.0


def test_latest_window_matches_the_linear_scan_it_replaced():
    import random

    from cordon.wrapper.reduce import _latest_window

    def linear(windows, born, slack_s):
        owner = None
        for i in sorted(range(len(windows)), key=lambda i: windows[i][0]):
            start, upper = windows[i]
            if start - slack_s > born:
                break
            if born < upper:
                owner = i
        return owner

    rng = random.Random(7)
    for _ in range(300):
        # Integer-ish times so equal starts, overlaps and born == upper edges all occur.
        windows = []
        for _ in range(rng.randint(0, 12)):
            start = float(rng.randint(0, 40))
            windows.append((start, start + rng.randint(0, 15)))
        latest = _latest_window(windows, 1.0)
        for born in range(-3, 60):
            assert latest(float(born)) == linear(windows, float(born), 1.0)
