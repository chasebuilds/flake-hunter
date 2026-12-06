"""Seeded synthetic CI history with planted truths, for the demo, the docs and the tests.

About 300 pytest-style tests over about 400 CI runs on three runners (linux, windows,
macos), with push builds, a nightly build at 02:00 UTC, reruns after failures, randomized
test order, two report files per run and a sidecar runs.csv. Everything comes from one
random.Random(seed); the same seed writes the same bytes on every machine.

Planted truths (see PLANTED):

* timing: fails mostly on windows when the run is under load.
* network: fails during the 02:00 UTC hour (a mirror's maintenance window).
* fixture: four tests that fail together when the database container is slow to start.
* order: fails when a cache-warming test ran earlier in the same process.
* broken: a real regression partway through, never fixed (not flaky).
* fixed: flaky until a fix lands partway through, clean after.
* outage: two runs where a worker crashed and most tests failed.
"""

from __future__ import annotations

import csv
import io
import math
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

START = datetime(2026, 9, 1, tzinfo=UTC)
OSES = ("linux", "windows", "macos")

TIMING = "tests.unit.test_upload::test_progress_callback_fires_within_deadline"
NETWORK = "tests.integration.test_registry::test_fetch_remote_index"
FIXTURE = (
    "tests.integration.test_orders::test_create_order",
    "tests.integration.test_orders::test_cancel_order",
    "tests.integration.test_invoices::test_invoice_totals",
    "tests.integration.test_refunds::test_partial_refund",
)
ORDER = "tests.unit.test_cache::test_cold_start_reports_miss"
ORDER_CULPRIT = "tests.unit.test_cache::test_warm_cache_populates"
BROKEN = "tests.unit.test_dates::test_parse_german_month_names"
FIXED = "tests.integration.test_scheduler::test_retry_backoff_jitter"
WIN_SKIP = "tests.unit.test_proc::test_fork_server_reuses_workers"

PLANTED = {
    "timing": TIMING, "network": NETWORK, "fixture": FIXTURE, "order": ORDER,
    "order_culprit": ORDER_CULPRIT, "broken": BROKEN, "fixed": FIXED,
}
BROKEN_FROM = 0.72  # fraction of push commits after which BROKEN always fails
FIXED_AT = 0.45  # fraction of push commits after which FIXED stops flaking

_UNIT = ["auth", "tokens", "config", "paths", "parser", "render", "format", "units", "cache",
         "upload", "dates", "money", "slug", "retry", "queue", "proc", "diff", "merge",
         "search", "pager", "i18n", "csv_io", "json_io", "events"]
_INTEG = ["registry", "orders", "invoices", "refunds", "scheduler", "webhooks", "accounts",
          "billing", "exports", "audit", "storage", "mailer"]
_VERBS = ["parses", "rejects", "accepts", "rounds", "escapes", "handles", "returns", "keeps",
          "builds", "skips", "merges", "sorts", "caches", "retries", "streams", "validates"]
_NOUNS = ["empty_input", "unicode_names", "large_payload", "nested_keys", "missing_field",
          "trailing_slash", "negative_values", "duplicate_ids", "expired_token", "utc_offsets",
          "zero_rows", "long_lines", "bad_encoding", "default_locale", "max_page_size",
          "partial_batch", "unknown_enum", "case_folding", "leap_years", "big_numbers"]
_BACKGROUND_MSGS = [
    "AssertionError: assert {a} == {b}",
    "KeyError: 'field_{a}'",
    "AssertionError: expected {a} items, got {b}",
]


@dataclass(frozen=True)
class TestSpec:
    id: str
    module: str
    kind: str  # unit | integration
    base_time: float
    noise_rate: float


@dataclass
class RunPlan:
    run_id: int
    attempt: int
    commit: str
    branch: str
    os: str
    job: str
    started: datetime
    commit_index: int
    push_index: int  # index among push commits, for the planted regressions


def _tests(rng: random.Random, n: int) -> list[TestSpec]:
    fixed_ids = {TIMING, NETWORK, *FIXTURE, ORDER, ORDER_CULPRIT, BROKEN, FIXED, WIN_SKIP}
    ids: list[str] = sorted(fixed_ids)
    seen = set(ids)
    while len(ids) < n:
        integ = rng.random() < 0.3
        mod = rng.choice(_INTEG if integ else _UNIT)
        tid = (f"tests.{'integration' if integ else 'unit'}.test_{mod}::test_"
               f"{rng.choice(_VERBS)}_{rng.choice(_NOUNS)}")
        if tid not in seen:
            seen.add(tid)
            ids.append(tid)
    ids.sort()
    noisy = set(rng.sample([t for t in ids if t not in fixed_ids], 5))
    out = []
    for tid in ids:
        module = tid.split("::")[0]
        kind = "integration" if ".integration." in module else "unit"
        base = math.exp(rng.gauss(-3.6, 0.9)) * (6 if kind == "integration" else 1)
        out.append(TestSpec(tid, module, kind, round(base, 4), 0.006 if tid in noisy else 0.0))
    return out


