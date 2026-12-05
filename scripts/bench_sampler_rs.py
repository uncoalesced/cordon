# Engineered by uncoalesced
"""Bake-off: psutil TreeSampler vs rust/cordon-sampler on one live process tree.

    python scripts/bench_sampler_rs.py [--kids 30] [--ticks 300] [--rounds 3] [--bin PATH]

Spawns a root with --kids children (every third one with a grandchild), each holding 8 MB and
sleeping. Then:
  speed:    rounds alternate Python and Rust, each a fresh sampler doing --ticks sample_once()
            calls 50 ms apart (unique memory every 4th tick, procs.jsonl written, as in a run).
            Wall time per tick (p50/p95) and CPU (this thread + the Rust child) per tick.
  accuracy: 20 times, read the tree with psutil, then the binary, then psutil again. The pid
            sets must be identical; rss/private within 1% of the psutil band; created within
            1 ms; CPU seconds within one 15.625 ms scheduler tick of the band.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

from cordon.wrapper.sampler import NativeTreeSampler, TreeSampler, native_sampler_path
from cordon.wrapper.schema import JsonlWriter

ROOT = Path(__file__).resolve().parent.parent
HOLD = "import sys,time,subprocess; b=bytearray(8<<20); b[::4096]=b'\\1'*len(b[::4096]); "
TICK_S = 1 / 64  # Windows scheduler tick: CPU times move in these steps
MEM_TOL = 0.01


def spawn_tree(kids: int) -> subprocess.Popen[bytes]:
    grandchild = HOLD + "time.sleep(3600)"
    child = HOLD + f"g=sys.argv[1]=='1' and subprocess.Popen([sys.executable,'-c',{grandchild!r}]); time.sleep(3600)"
    root = (
        "import sys,subprocess,time\n"
        f"ps=[subprocess.Popen([sys.executable,'-c',{child!r},str(int(i%3==0))]) for i in range({kids})]\n"
        "time.sleep(3600)\n"
    )
    # The base interpreter, not a venv's python.exe: that one is a launcher that doubles every process.
    proc = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c", root])
    want = 1 + kids + len(range(0, kids, 3))
    deadline = time.time() + 60
    while time.time() < deadline:
        if len(psutil.Process(proc.pid).children(recursive=True)) + 1 >= want:
            time.sleep(1.0)  # let every child finish touching its 8 MB
            return proc
        time.sleep(0.2)
    kill_tree(proc)
    raise RuntimeError("tree did not come up")


def kill_tree(proc: subprocess.Popen[bytes]) -> None:
    # Children first, collected before anything dies, so nothing is orphaned mid-walk.
    try:
        procs = psutil.Process(proc.pid).children(recursive=True)
    except psutil.Error:
        procs = []
    for p in reversed(procs):
        try:
            p.kill()
        except psutil.Error:
            pass
    proc.kill()
    psutil.wait_procs(procs, timeout=10)


def pct(values: list[float], q: float) -> float:
    return statistics.quantiles(values, n=100)[q - 1] if len(values) > 1 else values[0]


def speed_round(kind: str, binary: str, root: int, born: float, ticks: int, out: Path) -> dict[str, float]:
    with JsonlWriter(out / f"procs-{kind}.jsonl") as procs:
        # Every tree process is a kid: the worst case, each one recorded in procs.jsonl.
        kw = {"procs_writer": procs, "kids_since": born - 1.0}
        sampler = NativeTreeSampler(binary, root, **kw) if kind == "rust" else TreeSampler(root, **kw)
        walls, cpus, n = [], [], 0
        for _ in range(ticks):
            w0, c0 = time.perf_counter(), time.thread_time()
            sample = sampler.sample_once()
            walls.append((time.perf_counter() - w0) * 1000)
            cpus.append(time.thread_time() - c0)
            n = sample.n_procs
            time.sleep(0.05)
        child_cpu = 0.0
        native = getattr(sampler, "_native", None)
        if native is not None:
            t = psutil.Process(native.pid).cpu_times()
            child_cpu = t.user + t.system
            sampler.close()
    return {
        "p50": statistics.median(walls),
        "p95": pct(walls, 95),
        "cpu_ms": (sum(cpus) + child_cpu) / ticks * 1000,
        "cpu_s": sum(cpus) + child_cpu,
        "procs": n,
        "fallback": float(kind == "rust" and native is None),
    }


def psutil_read(root: int) -> dict[int, tuple[int, int, float, float]]:
    r = psutil.Process(root)
    out = {}
    for p in [r, *r.children(recursive=True)]:
        with p.oneshot():
            mi, ct = p.memory_info(), p.cpu_times()
            out[p.pid] = (mi.rss, getattr(mi, "private", mi.rss), ct.user + ct.system, p.create_time())
    return out


def accuracy(binary: str, root: int, checks: int = 20) -> dict[str, float]:
    proc = subprocess.Popen([binary, str(root), "0"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    worst = {"pid_mismatch": 0.0, "rss_err_pct": 0.0, "private_err_pct": 0.0, "created_err_ms": 0.0, "cpu_err_ms": 0.0}
    try:
        for _ in range(checks):
            before = psutil_read(root)
            proc.stdin.write(b"\n")  # type: ignore[union-attr]
            proc.stdin.flush()  # type: ignore[union-attr]
            rows = {r["pid"]: r for r in json.loads(proc.stdout.readline())["procs"]}  # type: ignore[union-attr]
            after = psutil_read(root)
            if set(rows) != set(before) or set(rows) != set(after):
                worst["pid_mismatch"] += 1
                continue

            def band_err(value: float, a: float, b: float) -> float:
                lo, hi = min(a, b), max(a, b)
                return 0.0 if lo <= value <= hi else min(abs(value - lo), abs(value - hi))

            for pid, row in rows.items():
                b, a = before[pid], after[pid]
                for i, key, field in ((0, "rss_err_pct", "rss"), (1, "private_err_pct", "private")):
                    err = band_err(row[field], b[i], a[i]) / max(b[i], 1) * 100
                    worst[key] = max(worst[key], err)
                worst["cpu_err_ms"] = max(worst["cpu_err_ms"], band_err(row["cpu_s"], b[2], a[2]) * 1000)
                worst["created_err_ms"] = max(worst["created_err_ms"], abs(row["created"] - b[3]) * 1000)
            time.sleep(0.1)
    finally:
        proc.kill()
    return worst


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kids", type=int, default=30)
    ap.add_argument("--ticks", type=int, default=300)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--bin", default=None)
    args = ap.parse_args()
    binary = args.bin or native_sampler_path() or str(ROOT / "rust" / "target" / "release" / "cordon-sampler.exe")

    tree = spawn_tree(args.kids)
    try:
        born = psutil.Process(tree.pid).create_time()
        acc = accuracy(binary, tree.pid)
        results: dict[str, list[dict[str, float]]] = {"python": [], "rust": []}
        with tempfile.TemporaryDirectory() as tmp:
            for _ in range(args.rounds):
                for kind in ("python", "rust"):
                    results[kind].append(speed_round(kind, binary, tree.pid, born, args.ticks, Path(tmp)))
    finally:
        kill_tree(tree)

    print(
        f"platform {sys.platform}, tree {results['python'][0]['procs']:.0f} processes, {args.ticks} ticks x {args.rounds} rounds\n"
    )
    print("| sampler | round | p50 ms/tick | p95 ms/tick | CPU ms/tick | CPU s total |\n|---|---|---|---|---|---|")
    for kind in ("python", "rust"):
        for i, r in enumerate(results[kind], 1):
            note = " (fell back to psutil)" if r["fallback"] else ""
            print(f"| {kind}{note} | {i} | {r['p50']:.2f} | {r['p95']:.2f} | {r['cpu_ms']:.2f} | {r['cpu_s']:.3f} |")
    for kind in ("python", "rust"):
        rs = results[kind]
        print(
            f"| {kind} | median | {statistics.median(r['p50'] for r in rs):.2f} | "
            f"{statistics.median(r['p95'] for r in rs):.2f} | {statistics.median(r['cpu_ms'] for r in rs):.2f} | "
            f"{statistics.median(r['cpu_s'] for r in rs):.3f} |"
        )
    print("\naccuracy vs psutil (worst over 20 bracketed reads):")
    print(json.dumps({k: round(v, 3) for k, v in acc.items()}))
    ok = (
        acc["pid_mismatch"] == 0
        and acc["rss_err_pct"] <= MEM_TOL * 100
        and acc["private_err_pct"] <= MEM_TOL * 100
        and acc["created_err_ms"] <= 1.0
        and acc["cpu_err_ms"] <= TICK_S * 1000
    )
    print(f"within tolerance: {ok}")


if __name__ == "__main__":
    main()
