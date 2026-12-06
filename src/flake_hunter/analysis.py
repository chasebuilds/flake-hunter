"""The analysis: per-test evidence and scores, effects, co-failure clusters, signatures.

Definitions (also in the README):

* A *context* is (commit, runner OS, job). Two results in one context ran the same code in
  the same environment, so a pass and a fail there is the strongest evidence of flakiness,
  as is a test that failed and then passed inside one run (in-run retry).
* A *same-commit flip* is a commit on which the test both passed and failed (any context).
* A *broken stretch* is a run of at least `broken_min_commits` consecutive commits (in the
  test's own history) on which every result was a failure. Those runs are a real breakage,
  not flakes, and are left out of the flake score.
* A *blip* (weak, cross-commit evidence) is a failure whose previous and next results in
  the same OS and job, on other commits, both passed. Code changed in between, so a blip
  alone is never called flaky, only `suspect`.
* The *flake score* is the posterior mean of the per-run flake rate under a Beta prior,
  using every usable run outside broken stretches; a run counts as a flake if the test
  failed in it or needed an in-run retry.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime

from . import __version__, stats
from .loader import Loaded
from .model import FAIL, PASS, RETRIED, SKIP, Run
from .signatures import normalize, sig_id

STATUS_ORDER = ("flaky", "fixed", "suspect", "broken", "stable", "insufficient")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_TIMEOUT = re.compile(r"time[d ]?out|timed out|deadline exceeded", re.I)


@dataclass
class Settings:
    prior_a: float = 0.5
    prior_b: float = 49.5
    level: float = 0.90
    min_runs: int = 5
    alpha: float = 0.05
    mass_failure: float = 0.30
    mass_min_tests: int = 20
    broken_min_commits: int = 3
    env_broken_rate: float = 0.90
    fixed_min_clean: int = 20
    fixed_min_flakes: int = 5
    fixed_p: float = 0.001
    cluster_jaccard: float = 0.40
    cluster_min_co: int = 3
    effects_min_events: int = 3


def _r(x: float | None, nd: int = 6) -> float | None:
    return None if x is None else round(x, nd)


def _sig(x: float, digits: int = 6) -> float:
    """Round to significant digits: keeps tiny p-values meaningful in the JSON."""
    return float(f"{x:.{digits}g}")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat().replace("+00:00", "Z") if dt else None


@dataclass
class _Entry:
    run: int
    outcome: str
    time: float | None
    message: str
    file_key: str
    position: int


@dataclass
class _Test:
    tid: str
    entries: list[_Entry] = field(default_factory=list)


def _merge(prev: _Entry, new: _Entry) -> _Entry:
    """Two results for one test in one run. Runners that rerun failures as separate test
    cases (gotestsum --rerun-fails, some Jest and NUnit setups) write a failure and then a
    pass; that is an in-run retry, the strongest flake evidence, not a plain failure."""
    rank = {FAIL: 3, RETRIED: 2, PASS: 1, SKIP: 0}
    best = new if rank[new.outcome] > rank[prev.outcome] else prev
    outcomes = {prev.outcome, new.outcome}
    outcome = RETRIED if FAIL in outcomes and outcomes & {PASS, RETRIED} else best.outcome
    times = [t for t in (prev.time, new.time) if t is not None]
    return _Entry(best.run, outcome, max(times) if times else None,
                  best.message or prev.message or new.message, prev.file_key, prev.position)


def _collect(runs: list[Run]) -> dict[str, _Test]:
    tests: dict[str, _Test] = {}
    for i, run in enumerate(runs):
        here: dict[str, _Entry] = {}
        for c in run.cases:
            e = _Entry(i, c.outcome, c.time, c.message, c.file_key, c.position)
            here[c.test_id] = _merge(here[c.test_id], e) if c.test_id in here else e
        for tid, e in here.items():
            t = tests.get(tid)
            if t is None:
                t = tests[tid] = _Test(tid)
            t.entries.append(e)
    return tests


def _loads(runs: list[Run]) -> list[float | None]:
    """How slow each run was: the median, over its tests, of the test's time divided by that
    test's median time on the same OS and job. A median of ratios is not moved by one test
    that hung, so a failing test cannot make its own run look loaded."""
    times: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for run in runs:
        env = (run.meta.os, run.meta.job)
        for c in run.cases:
            if c.time is not None and c.time > 0:
                times[(c.test_id, *env)].append(c.time)
    med = {k: stats.median(v) for k, v in times.items() if len(v) >= 3}
    out: list[float | None] = []
    for run in runs:
        env = (run.meta.os, run.meta.job)
        ratios = []
        for c in run.cases:
            m = med.get((c.test_id, *env))
            if m and c.time is not None and c.time > 0:
                ratios.append(c.time / m)
        out.append(stats.median(ratios) if len(ratios) >= 5 else None)
    return out


def _slow_flags(runs: list[Run], loads: list[float | None]) -> list[bool | None]:
    groups: dict[tuple[str, str], list[float]] = defaultdict(list)
    for run, ld in zip(runs, loads, strict=True):
        if ld is not None:
            groups[(run.meta.os, run.meta.job)].append(ld)
    cut = {k: stats.quantile(v, 0.75) for k, v in groups.items() if len(v) >= 8}
    out: list[bool | None] = []
    for run, ld in zip(runs, loads, strict=True):
        c = cut.get((run.meta.os, run.meta.job))
        out.append(None if ld is None or c is None else ld > c)
    return out


def _level_test(levels: dict[str, list[int]], kind: str, label: str, settings: Settings,
                m: int | None = None) -> dict[str, object] | None:
    """Best elevated level of a factor: Fisher exact vs the rest, Bonferroni over levels."""
    tot_k = sum(v[0] for v in levels.values())
    tot_n = sum(v[1] for v in levels.values())
    usable = {k: v for k, v in levels.items() if v[1] > 0}
    if len(usable) < 2 or tot_k == 0:
        return None
    tests = m if m is not None else (1 if len(usable) == 2 else len(usable))
    best: dict[str, object] | None = None
    for name, (k, n) in usable.items():
        rk, rn = tot_k - k, tot_n - n
        if rn == 0 or k / n <= rk / rn:
            continue
        p = stats.fisher_exact(k, n - k, rk, rn - rk)
        adj = stats.bonferroni(p, tests)
        if best is None or adj < best["p_adj"]:  # type: ignore[operator]
            best = {
                "factor": kind, "label": label, "level": name, "k": k, "n": n,
                "rate": _r(k / n), "rest_k": rk, "rest_n": rn, "rest_rate": _r(rk / rn),
                "p": _sig(p), "p_adj": _sig(adj), "comparisons": tests,
                "small": stats.min_expected(k, n - k, rk, rn - rk) < 5 or n < 10,
            }
    if best is None:
        return None
    best["significant"] = best["p_adj"] < settings.alpha  # type: ignore[operator]
    return best


def analyze(loaded: Loaded, settings: Settings | None = None) -> dict[str, object]:
    s = settings or Settings()
    runs = loaded.runs
    nruns = len(runs)
    tests = _collect(runs)
    loads = _loads(runs)
    slow = _slow_flags(runs, loads)

    # mass-failure runs (an outage, not a flaky test) are set aside
    run_total = [0] * nruns
    run_failed = [0] * nruns
    for t in tests.values():
        for e in t.entries:
            if e.outcome != SKIP:
                run_total[e.run] += 1
                if e.outcome == FAIL:
                    run_failed[e.run] += 1
    mass = [run_total[i] >= s.mass_min_tests and run_failed[i] > s.mass_failure * run_total[i]
            for i in range(nruns)]

    # commit order: by the first run that saw the commit
    commit_of = [r.meta.commit or f"(run {r.key})" for r in runs]
    commit_rank: dict[str, int] = {}
    for c in commit_of:
        commit_rank.setdefault(c, len(commit_rank))
    env_of = [f"{r.meta.os or '?'}/{r.meta.job or '?'}" for r in runs]

    # order lists per (run, file) for predecessor analysis
    order: dict[tuple[int, str], list[tuple[int, str]]] = defaultdict(list)
    for t in tests.values():
        for e in t.entries:
            if e.outcome != SKIP:
                order[(e.run, e.file_key)].append((e.position, t.tid))
    for v in order.values():
        v.sort()

    results: list[dict[str, object]] = []
    events_by_test: dict[str, set[int]] = {}
    sig_examples: dict[str, str] = {}
    sig_norm: dict[str, str] = {}
    sig_tests: dict[str, Counter[str]] = defaultdict(Counter)
    broken_runs_by_test: dict[str, set[int]] = {}

    for tid in sorted(tests):
        t = tests[tid]
        usable = [e for e in t.entries if not mass[e.run]]
        decided = [e for e in usable if e.outcome != SKIP]
        skips = sum(1 for e in usable if e.outcome == SKIP)

        # broken stretches over this test's commits in order
        per_commit: dict[str, list[_Entry]] = defaultdict(list)
        for e in decided:
            per_commit[commit_of[e.run]].append(e)
        commits = sorted(per_commit, key=lambda c: commit_rank[c])
        broken: set[int] = set()
        stretch: list[str] = []
        current_broken_since: str | None = None

        def close(stretch: list[str], at_end: bool, broken: set[int] = broken,
                  per_commit: dict[str, list[_Entry]] = per_commit) -> str | None:
            if len(stretch) >= s.broken_min_commits:
                for c in stretch:
                    broken.update(e.run for e in per_commit[c])
                return stretch[0] if at_end else None
            return None

        for c in commits:
            if all(e.outcome == FAIL for e in per_commit[c]):
                stretch.append(c)
            else:
                close(stretch, False)
                stretch = []
        current_broken_since = close(stretch, True)
        broken_runs_by_test[tid] = broken

        live = [e for e in decided if e.run not in broken]
        flakes = [e for e in live if e.outcome in (FAIL, RETRIED)]
        k, n = len(flakes), len(live)

        # same-commit evidence
        ctx: dict[tuple[str, str], set[str]] = defaultdict(set)
        by_commit: dict[str, set[str]] = defaultdict(set)
        by_commit_n: Counter[str] = Counter()
        for e in live:
            ctx[(commit_of[e.run], env_of[e.run])].add(e.outcome)
            by_commit[commit_of[e.run]].add(e.outcome)
            by_commit_n[commit_of[e.run]] += 1

        def mixed(o: set[str]) -> bool:
            return RETRIED in o or (FAIL in o and PASS in o)

        retry_flips = sum(1 for o in ctx.values() if mixed(o))
        flip_commits = sorted((c for c, o in by_commit.items() if mixed(o)),
                              key=lambda c: commit_rank[c])
        eligible = sum(1 for c, o in by_commit.items() if by_commit_n[c] >= 2 or RETRIED in o)
        in_run_retries = sum(1 for e in live if e.outcome == RETRIED)

        # env-specific deterministic failure: one OS/job always fails, the others pass
        env_counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for e in live:
            env_counts[env_of[e.run]][1] += 1
            if e.outcome == FAIL:
                env_counts[env_of[e.run]][0] += 1
        env_broken = sorted(env for env, (kf, nf) in env_counts.items()
                            if nf >= 3 and kf / nf >= s.env_broken_rate)
        env_only = retry_flips == 0 and 0 < len(env_broken) < len(env_counts)

        # blips: weak cross-commit evidence, per environment
        blips = 0
        per_env: dict[str, list[_Entry]] = defaultdict(list)
        for e in live:
            per_env[env_of[e.run]].append(e)
        for seq in per_env.values():
            for j in range(1, len(seq) - 1):
                a, b, c = seq[j - 1], seq[j], seq[j + 1]
                if (b.outcome == FAIL and a.outcome == PASS and c.outcome == PASS
                        and commit_of[a.run] != commit_of[b.run] != commit_of[c.run]):
                    blips += 1

        mean, lo, hi = stats.beta_posterior(k, n, s.prior_a, s.prior_b, s.level)
        strong = bool(flip_commits) or retry_flips > 0

        # fixed? zero flakes since the last one, and that would be unlikely at the old rate
        fixed_after: dict[str, object] | None = None
        if strong and k >= s.fixed_min_flakes:
            last_idx = max(i for i, e in enumerate(live) if e.outcome in (FAIL, RETRIED))
            clean = len(live) - last_idx - 1
            m = last_idx + 1
            # exact permutation test: if the k flakes were spread at random over all n runs,
            # the chance that every one of them lands in the first m is C(m, k) / C(n, k)
            chance = math.exp(stats.log_comb(m, k) - stats.log_comb(n, k))
            if clean >= s.fixed_min_clean and chance < s.fixed_p:
                last_commit = commit_of[live[last_idx].run]
                nxt_entry = next((e for e in live[last_idx + 1:]
                                  if commit_of[e.run] != last_commit), live[last_idx + 1])
                nxt = runs[nxt_entry.run]
                fixed_after = {"commit": nxt.meta.commit, "date": _iso(nxt.meta.started),
                               "clean_runs": clean, "old_rate": _r(k / m),
                               "chance_if_unfixed": _sig(chance)}

        trend = "steady"
        if n >= 20 and k >= 3:
            half = n // 2
            k1 = sum(1 for e in live[:half] if e.outcome in (FAIL, RETRIED))
            k2 = k - k1
            p = stats.fisher_exact(k1, half - k1, k2, (n - half) - k2)
            if p < s.alpha / 5:
                trend = "rising" if k2 / (n - half) > k1 / half else "falling"
        if fixed_after:
            trend = "fixed"

        if len(decided) < s.min_runs:
            status = "insufficient"
        elif current_broken_since is not None:
            status = "broken"
        elif env_only:
            status = "broken"
        elif strong and fixed_after:
            status = "fixed"
        elif strong:
            status = "flaky"
        elif blips >= 2:
            status = "suspect"
        else:
            status = "stable"

        evidence = ("retry" if retry_flips else "same-commit" if flip_commits
                    else "cross-commit" if blips else "none")

        # signatures of this test's failures (outside outage runs)
        sigs: Counter[str] = Counter()
        for e in usable:
            if e.outcome in (FAIL, RETRIED):
                norm = normalize(e.message)
                sid = sig_id(norm)
                sig_norm[sid] = norm
                sig_examples.setdefault(sid, e.message or "(no message)")
                sigs[sid] += 1
                sig_tests[sid][tid] += 1

        times = [e.time for e in decided if e.time is not None]
        flake_runs = [e.run for e in flakes]
        events_by_test[tid] = set(flake_runs)
        first = runs[flake_runs[0]].meta.started if flake_runs else None
        last = runs[flake_runs[-1]].meta.started if flake_runs else None

        row: dict[str, object] = {
            "id": tid, "status": status, "evidence": evidence,
            "runs": len(decided), "fails": sum(1 for e in decided if e.outcome == FAIL),
            "skips": skips, "retried_passes": in_run_retries,
            "scored_runs": n, "flakes": k, "broken_runs": len(broken),
            "flip_commits": len(flip_commits), "eligible_commits": eligible,
            "flip_rate": _r(len(flip_commits) / eligible) if eligible else None,
            "retry_flips": retry_flips, "blips": blips,
            "score": _r(mean), "ci": [_r(lo), _r(hi)],
            "first_flake": _iso(first), "last_flake": _iso(last),
            "first_flake_run": flake_runs[0] if flake_runs else None,
            "last_flake_run": flake_runs[-1] if flake_runs else None,
            "trend": trend, "fixed_after": fixed_after,
            "broken_since": None, "broken_envs": env_broken if env_only else [],
            "example_commits": [c for c in flip_commits[:3] if not c.startswith("(run ")],
            "median_time": _r(stats.median(times), 4),
            "signatures": [{"id": sid, "count": cnt} for sid, cnt in
                           sorted(sigs.items(), key=lambda x: (-x[1], x[0]))[:5]],
            "effects": [], "duration": None, "partners": [],
        }
        if current_broken_since is not None:
            first_run = runs[min(e.run for e in per_commit[current_broken_since])]
            row["broken_since"] = {"commit": first_run.meta.commit,
                                   "date": _iso(first_run.meta.started)}

        if status in ("flaky", "fixed", "suspect") and k >= s.effects_min_events:
            row["effects"], row["duration"] = _effects(live, runs, loads, slow, order, tid, s)
            row["timeouts"] = sum(1 for e in flakes if _TIMEOUT.search(e.message))
        results.append(row)

    # co-failure clusters
    clusters, partners = _clusters(events_by_test, results, mass, broken_runs_by_test,
                                   tests, sig_tests, s)
    for row in results:
        row["partners"] = partners.get(str(row["id"]), [])

    rank = {st: i for i, st in enumerate(STATUS_ORDER)}
    results.sort(key=lambda r: (rank[str(r["status"])], -float(r["score"]),  # type: ignore[arg-type]
                                str(r["id"])))

    signatures = []
    for sid, cnt in sig_tests.items():
        signatures.append({
            "id": sid, "pattern": sig_norm[sid], "example": sig_examples[sid][:300],
            "count": sum(cnt.values()), "tests": len(cnt),
            "top_tests": [{"id": t, "count": c} for t, c in
                          sorted(cnt.items(), key=lambda x: (-x[1], x[0]))[:8]],
        })
    signatures.sort(key=lambda x: (-int(x["count"]), str(x["id"])))  # type: ignore[call-overload]

    history_ids = [str(r["id"]) for r in results
                   if r["status"] != "stable" or int(r["fails"]) > 0]  # type: ignore[call-overload]
    history = {}
    for tid in history_ids:
        line = ["."] * nruns
        br = broken_runs_by_test[tid]
        for e in tests[tid].entries:
            line[e.run] = "B" if e.run in br and e.outcome == FAIL else e.outcome
        history[tid] = "".join(line)

    counts = Counter(str(r["status"]) for r in results)
    run_rows = []
    for i, r in enumerate(runs):
        run_rows.append({
            "index": i, "run_id": r.meta.run_id, "attempt": r.meta.attempt,
            "commit": r.meta.commit, "branch": r.meta.branch, "os": r.meta.os,
            "job": r.meta.job, "started": _iso(r.meta.started), "tests": run_total[i],
            "failed": run_failed[i], "load": _r(loads[i], 4), "slow": slow[i],
            "mass_failure": mass[i], "files": len(r.files),
        })
    starts = [r.meta.started for r in runs if r.meta.started]
    flagged_events = sum(int(r["flakes"]) for r in results  # type: ignore[call-overload]
                         if r["status"] in ("flaky", "fixed"))
    return {
        "tool": {"name": "flake-hunter", "version": __version__},
        "schema": 1,
        "settings": asdict(s),
        "input": {"files": loaded.files, "records": loaded.records,
                  "skipped_files": loaded.skipped, "warnings": loaded.warnings,
                  "filtered_runs": loaded.filtered_runs},
        "summary": {
            "tests": len(results), "runs": nruns,
            "commits": len({c for c in commit_of if not c.startswith("(run ")}),
            "records": loaded.records,
            "first_run": _iso(min(starts)) if starts else None,
            "last_run": _iso(max(starts)) if starts else None,
            "mass_failure_runs": [i for i in range(nruns) if mass[i]],
            "statuses": {st: counts.get(st, 0) for st in STATUS_ORDER},
            "flaky": counts.get("flaky", 0), "flake_events": flagged_events,
            "os": sorted({r.meta.os for r in runs if r.meta.os}),
            "jobs": sorted({r.meta.job for r in runs if r.meta.job}),
        },
        "tests": results,
        "runs": run_rows,
        "history": history,
        "clusters": clusters,
        "signatures": signatures,
        "effects": _global_effects(results, tests, runs, mass, broken_runs_by_test, slow),
    }


def _factor_values(runs: list[Run], slow: list[bool | None]) -> list[dict[str, str]]:
    out = []
    for i, r in enumerate(runs):
        v: dict[str, str] = {"os": r.meta.os or "unknown", "job": r.meta.job or "unknown"}
        if r.meta.started:
            v["hour"] = f"{r.meta.started.hour:02d}:00"
            v["weekday"] = WEEKDAYS[r.meta.started.weekday()]
        if slow[i] is not None:
            v["load"] = "slow run" if slow[i] else "normal run"
        out.append(v)
    return out


_FACTOR_LABEL = {"os": "runner OS", "job": "job", "hour": "hour of day (UTC)",
                 "weekday": "day of week", "load": "run load (slowest 25% of runs on its "
                 "runner)", "order": "position in the run", "after": "runs after another test"}


def _effects(live: list[_Entry], runs: list[Run], loads: list[float | None],
             slow: list[bool | None], order: dict[tuple[int, str], list[tuple[int, str]]],
             tid: str, s: Settings) -> tuple[list[dict[str, object]], dict[str, object] | None]:
    """Per-test effects. Every level is tested against the rest with Fisher's exact test and
    Bonferroni-corrected over all comparisons made for this test. An effect that disappears
    once the strongest effect's runs are removed is marked as explained by it."""
    values = _factor_values(runs, slow)
    rows: list[tuple[dict[str, str], int]] = []  # (factor -> level, flaked 0/1) per result
    before_of: list[dict[str, bool]] = []
    present: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    before: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for e in live:
        flake = 1 if e.outcome in (FAIL, RETRIED) else 0
        lv = dict(values[e.run])
        seq = order.get((e.run, e.file_key), [])
        idx = next((j for j, (_, t) in enumerate(seq) if t == tid), None)
        here: dict[str, bool] = {}
        if idx is not None and len(seq) >= 2:
            lv["order"] = "early" if idx < len(seq) / 2 else "late"
            for j, (_, other) in enumerate(seq):
                if other != tid:
                    here[other] = j < idx
                    present[other][0] += flake
                    present[other][1] += 1
                    if j < idx:
                        before[other][0] += flake
                        before[other][1] += 1
        rows.append((lv, flake))
        before_of.append(here)

    found: list[dict[str, object]] = []
    for factor in ("os", "job", "hour", "weekday", "load", "order"):
        levels: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for lv, flake in rows:
            if factor in lv:
                levels[lv[factor]][0] += flake
                levels[lv[factor]][1] += 1
        m = 24 if factor == "hour" else 7 if factor == "weekday" else None
        res = _level_test(levels, factor, _FACTOR_LABEL[factor], s, m)
        if res:
            found.append(res)

    cands = []
    for other, (pk, pn) in present.items():
        bk, bn = before.get(other, [0, 0])
        if min(bn, pn - bn) >= 3:
            cands.append((other, bk, bn, pk - bk, pn - bn))
    best = None
    for other, bk, bn, ak, an in cands:
        if bk / bn <= ak / an:
            continue
        p = stats.fisher_exact(bk, bn - bk, ak, an - ak)
        if best is None or p < best[0]:
            best = (p, other, bk, bn, ak, an)
    if best is not None:
        p, other, bk, bn, ak, an = best
        found.append({
            "factor": "after", "label": _FACTOR_LABEL["after"], "level": other,
            "k": bk, "n": bn, "rate": _r(bk / bn), "rest_k": ak, "rest_n": an,
            "rest_rate": _r(ak / an), "p": _sig(p), "p_adj": None,
            "comparisons": len(cands), "small": stats.min_expected(bk, bn - bk, ak, an - ak) < 5,
        })
        for (lv, _), here in zip(rows, before_of, strict=True):
            if other in here:
                lv["after"] = other if here[other] else "(not after)"

    total_m = sum(int(e["comparisons"]) for e in found)  # type: ignore[call-overload]
    for e in found:
        adj = stats.bonferroni(float(e["p"]), total_m)  # type: ignore[arg-type]
        e["p_adj"] = _sig(adj)
        e["comparisons"] = total_m
        e["significant"] = adj < s.alpha
        e["explained_by"] = None
        e["stratum"] = None
    found.sort(key=lambda x: (x["p_adj"], x["factor"]))  # type: ignore[arg-type, return-value]

    # confounding: test each weaker effect again inside and outside the strongest effect's
    # level. It stands if it holds in either stratum (that also keeps interactions, like
    # "slow runs, but only on windows"); otherwise it rode along with the strongest effect.
    # Looking in two strata is two chances to pass, so the stratum p-values are
    # Bonferroni-corrected for the strata that could be tested.
    top = found[0] if found and found[0]["significant"] else None
    if top is not None:
        tf, tl = str(top["factor"]), str(top["level"])
        for e in found[1:]:
            if not e["significant"]:
                continue
            f, level = str(e["factor"]), str(e["level"])
            best_stratum: dict[str, object] | None = None
            tested = 0
            for inside in (True, False):
                k1 = n1 = k2 = n2 = 0
                for lv, flake in rows:
                    if (lv.get(tf) == tl) != inside or f not in lv:
                        continue
                    if lv[f] == level:
                        k1, n1 = k1 + flake, n1 + 1
                    else:
                        k2, n2 = k2 + flake, n2 + 1
                if not n1 or not n2:
                    continue
                tested += 1
                if k1 / n1 <= k2 / n2:
                    continue
                p_s = stats.fisher_exact(k1, n1 - k1, k2, n2 - k2)
                if best_stratum is None or p_s < best_stratum["p"]:  # type: ignore[operator]
                    best_stratum = {"inside": inside, "factor": tf, "level": tl, "k": k1,
                                    "n": n1, "rate": _r(k1 / n1), "rest_k": k2, "rest_n": n2,
                                    "rest_rate": _r(k2 / n2), "p": _sig(p_s)}
            if best_stratum is not None:
                best_stratum["p_adj"] = _sig(stats.bonferroni(float(best_stratum["p"]),  # type: ignore[arg-type]
                                                              tested))
                best_stratum["strata"] = tested
            if best_stratum is not None and best_stratum["p_adj"] < s.alpha:  # type: ignore[operator]
                e["stratum"] = best_stratum
            else:
                e["significant"] = False
                e["explained_by"] = {"factor": tf, "level": tl,
                                     "p_without": best_stratum["p_adj"] if best_stratum else 1.0}

    duration = None
    ft = [e.time for e in live if e.outcome in (FAIL, RETRIED) and e.time is not None]
    pt = [e.time for e in live if e.outcome == PASS and e.time is not None]
    if len(ft) >= 3 and len(pt) >= 3:
        fm, pm = stats.median(ft), stats.median(pt)
        duration = {"fail_median": _r(fm, 4), "pass_median": _r(pm, 4),
                    "ratio": _r(fm / pm, 3) if pm else None, "fails": len(ft), "passes": len(pt)}
    return found, duration