def _sha(rng: random.Random) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(12))


def plan_runs(rng: random.Random, days: int = 42, pushes: int = 72) -> list[RunPlan]:
    """Push builds on weekday afternoons (UTC), a nightly at 02:xx UTC, reruns after failures
    are decided later, once outcomes are known."""
    push_times = []
    for _ in range(pushes):
        day = rng.randrange(days)
        if (START + timedelta(days=day)).weekday() >= 5 and rng.random() < 0.7:
            day = max(0, day - 2)
        hour = min(23, max(6, int(rng.gauss(16, 3.5))))
        push_times.append(START + timedelta(days=day, hours=hour, minutes=rng.randrange(60)))
    push_times.sort()
    commits = []
    for i, t in enumerate(push_times):
        branch = "main" if rng.random() < 0.78 else f"feature/{rng.choice(_UNIT)}-{i}"
        commits.append((t, _sha(rng), branch, i))
    plans: list[RunPlan] = []
    run_id = 7_340_000
    events: list[tuple[datetime, str, str, int]] = []
    for t, sha, branch, i in commits:
        events.append((t, sha, branch, i))
    for d in range(days):
        night = START + timedelta(days=d, hours=2, minutes=rng.randrange(5, 50))
        main = [c for c in commits if c[0] < night and c[2] == "main"]
        if main:
            t0, sha, _, i = main[-1]
            events.append((night, sha, "main", -1 - i))
    events.sort(key=lambda e: e[0])
    commit_index: dict[str, int] = {}
    for t, sha, branch, i in events:
        commit_index.setdefault(sha, len(commit_index))
        nightly = i < 0
        push_index = -1 - i if nightly else i
        for os_name in OSES:
            run_id += rng.randrange(1, 4)
            started = t + timedelta(seconds=rng.randrange(5, 90))
            plans.append(RunPlan(run_id, 1, sha, branch, os_name,
                                 "nightly" if nightly else "test", started,
                                 commit_index[sha], push_index))
    return plans


def _fail_message(rng: random.Random, tid: str, os_name: str) -> str:
    if tid == TIMING:
        return (f"AssertionError: progress callback fired after {rng.randrange(52, 160)} ms, "
                f"deadline 50 ms")
    if tid == NETWORK:
        return ("requests.exceptions.ReadTimeout: HTTPSConnectionPool(host='mirror.example.org',"
                " port=443): Read timed out. (read timeout=10)")
    if tid in FIXTURE:
        return (f"psycopg.OperationalError: connection to server at \"127.0.0.1\", port "
                f"{rng.randrange(54000, 54999)} failed: Connection refused")
    if tid == ORDER:
        return "AssertionError: assert 'hit' == 'miss'"
    if tid == BROKEN:
        return "AssertionError: assert None == datetime.date(2026, 3, 1)"
    if tid == FIXED:
        return (f"AssertionError: backoff {rng.uniform(1.51, 2.4):.3f}s outside "
                f"[0.5, 1.5] after attempt {rng.randrange(2, 6)}")
    a, b = rng.randrange(1, 99), rng.randrange(1, 99)
    return rng.choice(_BACKGROUND_MSGS).format(a=a, b=b)


def _simulate(rng: random.Random, plan: RunPlan, tests: list[TestSpec], pushes: int,
              outage: bool) -> tuple[list[tuple[TestSpec, str, float, str]], float]:
    load = math.exp(rng.gauss(0.12 if plan.os == "windows" else 0.0,
                              0.30 if plan.os == "windows" else 0.18))
    os_factor = {"linux": 1.0, "windows": 1.45, "macos": 1.15}[plan.os]
    fixture_down = rng.random() < 0.07
    order = {k: list(v) for k, v in (("unit", [t for t in tests if t.kind == "unit"]),
                                     ("integration", [t for t in tests
                                                      if t.kind == "integration"]))}
    for v in order.values():
        rng.shuffle(v)
    results = []
    for kind in ("unit", "integration"):
        culprit_seen = False
        for t in order[kind]:
            dur = t.base_time * load * os_factor * math.exp(rng.gauss(0, 0.12))
            p = t.noise_rate
            if t.id == WIN_SKIP and plan.os == "windows":
                results.append((t, "skip", 0.0, "fork() is not available on windows"))
                continue
            if t.id == TIMING:
                p = (0.7 if load > 1.45 else 0.03) if plan.os == "windows" else 0.003
            elif t.id == NETWORK:
                p = 0.55 if plan.started.hour == 2 else 0.008
            elif t.id in FIXTURE:
                p = 0.9 if fixture_down else 0.0
            elif t.id == ORDER:
                p = 0.7 if culprit_seen else 0.004
            elif t.id == BROKEN:
                p = 1.0 if plan.push_index >= int(BROKEN_FROM * pushes) else 0.0
            elif t.id == FIXED:
                p = 0.16 if plan.push_index < int(FIXED_AT * pushes) else 0.0
            if t.id == ORDER_CULPRIT:
                culprit_seen = True
            failed = rng.random() < p
            if outage and rng.random() < 0.65:
                results.append((t, "error", dur, "RuntimeError: worker 'gw1' crashed while "
                                "running the test (exit code -9)"))
                continue
            if failed:
                if t.id == NETWORK:
                    dur = 10.0 + rng.random() * 0.2
                elif t.id == TIMING:
                    dur *= 1.6
                results.append((t, "fail", dur, _fail_message(rng, t.id, plan.os)))
            else:
                results.append((t, "pass", dur, ""))
    return results, load


