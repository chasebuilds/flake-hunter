"""Committed examples and the GitHub Pages dashboard match a fresh build byte for byte."""

from pathlib import Path

import pytest

from flake_hunter import showcase

ROOT = Path(__file__).resolve().parents[1]
FILES = ["examples/demo/out/report.json", "examples/demo/out/summary.md",
         "examples/demo/out/quarantine.yaml", "examples/demo/out/quarantine.json",
         "examples/demo/out/badge.svg", "examples/demo/runs.csv", "docs/index.html"]


@pytest.fixture(scope="module")
def built(tmp_path_factory, demo_dir):
    out = tmp_path_factory.mktemp("site")
    showcase.build(out, demo_dir)
    return out


@pytest.mark.parametrize("rel", FILES)
def test_committed_file_matches_fresh_build(built, rel):
    assert (ROOT / rel).read_bytes() == (built / rel).read_bytes(), (
        f"{rel} is stale: run python tools/make_examples.py")


def test_history_sample_matches(built):
    committed = sorted(p.relative_to(ROOT / "examples/demo/history").as_posix()
                       for p in (ROOT / "examples/demo/history").rglob("*.xml"))
    fresh = sorted(p.relative_to(built / "examples/demo/history").as_posix()
                   for p in (built / "examples/demo/history").rglob("*.xml"))
    assert committed == fresh and len(committed) == 2
    for rel in committed:
        assert ((ROOT / "examples/demo/history" / rel).read_bytes()
                == (built / "examples/demo/history" / rel).read_bytes())


def test_committed_sample_matches_committed_runs_csv():
    """A visitor can scan the committed sample with the committed runs.csv: every file
    finds its row, so the run gets its commit, OS, job and start time."""
    from flake_hunter.loader import load

    loaded = load([ROOT / "examples/demo/history"], ROOT / "examples/demo/runs.csv")
    assert loaded.files == 2 and loaded.warnings == []
    (run,) = loaded.runs
    m = run.meta
    assert m.commit and m.os and m.job and m.started is not None


def test_build_without_history_generates_one(tmp_path):
    rep = showcase.build(tmp_path)
    assert rep["summary"]["runs"] == 412
    built = (tmp_path / "docs" / "index.html").read_bytes()
    assert built == (ROOT / "docs/index.html").read_bytes()


def test_docs_page_has_absolute_social_tags():
    html = (ROOT / "docs/index.html").read_text(encoding="utf-8")
    for tag in ('<meta property="og:image" content="https://chasebuilds.github.io/flake-hunter/og.png">',
                '<meta name="twitter:card" content="summary_large_image">',
                '<meta property="og:url" content="https://chasebuilds.github.io/flake-hunter/">',
                '<link rel="canonical" href="https://chasebuilds.github.io/flake-hunter/">'):
        assert tag in html


def test_og_image_and_favicon_exist():
    png = (ROOT / "docs/og.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    w = int.from_bytes(png[16:20], "big")
    h = int.from_bytes(png[20:24], "big")
    assert (w, h) == (1200, 630)
    assert (ROOT / "docs/favicon.svg").read_text(encoding="utf-8").startswith("<svg")


def test_hero_gif_size():
    gif = (ROOT / "docs/media/hero.gif").read_bytes()
    assert gif[:6] in (b"GIF89a", b"GIF87a")
    assert 100_000 < len(gif) < 6 * 1024 * 1024


@pytest.mark.parametrize("name", ["pytest.xml", "jest-junit.xml", "surefire.xml",
                                  "gotestsum.xml", "nunit-converted.xml"])
def test_variant_examples_present(name):
    assert (ROOT / "examples/variants" / name).is_file()
