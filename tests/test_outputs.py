"""Quarantine YAML/JSON, Markdown summary, badge."""

import json
import re

import pytest
from helpers import filler, make_run, report

from flake_hunter import outputs


def yaml_subset(text):
    """Parse the YAML subset quarantine_yaml writes (block maps, block lists of maps, flow
    lists of scalars, JSON-style scalars), so the tests can check it round-trips."""
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]

    def scalar(s):
        s = s.strip()
        if s.startswith("["):
            inner = s[1:-1].strip()
            return [] if not inner else json.loads("[" + inner + "]")
        return json.loads(s)

    def block(i, indent):
        if lines[i].startswith(" " * indent + "- "):
            out = []
            while i < len(lines) and lines[i].startswith(" " * indent + "- "):
                lines[i] = lines[i][: indent] + "  " + lines[i][indent + 2:]
                item, i = block(i, indent + 2)
                out.append(item)
            return out, i
        out = {}
        while i < len(lines):
            ln = lines[i]
            cur = len(ln) - len(ln.lstrip(" "))
            if cur < indent:
                break
            key, _, rest = ln.strip().partition(":")
            if rest.strip():
                out[key] = scalar(rest)
                i += 1
            else:
                out[key], i = block(i + 1, indent + 2)
        return out, i

    return block(0, 0)[0]


def flaky_report(name="pkg::flaky"):
    runs = []
    for c in range(8):
        res = {name: "F" if c % 2 == 0 else "P", **filler()}
        runs.append(make_run(2 * c, f"c{c}", res, messages={name: "boom 1"}))
        runs.append(make_run(2 * c + 1, f"c{c}", {**res, name: "P"}, attempt=2))
    return report(runs)


def test_quarantine_entries():
    rep = flaky_report()
    (q,) = outputs.quarantine(rep)
    assert q["test"] == "pkg::flaky" and q["evidence"] == "retry"
    assert q["flakes"] == 4 and q["same_commit_flips"] == 4
    assert "passed and failed on the same commit" in q["reason"]
    assert "top failure: boom <n>" in q["reason"]
    assert len(q["signature"]) == 8


def test_quarantine_json_and_yaml_round_trip():
    rep = flaky_report()
    want = outputs.quarantine(rep)
    assert json.loads(outputs.quarantine_json(rep))["quarantine"] == want
    y = yaml_subset(outputs.quarantine_yaml(rep))
    assert y["version"] == 1
    assert y["quarantine"] == json.loads(json.dumps(want))


def test_yaml_hostile_test_names_round_trip():
    name = 'weird: "quoted" # not a comment\n- [x] {y} \\ end'
    rep = flaky_report(name)
    y = yaml_subset(outputs.quarantine_yaml(rep))
    assert y["quarantine"][0]["test"] == name


def test_yaml_empty_list():
    rep = report([make_run(i, f"c{i}", filler()) for i in range(6)])
    text = outputs.quarantine_yaml(rep)
    assert text.endswith("quarantine: []\n") and yaml_subset(text)["quarantine"] == []


@pytest.mark.parametrize("value,want", [(None, "null"), (True, "true"), (False, "false"),
                                        (3, "3"), (0.25, "0.25"), ("a: b", '"a: b"'),
                                        ("ü", '"\\u00fc"'), ("", '""')])
def test_yaml_scalar(value, want):
    assert outputs._yaml_scalar(value) == want


def test_yaml_nested_values():
    lines = list(outputs._yaml_value("k", {"a": [1, 2], "b": [], "c": [{"x": 1}]}, ""))
    assert lines == ["k:", "  a: [1, 2]", "  b: []", "  c:", "    - x: 1"]


# ---- markdown ----

def test_markdown_table_and_sections():
    md = outputs.markdown(flaky_report())
    assert md.startswith("## flake-hunter\n")
    assert "**1 flaky**" in md
    assert "| `pkg::flaky` |" in md
    assert "retry, 4 commits" in md
    assert md.rstrip().endswith("prior.</sub>")


def test_markdown_escapes_pipes_and_backticks():
    md = outputs.markdown(flaky_report("a|b`c"))
    assert "`a\\|b'c`" in md


