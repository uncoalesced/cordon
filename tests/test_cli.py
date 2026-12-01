# Engineered by uncoalesced

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cordon.wrapper import agents
from cordon.wrapper.cli import _hook_command, build_parser, main
from cordon.wrapper.schema import MARKERS_FILENAME, SAMPLES_FILENAME, JsonlWriter, Marker, Sample

HOOK_EVENTS = (*agents.NESTED_EVENTS[agents.CLAUDE_CODE], *agents.EXTRA_EVENTS[agents.CLAUDE_CODE])
_merge_hooks = agents.merge_nested


def hook_settings():
    return agents.nested_settings(agents.CLAUDE_CODE, _hook_command())


def test_hook_settings_covers_every_lifecycle_event():
    settings = hook_settings()
    assert set(settings["hooks"]) == set(HOOK_EVENTS)
    for event in HOOK_EVENTS:
        assert settings["hooks"][event][0]["hooks"][0]["command"].endswith("hook")


def test_merge_hooks_preserves_unrelated_settings():
    existing = {"model": "opus", "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "other"}]}]}}
    merged = _merge_hooks(existing, hook_settings())
    assert merged["model"] == "opus"
    assert len(merged["hooks"]["PreToolUse"]) == 2


def test_merge_hooks_is_idempotent():
    once = _merge_hooks({}, hook_settings())
    twice = _merge_hooks(once, hook_settings())
    assert once == twice


def test_install_hooks_dry_run_writes_nothing(tmp_path: Path, capsys):
    assert main(["install-hooks", "--target", str(tmp_path)]) == 0
    assert not (tmp_path / ".claude" / "settings.json").exists()
    assert "dry run" in capsys.readouterr().out


def test_install_hooks_write_creates_valid_settings(tmp_path: Path):
    assert main(["install-hooks", "--target", str(tmp_path), "--write"]) == 0
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert set(settings["hooks"]) == set(HOOK_EVENTS)


def test_install_hooks_refuses_to_clobber_unreadable_settings(tmp_path: Path):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("{ broken", encoding="utf-8")
    assert main(["install-hooks", "--target", str(tmp_path), "--write"]) == 1
    assert settings_path.read_text(encoding="utf-8") == "{ broken"


def test_install_hooks_agent_codex_writes_hooks_json_and_feature_flag(tmp_path: Path):
    assert main(["install-hooks", "--target", str(tmp_path), "--agent", "codex", "--write"]) == 0
    settings = json.loads((tmp_path / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    assert set(settings["hooks"]) == {"SessionStart", "PreToolUse", "PostToolUse", "SessionEnd"}
    config = (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "codex_hooks = true" in config


def test_install_hooks_agent_codex_preserves_an_existing_feature_table(tmp_path: Path):
    config_path = tmp_path / ".codex" / "config.toml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("[features]\nother_flag = true\n", encoding="utf-8")
    assert main(["install-hooks", "--target", str(tmp_path), "--agent", "codex", "--write"]) == 0
    config = config_path.read_text(encoding="utf-8")
    assert "other_flag = true" in config
    assert "codex_hooks = true" in config


def test_install_hooks_agent_gemini_uses_before_after_tool_events(tmp_path: Path):
    assert main(["install-hooks", "--target", str(tmp_path), "--agent", "gemini", "--write"]) == 0
    settings = json.loads((tmp_path / ".gemini" / "settings.json").read_text(encoding="utf-8"))
    assert set(settings["hooks"]) == {"SessionStart", "BeforeTool", "AfterTool", "SessionEnd"}


def test_install_hooks_agent_cursor_writes_the_flat_shape(tmp_path: Path):
    assert main(["install-hooks", "--target", str(tmp_path), "--agent", "cursor", "--write"]) == 0
    settings = json.loads((tmp_path / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
    assert settings["version"] == 1
    assert "preToolUse" in settings["hooks"]
    assert isinstance(settings["hooks"]["preToolUse"][0]["command"], str)


def test_install_hooks_agent_hermes_writes_yaml_to_the_hermes_home(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(agents.ENV_HERMES_HOME, str(tmp_path))
    assert main(["install-hooks", "--target", "ignored", "--agent", "hermes", "--write"]) == 0

    import yaml

    config = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert set(config["hooks"]) == {"on_session_start", "pre_tool_call", "post_tool_call", "on_session_end"}


def test_install_hooks_agent_hermes_dry_run_writes_nothing(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv(agents.ENV_HERMES_HOME, str(tmp_path))
    assert main(["install-hooks", "--target", "ignored", "--agent", "hermes"]) == 0
    assert not (tmp_path / "config.yaml").exists()
    assert "dry run" in capsys.readouterr().out


def test_wrap_runs_the_command_and_writes_session_markers(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CORDON_RUN_ROOT", str(tmp_path))
    rc = main(["wrap", "--", sys.executable, "-c", "import sys; sys.exit(0)"])
    assert rc == 0

    run_dirs = list(tmp_path.iterdir())
    assert len(run_dirs) == 1
    events = [json.loads(line)["event"] for line in (run_dirs[0] / MARKERS_FILENAME).read_text().splitlines()]
    assert events == ["session_start", "session_end"]


def test_wrap_passes_through_a_nonzero_exit_code(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CORDON_RUN_ROOT", str(tmp_path))
    rc = main(["wrap", "--", sys.executable, "-c", "import sys; sys.exit(3)"])
    assert rc == 3


def test_wrap_without_a_command_is_a_usage_error(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CORDON_RUN_ROOT", str(tmp_path))
    assert main(["wrap", "--"]) == 2


def test_reduce_command_prints_summary(tmp_path: Path, capsys):
    run_dir = tmp_path / "run"
    with JsonlWriter(run_dir / MARKERS_FILENAME) as writer:
        writer.write(Marker(event="tool_start", ts=1.0, session_id="s", call_key="k", tool_type="Bash"))
        writer.write(Marker(event="tool_end", ts=2.0, session_id="s", call_key="k"))
    with JsonlWriter(run_dir / SAMPLES_FILENAME) as writer:
        writer.write(Sample(t=1.5, mem_mb=42.0, cpu_pct=1.0))

    assert main(["reduce", "--run-dir", str(run_dir)]) == 0
    assert json.loads(capsys.readouterr().out)["n_toolcalls"] == 1


def test_sample_command_writes_a_stream(tmp_path: Path):
    run_dir = tmp_path / "run"
    assert (
        main(["sample", "--run-dir", str(run_dir), "--pid", str(os.getpid()), "--interval", "0.01", "--max-duration", "0.15"])
        == 0
    )
    assert (run_dir / SAMPLES_FILENAME).exists()


def test_analyze_on_an_empty_root_still_reports(tmp_path: Path, capsys):
    assert main(["analyze", "--runs", str(tmp_path)]) == 0
    assert "## No dataset yet" in capsys.readouterr().out


def test_analyze_writes_a_report_file(tmp_path: Path):
    out = tmp_path / "docs" / "findings.md"
    assert main(["analyze", "--runs", str(tmp_path / "runs"), "--out", str(out), "--title", "Batch 1"]) == 0
    assert out.read_text(encoding="utf-8").startswith("# Batch 1")


def test_analyze_emits_json(tmp_path: Path, capsys):
    assert main(["analyze", "--runs", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["n_runs"] == 0


def test_analyze_reports_measured_numbers(tmp_path: Path, capsys):
    run_dir = tmp_path / "runs" / "sess"
    with JsonlWriter(run_dir / MARKERS_FILENAME) as writer:
        writer.write(Marker(event="tool_start", ts=1.0, session_id="sess", call_key="k", tool_type="Bash", command="pytest -q"))
        writer.write(Marker(event="tool_end", ts=3.0, session_id="sess", call_key="k"))
    with JsonlWriter(run_dir / SAMPLES_FILENAME) as writer:
        for t, mem in [(0.0, 200.0), (1.5, 900.0), (2.5, 400.0), (4.0, 210.0)]:
            writer.write(Sample(t=t, mem_mb=mem, cpu_pct=20.0))

    assert main(["reduce", "--run-dir", str(run_dir)]) == 0
    capsys.readouterr()
    assert main(["analyze", "--runs", str(tmp_path / "runs"), "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["n_runs"] == 1
    assert payload["n_toolcalls"] == 1
    assert payload["tool_types"][0]["tool_type"] == "Bash"
    assert payload["bash_categories"][0]["tool_type"] == "test"


def test_analyze_aborts_cleanly_when_loading_explodes(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "cordon.analysis.dataset.load_dataset",
        lambda _root: (_ for _ in ()).throw(RuntimeError("disk on fire")),
    )
    assert main(["analyze", "--runs", str(tmp_path)]) == 1


def test_control_probe_reports_this_machine(capsys):
    exit_code = main(["control", "probe"])
    out = capsys.readouterr().out
    assert "enforcement tier:" in out
    assert exit_code in (0, 1)


def test_control_probe_emits_json(capsys):
    main(["control", "probe", "--json"])
    names = {cap["name"] for cap in json.loads(capsys.readouterr().out)}
    assert "sched_ext" in names


def test_control_probe_runs_on_a_host_without_psutil():
    # The probe exists to be the first thing run on an unknown machine, so it must not need
    # psutil, which does not build everywhere (Android is one). Run in a subprocess with psutil
    # blocked at import, because the CLI is already imported in this one.
    script = (
        "import builtins, sys\n"
        "_real = builtins.__import__\n"
        "def _guard(name, *a, **k):\n"
        "    if name == 'psutil' or name.startswith('psutil.'):\n"
        "        raise ImportError('No module named psutil')\n"
        "    return _real(name, *a, **k)\n"
        "builtins.__import__ = _guard\n"
        "from cordon.wrapper.cli import main\n"
        "sys.exit(main(['control', 'probe']))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parent.parent,
    )
    assert "psutil" not in proc.stderr
    assert "enforcement tier:" in proc.stdout
    assert proc.returncode in (0, 1)


def test_control_run_passes_the_exit_code_through():
    assert main(["control", "run", "--", sys.executable, "-c", "raise SystemExit(4)"]) == 4


def test_control_run_maps_a_signal_death_to_128_plus_n(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("cordon.control.guard.run_guarded", lambda *_a, **_k: SimpleNamespace(returncode=-9))
    assert main(["control", "run", "--", "true"]) == 137


def test_control_run_needs_a_command():
    assert main(["control", "run"]) == 2


def test_control_run_records_the_call(tmp_path: Path, capsys):
    record = tmp_path / "control.jsonl"
    argv = ["control", "run", "--hint", "memory:high", "--record", str(record), "--json", "--", sys.executable, "-c", "pass"]
    assert main(argv) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["intent"]["memory_tier"] == "high"
    assert payload["cgroup_name"].startswith("tool_")
    assert record.exists()


def test_control_run_aborts_cleanly_when_the_guard_explodes(monkeypatch):
    monkeypatch.setattr(
        "cordon.control.guard.run_guarded",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("cgroupfs on fire")),
    )
    assert main(["control", "run", "--", "true"]) == 1


def test_control_contend_writes_a_report(tmp_path: Path):
    out = tmp_path / "contention.md"
    assert main(["control", "contend", "--high", "1", "--low", "1", "--work", "20000", "--out", str(out)]) == 0
    assert "Synthetic CPU contention" in out.read_text(encoding="utf-8")


def test_control_contend_aborts_cleanly(monkeypatch):
    monkeypatch.setattr(
        "cordon.control.contention.run_contention",
        lambda **_k: (_ for _ in ()).throw(RuntimeError("no cores")),
    )
    assert main(["control", "contend"]) == 1


def test_parser_requires_a_subcommand(capsys):
    parser = build_parser()
    try:
        parser.parse_args([])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("expected SystemExit")


def _home(monkeypatch, tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv(agents.ENV_HERMES_HOME, raising=False)
    return home


def test_install_hooks_hermes_needs_no_target(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv(agents.ENV_HERMES_HOME, str(tmp_path))
    assert main(["install-hooks", "--agent", "hermes"]) == 0
    assert "--run-root" in capsys.readouterr().out
    assert main(["install-hooks", "--agent", "hermes", "--write"]) == 0
    assert (tmp_path / "config.yaml").exists()


def test_install_hooks_user_scope_writes_every_agent_under_home(tmp_path: Path, monkeypatch):
    home = _home(monkeypatch, tmp_path)
    for agent in agents.AGENT_CHOICES:
        assert main(["install-hooks", "--agent", agent, "--scope", "user", "--write"]) == 0
    expected = [
        home / ".claude" / "settings.json",
        home / ".codex" / "hooks.json",
        home / ".codex" / "config.toml",
        home / ".gemini" / "settings.json",
        home / ".cursor" / "hooks.json",
        home / ".hermes" / "config.yaml",
    ]
    for path in expected:
        assert path.exists(), path
    settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    ensure = settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert ensure.endswith(host_quote(str(user_runs())))
    post = settings["hooks"]["PostToolUse"][0]["hooks"][0]
    assert post["type"] == "http"
    assert parse_qs(urlsplit(post["url"]).query)["run_root"] == [str(user_runs())]
    codex = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    assert codex["hooks"]["PostToolUse"][0]["hooks"][0]["command"].endswith(host_quote(str(user_runs())))


def test_install_hooks_claude_code_defaults_to_the_quiet_daemon(tmp_path: Path):
    assert main(["install-hooks", "--target", str(tmp_path), "--write"]) == 0
    hooks = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]
    start = hooks["SessionStart"][0]["hooks"][0]
    assert start["type"] == "command" and " serve --ensure" in start["command"]
    for event in ("PreToolUse", "PostToolUse", "SessionEnd"):
        hook = hooks[event][0]["hooks"][0]
        assert hook["type"] == "http"
        assert hook["url"].startswith("http://127.0.0.1:") and urlsplit(hook["url"]).path == "/hook"
        assert hook["timeout"] <= 10  # an unreachable daemon must not stall the agent


def test_install_hooks_switching_transport_replaces_instead_of_doubling(tmp_path: Path):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}
    settings_path.write_text(json.dumps({"hooks": {"PreToolUse": [other]}}), encoding="utf-8")
    assert main(["install-hooks", "--target", str(tmp_path), "--transport", "command", "--write"]) == 0
    assert main(["install-hooks", "--target", str(tmp_path), "--write"]) == 0
    pre = json.loads(settings_path.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert pre[0] == other
    assert [h["type"] for group in pre[1:] for h in group["hooks"]] == ["http"]


def test_install_hooks_project_scope_command_transport_has_no_run_root(tmp_path: Path):
    assert main(["install-hooks", "--target", str(tmp_path), "--transport", "command", "--write"]) == 0
    assert "--run-root" not in (tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8")


def host_quote(value: str) -> str:
    from cordon import host

    return host.shell_quote(value)


def user_runs() -> Path:
    from cordon.wrapper.cli import user_run_root

    return user_run_root()
