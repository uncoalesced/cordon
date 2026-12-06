# Engineered by uncoalesced

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from cordon.wrapper.schema import SAMPLES_FILENAME, TOOLCALLS_FILENAME, Sample, ToolCallRecord

ROOT = Path(__file__).resolve().parent.parent
CASE = ROOT / "docs" / "case-study"
_spec = importlib.util.spec_from_file_location("case_study_stats", ROOT / "scripts" / "case_study_stats.py")
stats = importlib.util.module_from_spec(_spec)
sys.modules["case_study_stats"] = stats
_spec.loader.exec_module(stats)


def _write(path: Path, rows) -> None:
    path.write_text("".join(json.dumps(r.to_dict()) + "\n" for r in rows), encoding="utf-8")


def _runs(tmp_path: Path) -> Path:
    root = tmp_path / "runs"
    for name, tools in (("a", ["Bash", "Read", "mcp__x__y"]), ("b", ["PowerShell"]), ("empty", [])):
        d = root / name
        d.mkdir(parents=True)
        calls = [
            ToolCallRecord(
                task_id=name,
                tool_type=t,
                command="secret-command --token",
                start_ts=10.0 + i * 2,
                end_ts=11.0 + i * 2,
                peak_memory_mb=900.0,
                avg_memory_mb=500.0,
                avg_cpu_pct=10.0,
                duration_s=1.0,
                call_key=f"k{i}",
            )
            for i, t in enumerate(tools)
        ]
        _write(d / TOOLCALLS_FILENAME, calls)
        _write(
            d / SAMPLES_FILENAME,
            [Sample(t=float(t), mem_mb=200.0 + (800 if 10 <= t <= 12 else 0), cpu_pct=5.0) for t in range(30)],
        )
    return root


def test_stats_schema_and_no_leaks(tmp_path):
    out = tmp_path / "out"
    runs = _runs(tmp_path)
    assert stats.main(["--runs", str(runs), "--out", str(out)]) == 0
    numbers = json.loads((out / "numbers.json").read_text(encoding="utf-8"))
    assert set(numbers) == {"dataset", "tool_types", "memory", "time", "bursts", "retries", "attribution"}
    assert numbers["dataset"]["runs_non_empty"] == 2
    assert numbers["dataset"]["runs_empty"] == 1
    assert numbers["dataset"]["tool_calls"] == 4
    assert numbers["tool_types"]["calls"] == {"Bash": 1, "PowerShell": 1, "Read": 1, "mcp": 1}
    assert set(numbers["memory"]["peak_mb"]) >= {"min", "p50", "p90", "max"}
    assert (out / "figures" / "tool_calls.svg").read_text(encoding="utf-8").startswith("<svg")
    # --check agrees with what was just written, and fails when the file drifts.
    assert stats.main(["--runs", str(runs), "--out", str(out), "--check"]) == 0
    (out / "numbers.json").write_text("{}\n", encoding="utf-8")
    assert stats.main(["--runs", str(runs), "--out", str(out), "--check"]) == 1
    blob = json.dumps(numbers) + "".join(p.read_text(encoding="utf-8") for p in (out / "figures").iterdir())
    assert "secret-command" not in blob and "mcp__x__y" not in blob


def test_check_without_runs_root_is_ok(tmp_path, capsys):
    assert stats.main(["--runs", str(tmp_path / "missing"), "--out", str(tmp_path), "--check"]) == 0
    assert "not found" in capsys.readouterr().out


def _json_numbers(node) -> set[float]:
    if isinstance(node, dict):
        return {n for v in node.values() for n in _json_numbers(v)}
    if isinstance(node, list):
        return {n for v in node for n in _json_numbers(v)}
    return {float(node)} if isinstance(node, (int, float)) and not isinstance(node, bool) else set()


def _readme_tokens(text: str) -> list[str]:
    """Numeric tokens that must be backed by numbers.json.

    Rule: strip HTML comments, headings, inline and fenced code, link targets and ordered-list
    numerals; then every remaining number (thousands commas allowed, optional trailing %) must
    equal some numbers.json value after rounding that value to the token's own decimals. A
    percentage token matches value * 100. Four-digit years (19xx, 20xx) and ordinals (90th) are ignored.
    """
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"```.*?```|`[^`]*`|\]\([^)]*\)", " ", text, flags=re.S)
    kept = [ln for ln in text.splitlines() if not ln.startswith("#") and not ln.startswith("    ")]
    text = re.sub(r"^\s*\d+\.\s", "", "\n".join(kept), flags=re.M)
    tokens = re.findall(r"(?<![\w.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?(?!\w)", text)
    return [t for t in tokens if not re.fullmatch(r"(19|20)\d\d", t)]


def test_readme_numbers_come_from_numbers_json():
    values = _json_numbers(json.loads((CASE / "numbers.json").read_text(encoding="utf-8")))
    tokens = _readme_tokens((CASE / "README.md").read_text(encoding="utf-8"))
    assert tokens, "README has no numeric tokens; the extractor is broken"
    missing = []
    for tok in tokens:
        pct = tok.endswith("%")
        raw = tok.rstrip("%").replace(",", "")
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        want = float(raw)
        scale = 100 if pct else 1
        if not any(round(v * scale, decimals) == pytest.approx(want, abs=1e-9) for v in values):
            missing.append(tok)
    assert not missing, f"not in numbers.json: {missing}"


def test_readme_token_extractor():
    text = "# 1 Head\n1. item\nIn 2026, 3 of 4,500 were 12.5% (see `7`).\n    code 99\n"
    assert _readme_tokens(text) == ["3", "4,500", "12.5%"]


@pytest.mark.parametrize("name", ["README.md", "numbers.json"])
def test_no_private_strings(name):
    text = (CASE / name).read_text(encoding="utf-8").lower()
    for needle in ("joel", "appdata", "e:\\parentheses", "e:/parentheses", "users\\", "/users/", "c:\\"):
        assert needle not in text, needle
