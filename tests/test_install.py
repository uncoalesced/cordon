# Engineered by uncoalesced

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cordon.wrapper import agents
from cordon.wrapper.cli import main


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    """Hermes and user-scope installs resolve under HOME; keep them out of the real one."""
    fake = tmp_path / "home"
    fake.mkdir()
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setenv("USERPROFILE", str(fake))
    monkeypatch.setenv(agents.ENV_HERMES_HOME, str(fake / ".hermes"))
    return fake


def _tree(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def test_dry_run_all_writes_nothing(tmp_path: Path, home: Path, monkeypatch, capsys):
    monkeypatch.setattr(agents, "detected", lambda client: True)
    repo = tmp_path / "repo"
    repo.mkdir()
    before = (_tree(repo), _tree(home))

    assert main(["install", "--client", "all", "--dry-run", "--target", str(repo)]) == 0

    assert (_tree(repo), _tree(home)) == before
    out = capsys.readouterr().out
    assert "opencode.json" in out and "mcp.json" in out
    assert out.count("dry run: would write") >= len(agents.INSTALL_CLIENTS)


def test_all_skips_clients_that_are_not_installed(tmp_path: Path, home: Path, monkeypatch, capsys):
    monkeypatch.setattr(agents, "detected", lambda client: client == agents.OPENCODE)
    assert main(["install", "--client", "all", "--dry-run", "--target", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "claude-code: not found on PATH, skipped" in out
    assert "opencode.json" in out


def test_all_writes_every_client(tmp_path: Path, home: Path, monkeypatch):
    monkeypatch.setattr(agents, "detected", lambda client: True)
    assert main(["install", "--client", "all", "--target", str(tmp_path)]) == 0
    assert (tmp_path / ".claude" / "settings.json").exists()
    assert (tmp_path / ".codex" / "hooks.json").exists()
    assert (tmp_path / ".gemini" / "settings.json").exists()
    assert (tmp_path / ".cursor" / "hooks.json").exists()
    assert (home / ".hermes" / "config.yaml").exists()
    assert json.loads((tmp_path / "opencode.json").read_text())["mcp"]["cordon"]["command"] == ["cordon", "mcp"]
    assert json.loads((tmp_path / ".vscode" / "mcp.json").read_text())["servers"]["cordon"]["args"] == ["mcp"]


def test_explicit_client_ignores_detection(tmp_path: Path, home: Path, monkeypatch):
    monkeypatch.setattr(agents, "detected", lambda client: False)
    assert main(["install", "--client", "vscode", "--target", str(tmp_path)]) == 0
    assert (tmp_path / ".vscode" / "mcp.json").exists()


def test_mcp_install_is_idempotent_and_keeps_other_servers(tmp_path: Path, home: Path):
    cfg = tmp_path / ".vscode" / "mcp.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"servers": {"other": {"command": "x"}}, "inputs": []}))
    for _ in range(2):
        assert main(["install", "--client", "vscode", "--target", str(tmp_path)]) == 0
    data = json.loads(cfg.read_text())
    assert set(data["servers"]) == {"other", "cordon"}
    assert data["inputs"] == []


def test_mcp_install_refuses_to_clobber_unreadable_config(tmp_path: Path, home: Path):
    (tmp_path / "opencode.json").write_text("{not json")
    assert main(["install", "--client", "opencode", "--target", str(tmp_path)]) == 1
    assert (tmp_path / "opencode.json").read_text() == "{not json"


def test_mcp_clients_skip_user_scope(tmp_path: Path, home: Path, capsys):
    assert main(["install", "--client", "opencode", "--scope", "user"]) == 0
    assert "skipped for --scope user" in capsys.readouterr().out
    assert not (home / "opencode.json").exists()
