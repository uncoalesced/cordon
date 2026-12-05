# Engineered by uncoalesced

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_attribution import INLINE_HOOK, _claude_run  # tests/ is on sys.path (rootdir conftest)

import cordon.analysis.report as report_module
from cordon.analysis.dataset import load_dataset
from cordon.analysis.metrics import added_mb, analyze_dataset, tool_type_breakdown
from cordon.analysis.report import render_report
from cordon.wrapper.hook import build_marker
from cordon.wrapper.reduce import max_parallel, reduce_run
from cordon.wrapper.schema import (
    EVENT_TOOL_END,
    EVENT_TOOL_START,
    MARKERS_FILENAME,
    PROCS_FILENAME,
    SAMPLES_FILENAME,
    JsonlWriter,
    Marker,
    Sample,
    ToolCallRecord,
    read_jsonl,
)

AGENT = 100
BASH = r"C:\Program Files\Git\bin\bash.exe"
# What Code Mode's `$` helper starts: an inner Bash tool call, so the Bash tool's own snapshot shell.
DOLLAR_SHELL = f"{BASH} -c source '/c/u/.claude/shell-snapshots/snapshot-bash-1.sh' && git status --short"
CODE = "const [a, b] = await Promise.all([$`git log --oneline`.text(), tools.Read({file_path: 'one.txt'})]);"
FIXTURES = Path(__file__).parent / "fixtures"


def _write(path: Path, rows: list) -> None:
    with JsonlWriter(path) as writer:
        for row in rows:
            writer.write(row)


def _call(key: str, tool: str, start: float, end: float, command: str = "") -> list[Marker]:
    return [
        Marker(event=EVENT_TOOL_START, ts=start, session_id="s", call_key=key, tool_type=tool, command=command, agent_pid=AGENT),
        Marker(event=EVENT_TOOL_END, ts=end, session_id="s", call_key=key, tool_type=tool, command=command, agent_pid=AGENT),
    ]


def _run(tmp_path: Path, calls: list[tuple], shells: list[tuple[int, float, float]] | None = None) -> Path:
    """calls: (key, tool, start, end). shells: (pid, born, died), each a Bash snapshot shell at 300 MB, 50% CPU."""
    run_dir = tmp_path / "runs" / "s"
    run_dir.mkdir(parents=True)
    _write(run_dir / MARKERS_FILENAME, [m for call in calls for m in _call(*call)])
    shells = shells or []
    _write(
        run_dir / PROCS_FILENAME, [{"pid": pid, "ppid": AGENT, "created": born, "cmd": DOLLAR_SHELL} for pid, born, _ in shells]
    )
    samples = []
    for i in range(80, 260):
        t = round(i * 0.1, 3)
        kids = {str(pid): [300.0, 50.0] for pid, born, died in shells if born <= t <= died}
        samples.append(Sample(t=t, mem_mb=1500.0 + 300.0 * len(kids), cpu_pct=20.0, kids=kids or None))
    _write(run_dir / SAMPLES_FILENAME, samples)
    (run_dir / "hooks.json").write_text(json.dumps({"hooks": []}), encoding="utf-8")
    return run_dir


def _records(result) -> dict[str, ToolCallRecord]:
    return {r.call_key: r for r in result.records}


# --- hook -------------------------------------------------------------------------------------


@pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse", "PostToolUseFailure"])
@pytest.mark.parametrize("tool", ["REPL", "Eval"])
def test_repl_markers_keep_the_code_length_and_hash_never_the_code(event: str, tool: str):
    payload = {
        "hook_event_name": event,
        "session_id": "s",
        "tool_name": tool,
        "tool_input": {"code": CODE, "description": "Read the log and a file"},
        "tool_use_id": "toolu_01",
        "tool_response": {"stdout": "", "stderr": ""},
    }
    marker = build_marker(payload, now=1.0, agent_pid=AGENT)
    digest = hashlib.sha256(CODE.encode()).hexdigest()[:12]
    assert marker.command == f"Read the log and a file [code {len(CODE)} chars, sha256 {digest}]"
    assert "git log" not in json.dumps(marker.to_dict())
    assert marker.call_key == "toolu_01"


