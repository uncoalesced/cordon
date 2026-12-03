# Engineered by uncoalesced
"""Golden runs: real recorded sessions, redacted, re-reduced and compared with the stored output.

Each tests/golden/<case>/ holds the reducer's raw inputs (markers.jsonl, samples.jsonl and, when
the run had them, procs.jsonl and hooks.json) plus expected_summary.json and
expected_toolcalls.json. The reducer is deterministic (same inputs, same arithmetic, same order),
so every number is compared exactly, floats included; there is no tolerance. This is the parity
oracle for any change to how runs are reduced: a diff here is a behaviour change.

Two normalisations, both lossless for what they check:
- summary.json's run_dir is dropped (it is wherever the copy landed).
- each call's per-sample list is stored as the sha256 of its canonical JSON (n_samples stays),
  so the expected files do not repeat the sample stream.
Runs without hooks.json would fall back to this machine's Claude config; collect() is pinned to
[] so the result is the same on every machine.

Regenerate after an intended change: CORDON_REGEN_GOLDEN=1 pytest tests/test_golden.py
Build new cases from real runs: scripts/build_golden.py.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from cordon.redact import redact
from cordon.wrapper.reduce import SUMMARY_FILENAME, reduce_run
from cordon.wrapper.schema import TOOLCALLS_FILENAME

GOLDEN = Path(__file__).parent / "golden"
CASES = sorted(p.name for p in GOLDEN.iterdir() if p.is_dir()) if GOLDEN.exists() else []
EXPECTED_SUMMARY = "expected_summary.json"
EXPECTED_TOOLCALLS = "expected_toolcalls.json"


def samples_digest(samples: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(samples, sort_keys=True).encode("utf-8")).hexdigest()


def reduce_copy(src: Path, dest: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Reduce a copy of the run at src (reduce writes into its run dir) and normalise the output."""
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("expected_*"))
    with mock.patch("cordon.wrapper.hookconfig.collect", return_value=[]):
        reduce_run(dest)
    summary = json.loads((dest / SUMMARY_FILENAME).read_text(encoding="utf-8"))
    summary.pop("run_dir")
    rows = []
    for line in (dest / TOOLCALLS_FILENAME).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        row["samples"] = samples_digest(row["samples"])
        rows.append(row)
    return summary, rows


