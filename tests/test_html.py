"""The single-file dashboard: self-contained, escaped, complete."""

import json
import re
from pathlib import Path

import pytest
from helpers import filler, make_run, report

from flake_hunter import html_report

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "flake_hunter" / "assets"


def page(name="pkg::t"):
    runs = []
    for c in range(6):
        res = {name: "F" if c % 2 == 0 else "P", **filler()}
        runs.append(make_run(2 * c, f"c{c}", res, messages={name: "</script><b>x</b>"}))
        runs.append(make_run(2 * c + 1, f"c{c}", {**res, name: "P"}, attempt=2))
    rep = report(runs)
    return rep, html_report.render(rep)


def embedded(html):
    m = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))


def test_data_round_trips():
    rep, html = page()
    data = embedded(html)
    assert data["tests"] == rep["tests"]
    assert data["summary"] == rep["summary"]
    assert set(data["runs"][0]) == {"run_id", "attempt", "commit", "os", "job", "started",
                                    "mass_failure"}


def test_hostile_test_name_cannot_break_out():
    name = 'x</script><script>alert(1)</script>&<!--'
    rep, html = page(name)
    assert html.count("</script>") == 2
    data = embedded(html)
    assert any(t["id"] == name for t in data["tests"])
    assert "<script>alert" not in html


@pytest.mark.parametrize("ch", [" ", " "])
def test_line_separators_escaped(ch):
    assert ch not in html_report.embed_json({"a": f"x{ch}y"})
    assert json.loads(html_report.embed_json({"a": f"x{ch}y"}))["a"] == f"x{ch}y"


def test_no_external_requests():
    _, html = page()
    assert not re.search(r'(src|href)="https?://', html)
    assert "@import" not in html and "fonts.googleapis" not in html
    assert "fetch(" not in html and "XMLHttpRequest" not in html


def test_placeholders_all_filled():
    _, html = page()
    for ph in ("{{TITLE}}", "{{CSS}}", "{{JS}}", "{{DATA}}", "{{HEAD}}", "{{DESCRIPTION}}"):
        assert ph not in html


def test_title_and_description_escaped():
    rep, _ = page()
    html = html_report.render(rep, title='a "b" <c>', description="d & e")
    assert "<title>a &quot;b&quot; &lt;c&gt;</title>" in html
    assert 'content="d &amp; e"' in html


def test_head_injected():
    rep, _ = page()
    html = html_report.render(rep, head='<meta name="x" content="y">\n')
    assert '<meta name="x" content="y">' in html


@pytest.mark.parametrize("view", ["overview", "tests", "heatmap", "effects", "clusters",
                                  "signatures"])
def test_every_view_is_in_the_dock_and_router(view):
    html = (ASSETS / "dashboard.html").read_text(encoding="utf-8")
    js = (ASSETS / "dashboard.js").read_text(encoding="utf-8")
    assert f'data-view="{view}"' in html
    assert re.search(rf"\b{view}\b[^,]*,|{view}: ", js.split("const VIEWS")[1].split("};")[0])


def test_dark_mode_defined_three_ways():
    css = (ASSETS / "dashboard.css").read_text(encoding="utf-8")
    assert '@media (prefers-color-scheme: dark) { :root:not([data-theme="light"])' in css
    assert ':root[data-theme="dark"]' in css
    assert "prefers-reduced-motion" in css
    assert "backdrop-filter" in css


def test_glass_tokens_match_both_dark_blocks():
    css = (ASSETS / "dashboard.css").read_text(encoding="utf-8")
    blocks = re.findall(r'(?:prefers-color-scheme: dark\) \{ :root:not\(\[data-theme="light"\]\) '
                        r'\{|:root\[data-theme="dark"\] \{)(.*?)\}', css, re.S)
    assert len(blocks) == 2
    norm = [sorted(re.findall(r"(--[\w-]+):\s*([^;]+);", b)) for b in blocks]
    assert norm[0] == norm[1]


def test_js_escapes_everything_it_injects():
    js = (ASSETS / "dashboard.js").read_text(encoding="utf-8")
    # test ids reach the DOM only through esc(); spot-check the risky sites
    assert "esc(name)" in js and "esc(owner)" in js and "esc(s.pattern)" in js
    assert "innerHTML = html" in js  # tooltips: html built from esc() pieces or TIPS
    assert "eval(" not in js and "new Function" not in js


def test_js_marks_ready_for_capture():
    assert "root.dataset.ready = '1'" in (ASSETS / "dashboard.js").read_text(encoding="utf-8")


def test_page_size_reasonable_for_demo():
    size = (ROOT / "docs" / "index.html").stat().st_size
    assert 100_000 < size < 1_500_000


def test_assets_have_no_tabs_or_trailing_spaces():
    for name in ("dashboard.css", "dashboard.js", "dashboard.html"):
        for i, line in enumerate((ASSETS / name).read_text(encoding="utf-8").splitlines(), 1):
            assert "\t" not in line and line == line.rstrip(), f"{name}:{i}"