def test_repl_marker_without_description_or_code():
    marker = build_marker({"hook_event_name": "PreToolUse", "tool_name": "REPL", "tool_input": {}}, now=1.0, agent_pid=AGENT)
    assert marker.command == f"[code 0 chars, sha256 {hashlib.sha256(b'').hexdigest()[:12]}]"


def test_inner_calls_keep_their_own_tool_and_repl_id():
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "git status --short"},
        "tool_use_id": "repl_7",
    }
    marker = build_marker(payload, now=1.0, agent_pid=AGENT)
    assert (marker.tool_type, marker.call_key, marker.command) == ("Bash", "repl_7", "git status --short")


# --- reduce -----------------------------------------------------------------------------------


def test_sequential_children_link_to_the_repl_and_are_not_charged_to_it(tmp_path: Path):
    run_dir = _run(
        tmp_path,
        [("toolu_r", "REPL", 10.0, 20.0), ("repl_a", "Bash", 11.0, 13.0), ("repl_b", "Bash", 14.0, 16.0)],
        shells=[(201, 11.2, 12.8), (202, 14.2, 15.8)],
    )
    result = reduce_run(run_dir, write=False)
    calls = _records(result)
    assert result.attribution_mode == "positive"
    assert calls["repl_a"].parent_call == calls["repl_b"].parent_call == "toolu_r"
    assert calls["toolu_r"].own_procs == 0 and calls["toolu_r"].own_peak_mb == 0.0
    assert calls["repl_a"].own_peak_mb == 300.0 and calls["repl_b"].own_peak_mb == 300.0
    assert all(r.concurrent_calls == 0 for r in result.records)
    (step,) = result.code_mode_steps
    assert step["children"] == 2 and step["max_parallel"] == 1 and step["child_tools"] == {"Bash": 2}
    assert step["envelope_s"] == 10.0 and step["own_s"] == 6.0
    assert step["added_peak_mb"] == 300.0  # one shell at a time, not 600
    assert step["attribution"] == "subtree"


def test_parallel_children_overlap_without_double_counting(tmp_path: Path):
    run_dir = _run(
        tmp_path,
        [("toolu_r", "REPL", 10.0, 20.0), ("repl_a", "Bash", 11.0, 15.0), ("repl_b", "Bash", 12.0, 16.0)],
        shells=[(201, 11.2, 14.8), (202, 12.2, 15.8)],
    )
    result = reduce_run(run_dir, write=False)
    calls = _records(result)
    (step,) = result.code_mode_steps
    assert step["max_parallel"] == 2
    assert step["own_s"] == 5.0  # 10 s envelope minus the 5 s union (11-16), not minus 8 s
    assert step["added_peak_mb"] == 600.0  # both shells at once
    assert calls["repl_a"].own_peak_mb == 300.0 and calls["repl_b"].own_peak_mb == 300.0
    assert calls["repl_a"].concurrent_calls == calls["repl_b"].concurrent_calls == 1
    assert calls["toolu_r"].concurrent_calls == 0


def test_repl_with_no_children(tmp_path: Path):
    result = reduce_run(_run(tmp_path, [("toolu_r", "REPL", 10.0, 12.5)]), write=False)
    (step,) = result.code_mode_steps
    assert step["children"] == 0 and step["max_parallel"] == 0
    assert step["envelope_s"] == step["own_s"] == 2.5
    assert step["added_peak_mb"] == 0.0 and step["child_tools"] == {}


def test_child_that_outlives_the_repl_extends_the_envelope(tmp_path: Path):
    run_dir = _run(
        tmp_path,
        [("toolu_r", "REPL", 10.0, 20.0), ("repl_a", "Bash", 18.0, 23.0), ("repl_late", "Bash", 24.0, 25.0)],
        shells=[(201, 18.2, 22.8)],
    )
    result = reduce_run(run_dir, write=False)
    calls = _records(result)
    assert calls["repl_a"].parent_call == "toolu_r"
    assert calls["repl_late"].parent_call == "toolu_r"  # async REPL code ran on after the call returned
    (step,) = result.code_mode_steps
    assert step["envelope_s"] == 15.0 and step["own_s"] == pytest.approx(9.0)
    assert step["added_peak_mb"] == 300.0


