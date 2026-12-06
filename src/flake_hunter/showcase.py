"""Build the committed demo outputs and the GitHub Pages dashboard from the seeded history.

`python tools/make_examples.py` calls build(); the tests call it into a temp folder and
compare every file byte for byte with the committed copies.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from . import html_report, outputs, synth
from .analysis import analyze
from .loader import load

SITE = "https://chasebuilds.github.io/flake-hunter/"
TITLE = "flake-hunter demo: flaky tests in a synthetic CI history"
DESCRIPTION = ("flake-hunter on a seeded synthetic CI history: 300 tests, about 400 runs on "
               "linux, windows and macos, with planted flaky tests it has to find.")
SEED = 7
SAMPLE_RUNS = 1


def social_head() -> str:
    tags = [
        ('property="og:type"', "website"),
        ('property="og:title"', TITLE),
        ('property="og:description"', DESCRIPTION),
        ('property="og:url"', SITE),
        ('property="og:image"', SITE + "og.png"),
        ('property="og:image:width"', "1200"),
        ('property="og:image:height"', "630"),
        ('name="twitter:card"', "summary_large_image"),
        ('name="twitter:title"', TITLE),
        ('name="twitter:description"', DESCRIPTION),
        ('name="twitter:image"', SITE + "og.png"),
    ]
    lines = [f'<meta {attr} content="{value}">' for attr, value in tags]
    lines.append(f'<link rel="canonical" href="{SITE}">')
    return "\n".join(lines) + "\n"


def build(root: str | Path, history: str | Path | None = None) -> dict[str, object]:
    """Write examples/demo/** and docs/index.html under root. Returns the report."""
    root = Path(root)
    tmp = None
    if history is None:
        tmp = tempfile.mkdtemp(prefix="flake-hunter-demo-")
        history = tmp
        synth.generate(history, seed=SEED)
    history = Path(history)
    try:
        loaded = load([history / "history"], history / "runs.csv")
        report = analyze(loaded)
        report["new_flakes"] = None
        demo = root / "examples" / "demo"
        out = demo / "out"
        out.mkdir(parents=True, exist_ok=True)
        files = {
            out / "report.json": outputs.dump_json(report),
            out / "summary.md": outputs.markdown(report, dashboard_url=SITE),
            out / "quarantine.yaml": outputs.quarantine_yaml(report),
            out / "quarantine.json": outputs.quarantine_json(report),
            out / "badge.svg": outputs.badge(int(report["summary"]["flaky"])),  # type: ignore[index, call-overload]
            root / "docs" / "index.html": html_report.render(report, TITLE, social_head(),
                                                             DESCRIPTION),
        }
        runs_csv = (history / "runs.csv").read_text(encoding="utf-8")
        files[demo / "runs.csv"] = runs_csv
        for path, text in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
        sample = demo / "history"
        if sample.exists():
            shutil.rmtree(sample)
        first = sorted((history / "history").iterdir())[:SAMPLE_RUNS]
        for run_dir in first:
            dest = sample / run_dir.name
            dest.mkdir(parents=True)
            for f in sorted(run_dir.iterdir()):
                dest.joinpath(f.name).write_bytes(f.read_bytes())
        return report
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