def _clusters(events: dict[str, set[int]], results: list[dict[str, object]], mass: list[bool],
              broken: dict[str, set[int]], tests: dict[str, _Test],
              sig_tests: dict[str, Counter[str]], s: Settings
              ) -> tuple[list[dict[str, object]], dict[str, list[dict[str, object]]]]:
    cand = sorted(t for t, ev in events.items() if len(ev) >= s.cluster_min_co)
    pairs: list[tuple[str, str, float, int]] = []
    partners: dict[str, list[dict[str, object]]] = defaultdict(list)
    for i, a in enumerate(cand):
        ea = events[a]
        for b in cand[i + 1:]:
            eb = events[b]
            co = len(ea & eb)
            if co < 2:
                continue
            j = stats.jaccard(ea, eb)
            partners[a].append({"id": b, "jaccard": _r(j, 4), "together": co})
            partners[b].append({"id": a, "jaccard": _r(j, 4), "together": co})
            if j >= s.cluster_jaccard and co >= s.cluster_min_co:
                pairs.append((a, b, j, co))
    for k in partners:
        partners[k] = sorted(partners[k], key=lambda x: (-float(x["jaccard"]),  # type: ignore[arg-type]
                                                         str(x["id"])))[:5]
    parent = {t: t for t in cand}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, _, _ in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    groups: dict[str, list[str]] = defaultdict(list)
    for t in cand:
        groups[find(t)].append(t)
    status = {str(r["id"]): str(r["status"]) for r in results}
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort()
        js = [stats.jaccard(events[a], events[b])
              for i, a in enumerate(members) for b in members[i + 1:]]
        union = set().union(*(events[m] for m in members))
        all_fail = set.intersection(*(events[m] for m in members))
        shared = Counter()
        for sid, per in sig_tests.items():
            hit = sum(1 for m in members if per.get(m))
            if hit >= 2:
                shared[sid] = hit
        out.append({
            "members": members, "size": len(members),
            "mean_jaccard": _r(sum(js) / len(js), 4), "min_jaccard": _r(min(js), 4),
            "runs_any": len(union), "runs_all": len(all_fail),
            "statuses": {m: status.get(m, "") for m in members},
            "shared_signatures": [sid for sid, _ in sorted(shared.items(),
                                                            key=lambda x: (-x[1], x[0]))[:3]],
        })
    out.sort(key=lambda c: (-int(c["size"]), -float(c["mean_jaccard"]),  # type: ignore[arg-type]
                            str(c["members"][0])))  # type: ignore[index]
    for i, c in enumerate(out, start=1):
        c["id"] = f"C{i}"
    return out, partners