def test_top_level_calls_beside_a_repl_are_not_its_children(tmp_path: Path):
    run_dir = _run(
        tmp_path,
        [
            ("toolu_r", "REPL", 10.0, 20.0),
            ("toolu_read", "Read", 12.0, 13.0),  # the model's own parallel call: a real id, not repl_
            ("0123456789abcdef", "Grep", 14.0, 15.0),  # no tool_use_id at all: linked by window
            ("fedcba9876543210", "Glob", 21.0, 22.0),  # no id, after the REPL ended: not linked
        ],
    )
    calls = _records(reduce_run(run_dir, write=False))
    assert calls["toolu_read"].parent_call == ""
    assert calls["toolu_read"].concurrent_calls == 1  # it does share the REPL's window
    assert calls["0123456789abcdef"].parent_call == "toolu_r"
    assert calls["fedcba9876543210"].parent_call == ""


def test_children_go_to_the_latest_repl_that_started_before_them(tmp_path: Path):
    run_dir = _run(
        tmp_path,
        [("toolu_r1", "REPL", 10.0, 12.0), ("toolu_r2", "REPL", 13.0, 16.0), ("repl_a", "Read", 14.0, 14.5)],
    )
    result = reduce_run(run_dir, write=False)
    assert _records(result)["repl_a"].parent_call == "toolu_r2"
    assert [s["children"] for s in result.code_mode_steps] == [0, 1]


def test_without_per_process_data_the_step_uses_the_tree_rise(tmp_path: Path):
    run_dir = _run(tmp_path, [("toolu_r", "REPL", 10.0, 20.0), ("repl_a", "Read", 11.0, 12.0)])
    (run_dir / PROCS_FILENAME).unlink()
    rows = list(read_jsonl(run_dir / SAMPLES_FILENAME))
    for row in rows:
        row.pop("kids", None)
        if 11.0 <= row["t"] <= 12.0:
            row["mem_mb"] = 1900.0
    (run_dir / SAMPLES_FILENAME).unlink()
    _write(run_dir / SAMPLES_FILENAME, rows)

    result = reduce_run(run_dir, write=False)
    (step,) = result.code_mode_steps
    assert step["attribution"] == "delta" and step["added_peak_mb"] == pytest.approx(400.0)
    repl = _records(result)["toolu_r"]
    assert repl.delta_peak_mb == pytest.approx(400.0)  # whole-tree rise holds the child's
    assert added_mb(repl) == 0.0  # so the REPL row is not charged with it again


