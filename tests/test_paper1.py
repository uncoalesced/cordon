# Engineered by uncoalesced
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAPER = ROOT / "docs" / "paper1" / "paper.md"
CASE = ROOT / "docs" / "case-study"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_cs = _load("_paper1_case_study_tests", ROOT / "tests" / "test_case_study.py")
_ex = _load("_paper1_example_bundle_tests", ROOT / "tests" / "test_example_bundle.py")

TEXT = PAPER.read_text(encoding="utf-8")
BODY = TEXT.split("\n## References", 1)[0]
SECTIONS = [
    "Abstract",
    "1 Introduction",
    "2 Background and related work",
    "3 Method",
    "4 Case study results",
    "5 Discussion",
    "6 Limitations and threats to validity",
    "7 Conclusion",
    "References",
]


def test_required_sections():
    headings = {m.group(1).strip() for m in re.finditer(r"^##\s+(.+)$", TEXT, flags=re.M)}
    assert not [s for s in SECTIONS if s not in headings]


def test_no_placeholders():
    assert not re.search(r"\b(TODO|TBD|FIXME|lorem|placeholder)\b", TEXT, flags=re.I)


def test_numbers_come_from_numbers_json():
    values = _cs._json_numbers(json.loads((CASE / "numbers.json").read_text(encoding="utf-8")))
    body = re.sub(r"\[\d+(?:,\s*\d+)*\]", " ", BODY)
    tokens = _cs._readme_tokens(body)
    assert len(tokens) > 20, "extractor found too few numbers"
    missing = []
    for tok in tokens:
        raw = tok.rstrip("%").replace(",", "")
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        scale = 100 if tok.endswith("%") else 1
        if not any(round(v * scale, decimals) == pytest.approx(float(raw), abs=1e-9) for v in values):
            missing.append(tok)
    assert not missing, f"not in numbers.json: {missing}"


def test_figures_exist():
    paths = re.findall(r"\]\((\.\./[^)\s]+\.svg)\)", TEXT)
    assert paths
    for p in paths:
        assert (PAPER.parent / p).resolve().is_file(), p


def test_no_private_strings():
    assert not _ex.PRIVATE.search(TEXT)
    lowered = TEXT.lower()
    for needle in ("joel", "appdata", "parentheses", "users\\", "c:\\"):
        assert needle not in lowered, needle
    hits = [w for w in _ex._identity_words() if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", lowered)]
    assert not hits