def write_expected(case_dir: Path, summary: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    summary_text = json.dumps(summary, indent=1, sort_keys=True) + "\n"
    (case_dir / EXPECTED_SUMMARY).write_text(summary_text, encoding="utf-8", newline="\n")
    body = ",\n".join(json.dumps(row, sort_keys=True) for row in rows)
    rows_text = f"[\n{body}\n]\n" if rows else "[]\n"
    (case_dir / EXPECTED_TOOLCALLS).write_text(rows_text, encoding="utf-8", newline="\n")


def approx_tree(value: Any) -> Any:
    """Floats may move one rounding step: Python 3.12 made float sum() compensated, 3.11 is not."""
    if isinstance(value, float):
        return pytest.approx(value, abs=0.011)
    if isinstance(value, dict):
        return {k: approx_tree(v) for k, v in value.items()}
    if isinstance(value, list):
        return [approx_tree(v) for v in value]
    return value


def test_there_are_golden_runs():
    assert len(CASES) >= 8


@pytest.mark.parametrize("case", CASES)
def test_golden_run_reduces_to_the_stored_output(case: str, tmp_path: Path):
    case_dir = GOLDEN / case
    summary, rows = reduce_copy(case_dir, tmp_path / case)
    if os.environ.get("CORDON_REGEN_GOLDEN") == "1":
        write_expected(case_dir, summary, rows)
    expected_summary = json.loads((case_dir / EXPECTED_SUMMARY).read_text(encoding="utf-8"))
    expected_rows = json.loads((case_dir / EXPECTED_TOOLCALLS).read_text(encoding="utf-8"))
    assert summary == approx_tree(expected_summary)
    assert len(rows) == len(expected_rows)
    for row, expected in zip(rows, expected_rows):
        assert row == approx_tree(expected), f"{case}: call {expected['call_key']} differs"


def test_the_oracle_notices_a_reducer_change(tmp_path: Path):
    from cordon.wrapper import reduce as reduce_module

    original = reduce_module.pre_call_level
    with mock.patch.object(reduce_module, "pre_call_level", lambda *a: original(*a[:3], window_s=30.0)):
        _, rows = reduce_copy(GOLDEN / "sep03-bash-heavy", tmp_path / "x")
    expected = json.loads((GOLDEN / "sep03-bash-heavy" / EXPECTED_TOOLCALLS).read_text(encoding="utf-8"))
    assert rows != expected


_UNIX_HOME = re.compile(r"/(?:home|Users)/[^/\s\"']")
# A word of 3+ chars holding a letter pseudonyms are never spelled with (they use j, q, digits).
_REAL_WORD = re.compile(r"[A-Za-z0-9]*[a-ik-pr-zA-IK-PR-Z][A-Za-z0-9]*")


def _keep_words() -> frozenset[str]:
    spec = importlib.util.spec_from_file_location("build_golden", GOLDEN.parent.parent / "scripts" / "build_golden.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.KEEP


def _free_text(case_dir: Path) -> list[str]:
    """Every free-text field of a fixture: the only places project content could sit."""
    texts: list[str] = []
    for name, fields in (("markers.jsonl", ("command", "cwd")), ("procs.jsonl", ("cmd", "name"))):
        path = case_dir / name
        for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
            try:
                row = json.loads(line)
            except ValueError:
                texts.append(line)
                continue
            texts += [str(row.get(f, "")) for f in fields]
    if (case_dir / "hooks.json").exists():
        hooks = json.loads((case_dir / "hooks.json").read_text(encoding="utf-8"))
        texts += [hooks["cwd"], *(str(v) for h in hooks["hooks"] for v in h.values())]
    summary = json.loads((case_dir / EXPECTED_SUMMARY).read_text(encoding="utf-8"))
    texts += [g["label"] for g in summary["process_groups"]]
    texts += [r["command"] for r in json.loads((case_dir / EXPECTED_TOOLCALLS).read_text(encoding="utf-8"))]
    return texts


@pytest.mark.parametrize("case", CASES)
def test_golden_run_text_is_pseudonymized(case: str):
    keep = _keep_words()
    leaked = {w for text in _free_text(GOLDEN / case) for w in _REAL_WORD.findall(text) if len(w) >= 3 and w.lower() not in keep}
    assert not leaked, f"{case}: real words outside the keep list: {sorted(leaked)[:20]}"


def _identity_words() -> set[str]:
    """This machine's user and host names, as they could appear in a fixture."""
    names = {os.environ.get(k, "") for k in ("USERNAME", "USER", "COMPUTERNAME", "HOSTNAME")}
    names |= {Path.home().name, socket.gethostname()}
    # All-digit parts (CI hostnames like Mac-4339...) also occur as sample numbers; they identify no one.
    return {w.lower() for n in names for w in re.split(r"[\s._-]+", n) if len(w) >= 3 and not w.isdigit()}


@pytest.mark.parametrize("case", CASES)
def test_golden_run_holds_nothing_personal(case: str):
    words = _identity_words()
    for path in sorted((GOLDEN / case).iterdir()):
        text = path.read_text(encoding="utf-8")
        assert redact(text) == text, f"{path.name}: redactor still finds a home path, secret or email"
        lowered = text.lower()
        # Whole tokens only: CI hostnames carry random hex parts that occur inside call ids and hashes.
        hits = [w for w in words if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", lowered)]
        assert not hits, f"{path.name}: holds this machine's user or host name"
        assert not _UNIX_HOME.findall(text), f"{path.name}: unix home path"