def _global_effects(results: list[dict[str, object]], tests: dict[str, _Test],
                    runs: list[Run], mass: list[bool], broken: dict[str, set[int]],
                    slow: list[bool | None]) -> dict[str, object]:
    """Pooled flake rate by factor across flaky and fixed tests. Descriptive only: flakes of
    one test, or of a cluster, are not independent, so no p-values here."""
    values = _factor_values(runs, slow)
    chosen = [str(r["id"]) for r in results if r["status"] in ("flaky", "fixed")]
    factors: dict[str, dict[str, list[int]]] = {f: defaultdict(lambda: [0, 0])
                                                for f in ("os", "job", "hour", "weekday", "load")}
    for tid in chosen:
        br = broken[tid]
        for e in tests[tid].entries:
            if mass[e.run] or e.run in br or e.outcome == SKIP:
                continue
            for f, table in factors.items():
                lv = values[e.run].get(f)
                if lv is None:
                    continue
                table[lv][1] += 1
                if e.outcome in (FAIL, RETRIED):
                    table[lv][0] += 1
    order = {"hour": [f"{h:02d}:00" for h in range(24)], "weekday": list(WEEKDAYS),
             "load": ["normal run", "slow run"]}
    out: dict[str, object] = {"tests": len(chosen)}
    for f, table in factors.items():
        keys = order.get(f) or sorted(table)
        out[f] = [{"level": k, "flakes": table[k][0], "runs": table[k][1],
                   "rate": _r(table[k][0] / table[k][1]) if table[k][1] else None}
                  for k in keys if k in table or f in order]
    return out
