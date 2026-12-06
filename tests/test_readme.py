"""The README says what the code does: its numbers, links, options and snippets are checked."""

import re
from pathlib import Path

import pytest

from flake_hunter import __version__, synth
from flake_hunter.cli import build_parser
from flake_hunter.loader import load

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
P = synth.PLANTED
ALLOWED = ("https://github.com/chasebuilds/", "https://chasebuilds.github.io/",
           "https://img.shields.io/")


def section(title):
    m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", README, re.M | re.S)
    assert m, title
    return m.group(1)


def name(tid):
    return tid.split("::")[-1]


def test_section_order():
    heads = re.findall(r"^## (.+)$", README, re.M)
    assert heads == ["Quickstart", "Input formats", "What it finds", "How it scores",
                     "Effects and clusters", "Outputs", "GitHub Actions", "Performance",
                     "Limitations", "Project structure", "Tests", "License"]


def test_badges_and_hero():
    top = README.split("## Quickstart")[0]
    assert "actions/workflows/ci.yml/badge.svg" in top
    for badge in ("python-3.11%2B", "license-MIT", "dependencies-none"):
        assert f"https://img.shields.io/badge/{badge}" in top
    assert "](docs/media/hero.gif)" in top
    assert "[Try the demo](https://chasebuilds.github.io/flake-hunter/)" in top


def test_every_url_is_allowed():
    urls = re.findall(r"https?://[^\s)\"'<>`]+", README)
    assert urls
    bad = [u for u in urls if not u.startswith(ALLOWED)]
    assert bad == []


def test_relative_links_exist():
    links = re.findall(r"\]\((?!https?://|#)([^)\s]+)\)", README)
    assert len(links) >= 10
    for link in links:
        assert (ROOT / link).exists(), link


def test_no_claim_of_published_package():
    assert "There is no published action or PyPI package" in README
    assert not re.search(r"pip install flake-hunter\b", README)
    assert "uses: chasebuilds/" not in README
    assert "npm" not in README.lower()


def test_license_line():
    assert section("License").strip() == ("MIT, see [LICENSE](LICENSE). "
                                          "Copyright (c) 2026 chasebuilds.")
    assert "Copyright (c) 2026 chasebuilds" in (ROOT / "LICENSE").read_text(encoding="utf-8")


def test_options_table_matches_the_parser():
    sub = build_parser()._subparsers._group_actions[0].choices["scan"]
    flags = {o for a in sub._actions for o in a.option_strings if o.startswith("--")}
    documented = set(re.findall(r"^\| `(--[a-z-]+)", section("Quickstart"), re.M))
    assert documented == flags - {"--help", "--title", "--quiet"}


def test_exit_codes_documented():
    q = section("Quickstart")
    for code in ("`0` done", "`1` new flaky", "`2` bad arguments", "`3` no readable"):
        assert code in q


def test_variant_links_cover_every_example():
    files = sorted(p.name for p in (ROOT / "examples/variants").glob("*.xml"))
    for f in files:
        assert f"(examples/variants/{f})" in README


# ---- "What it finds" quotes the demo report exactly ----

def test_history_numbers(demo_report):
    s = demo_report["summary"]
    w = section("What it finds")
    assert f"{s['tests']} tests, {s['runs']} runs, {s['commits']} commits" in w
    assert f"{s['records']:,} results" in w
    assert f"**{s['statuses']['flaky']}\nflaky**" in w or f"**{s['statuses']['flaky']} flaky**" in w
    assert f"**{s['statuses']['stable']}** stable" in w
    assert f"The **{len(s['mass_failure_runs'])}** outage runs" in w
    assert "random.Random(7)" in w and synth.generate.__defaults__[0] == 7


def test_order_row(demo_rows):
    t = demo_rows[P["order"]]
    a = next(e for e in t["effects"] if e["significant"])
    w = section("What it finds")
    lo, hi = t["ci"]
    assert (f"`{name(P['order'])}`: score **{t['score']:.1%}** "
            f"(90% CI {lo:.1%} to {hi:.1%})") in w
    assert f"**{a['k']}/{a['n']}** when it runs after `{name(a['level'])}`" in w
    assert f"**{a['rest_k']}/{a['rest_n']}** otherwise" in w


def test_network_row(demo_rows):
    t = demo_rows[P["network"]]
    h = next(e for e in t["effects"] if e["significant"])
    w = section("What it finds")
    assert (f"`{name(P['network'])}`: flakes **{h['k']}/{h['n']}** in the {h['level']} UTC "
            f"hour, **{h['rest_k']}/{h['rest_n']}** otherwise; all **{t['timeouts']}** "
            "failures are timeouts") in w


def test_timing_row(demo_rows):
    t = demo_rows[P["timing"]]
    eff = {e["factor"]: e for e in t["effects"] if e["significant"]}
    o, st = eff["os"], eff["load"]["stratum"]
    w = section("What it finds")
    assert f"**{o['k']}/{o['n']}** on windows, **{o['rest_k']}/{o['rest_n']}** elsewhere" in w
    assert f"(**{st['k']}/{st['n']}** vs **{st['rest_k']}/{st['rest_n']}**)" in w


