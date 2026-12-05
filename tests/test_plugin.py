# Engineered by uncoalesced

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def test_marketplace_lists_the_plugin_at_the_repo_root():
    market = _load(".claude-plugin/marketplace.json")
    (entry,) = market["plugins"]
    assert entry["name"] == _load(".claude-plugin/plugin.json")["name"] == "cordon"
    assert entry["source"] == "./"


def test_plugin_parts_exist_where_the_manifest_points():
    manifest = _load(".claude-plugin/plugin.json")
    for key in ("skills", "commands", "mcpServers"):
        assert (ROOT / manifest[key]).exists(), key
    assert (ROOT / "skills" / "cordon" / "SKILL.md").is_file()
    assert (ROOT / "commands" / "report.md").read_text(encoding="utf-8").startswith("---\ndescription:")


def test_mcp_entry_runs_the_read_only_stdio_server():
    server = _load(".mcp.json")["mcpServers"]["cordon"]
    assert [server["command"], *server["args"]] == ["cordon", "mcp"]
