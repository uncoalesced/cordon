# Engineered by uncoalesced

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cordon.redact import redact


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        (r'"C:\Users\Ada Lovelace\.local\bin\rtk.exe" hook claude', r'"~\.local\bin\rtk.exe" hook claude'),
        (r"C:\Users\ADALOV~1\AppData\Local\Temp\x.txt", r"~\AppData\Local\Temp\x.txt"),
        ("cd C:/Users/ada/proj && ls", "cd ~/proj && ls"),
        (r"type C:\\Users\\ada\\notes.md", r"type ~\\notes.md"),
        ("ls /c/Users/ada/proj", "ls ~/proj"),
        ("ls /mnt/c/Users/ada/proj", "ls ~/proj"),
        ("cat /home/ada/.bashrc", "cat ~/.bashrc"),
        ("open /Users/ada/Desktop/a.png", "open ~/Desktop/a.png"),
        (r"dir C:\Users\ada", "dir ~"),
    ],
)
def test_home_folders_become_tilde(raw: str, clean: str):
    assert redact(raw) == clean


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("export OPENAI_API_KEY=sk-proj-abcdefghij1234567890XYZ", "export OPENAI_API_KEY=<redacted>"),
        ("curl -H 'x-api-key: sk-ant-api03-abcdefghijklmnopqrstuv'", "curl -H 'x-api-key: <redacted>'"),
        ("git clone https://ghp_" + "a" * 36 + "@github.com/o/r", "git clone https://<redacted>@github.com/o/r"),
        ("echo github_pat_11ABCDEFG0123456789_abcdefghij", "echo <redacted>"),
        ("aws s3 ls # AKIAIOSFODNN7EXAMPLE", "aws s3 ls # <redacted>"),
        ("curl -H 'Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.e30.abc'", "curl -H 'Authorization: Bearer <redacted>'"),
        ("curl -H 'Authorization: Basic dXNlcjpwYXNz'", "curl -H 'Authorization: Basic <redacted>'"),
        ("tool --token=abc123def456", "tool --token=<redacted>"),
        ("tool --token abc123def456 --verbose", "tool --token <redacted> --verbose"),
        ("mysql --password hunter2", "mysql --password <redacted>"),
        ("psql 'host=db password=hunter2 user=x'", "psql 'host=db password=<redacted> user=x'"),
        ("GITHUB_TOKEN=0123456789abcdef0123456789abcdef npm publish", "GITHUB_TOKEN=<redacted> npm publish"),
        ('{"api_key": "AbC123xyz987"}', '{"api_key": "<redacted>"}'),
        ("git remote add o https://bob:s3cret@example.com/r.git", "git remote add o https://<redacted>@example.com/r.git"),
        ("xoxb-1234567890-abcdefghij", "<redacted>"),
        ("key AIza" + "B" * 35, "key <redacted>"),
    ],
)
def test_secrets_are_redacted(raw: str, clean: str):
    assert redact(raw) == clean


def test_emails_are_redacted():
    assert redact('git commit --author "Ada <ada.l+x@example.co.uk>"') == 'git commit --author "Ada <<email>>"'
    assert redact("git -c user.email=ada@example.com commit") == "git -c user.email=<email> commit"


@pytest.mark.parametrize(
    "ordinary",
    [
        "git push git@github.com:owner/repo.git",
        "npm i react@18.3.1 @types/node",
        r"C:\Program Files\Git\bin\bash.exe -c 'ls'",
        r"C:\Users\Public\Documents\a.txt",
        "ls /usr/lib/x86_64-linux-gnu /opt/home/x",
        "python train.py --max_tokens=4096 --tokenizer=gpt2",
        "echo $GITHUB_TOKEN && export TOKEN=$SECRET_FROM_VAULT",
        "rg -n 'password' src/",
        "pytest -k test_token_refresh tests/",
        "ssh user@localhost",
        "E:\\Parentheses\\cordon\\runs",
        "Read the Basic usage section",
        "sk-short",
        "",
    ],
)
def test_ordinary_commands_are_left_alone(ordinary: str):
    assert redact(ordinary) == ordinary


