"""The tool recovers every planted truth in the seeded synthetic history.

These numbers are the ones the README's "What it finds" section quotes; test_readme.py
checks that the README says exactly these.
"""

import random

import pytest

from flake_hunter import synth

P = synth.PLANTED


def sig_effects(row):
    return {e["factor"]: e for e in row["effects"] if e["significant"]}


def test_history_size(demo_report):
    s = demo_report["summary"]
    assert (s["tests"], s["runs"], s["commits"], s["records"]) == (300, 412, 72, 123_600)
    assert s["os"] == ["linux", "macos", "windows"]
    assert s["jobs"] == ["nightly", "test"]


def test_status_counts(demo_report):
    assert demo_report["summary"]["statuses"] == {
        "flaky": 12, "fixed": 1, "suspect": 0, "broken": 1, "stable": 286, "insufficient": 0}


def test_timing_test_fails_on_windows_under_load(demo_rows):
    t = demo_rows[P["timing"]]
    assert t["status"] == "flaky" and t["evidence"] == "retry"
    eff = sig_effects(t)
    assert set(eff) == {"os", "load"}
    assert eff["os"]["level"] == "windows"
    assert (eff["os"]["k"], eff["os"]["n"], eff["os"]["rest_k"]) == (24, 139, 0)
    load = eff["load"]
    assert load["level"] == "slow run"
    st = load["stratum"]
    assert st["inside"] and st["level"] == "windows"
    assert (st["k"], st["n"], st["rest_k"], st["rest_n"]) == (18, 35, 6, 104)
    # two strata were looked at, so the stratum p-value is corrected for both
    assert st["strata"] == 2
    assert st["p_adj"] == pytest.approx(min(1.0, 2 * st["p"]), rel=1e-5)
    assert st["p_adj"] < 0.05
    assert t["duration"]["ratio"] > 2


def test_network_test_fails_in_the_0200_hour(demo_rows):
    t = demo_rows[P["network"]]
    assert t["status"] == "flaky"
    eff = sig_effects(t)
    assert list(eff) == ["hour"]
    h = eff["hour"]
    assert (h["level"], h["k"], h["n"], h["rest_k"], h["rest_n"]) == ("02:00", 64, 123, 1, 287)
    explained = {e["factor"]: e["explained_by"]["level"] for e in t["effects"]
                 if e["explained_by"]}
    assert explained == {"job": "02:00", "weekday": "02:00"}
    assert t["timeouts"] == t["flakes"] == 65
    assert t["duration"]["fail_median"] >= 10


def test_shared_fixture_cluster(demo_report, demo_rows):
    (c,) = demo_report["clusters"]
    assert c["members"] == sorted(P["fixture"])
    assert (c["runs_all"], c["runs_any"]) == (18, 31)
    assert c["mean_jaccard"] == pytest.approx(0.7632)
    (sig,) = c["shared_signatures"]
    pattern = next(s["pattern"] for s in demo_report["signatures"] if s["id"] == sig)
    assert pattern.startswith("psycopg.OperationalError: connection to server at \"<ip>\"")
    for m in P["fixture"]:
        assert demo_rows[m]["status"] == "flaky" and not sig_effects(demo_rows[m])


def test_order_dependent_test(demo_rows):
    t = demo_rows[P["order"]]
    assert t["status"] == "flaky"
    eff = sig_effects(t)
    assert list(eff) == ["after"]
    a = eff["after"]
    assert a["level"] == P["order_culprit"]
    assert (a["k"], a["n"], a["rest_k"], a["rest_n"]) == (135, 198, 0, 212)
    late = next(e for e in t["effects"] if e["factor"] == "order")
    assert late["explained_by"]["factor"] == "after"
    assert demo_rows[P["order_culprit"]]["status"] == "stable"


def test_broken_test_is_not_flaky(demo_rows):
    t = demo_rows[P["broken"]]
    assert t["status"] == "broken" and t["flakes"] == 0 and t["flip_commits"] == 0
    assert t["broken_runs"] == t["fails"] == 140
    assert t["broken_since"]["date"].startswith("2026-09-28")


def test_fixed_test_is_recognised(demo_rows):
    t = demo_rows[P["fixed"]]
    assert t["status"] == "fixed" and t["trend"] == "fixed"
    fa = t["fixed_after"]
    assert fa["clean_runs"] == 237 and fa["date"].startswith("2026-09-18")
    assert fa["chance_if_unfixed"] < 1e-9
    assert fa["old_rate"] == pytest.approx(0.150289)


def test_low_rate_flaky_tests_found_and_nothing_else(demo_report):
    tests = synth._tests(random.Random(7), 300)
    noisy = {t.id for t in tests if t.noise_rate > 0}
    planted = {P["timing"], P["network"], P["order"], *P["fixture"]}
    flaky = {t["id"] for t in demo_report["tests"] if t["status"] == "flaky"}
    assert flaky == planted | noisy
    assert len(noisy) == 5


def test_no_false_suspects_or_broken(demo_report):
    others = [t for t in demo_report["tests"] if t["status"] in ("suspect", "broken", "fixed")]
    assert {t["id"] for t in others} == {P["broken"], P["fixed"]}


def test_outages_set_aside(demo_report):
    mass = demo_report["summary"]["mass_failure_runs"]
    assert len(mass) == 2
    for i in mass:
        r = demo_report["runs"][i]
        assert r["failed"] > 0.3 * r["tests"]


def test_flakiest_first(demo_report):
    flaky = [t for t in demo_report["tests"] if t["status"] == "flaky"]
    assert flaky[0]["id"] == P["order"] and flaky[1]["id"] == P["network"]
    scores = [t["score"] for t in flaky]
    assert scores == sorted(scores, reverse=True)


def test_windows_skip_counted(demo_rows):
    t = demo_rows[synth.WIN_SKIP]
    assert t["skips"] > 100 and t["status"] == "stable"


def test_generator_is_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    ia = synth.generate(a, seed=11, n_tests=40)
    ib = synth.generate(b, seed=11, n_tests=40)
    assert ia == ib
    fa = sorted(p.relative_to(a).as_posix() for p in a.rglob("*") if p.is_file())
    fb = sorted(p.relative_to(b).as_posix() for p in b.rglob("*") if p.is_file())
    assert fa == fb
    for rel in fa[:20] + ["runs.csv"]:
        assert (a / rel).read_bytes() == (b / rel).read_bytes()


def test_other_seed_differs(tmp_path):
    synth.generate(tmp_path / "a", seed=1, n_tests=30)
    synth.generate(tmp_path / "b", seed=2, n_tests=30)
    assert (tmp_path / "a" / "runs.csv").read_bytes() != (tmp_path / "b" / "runs.csv").read_bytes()


def test_planted_ids_exist_in_every_size(tmp_path):
    synth.generate(tmp_path, seed=3, n_tests=20)
    text = next((tmp_path / "history").iterdir()).joinpath("junit-unit.xml").read_text("utf-8")
    assert 'name="test_cold_start_reports_miss"' in text
