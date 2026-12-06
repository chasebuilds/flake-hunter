"""Command line: `flake-hunter scan` and `flake-hunter demo`.

Exit codes: 0 done; 1 --fail-on-new-flakes found a flaky test not in the baseline;
2 usage or input error (bad option, missing path, bad runs.csv, no reports found);
3 reports were found but none could be read.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__, html_report, junit, meta, outputs, synth
from .analysis import Settings, analyze
from .loader import load

FORMATS = ("html", "json", "md", "yaml", "badge")
FILES = {"html": ["report.html"], "json": ["report.json"], "md": ["summary.md"],
         "yaml": ["quarantine.yaml", "quarantine.json"], "badge": ["badge.svg"]}


class UsageError(Exception):
    pass


def _since(raw: str) -> datetime:
    dt = meta.parse_time(raw)
    if dt is None:
        raise argparse.ArgumentTypeError(f"not a date: {raw!r} (use 2026-09-01 or ISO 8601)")
    return dt


def _prior(raw: str) -> tuple[float, float]:
    try:
        a, b = (float(x) for x in raw.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("use two numbers: --prior 0.5,49.5") from None
    if a <= 0 or b <= 0:
        raise argparse.ArgumentTypeError("prior parameters must be positive")
    return a, b


def _formats(raw: str) -> list[str]:
    out = [f.strip().lower() for f in raw.split(",") if f.strip()]
    if "all" in out:
        return list(FORMATS)
    bad = [f for f in out if f not in FORMATS]
    if bad or not out:
        raise argparse.ArgumentTypeError(f"unknown format(s) {', '.join(bad) or '(none)'}; "
                                         f"choose from {', '.join(FORMATS)}")
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="flake-hunter",
                                description="Find flaky tests in CI history (JUnit XML).")
    p.add_argument("--version", action="version", version=f"flake-hunter {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scan", help="analyze JUnit XML reports and write the outputs")
    s.add_argument("inputs", nargs="+", help="report files or directories (searched for *.xml)")
    s.add_argument("--runs", help="runs.csv with one row per report file, directory or glob")
    s.add_argument("--name-pattern", help="regex with named groups (run_id, commit, branch, os, "
                   "job, started, attempt) matched against each report's relative path")
    s.add_argument("--since", type=_since, help="only runs that started at or after this time")
    s.add_argument("--branch", help="only runs on this branch")
    s.add_argument("--min-runs", type=int, default=5,
                   help="tests with fewer results are listed as 'too few runs' (default 5)")
    s.add_argument("--out", default="flake-report", help="output directory (default flake-report)")
    s.add_argument("--format", type=_formats, default=list(FORMATS),
                   help="comma list of html,json,md,yaml,badge or all (default all)")
    s.add_argument("--baseline", help="an earlier quarantine.json or report.json; flaky tests "
                   "not in it are 'new'")
    s.add_argument("--fail-on-new-flakes", action="store_true",
                   help="exit 1 when a flaky test is not in the baseline (every flaky test is "
                   "new when there is no baseline)")
    s.add_argument("--prior", type=_prior, default=(0.5, 49.5),
                   help="Beta prior a,b for the flake rate (default 0.5,49.5: mean 1%%)")
    s.add_argument("--max-file-mb", type=float, default=junit.MAX_BYTES / 1048576,
                   help="refuse report files larger than this (default 512)")
    s.add_argument("--strict", action="store_true",
                   help="stop at the first unreadable report instead of skipping it")
    s.add_argument("--title", default="flake-hunter report", help="dashboard title")
    s.add_argument("--quiet", action="store_true", help="print nothing but errors")

    d = sub.add_parser("demo", help="write a seeded synthetic CI history to try the tool on")
    d.add_argument("out", nargs="?", default="flake-demo", help="output directory")
    d.add_argument("--seed", type=int, default=7)
    d.add_argument("--tests", type=int, default=300)
    return p


def _baseline(path: str) -> set[str]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UsageError(f"cannot read baseline {path}: {exc}") from None
    if isinstance(data, dict) and isinstance(data.get("quarantine"), list):
        return {str(x.get("test")) for x in data["quarantine"] if isinstance(x, dict)}
    if isinstance(data, dict) and isinstance(data.get("tests"), list):
        return {str(t.get("id")) for t in data["tests"]
                if isinstance(t, dict) and t.get("status") == "flaky"}
    raise UsageError(f"{path} is not a flake-hunter quarantine.json or report.json")


def _print_summary(report: dict[str, Any], elapsed: float, out: Path,
                   written: list[str]) -> None:
    summ = report["summary"]
    st = summ["statuses"]
    inp = report["input"]
    print(f"flake-hunter {__version__}: {inp['records']:,} results from {inp['files']} files, "
          f"{summ['runs']} runs, {summ['tests']} tests in {elapsed:.2f}s")
    print(f"  {st['flaky']} flaky, {st['fixed']} likely fixed, {st['suspect']} suspect, "
          f"{st['broken']} broken, {st['stable']} stable, {st['insufficient']} too few runs")
    flaky = [t for t in report["tests"] if t["status"] == "flaky"][:10]
    for t in flaky:
        print(f"  {outputs.pct(t['score']):>6}  {t['flakes']:>4}/{t['scored_runs']:<5} "
              f"{outputs.shorten(str(t['id']), 80)}")
    skipped = inp["skipped_files"]
    if skipped:
        print(f"  skipped {len(skipped)} unreadable file(s), first: {skipped[0]['file']}: "
              f"{skipped[0]['reason']}")
    for w in inp["warnings"][:5]:
        print(f"  note: {w}")
    print(f"  wrote {', '.join(written)} to {out.as_posix()}")


def scan(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    if args.min_runs < 1:
        raise UsageError("--min-runs must be at least 1")
    if not args.max_file_mb > 0:
        raise UsageError("--max-file-mb must be greater than 0")
    baseline = _baseline(args.baseline) if args.baseline else None
    try:
        loaded = load(args.inputs, args.runs, args.name_pattern, since=args.since,
                      branch=args.branch, strict=args.strict,
                      max_bytes=int(args.max_file_mb * 1048576))
    except (FileNotFoundError, meta.MetaError, junit.JUnitError) as exc:
        raise UsageError(str(exc)) from None
    if loaded.files == 0 and not loaded.skipped:
        raise UsageError("no *.xml report files found in " + ", ".join(args.inputs))
    if loaded.files == 0:
        first = loaded.skipped[0]
        print(f"flake-hunter: none of {len(loaded.skipped)} report file(s) could be read; "
              f"first: {first['file']}: {first['reason']}", file=sys.stderr)
        return 3
    settings = Settings(prior_a=args.prior[0], prior_b=args.prior[1], min_runs=args.min_runs)
    report = analyze(loaded, settings)
    flaky_ids = [str(t["id"]) for t in report["tests"] if t["status"] == "flaky"]  # type: ignore[attr-defined]
    new = [t for t in flaky_ids if baseline is None or t not in baseline]
    report["new_flakes"] = new if baseline is not None else None

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    def write(name: str, text: str) -> None:
        (out / name).write_bytes(text.encode("utf-8"))
        written.append(name)

    if "json" in args.format:
        write("report.json", outputs.dump_json(report))
    if "yaml" in args.format:
        write("quarantine.yaml", outputs.quarantine_yaml(report))
        write("quarantine.json", outputs.quarantine_json(report))
    if "md" in args.format:
        write("summary.md", outputs.markdown(report, new if baseline is not None else None))
    if "badge" in args.format:
        write("badge.svg", outputs.badge(len(flaky_ids)))
    if "html" in args.format:
        write("report.html", html_report.render(report, args.title))
    if not args.quiet:
        _print_summary(report, time.perf_counter() - t0, out, written)
    if args.fail_on_new_flakes and new:
        if not args.quiet:
            print(f"  {len(new)} new flaky test(s); exiting 1 (--fail-on-new-flakes)")
        return 1
    return 0


def demo(args: argparse.Namespace) -> int:
    info = synth.generate(args.out, seed=args.seed, n_tests=args.tests)
    out = Path(args.out).as_posix()
    print(f"wrote {info['runs']} runs x {info['tests']} tests ({info['records']:,} results) "
          f"to {out}")
    print(f"next: flake-hunter scan {out}/history --runs {out}/runs.csv --out {out}/report")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            return scan(args)
        return demo(args)
    except UsageError as exc:
        print(f"flake-hunter: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:  # an unwritable --out, a full disk: say so, no traceback
        print(f"flake-hunter: {exc.strerror or exc}: {exc.filename or ''}".rstrip(": "),
              file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
