# Engineered by uncoalesced
"""The docs only promise what exists: every `cordon ...` command in a fenced block parses with the
real argparse parser, every relative link resolves, and no private string is in the user docs."""

from __future__ import annotations

import re
import shlex
import socket
from pathlib import Path

import pytest

from cordon.wrapper.cli import build_parser

REPO = Path(__file__).resolve().parents[1]
DOCS = ("README.md", "CONTRIBUTING.md")
USER_DOCS = (*DOCS, "SECURITY.md", "CHANGELOG.md")

FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"\]\(([^)\s]+)\)|(?:href|src)=\"([^\"]+)\"")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*$", re.MULTILINE)
PRIVATE = re.compile(
    r"[A-Za-z]:[\/]+Users[\/]|/home/\w|/Users/|joel|anthony|\bAppData[\/]|Temp[\/]+claude|scratchpad|[A-Za-z]:[\/]+(?:Parentheses|Cordon)",
    re.IGNORECASE,
)


def cordon_commands(text: str) -> list[list[str]]:
    """argv (without the leading `cordon`) of every `cordon ...` line inside a fenced block."""
    found = []
    for block in FENCE.findall(text):
        for line in block.splitlines():
            line = line.strip().removeprefix("$ ")
            if line.split(" ", 1)[0] == "cordon":
                found.append(shlex.split(line, comments=True)[1:])
    return found


def accepted(argv: list[str]) -> bool:
    try:
        build_parser().parse_args(argv)
    except SystemExit:
        return False
    return True


def slug(heading: str) -> str:
    """GitHub's heading anchor: lower case, punctuation dropped, spaces to hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.lower().replace("`", "")).replace(" ", "-")


def links(text: str) -> list[str]:
    text = FENCE.sub("", text)
    return [a or b for a, b in LINK.findall(text)]


def test_the_extractor_finds_commands_and_the_parser_rejects_bad_ones():
    text = "```bash\n$ cordon report --last  # a comment\npipx install x\ncordon nosuchcommand\n```\ncordon report outside\n"
    assert cordon_commands(text) == [["report", "--last"], ["nosuchcommand"]]
    assert accepted(["report", "--last"])
    assert not accepted(["nosuchcommand"])
    assert not accepted(["report", "--no-such-flag"])


@pytest.mark.parametrize("name", DOCS)
def test_every_documented_cordon_command_is_accepted(name: str):
    commands = cordon_commands((REPO / name).read_text(encoding="utf-8"))
    if name == "README.md":
        assert len(commands) >= 15
    bad = [" ".join(argv) for argv in commands if not accepted(argv)]
    assert not bad, f"{name}: not accepted by the cordon parser: {bad}"


@pytest.mark.parametrize("name", DOCS)
def test_links_resolve(name: str):
    path = REPO / name
    text = path.read_text(encoding="utf-8")
    anchors = {slug(h) for h in HEADING.findall(FENCE.sub("", text))}
    broken = []
    for target in links(text):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        target, _, fragment = target.partition("#")
        if not target:
            if fragment not in anchors:
                broken.append(f"#{fragment}")
        elif not (path.parent / target).exists():
            broken.append(target)
    assert not broken, f"{name}: broken links {broken}"


@pytest.mark.parametrize("name", USER_DOCS)
def test_no_private_strings(name: str):
    text = (REPO / name).read_text(encoding="utf-8")
    assert not PRIVATE.search(text), PRIVATE.search(text).group(0)
    host = socket.gethostname().lower()
    if len(host) >= 5:
        assert host not in text.lower()