def test_cluster_row(demo_report):
    (c,) = demo_report["clusters"]
    w = section("What it finds")
    assert f"Cluster **{c['id']}**: all four, mean Jaccard **{c['mean_jaccard']:.2f}**" in w
    assert f"all failed together in **{c['runs_all']}** runs" in w
    sig = next(s["pattern"] for s in demo_report["signatures"]
               if s["id"] == c["shared_signatures"][0])
    quoted = re.search(r"one shared signature `([^`]+)`", w).group(1)
    assert sig.startswith(quoted)


def test_broken_and_fixed_rows(demo_rows):
    b, f = demo_rows[P["broken"]], demo_rows[P["fixed"]]
    w = section("What it finds")
    assert (f"`{name(P['broken'])}`: **broken**, not flaky, since "
            f"{b['broken_since']['date'][:10]}; its **{b['broken_runs']}** failing runs") in w
    fa = f["fixed_after"]
    assert (f"`{name(P['fixed'])}`: **likely fixed** after {fa['date'][:10]}, **0** flakes in "
            f"**{fa['clean_runs']}** runs at an old rate of **{fa['old_rate']:.1%}**") in w
    assert fa["chance_if_unfixed"] < 1e-9


def test_noise_count(demo_report):
    import random

    noisy = [t for t in synth._tests(random.Random(7), 300) if t.noise_rate > 0]
    w = section("What it finds")
    assert f"the **{len(noisy)}** tests planted with a quiet " in w
    assert f"{noisy[0].noise_rate:.1%} flake rate" in w


# ---- scoring section ----

def test_prior_and_worked_example():
    from flake_hunter.analysis import Settings

    s = Settings()
    sc = " ".join(section("How it scores").split())
    assert f"**Beta({s.prior_a}, {s.prior_b})**" in sc
    mean = s.prior_a / (s.prior_a + s.prior_b)
    assert f"a mean of {mean:.0%}, worth {s.prior_a + s.prior_b:.0f} runs" in sc
    assert f"down to {(1 + s.prior_a) / (3 + s.prior_a + s.prior_b):.1%}" in sc
    assert f"at least {s.fixed_min_clean} clean runs" in sc
    assert f"at least {s.fixed_min_flakes} flakes" in sc
    assert f"below {s.fixed_p}" in sc
    e = " ".join(section("Effects and clusters").split())
    assert f"at least {s.cluster_jaccard} over at least {s.cluster_min_co}" in e
    assert f"at least {s.effects_min_events} flake events" in e


def test_performance_section_numbers(demo_report):
    perf = section("Performance")
    assert f"**{demo_report['summary']['records']:,}** results" in perf
    assert "[tools/bench.py](tools/bench.py)" in perf
    kb = round((ROOT / "docs/index.html").stat().st_size / 1000)
    quoted = int(re.search(r"The dashboard is (\d+) KB", perf).group(1))
    assert abs(quoted - kb) <= 3


# ---- the Actions snippet's artifact layout really parses ----

def test_artifact_name_layout_loads(tmp_path):
    tmpl = re.search(r"name: (run=\$\{\{ github\.run_id \}\},.*)$", README, re.M).group(1)
    values = {"github.run_id": "9001", "github.run_attempt": "2", "github.sha": "a1b2c3d4e5f6",
              "runner.os": "Windows", "github.job": "test", "steps.t.outputs.s": "1788264407"}
    folder = re.sub(r"\$\{\{ ([\w.]+) \}\}", lambda m: values[m.group(1)], tmpl)
    report = tmp_path / "history" / "9001" / folder / "junit.xml"
    report.parent.mkdir(parents=True)
    report.write_text('<testsuite name="s"><testcase classname="m" name="t"/></testsuite>',
                      encoding="utf-8")
    loaded = load([tmp_path / "history"])
    (run,) = loaded.runs
    m = run.meta
    assert (m.run_id, m.attempt, m.commit, m.os, m.job) == ("9001", 2, "a1b2c3d4e5f6",
                                                           "windows", "test")
    assert m.started is not None and m.started.isoformat().startswith("2026-09-01T12:06:47")


@pytest.mark.parametrize("example", [
    "reports/run=812,attempt=2,os=windows,sha=4f7f505aef9e/junit.xml",
    "reports/run=813/os=linux/job=unit__sha=62e338d74ff1.xml",
])
def test_layout_examples_parse(tmp_path, example):
    assert example in README
    p = tmp_path / example
    p.parent.mkdir(parents=True)
    p.write_text('<testsuite name="s"><testcase classname="m" name="t"/></testsuite>',
                 encoding="utf-8")
    (run,) = load([tmp_path / "reports"]).runs
    assert run.meta.run_id in ("812", "813") and run.meta.commit and run.meta.os


def test_name_pattern_example_compiles():
    pat = re.search(r"--name-pattern '([^']+)'", README).group(1)
    m = re.search(pat, "4411-linux-62e338d.xml")
    assert m.groupdict() == {"run_id": "4411", "os": "linux", "commit": "62e338d"}


def test_runs_csv_example_columns():
    head = (ROOT / "examples/demo/runs.csv").read_text(encoding="utf-8").splitlines()[0]
    assert f"   {head}\n" in README


def test_version_mentioned_nowhere_stale():
    assert __version__ == "0.1.0"
    assert "0.0." not in README