@pytest.mark.parametrize(
    "raw",
    [
        r"C:\Users\Ada Lovelace\x --token abc123def --password=p https://u:p@h.io a@b.com",
        "Authorization: Bearer abcdefghijkl /home/ada/x",
    ],
)
def test_redact_is_idempotent(raw: str):
    once = redact(raw)
    assert redact(once) == once
    assert "Ada" not in once and "abcdefghijkl" not in once


def test_this_machines_home_is_redacted_even_without_a_separator(monkeypatch: pytest.MonkeyPatch):
    import cordon.redact as module

    monkeypatch.setattr(module, "_HOME_LITERALS", ["D:\\Homes\\Ada Lovelace", "D:/Homes/Ada Lovelace"])
    assert module.redact("cd D:\\Homes\\Ada Lovelace") == "cd ~"
    assert module.redact("ls D:/Homes/Ada Lovelace/src") == "ls ~/src"
    assert module.redact("ls D:/Homes/Ada Lovelacex") == "ls D:/Homes/Ada Lovelacex"


SECRET_ARG = "--token=0123456789abcdefSECRET"
HOME_ARG = r"C:\Users\Ada Lovelace\proj\train.py"


def test_a_written_run_holds_no_raw_home_path_or_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Markers, procs.jsonl, hooks.json, cordon.log and the reducer output are all scrubbed."""
    from cordon.wrapper import hook as hook_module
    from cordon.wrapper.hookconfig import write_snapshot
    from cordon.wrapper.logging_setup import get_logger, log_failure
    from cordon.wrapper.reduce import reduce_run
    from cordon.wrapper.sampler import TreeSampler
    from cordon.wrapper.schema import PROCS_FILENAME, SAMPLES_FILENAME, JsonlWriter

    monkeypatch.setattr(hook_module, "spawn_sampler", lambda *a: None)
    monkeypatch.setattr(hook_module, "spawn_finalize", lambda *a: None)
    command = f"python {HOME_ARG} {SECRET_ARG} && git -c user.email=ada@example.com commit"
    payload = {
        "session_id": "s1",
        "cwd": r"C:\Users\Ada Lovelace\proj",
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    hook_module.handle({**payload, "hook_event_name": "SessionStart"}, run_root=tmp_path)
    hook_module.handle({**payload, "hook_event_name": "PreToolUse"}, run_root=tmp_path)
    run_dir = tmp_path / "s1"

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)", HOME_ARG, SECRET_ARG])
    try:
        with JsonlWriter(run_dir / SAMPLES_FILENAME) as samples, JsonlWriter(run_dir / PROCS_FILENAME) as procs:
            sampler = TreeSampler(root_pid=os.getpid(), writer=samples, procs_writer=procs)
            deadline = time.monotonic() + 10
            while child.pid not in sampler._kid_include and time.monotonic() < deadline:
                samples.write(sampler.sample_once())
                time.sleep(0.05)
    finally:
        child.kill()
        child.wait()
    post = {**payload, "hook_event_name": "PostToolUse", "tool_response": {"exit_code": 0}}
    hook_module.handle(post, run_root=tmp_path)

    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    hooks = {"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": f"node {HOME_ARG} {SECRET_ARG}"}]}]}}
    (home / ".claude" / "settings.json").write_text(json.dumps(hooks), encoding="utf-8")
    write_snapshot(run_dir, r"C:\Users\Ada Lovelace\proj", home=home)
    log_failure(get_logger("test"), "spawn failed", command=command)
    reduce_run(run_dir)

    procs_text = (run_dir / PROCS_FILENAME).read_text(encoding="utf-8")
    assert "<redacted>" in procs_text, "the child was not recorded"
    for path in run_dir.iterdir():
        text = path.read_text(encoding="utf-8")
        for leak in ("Ada", "0123456789abcdefSECRET", "ada@example.com"):
            assert leak not in text, f"{path.name} leaks {leak!r}"
    assert (run_dir / "markers.jsonl").read_text(encoding="utf-8").count(r"~\\proj") >= 2
