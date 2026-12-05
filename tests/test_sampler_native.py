# Engineered by uncoalesced
"""rust/cordon-sampler behind NativeTreeSampler: lookup, parity with psutil, fallback."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

import cordon
from cordon.wrapper import sampler as sampler_module
from cordon.wrapper.sampler import NativeTreeSampler, TreeSampler, native_sampler_path
from cordon.wrapper.schema import PROCS_FILENAME, SAMPLES_FILENAME, JsonlWriter, read_jsonl

ROOT = Path(__file__).resolve().parents[1]
CRATE = ROOT / "rust" / "cordon-sampler"


def _built() -> Path | None:
    for profile in ("release", "debug"):
        path = ROOT / "rust" / "target" / profile / "cordon-sampler.exe"
        if path.is_file():
            return path
    return None


needs_binary = pytest.mark.skipif(
    sys.platform != "win32" or _built() is None, reason="cordon-sampler reads Windows process tables; not built"
)


def test_crate_version_matches_package():
    cargo = (CRATE / "Cargo.toml").read_text(encoding="utf-8")
    assert re.search(r'^version = "([^"]+)"', cargo, re.M).group(1) == cordon.__version__


def test_lookup_honours_env_and_ignores_a_missing_file(monkeypatch, tmp_path: Path):
    fake = tmp_path / "cordon-sampler.exe"
    monkeypatch.setenv(sampler_module.ENV_SAMPLER_BIN, str(fake))
    assert native_sampler_path() is None
    fake.write_bytes(b"")
    assert native_sampler_path() == str(fake)


def test_broken_binary_falls_back_to_psutil(tmp_path: Path):
    # A program that exits at once: the first tick reads EOF and psutil takes over for good.
    with JsonlWriter(tmp_path / PROCS_FILENAME) as procs:
        sampler = NativeTreeSampler(sys.executable, os.getpid(), procs_writer=procs)
        first = sampler.sample_once()
        second = sampler.sample_once()
    assert sampler._native is None
    assert first.n_procs >= 1 and second.n_procs >= 1 and first.mem_mb > 0


def test_missing_binary_falls_back_to_psutil(tmp_path: Path):
    sampler = NativeTreeSampler(str(tmp_path / "nope.exe"), os.getpid())
    assert sampler._native is None
    assert sampler.sample_once().n_procs >= 1


def test_reduce_treats_the_binary_as_cordons_own():
    from cordon.wrapper.schema import is_cordon_cmd

    assert is_cordon_cmd(r"C:\venv\Scripts\cordon-sampler.exe 4242 1796289435.4")


@pytest.fixture
def child_tree():
    code = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); time.sleep(60)"
    child = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c", code])
    deadline = time.time() + 20
    import psutil

    while len(psutil.Process(child.pid).children()) < 1 and time.time() < deadline:
        time.sleep(0.05)
    yield child
    for p in psutil.Process(child.pid).children(recursive=True):
        p.kill()
    child.kill()
    child.wait()


@needs_binary
def test_native_sample_matches_psutil(child_tree, tmp_path: Path):
    since = time.time() - 30
    with (
        JsonlWriter(tmp_path / "py.jsonl") as py_procs,
        JsonlWriter(tmp_path / "rs.jsonl") as rs_procs,
    ):
        py = TreeSampler(child_tree.pid, procs_writer=py_procs, kids_since=since)
        rs = NativeTreeSampler(str(_built()), child_tree.pid, procs_writer=rs_procs, kids_since=since)
        try:
            for _ in range(3):
                a, b = py.sample_once(), rs.sample_once()
                time.sleep(0.05)
            assert rs._native is not None  # it never fell back
        finally:
            rs.close()
    assert a.n_procs == b.n_procs == 2
    assert set(a.kids) == set(b.kids)
    assert b.mem_mb == pytest.approx(a.mem_mb, rel=0.05)
    assert b.mem_mb_unique == pytest.approx(a.mem_mb_unique, rel=0.05)
    strip = lambda rows: sorted((r["pid"], r["ppid"], r["created"], r["name"], r["cmd"]) for r in rows)  # noqa: E731
    assert strip(read_jsonl(tmp_path / "rs.jsonl")) == strip(read_jsonl(tmp_path / "py.jsonl"))


@needs_binary
def test_short_lived_kids_neither_leak_handles_nor_linger():
    """Tool shells exit seconds after they start. The binary holds a handle per cached process,
    so an exited one must leave the cache (no zombie pinned, no dead pid kept in kids)."""
    import psutil

    churn = (
        "import subprocess,sys,time\nn=0\nt=time.time()\n"
        "while time.time()-t<3: subprocess.run(['cmd','/c','exit']); n+=1\n"
        "print(n, flush=True)\ntime.sleep(60)\n"
    )
    root = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c", churn], stdout=subprocess.PIPE)
    sampler = NativeTreeSampler(str(_built()), root.pid, kids_since=time.time() - 5)
    try:
        sampler.sample_once()
        handles = [psutil.Process(sampler._native.pid).num_handles()]
        deadline = time.time() + 3.5  # the root churns for 3 s
        while time.time() < deadline:
            sampler.sample_once()
            handles.append(psutil.Process(sampler._native.pid).num_handles())
            time.sleep(0.02)
        spawned = int(root.stdout.readline())
        last = sampler.sample_once()
        assert sampler._native is not None
    finally:
        sampler.close()
        root.kill()
        root.wait()
    assert spawned > 20
    assert max(handles) - handles[0] < 20  # flat, not one per exited child
    assert last.n_procs == 1 and last.kids is None  # only the (sleeping) root is left


@needs_binary
def test_run_sampler_uses_the_binary(monkeypatch, child_tree, tmp_path: Path):
    monkeypatch.setenv(sampler_module.ENV_SAMPLER_BIN, str(_built()))
    started = []
    real = NativeTreeSampler.__init__

    def spy(self, *args, **kwargs):
        started.append(args[0])
        real(self, *args, **kwargs)

    monkeypatch.setattr(NativeTreeSampler, "__init__", spy)
    written = sampler_module.run_sampler(tmp_path, child_tree.pid, interval=0.02, max_duration_s=0.3)
    assert started == [str(_built())]
    assert written > 0 and len(list(read_jsonl(tmp_path / SAMPLES_FILENAME))) == written
