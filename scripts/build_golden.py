# Engineered by uncoalesced
"""Freeze real Cordon runs as golden fixtures under tests/golden/.

Usage:
  python scripts/build_golden.py SOURCE_RUNS NAME=RUN_ID [NAME=RUN_ID ...]

For each run it copies only what the reducer reads (markers.jsonl, samples.jsonl, procs.jsonl,
hooks.json) and pseudonymizes every free-text field (marker command/cwd, process cmd/name, hook
command/source/event/cwd): only the words the reducer's classification reads survive, see KEEP.
The fixture keeps the run's shape, never what the project contains. JSON lines are rewritten
with compact separators. It then proves the fixture is faithful: the untouched source and the
fixture are both reduced, the source's output text fields (call commands, process-group labels)
get the same pseudonymizer, and everything must be equal: every number, kind, attribution and
count exactly. Only then are expected_summary.json / expected_toolcalls.json written.
SOURCE_RUNS is never modified.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from cordon.redact import redact  # noqa: E402

INPUTS = ("markers.jsonl", "samples.jsonl", "procs.jsonl", "hooks.json")

# Words the reducer's classification reads (is_cordon_cmd, the tool fingerprints, the shell
# wrapper, HOOK_PATH_RE, _AGENT_INTERNAL, exe_label's interpreter list, the plugin and hook-script
# label regexes) plus the literal words reduce itself puts into labels. Everything else goes.
KEEP = frozenset(
    """
    cordon features wrapper cli hook hooks sample finalize serve exe
    shell snapshots snapshot file shopt extglob claudecodescript claude code launcher
    bash zsh cmd powershell pwsh command echo path npx node python python3 uvx
    mjs cjs ps1 plugins plugin cache marketplaces sharing one tool call git
    grep glob
    """.split()
)
# No keep word can be spelled from these, so a pseudonym never turns into a fingerprint.
ALPHABET = "jq0123456789"
_WORD = re.compile(r"[A-Za-z0-9]+")


def make_pseudonymizer(salt: str):
    """Text -> the same text with every word outside KEEP (3+ chars, not all digits) replaced.

    The i-th char of a pseudonym is a hash of the word's first i+1 chars, so the mapping is stable
    within a run (equal strings stay equal) and prefix-preserving: a command line the sampler cut
    at 300 chars still prefix-matches the full hook command, as it did before. Separators,
    quotes, flags and lengths survive, so shell wrappers, path shapes and exe_label still parse.
    """
    cache: dict[str, str] = {}

    def word(match: re.Match[str]) -> str:
        w = match.group(0)
        if len(w) <= 2 or w.isdigit() or w.lower() in KEEP:
            return w
        if w not in cache:
            digests = (hashlib.sha256(f"{salt}\0{w[: i + 1]}".encode()).digest()[0] for i in range(len(w)))
            cache[w] = "".join(ALPHABET[d % len(ALPHABET)] for d in digests)
        return cache[w]

    def text(value: str) -> str:
        return _WORD.sub(word, redact(value))

    return text


# The only free-text fields among the reducer's inputs.
FIELDS = {"markers.jsonl": ("command", "cwd"), "procs.jsonl": ("cmd", "name")}


def scrub_output(summary: dict[str, Any], rows: list[dict[str, Any]], text) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The reducer's only free-text outputs: call commands and process-group labels."""
    groups = [{**g, "label": text(g["label"])} for g in summary.get("process_groups", [])]
    return {**summary, "process_groups": groups}, [{**r, "command": text(r["command"])} for r in rows]


def copy_run(src: Path, dest: Path, text) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name in INPUTS:
        path = src / name
        if not path.exists():
            continue
        if name == "hooks.json":
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            hooks = [{k: text(v) if isinstance(v, str) else v for k, v in h.items()} for h in data.get("hooks", [])]
            payload = {"cwd": text(str(data.get("cwd", ""))), "hooks": hooks}
            (dest / name).write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8", newline="\n")
            continue
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                out.append(text(line))  # torn line: kept (the reducer counts it), still scrubbed
                continue
            for field in FIELDS.get(name, ()):
                if isinstance(row.get(field), str):
                    row[field] = text(row[field])
            out.append(json.dumps(row, separators=(",", ":")))
        (dest / name).write_text("".join(f"{line}\n" for line in out), encoding="utf-8", newline="\n")


def _golden_module() -> Any:
    spec = importlib.util.spec_from_file_location("golden", REPO / "tests" / "test_golden.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, default=REPO / "tests" / "golden")
    parser.add_argument("cases", nargs="+", metavar="NAME=RUN_ID")
    args = parser.parse_args(argv)

    golden = _golden_module()
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        for spec in args.cases:
            name, _, run_id = spec.partition("=")
            src = next(p for p in args.source.iterdir() if p.is_dir() and p.name.startswith(run_id))
            case_dir = args.out / name
            shutil.rmtree(case_dir, ignore_errors=True)
            text = make_pseudonymizer(name)
            copy_run(src, case_dir, text)

            raw_summary, raw_rows = golden.reduce_copy(src, Path(tmp) / f"raw-{name}")
            summary, rows = golden.reduce_copy(case_dir, Path(tmp) / f"fix-{name}")
            same = scrub_output(raw_summary, raw_rows, text) == (summary, rows)
            if same:
                golden.write_expected(case_dir, summary, rows)
            else:
                failed += 1
                shutil.rmtree(case_dir)
            size = sum(p.stat().st_size for p in case_dir.iterdir()) if case_dir.exists() else 0
            verdict = "identical" if same else "DIFFERS"
            print(f"{name}: {verdict} calls={summary['n_toolcalls']} samples={summary['n_samples']} size={size // 1024}K")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