def test_summary_and_toolcalls_carry_code_mode_only_when_present(tmp_path: Path):
    repl_dir = _run(tmp_path / "a", [("toolu_r", "REPL", 10.0, 20.0), ("repl_a", "Read", 11.0, 12.0)])
    reduce_run(repl_dir)
    summary = json.loads((repl_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["code_mode_steps"][0]["call_key"] == "toolu_r"
    rows = {row["call_key"]: row for row in read_jsonl(repl_dir / "toolcalls.jsonl")}
    assert rows["repl_a"]["parent_call"] == "toolu_r" and "parent_call" not in rows["toolu_r"]
    assert ToolCallRecord.from_dict(rows["repl_a"]).parent_call == "toolu_r"

    plain_dir = _run(tmp_path / "b", [("toolu_x", "Read", 10.0, 11.0)])
    reduce_run(plain_dir)
    assert "code_mode_steps" not in json.loads((plain_dir / "summary.json").read_text(encoding="utf-8"))
    assert all("parent_call" not in row for row in read_jsonl(plain_dir / "toolcalls.jsonl"))


def test_code_mode_payload_fixture_end_to_end(tmp_path: Path):
    """Hook payloads shaped like Claude Code 2.1.327's (schema read from the binary; see gate L2)."""
    run_dir = tmp_path / "runs" / "cm"
    run_dir.mkdir(parents=True)
    rows = list(read_jsonl(FIXTURES / "l2_code_mode_payloads.jsonl"))
    _write(run_dir / MARKERS_FILENAME, [build_marker(row["payload"], now=row["t"], agent_pid=AGENT) for row in rows])
    assert "Promise.all" not in (run_dir / MARKERS_FILENAME).read_text(encoding="utf-8")

    result = reduce_run(run_dir, write=False)
    calls = _records(result)
    assert {key: r.parent_call for key, r in calls.items()} == {
        "toolu_01CodeMode": "",
        "repl_a1": "toolu_01CodeMode",
        "repl_a2": "toolu_01CodeMode",
        "repl_a3": "toolu_01CodeMode",
    }
    (step,) = result.code_mode_steps
    assert step["command"].startswith("Read git state and one file [code ")
    assert (step["children"], step["max_parallel"], step["envelope_s"]) == (3, 2, 2.5)
    assert step["own_s"] == pytest.approx(0.9)  # 2.5 s minus the 1.6 s union (10.4-11.9, 12.0-12.1)


def test_max_parallel():
    assert max_parallel([]) == 0
    assert max_parallel([(0, 1), (1, 2)]) == 1
    assert max_parallel([(0, 3), (1, 2), (1.5, 4)]) == 3


# --- report -----------------------------------------------------------------------------------


@pytest.fixture
def frozen_clock(monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 1, tzinfo=UTC)

    monkeypatch.setattr(report_module, "datetime", Frozen)


def test_runs_without_repl_calls_report_byte_identically_to_before_code_mode(tmp_path: Path, frozen_clock):
    run_dir = tmp_path / "runs" / "s"
    _claude_run(run_dir, hooks=[{"source": "plugin ecc", "event": "PreToolUse", "command": INLINE_HOOK}])
    reduce_run(run_dir)
    text = render_report(analyze_dataset(load_dataset(run_dir.parent)))
    # Rendered by the code before Code Mode support (commit db6fdcb), same fixture, same clock.
    assert text == (FIXTURES / "l2_claude_run_report_baseline.md").read_text(encoding="utf-8")


def test_report_has_a_code_mode_section_for_repl_runs(tmp_path: Path, frozen_clock):
    run_dir = _run(
        tmp_path,
        [("toolu_r", "REPL", 10.0, 20.0, "Read the log [code 99 chars, sha256 0123456789ab]")]
        + [("repl_a", "Bash", 11.0, 15.0), ("repl_b", "Bash", 12.0, 16.0), ("repl_c", "Read", 12.0, 12.5)],
        shells=[(201, 11.2, 14.8), (202, 12.2, 15.8)],
    )
    reduce_run(run_dir)
    dataset = analyze_dataset(load_dataset(run_dir.parent))
    text = render_report(dataset)
    assert "## Code Mode steps" in text
    row = next(line for line in text.splitlines() if line.startswith("| `Read the log"))
    # Two shells at 50% CPU for ~3.6 s each over a 10 s envelope: ~37% mean, ~3.7 CPU-s.
    assert (
        row == "| `Read the log [code 99 chars, sha256 0123456789ab]` | 3 | 3 | 10.0 | 5.0 | 600 | 37% | 3.7 | Bash 2, Read 1 |"
    )
    assert text.index("## Code Mode steps") < text.index("## Per-tool-type breakdown")
    repl_row = next(line for line in text.splitlines() if line.startswith("| REPL |"))
    assert "holds its calls" in repl_row


def test_code_mode_section_lists_the_heaviest_steps_and_counts_the_rest():
    from cordon.analysis.metrics import DatasetMetrics
    from cordon.analysis.report import CODE_MODE_STEP_LIMIT, _code_mode_section

    steps = [{"command": f"step {i}", "cpu_s": float(i)} for i in range(CODE_MODE_STEP_LIMIT + 2)]
    lines = "\n".join(_code_mode_section(DatasetMetrics(n_runs=1, code_mode_steps=steps)))
    assert f"step {CODE_MODE_STEP_LIMIT + 1}" in lines and "`step 0`" not in lines and "`step 1`" not in lines
    assert "2 more step(s) not shown." in lines


def test_repl_window_is_left_out_of_tool_time_shares(make_call):
    calls = [make_call(tool_type="REPL", duration=10.0), make_call(tool_type="Bash", duration=4.0)]
    shares = {s.tool_type: s.time_share for s in tool_type_breakdown(calls)}
    assert shares == {"REPL": 0.0, "Bash": 1.0}
