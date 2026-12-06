"""The analysis on small hand-built histories with known answers."""

import math
from datetime import timedelta

import pytest
from helpers import T0, filler, make_run, report, row_of

from flake_hunter import stats
from flake_hunter.analysis import STATUS_ORDER, Settings

T = "pkg::test_target"


def commits_history(pattern, envs=("linux",), extra=None):
    """pattern: one string per commit, each char one run's outcome for T (in envs order)."""
    runs = []
    i = 0
    for c, outcomes in enumerate(pattern):
        for j, o in enumerate(outcomes):
            res = {T: o, **filler(), **(extra or {})}
            runs.append(make_run(i, f"c{c:03d}", res, os=envs[j % len(envs)],
                                 attempt=1 + j // len(envs)))
            i += 1
    return runs


# ---- evidence and status ----

def test_retry_flip_is_flaky_with_retry_evidence():
    rep = report(commits_history(["P", "P", "FP", "P", "P", "P"]))
    t = row_of(rep, T)
    assert t["status"] == "flaky" and t["evidence"] == "retry"
    assert t["flip_commits"] == 1 and t["retry_flips"] == 1
    assert t["eligible_commits"] == 1 and t["flip_rate"] == 1.0
    assert t["example_commits"] == ["c002"]


def test_cross_env_flip_is_same_commit_evidence():
    rep = report(commits_history(["PP", "PP", "PF", "PP", "PP"], envs=("linux", "windows")))
    t = row_of(rep, T)
    assert t["status"] == "flaky" and t["evidence"] == "same-commit"
    assert t["retry_flips"] == 0 and t["flip_commits"] == 1


def test_in_run_retry_alone_is_flaky():
    rep = report(commits_history(["P", "R", "P", "P", "P"]))
    t = row_of(rep, T)
    assert t["status"] == "flaky" and t["retried_passes"] == 1 and t["flakes"] == 1
    assert t["retry_flips"] == 1


def test_platform_only_failure_is_broken_not_flaky():
    rep = report(commits_history(["PF"] * 6, envs=("linux", "windows")))
    t = row_of(rep, T)
    assert t["status"] == "broken" and t["broken_envs"] == ["windows/test"]
    assert t["flip_commits"] == 6


def test_platform_failure_with_retry_flip_stays_flaky():
    rep = report(commits_history(["PF"] * 5 + ["PFPP"], envs=("linux", "windows")))
    assert row_of(rep, T)["status"] == "flaky"


def test_broken_stretch_at_the_end():
    rep = report(commits_history(["P"] * 6 + ["FF"] * 4))
    t = row_of(rep, T)
    assert t["status"] == "broken"
    assert t["broken_since"]["commit"] == "c006"
    assert t["broken_runs"] == 8 and t["flakes"] == 0 and t["scored_runs"] == 6


def test_broken_stretch_then_fixed_is_not_broken():
    rep = report(commits_history(["P"] * 4 + ["F"] * 3 + ["P"] * 4))
    t = row_of(rep, T)
    assert t["status"] == "stable" and t["broken_runs"] == 3 and t["broken_since"] is None


def test_two_failing_commits_are_too_short_for_a_broken_stretch():
    rep = report(commits_history(["P"] * 4 + ["F"] * 2 + ["P"] * 4))
    t = row_of(rep, T)
    assert t["broken_runs"] == 0 and t["flakes"] == 2


def test_broken_min_commits_setting():
    rep = report(commits_history(["P"] * 4 + ["F"] * 2 + ["P"] * 4), broken_min_commits=2)
    assert row_of(rep, T)["broken_runs"] == 2


def test_blips_are_suspect_only():
    rep = report(commits_history(list("PPFPPPFPPP")))
    t = row_of(rep, T)
    assert t["status"] == "suspect" and t["evidence"] == "cross-commit" and t["blips"] == 2


def test_one_blip_is_stable():
    t = row_of(report(commits_history(list("PPPFPPP"))), T)
    assert t["status"] == "stable" and t["blips"] == 1 and t["evidence"] == "cross-commit"


def test_blip_at_edges_does_not_count():
    assert row_of(report(commits_history(list("FPPPPF"))), T)["blips"] == 0


def test_insufficient_runs():
    rep = report(commits_history(["FP", "P"]))
    assert row_of(rep, T)["status"] == "insufficient"


def test_min_runs_setting():
    rep = report(commits_history(["FP", "P"]), min_runs=2)
    assert row_of(rep, T)["status"] == "flaky"


def test_all_pass_is_stable_with_prior_score():
    rep = report(commits_history(["P"] * 10))
    t = row_of(rep, T)
    assert t["status"] == "stable" and t["evidence"] == "none"
    assert t["score"] == pytest.approx(0.5 / (0.5 + 49.5 + 10), abs=1e-6)


def test_skips_are_not_runs():
    rep = report(commits_history(["P", "S", "S", "P", "P", "FP"]))
    t = row_of(rep, T)
    assert t["skips"] == 2 and t["runs"] == 5


# ---- the score ----

@pytest.mark.parametrize("pattern", [["P"] * 9 + ["FP"], ["FP", "PF", "P", "P", "P", "P"],
                                     ["FPP"] * 5, ["RP"] * 4 + ["P"] * 6])
def test_score_is_the_beta_posterior(pattern):
    t = row_of(report(commits_history(pattern)), T)
    mean, lo, hi = stats.beta_posterior(t["flakes"], t["scored_runs"], 0.5, 49.5)
    assert t["score"] == pytest.approx(mean, abs=1e-6)
    assert t["ci"] == [pytest.approx(lo, abs=1e-6), pytest.approx(hi, abs=1e-6)]


def test_prior_setting_changes_the_score():
    runs = commits_history(["FP"] * 3 + ["P"] * 7)
    a = row_of(report(runs), T)["score"]
    b = row_of(report(runs, prior_a=1, prior_b=1), T)["score"]
    assert b == pytest.approx((1 + 3) / (2 + 13), abs=1e-6) and a < b


def test_credible_level_setting():
    runs = commits_history(["FP"] * 3 + ["P"] * 7)
    w90 = row_of(report(runs), T)["ci"]
    w50 = row_of(report(runs, level=0.5), T)["ci"]
    assert w50[1] - w50[0] < w90[1] - w90[0]


# ---- fixed ----

def fixed_history(clean):
    return commits_history(["FP", "P", "P", "FP", "P"] * 4 + ["P"] * clean)


def test_fixed_with_permutation_chance():
    t = row_of(report(fixed_history(60)), T)
    assert t["status"] == "fixed" and t["trend"] == "fixed"
    k, n = t["flakes"], t["scored_runs"]
    fa = t["fixed_after"]
    m = n - fa["clean_runs"]
    assert fa["chance_if_unfixed"] == pytest.approx(math.comb(m, k) / math.comb(n, k), rel=1e-6)
    assert fa["old_rate"] == pytest.approx(k / m, abs=1e-6)
    assert fa["commit"] == "c019"


def test_not_fixed_when_clean_streak_is_short():
    t = row_of(report(fixed_history(10)), T)
    assert t["status"] == "flaky" and t["fixed_after"] is None


def test_fixed_needs_enough_flakes():
    runs = commits_history(["FP", "P", "P"] + ["P"] * 200)
    t = row_of(report(runs), T)
    assert t["status"] == "flaky" and t["fixed_after"] is None


def test_fixed_not_in_quarantine_status():
    rep = report(fixed_history(60))
    assert rep["summary"]["statuses"]["fixed"] == 1 and rep["summary"]["flaky"] == 0


# ---- trend ----

def test_trend_rising():
    t = row_of(report(commits_history(["P"] * 30 + ["FP", "PF", "FP"] * 6)), T)
    assert t["trend"] == "rising"


def test_trend_steady_for_even_flakes():
    t = row_of(report(commits_history(["FP", "P", "P", "P"] * 8)), T)
    assert t["trend"] == "steady"


# ---- outages ----

def test_mass_failure_run_is_set_aside():
    runs = commits_history(["P"] * 6, extra={f"x::t{i}": "P" for i in range(25)})
    bad = {T: "F", **{f"x::t{i}": "F" for i in range(25)}, **filler()}
    runs.append(make_run(50, "c099", bad))
    rep = report(runs)
    assert rep["summary"]["mass_failure_runs"] == [6]
    assert rep["runs"][6]["mass_failure"] is True
    t = row_of(rep, T)
    assert t["fails"] == 0 and t["status"] == "stable"


def test_small_runs_are_never_outages():
    runs = commits_history(["P"] * 5)
    runs.append(make_run(9, "c009", {T: "F", **{k: "F" for k in filler()}}))
    assert report(runs)["summary"]["mass_failure_runs"] == []


# ---- unknown commits ----

def test_unknown_commits_never_pair_up():
    runs = [make_run(i, "", {T: o, **filler()}) for i, o in enumerate("PFPFPFPF")]
    rep = report(runs)
    t = row_of(rep, T)
    assert t["flip_commits"] == 0 and t["status"] == "suspect"
    assert rep["summary"]["commits"] == 0


# ---- duplicate results in one run ----

def test_duplicate_fail_then_pass_in_one_run_is_a_retry():
    # gotestsum --rerun-fails writes the failure and the passing rerun as two test cases
    run = make_run(0, "c0", {T: "F"})
    run.cases.extend(make_run(0, "c0", {T: "P"}).cases)
    runs = [run] + [make_run(i, f"c{i}", {T: "P"}) for i in range(1, 6)]
    t = row_of(report(runs), T)
    assert t["runs"] == 6 and t["fails"] == 0 and t["retried_passes"] == 1
    assert t["status"] == "flaky" and t["evidence"] == "retry"


def test_duplicate_failures_in_one_run_stay_a_failure():
    run = make_run(0, "c0", {T: "F"})
    run.cases.extend(make_run(0, "c0", {T: "F"}).cases)
    runs = [run] + [make_run(i, f"c{i}", {T: "P"}) for i in range(1, 6)]
    t = row_of(report(runs), T)
    assert t["fails"] == 1 and t["retried_passes"] == 0


# ---- history ----

def test_history_string():
    runs = commits_history(["P"] * 3 + ["F"] * 3)
    runs[1].cases = [c for c in runs[1].cases if c.test_id != T]
    rep = report(runs)
    assert rep["history"][T] == "P.PBBB"
    assert "stable::t0" not in rep["history"]


# ---- effects ----

def os_history(n_commits=40):
    runs = []
    i = 0
    for c in range(n_commits):
        for os_ in ("linux", "windows"):
            fail = os_ == "windows" and c % 2 == 0
            runs.append(make_run(i, f"c{c:03d}", {T: "F" if fail else "P", **filler()},
                                 os=os_))
            i += 1
            if fail:
                runs.append(make_run(i, f"c{c:03d}", {T: "P", **filler()}, os=os_, attempt=2))
                i += 1
    return runs


def test_os_effect_found():
    t = row_of(report(os_history()), T)
    eff = {e["factor"]: e for e in t["effects"]}
    os_e = eff["os"]
    assert os_e["level"] == "windows" and os_e["significant"]
    assert (os_e["k"], os_e["n"], os_e["rest_k"], os_e["rest_n"]) == (20, 60, 0, 40)
    p = stats.fisher_exact(20, 40, 0, 40)
    assert os_e["p"] == pytest.approx(p, rel=1e-5)
    assert os_e["p_adj"] == pytest.approx(min(1, p * os_e["comparisons"]), rel=1e-5)


def test_hour_effect_found_and_job_explained():
    runs = []
    for c in range(60):
        at = T0 + timedelta(days=c, hours=(2 if c % 3 == 0 else 15) - 12)
        nightly = c % 3 == 0
        fail = nightly and c % 2 == 0
        runs.append(make_run(c, f"c{c:03d}", {T: "F" if fail else "P", **filler()}, at=at,
                             job="nightly" if nightly else "test"))
        if fail:
            runs.append(make_run(100 + c, f"c{c:03d}", {T: "P", **filler()},
                                 at=at + timedelta(minutes=20),
                                 job="nightly"))
    t = row_of(report(runs), T)
    eff = {e["factor"]: e for e in t["effects"]}
    assert eff["hour"]["level"] == "02:00"
    sig = [e for e in t["effects"] if e["significant"]]
    assert len(sig) == 1
    assert eff["job"]["explained_by"]["level"] == sig[0]["level"]


def test_confounding_check_corrects_for_both_strata():
    """Job b looks significant overall (p_adj 0.049), but inside windows it holds only at
    p = 0.030 and not at all on linux. Looking in two strata, 0.030 corrects to 0.061, so
    the job effect is explained by windows instead of kept."""
    cells = {("windows", "b"): 11, ("windows", "a"): 3, ("linux", "b"): 1, ("linux", "a"): 0}
    runs = []
    for (os_, job), flakes in cells.items():
        for j in range(30):
            i = len(runs)
            at = T0 + timedelta(days=7 * i)  # one hour and weekday: only os and job vary
            runs.append(make_run(i, f"c{i:03d}", {T: "R" if j < flakes else "P", **filler()},
                                 os=os_, job=job, at=at))
    t = row_of(report(runs), T)
    eff = {e["factor"]: e for e in t["effects"]}
    assert set(eff) == {"os", "job"}
    assert eff["os"]["significant"] and eff["os"]["level"] == "windows"
    job = eff["job"]
    assert job["p_adj"] < 0.05  # significant before the confounding check
    assert not job["significant"] and job["stratum"] is None
    assert job["explained_by"]["level"] == "windows"
    p_in = stats.fisher_exact(11, 19, 3, 27)
    assert 0.025 < p_in < 0.05
    assert job["explained_by"]["p_without"] == pytest.approx(2 * p_in, rel=1e-5)


def test_order_effect_found():
    runs = []
    for c in range(60):
        after = c % 2 == 0
        first = ["pkg::culprit", T] if after else [T, "pkg::culprit"]
        order = [*first, "a::x", "a::y"]
        fail = after and c % 4 == 0
        res = {T: "F" if fail else "P", "pkg::culprit": "P", "a::x": "P", "a::y": "P"}
        runs.append(make_run(c, f"c{c:03d}", res, order=order))
        if fail:
            runs.append(make_run(200 + c, f"c{c:03d}", {**res, T: "P"}, order=order,
                                 attempt=2))
    t = row_of(report(runs), T)
    after = next(e for e in t["effects"] if e["factor"] == "after")
    assert after["level"] == "pkg::culprit" and after["significant"]
    assert after["rest_k"] == 0


def test_effects_only_for_flaky_like_tests():
    t = row_of(report(commits_history(["P"] * 10)), T)
    assert t["effects"] == [] and t["duration"] is None


def test_duration_and_timeouts():
    runs = []
    for c in range(30):
        fail = c % 3 == 0
        runs.append(make_run(c, f"c{c:03d}", {T: "F" if fail else "P", **filler()},
                             times={T: 10.0 if fail else 1.0},
                             messages={T: "ReadTimeout: Read timed out (read timeout=10)"}))
        if fail:
            runs.append(make_run(100 + c, f"c{c:03d}", {T: "P", **filler()}, attempt=2,
                                 times={T: 1.0}))
    t = row_of(report(runs), T)
    assert t["duration"]["fail_median"] == 10.0 and t["duration"]["ratio"] == 10.0
    assert t["timeouts"] == 10


def test_level_test_handles_degenerate_factors():
    from flake_hunter.analysis import _level_test

    s = Settings()
    assert _level_test({"a": [0, 5]}, "os", "x", s) is None
    assert _level_test({"a": [0, 5], "b": [0, 5]}, "os", "x", s) is None
    assert _level_test({"a": [1, 5], "b": [1, 5]}, "os", "x", s) is None
    r = _level_test({"a": [5, 5], "b": [0, 5]}, "os", "x", s)
    assert r["level"] == "a" and r["comparisons"] == 1 and r["small"] is True


# ---- clusters ----

def cluster_history():
    runs = []
    for i in range(60):
        together = i % 6 == 0
        lone = i % 7 == 3
        res = {"db::a": "F" if together else "P", "db::b": "F" if together else "P",
               "db::c": "F" if together and i % 12 == 0 else "P", "x::lone": "F" if lone else "P",
               **filler()}
        runs.append(make_run(i, f"c{i:03d}", res))
        runs.append(make_run(100 + i, f"c{i:03d}", {k: "P" for k in res}, attempt=2))
    return runs


def test_cluster_found_with_exact_jaccard():
    rep = report(cluster_history())
    (c,) = rep["clusters"]
    assert c["id"] == "C1" and c["members"] == ["db::a", "db::b", "db::c"]
    assert c["runs_all"] == 5 and c["runs_any"] == 10
    assert c["min_jaccard"] == pytest.approx(0.5)
    assert c["mean_jaccard"] == pytest.approx((1 + 0.5 + 0.5) / 3, abs=1e-4)
    assert len(c["shared_signatures"]) == 1


def test_partners_listed_per_test():
    rep = report(cluster_history())
    a = row_of(rep, "db::a")
    assert a["partners"][0] == {"id": "db::b", "jaccard": 1.0, "together": 10}
    assert all(p["id"] != "x::lone" for p in a["partners"])


def test_cluster_threshold_setting():
    assert report(cluster_history(), cluster_jaccard=0.75)["clusters"][0]["members"] == [
        "db::a", "db::b"]
    assert report(cluster_history(), cluster_min_co=11)["clusters"] == []


# ---- signatures ----

def test_signatures_group_across_tests():
    runs = []
    for i in range(12):
        res = {"a::t": "F" if i % 3 == 0 else "P", "b::t": "F" if i % 4 == 0 else "P",
               **filler()}
        msgs = {"a::t": f"timeout after {i * 10} ms", "b::t": f"timeout after {i} ms"}
        runs.append(make_run(i, f"c{i}", res, messages=msgs))
        runs.append(make_run(50 + i, f"c{i}", {k: "P" for k in res}, attempt=2))
    rep = report(runs)
    (sig,) = rep["signatures"]
    assert sig["pattern"] == "timeout after <n> ms"
    assert sig["count"] == 7 and sig["tests"] == 2
    assert sig["top_tests"][0] == {"id": "a::t", "count": 4}
    assert row_of(rep, "a::t")["signatures"] == [{"id": sig["id"], "count": 4}]


# ---- report shape ----

def test_report_shape_and_order():
    rep = report(cluster_history())
    assert rep["schema"] == 1 and rep["tool"]["name"] == "flake-hunter"
    assert set(rep) >= {"settings", "input", "summary", "tests", "runs", "history", "clusters",
                        "signatures", "effects"}
    ranks = [STATUS_ORDER.index(t["status"]) for t in rep["tests"]]
    assert ranks == sorted(ranks)
    assert rep["summary"]["statuses"]["flaky"] == rep["summary"]["flaky"]
    assert sum(rep["summary"]["statuses"].values()) == rep["summary"]["tests"]


def test_global_effects_are_descriptive():
    rep = report(os_history())
    eff = rep["effects"]
    assert eff["tests"] == 1
    by = {x["level"]: x for x in eff["os"]}
    assert by["windows"]["flakes"] == 20 and by["windows"]["runs"] == 60
    assert by["linux"]["rate"] == 0
    assert [x["level"] for x in eff["hour"]] == [f"{h:02d}:00" for h in range(24)]


def test_load_is_none_without_durations():
    runs = commits_history(["P"] * 4)
    for r in runs:
        for c in r.cases:
            c.time = None
    rep = report(runs)
    assert all(r["load"] is None and r["slow"] is None for r in rep["runs"])


def test_empty_history():
    rep = report([])
    assert rep["summary"]["tests"] == 0 and rep["tests"] == [] and rep["clusters"] == []
    assert rep["summary"]["first_run"] is None