def test_markdown_new_flakes_and_link():
    md = outputs.markdown(flaky_report(), new_flakes=["pkg::flaky"],
                          dashboard_url="https://chasebuilds.github.io/flake-hunter/")
    assert "> **1 new flaky test** not in the baseline: `pkg::flaky`" in md
    assert "[Open the dashboard](https://chasebuilds.github.io/flake-hunter/)" in md


def test_markdown_nothing_flaky():
    rep = report([make_run(i, f"c{i}", filler()) for i in range(6)])
    md = outputs.markdown(rep)
    assert "Nothing to quarantine." in md and "|" not in md.split("<sub>")[0]


def test_markdown_lists_broken_and_fixed():
    runs = [make_run(i, f"c{i}", {"b::t": "P" if i < 4 else "F", **filler()}) for i in range(10)]
    md = outputs.markdown(report(runs))
    assert "**Broken, not flaky**" in md and "`b::t` since c4" in md


def test_markdown_top_limit():
    runs = []
    for c in range(8):
        res = {f"p::t{i}": "F" if c % 2 == 0 else "P" for i in range(4)}
        runs.append(make_run(2 * c, f"c{c}", res, messages={k: f"m{k}" for k in res}))
        runs.append(make_run(2 * c + 1, f"c{c}", {k: "P" for k in res}, attempt=2))
    md = outputs.markdown(report(runs), top=2)
    assert "2 more in the full report." in md


@pytest.mark.parametrize("x,want", [(None, "n/a"), (0, "0.0%"), (0.0004, "<0.1%"),
                                    (0.123, "12.3%"), (1, "100.0%")])
def test_pct(x, want):
    assert outputs.pct(x) == want


def test_shorten():
    assert outputs.shorten("x" * 100, 20) == "..." + "x" * 17
    assert outputs.shorten("abc", 20) == "abc"


# ---- badge ----

@pytest.mark.parametrize("n,color", [(0, "#4c1"), (1, "#dfb317"), (3, "#dfb317"),
                                     (4, "#fe7d37"), (10, "#fe7d37"), (11, "#e05d44"),
                                     (250, "#e05d44")])
def test_badge_color(n, color):
    svg = outputs.badge(n)
    assert f'fill="{color}"' in svg and f">{n}</text>" in svg


def test_badge_is_well_formed_svg():
    import xml.dom.minidom

    doc = xml.dom.minidom.parseString(outputs.badge(12))
    svg = doc.documentElement
    assert svg.tagName == "svg" and svg.getAttribute("aria-label") == "flaky: 12"
    widths = [int(r.getAttribute("width")) for r in doc.getElementsByTagName("rect")]
    assert widths[0] == widths[1] + widths[2]


def test_badge_escapes_label():
    svg = outputs.badge(1, label='<x&"y>')
    assert "<x&" not in svg and "&lt;x&amp;&quot;y&gt;" in svg


@pytest.mark.parametrize("s,want", [("flaky", 27), ("0", 7), ("12", 14), ("", 0)])
def test_text_width(s, want):
    assert outputs.text_width(s) == want


def test_badge_width_grows_with_digits():
    def w(n):
        return int(re.search(r'width="(\d+)"', outputs.badge(n)).group(1))

    assert w(5) < w(50) < w(500)


def test_effect_phrases():
    e = {"factor": "hour", "level": "02:00", "rate": 0.5, "k": 5, "n": 10, "rest_rate": 0.01,
         "rest_k": 1, "rest_n": 100}
    assert outputs.effect_phrase(e) == ("flakes 50% (5/10) in the 02:00 UTC hour, 1% (1/100) "
                                        "otherwise")
    assert "when it runs after a::b" in outputs.effect_phrase({**e, "factor": "after",
                                                                "level": "a::b"})
    assert "at x" in outputs.effect_phrase({**e, "factor": "other", "level": "x"})


@pytest.mark.parametrize("n,want", [(0, "0 commits"), (1, "1 commit"), (2, "2 commits")])
def test_plural(n, want):
    assert outputs.plural(n, "commit") == want
