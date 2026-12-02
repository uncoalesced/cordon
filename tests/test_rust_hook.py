# Engineered by uncoalesced
"""rust/cordon-hook: its contract with the Python side, and (when built) the binary end to end."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import cordon
from cordon.wrapper import agents, cli
from cordon.wrapper import daemon as daemon_module
from cordon.wrapper import hook as hook_module
from cordon.wrapper.schema import MARKERS_FILENAME, is_cordon_cmd, read_jsonl

ROOT = Path(__file__).resolve().parents[1]
CRATE = ROOT / "rust" / "cordon-hook"
EXE = "cordon-hook.exe" if sys.platform == "win32" else "cordon-hook"


def _built() -> Path | None:
    for profile in ("release", "debug"):
        path = ROOT / "rust" / "target" / profile / EXE
        if path.is_file():
            return path
    return None


def test_crate_version_matches_package():
    cargo = (CRATE / "Cargo.toml").read_text(encoding="utf-8")
    assert re.search(r'^version = "([^"]+)"', cargo, re.M).group(1) == cordon.__version__


def test_rust_start_events_match_the_python_hook():
    source = (CRATE / "src" / "main.rs").read_text(encoding="utf-8")
    listed = re.search(r"const START_EVENTS: \[&str; \d+\] = \[([^\]]*)\]", source).group(1)
    assert set(re.findall(r'"([^"]+)"', listed)) == hook_module._START_EVENTS


@pytest.fixture
def rust_command(monkeypatch, tmp_path: Path) -> str:
    binary = tmp_path / "bin dir" / EXE
    monkeypatch.setattr(cli, "_rust_hook", lambda os_name=None: binary)
    return cli._hook_command(tmp_path / "runs")


def test_hook_command_prefers_the_binary_and_passes_python(rust_command: str, tmp_path: Path):
    quote = cli.host.shell_quote
    assert rust_command.startswith(quote(str(tmp_path / "bin dir" / EXE)))
    assert f"--python {quote(sys.executable)}" in rust_command
    assert rust_command.endswith(f"--run-root {quote(str(tmp_path / 'runs'))}")
    # serve --ensure stays Python: it walks the agent's ancestry with psutil.
    ensure = cli._hook_command(subcommand="serve --ensure")
    assert "serve --ensure" in ensure and EXE not in ensure


def test_rust_hook_lookup_needs_the_binary_beside_cordon(monkeypatch, tmp_path: Path):
    monkeypatch.undo()  # drop the conftest stub: exercise the real lookup
    monkeypatch.setattr(cli.host, "venv_script", lambda name, os_name=None: tmp_path / f"{name}.exe")
    assert cli._rust_hook("nt") is None
    (tmp_path / "cordon-hook.exe").write_bytes(b"")
    assert cli._rust_hook("nt") == tmp_path / "cordon-hook.exe"


def test_binary_command_counts_as_cordon_and_reinstall_swaps_cleanly(rust_command: str):
    assert is_cordon_cmd(rust_command)
    assert is_cordon_cmd(f'bash -c "{rust_command}"')
    python_command = '"/v/cordon" hook'
    rust = agents.nested_settings(agents.CODEX, rust_command)
    python = agents.nested_settings(agents.CODEX, python_command)
    for first, second, expected in ((python, rust, rust_command), (rust, python, python_command)):
        merged = agents.merge_nested(agents.merge_nested({}, first), second)
        for groups in merged["hooks"].values():
            assert [h["command"] for g in groups for h in g["hooks"]] == [expected]


# -- the built binary, end to end -----------------------------------------------------------------

needs_binary = pytest.mark.skipif(_built() is None, reason="cordon-hook not built (cargo build in rust/)")


@pytest.fixture
def served(tmp_path: Path):
    instance = daemon_module.Daemon(tmp_path / "default", interval=0.05)
    server = daemon_module.make_server(instance, 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()
    instance.shutdown()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run(payload: dict, port: int, run_root: Path, **env: str) -> subprocess.CompletedProcess:
    full_env = {k: v for k, v in os.environ.items() if not k.startswith("CORDON_")}
    full_env.update(CORDON_PORT=str(port), **env)
    body = b"\xef\xbb\xbf" + json.dumps(payload).encode()  # PowerShell-style BOM must be stripped
    command = [str(_built()), "--python", sys.executable, "--run-root", str(run_root)]
    return subprocess.run(command, input=body, capture_output=True, env=full_env, timeout=60)


PRE = {"hook_event_name": "PreToolUse", "session_id": "rs", "tool_name": "Bash", "tool_input": {"command": "ls"}}


@needs_binary
def test_binary_posts_to_the_daemon(served: int, tmp_path: Path):
    proc = _run(PRE, served, tmp_path / "runs")
    assert proc.returncode == 0 and proc.stdout == b""
    markers = list(read_jsonl(tmp_path / "runs" / "rs" / MARKERS_FILENAME))
    assert [m["event"] for m in markers] == ["tool_start"]
    assert not markers[0].get("hook_overhead_ms")  # written by the daemon, not a Python hook process


@needs_binary
def test_binary_falls_back_to_python_when_daemon_is_down(tmp_path: Path):
    proc = _run({**PRE, "hook_event_name": "PostToolUse"}, _free_port(), tmp_path / "runs")
    assert proc.returncode == 0 and proc.stdout == b""
    markers = list(read_jsonl(tmp_path / "runs" / "rs" / MARKERS_FILENAME))
    assert [m["event"] for m in markers] == ["tool_end"]


@needs_binary
def test_binary_honours_disable_and_empty_stdin(served: int, tmp_path: Path):
    assert _run(PRE, served, tmp_path / "runs", CORDON_DISABLE="1").returncode == 0
    assert not (tmp_path / "runs").exists()
    empty = subprocess.run([str(_built())], input=b"  \n", capture_output=True, timeout=30)
    assert empty.returncode == 0 and empty.stdout == b""
