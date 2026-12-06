"""Build small in-memory CI histories for analysis tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from flake_hunter.analysis import Settings, analyze
from flake_hunter.loader import Loaded
from flake_hunter.model import Case, Run, RunMeta

T0 = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)


def make_run(i: int, commit: str, results: dict[str, str], *, os: str = "linux",
             job: str = "test", attempt: int = 1, at: datetime | None = None,
             times: dict[str, float] | None = None, messages: dict[str, str] | None = None,
             order: list[str] | None = None, branch: str = "main") -> Run:
    """results maps test id to P, F, S or R. Runs are an hour apart unless `at` is given."""
    meta = RunMeta(run_id=str(1000 + i), commit=commit, branch=branch, os=os, job=job,
                   started=at or T0 + timedelta(hours=i), attempt=attempt)
    run = Run(key=f"{1000 + i}#{attempt}|{job}|{os}", meta=meta, files=["r.xml"])
    ids = order or list(results)
    for pos, tid in enumerate(ids):
        outcome = results[tid]
        msg = (messages or {}).get(tid, "AssertionError: boom" if outcome in "FR" else "")
        run.cases.append(Case(test_id=tid, outcome=outcome,
                              time=(times or {}).get(tid, 0.1), message=msg,
                              kind="failure" if outcome == "F" else "",
                              retries=1 if outcome == "R" else 0, file_key="0:r.xml",
                              position=pos))
    return run


def report(runs: list[Run], **settings) -> dict:
    s = Settings(**settings) if settings else Settings()
    return analyze(Loaded(runs=runs, files=len(runs),
                          records=sum(len(r.cases) for r in runs)), s)


def row_of(rep: dict, tid: str) -> dict:
    return next(t for t in rep["tests"] if t["id"] == tid)


def filler(n: int = 3) -> dict[str, str]:
    return {f"stable::t{i}": "P" for i in range(n)}