def _xml(results: list[tuple[TestSpec, str, float, str]], kind: str, started: datetime,
         rng: random.Random) -> str:
    rows = [r for r in results if r[0].kind == kind]
    fails = sum(1 for r in rows if r[1] == "fail")
    errors = sum(1 for r in rows if r[1] == "error")
    skips = sum(1 for r in rows if r[1] == "skip")
    total_time = sum(r[2] for r in rows)
    out = io.StringIO()
    out.write('<?xml version="1.0" encoding="utf-8"?>\n<testsuites name="pytest tests">\n')
    out.write(f'  <testsuite name="pytest" errors="{errors}" failures="{fails}" '
              f'skipped="{skips}" tests="{len(rows)}" time="{total_time:.3f}" '
              f'timestamp="{started.strftime("%Y-%m-%dT%H:%M:%S")}" hostname="runner">\n')
    for t, outcome, dur, msg in rows:
        classname, name = t.id.split("::")
        head = f'    <testcase classname="{classname}" name="{name}" time="{dur:.3f}"'
        if outcome == "pass":
            out.write(head + " />\n")
            continue
        out.write(head + ">\n")
        if outcome == "skip":
            out.write(f"      <skipped type=\"pytest.skip\" message={quoteattr(msg)}>"
                      f"{escape(msg)}</skipped>\n")
        else:
            tag = "error" if outcome == "error" else "failure"
            line = rng.randrange(20, 400)
            body = (f"{msg.split(':')[0]}\n{t.module.replace('.', '/')}.py:{line}: in {name}\n"
                    f"    {msg}")
            out.write(f"      <{tag} message={quoteattr(msg)}>{escape(body)}</{tag}>\n")
        out.write("    </testcase>\n")
    out.write("  </testsuite>\n</testsuites>\n")
    return out.getvalue()


def generate(out_dir: str | Path, seed: int = 7, n_tests: int = 300) -> dict[str, object]:
    """Write history/<run>-<attempt>/junit-{unit,integration}.xml and runs.csv."""
    rng = random.Random(seed)
    root = Path(out_dir)
    tests = _tests(rng, n_tests)
    plans = plan_runs(rng)
    pushes = 1 + max(p.push_index for p in plans)
    outages = set(rng.sample(range(len(plans)), 2))
    rows: list[dict[str, str]] = []
    count = 0
    records = 0
    last_id = max(p.run_id for p in plans)
    queue = list(plans)
    i = 0
    while i < len(queue):
        plan = queue[i]
        results, _ = _simulate(rng, plan, tests, pushes, i in outages)
        folder = f"history/{plan.run_id}-{plan.attempt}"
        for kind in ("unit", "integration"):
            path = root / folder / f"junit-{kind}.xml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_xml(results, kind, plan.started, rng).encode("utf-8"))
        rows.append({"file": folder, "run_id": str(plan.run_id), "attempt": str(plan.attempt),
                     "commit": plan.commit, "branch": plan.branch, "os": plan.os,
                     "job": plan.job,
                     "started_at": plan.started.strftime("%Y-%m-%dT%H:%M:%SZ")})
        records += len(results)
        count += 1
        failed = any(r[1] in ("fail", "error") for r in results)
        if failed and plan.attempt == 1 and plan.job == "test" and rng.random() < 0.5:
            retry = RunPlan(plan.run_id, 2, plan.commit, plan.branch, plan.os, plan.job,
                            plan.started + timedelta(minutes=rng.randrange(12, 45)),
                            plan.commit_index, plan.push_index)
            queue.insert(i + 1, retry)
        i += 1
    rows.sort(key=lambda r: (r["started_at"], int(r["run_id"]), r["attempt"]))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["file", "run_id", "attempt", "commit", "branch", "os",
                                        "job", "started_at"], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    (root / "runs.csv").write_bytes(buf.getvalue().encode("utf-8"))
    return {"runs": count, "tests": len(tests), "records": records, "last_id": last_id,
            "pushes": pushes}
