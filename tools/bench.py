"""Time load, analyze and render on seeded synthetic histories.

    python tools/bench.py [--tests 300 1000] [--repeat 3]

Each size is generated once into a temp folder, then timed `repeat` times; the table shows
the median and the best of each stage. The first load after generation is a warm file cache.
"""

from __future__ import annotations

import argparse
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from flake_hunter import html_report, loader, synth  # noqa: E402
from flake_hunter.analysis import Settings, analyze  # noqa: E402


def bench(n_tests: int, repeat: int) -> dict[str, object]:
    with tempfile.TemporaryDirectory() as tmp:
        synth.generate(tmp, seed=7, n_tests=n_tests)
        times: dict[str, list[float]] = {"load": [], "analyze": [], "render": []}
        records = files = 0
        for _ in range(repeat):
            t0 = time.perf_counter()
            loaded = loader.load([Path(tmp) / "history"], Path(tmp) / "runs.csv")
            t1 = time.perf_counter()
            report = analyze(loaded, Settings())
            t2 = time.perf_counter()
            html_report.render(report)
            t3 = time.perf_counter()
            times["load"].append(t1 - t0)
            times["analyze"].append(t2 - t1)
            times["render"].append(t3 - t2)
            records, files = loaded.records, loaded.files
    return {"tests": n_tests, "records": records, "files": files, "times": times}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tests", type=int, nargs="+", default=[300, 1000])
    ap.add_argument("--repeat", type=int, default=3)
    args = ap.parse_args()
    print(f"python {platform.python_version()} on {platform.system()} {platform.machine()}")
    print(f"{'tests':>6} {'records':>9} {'files':>6}  {'stage':<8} {'median s':>9} {'best s':>7}"
          f" {'records/s':>10}")
    for n in args.tests:
        r = bench(n, args.repeat)
        total = [sum(v) for v in zip(*r["times"].values(), strict=True)]
        for stage, vals in [*r["times"].items(), ("total", total)]:
            med = statistics.median(vals)
            print(f"{r['tests']:>6} {r['records']:>9,} {r['files']:>6}  {stage:<8} {med:>9.2f}"
                  f" {min(vals):>7.2f} {r['records'] / med:>10,.0f}")


if __name__ == "__main__":
    main()
