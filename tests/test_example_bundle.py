# Engineered by uncoalesced
from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
from pathlib import Path

import pytest

from cordon.redact import redact

REPO = Path(__file__).resolve().parent.parent
BUNDLE = REPO / "docs" / "examples" / "sample-run"
FILES = ("README.md", "summary.json", "markers.jsonl", "toolcalls.jsonl", "samples.jsonl", "report.md")

PRIVATE = re.compile(
    r"[A-Za-z]:[\\/]+Users[\\/]|/home/|/Users/|Joel|Anthony|AppData|Temp[\\/]+claude|scratchpad|[A-Za-z]:[\\/]+Parentheses",
    re.IGNORECASE,
)


def _builder():
    spec = importlib.util.spec_from_file_location("build_example_bundle", REPO / "scripts" / "build_example_bundle.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _identity_words() -> set[str]:
    names = {os.environ.get(k, "") for k in ("USERNAME", "USER", "COMPUTERNAME", "HOSTNAME")}
    names |= {Path.home().name, socket.gethostname()}
    return {w.lower() for n in names for w in re.split(r"[\s._-]+", n) if len(w) >= 3 and not w.isdigit()}


def test_bundle_files_exist_and_parse():
    for name in FILES:
        assert (BUNDLE / name).is_file(), name
    json.loads((BUNDLE / "summary.json").read_text(encoding="utf-8"))
    for name in ("markers.jsonl", "toolcalls.jsonl", "samples.jsonl"):
        rows = [json.loads(line) for line in (BUNDLE / name).read_text(encoding="utf-8").splitlines()]
        assert rows, name
    assert sum(p.stat().st_size for p in BUNDLE.iterdir()) < 100_000


def test_bundle_matches_a_fresh_regeneration(tmp_path: Path):
    out = tmp_path / "sample-run"
    _builder().build(out)
    for name in FILES[1:]:
        assert (out / name).read_text(encoding="utf-8") == (BUNDLE / name).read_text(encoding="utf-8"), name


@pytest.mark.parametrize("name", FILES)
def test_bundle_holds_nothing_private(name: str):
    text = (BUNDLE / name).read_text(encoding="utf-8")
    assert not PRIVATE.search(text)
    lowered = text.lower()
    hits = [w for w in _identity_words() if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", lowered)]
    assert not hits, "holds this machine's user or host name"


@pytest.mark.parametrize("name", FILES)
def test_redacting_the_bundle_changes_nothing(name: str):
    text = (BUNDLE / name).read_text(encoding="utf-8")
    assert redact(text) == text
