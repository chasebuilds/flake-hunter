"""The single-file HTML dashboard: template, CSS, JS and the report JSON inlined.

No network requests: no fonts, scripts or images are fetched. The report data sits in a
<script type="application/json"> block with "<", ">", "&" and U+2028/U+2029 escaped, so a
test name cannot close the script element or inject markup.
"""

from __future__ import annotations

import json
from html import escape
from importlib.resources import files

ASSETS = files("flake_hunter") / "assets"


def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def embed_json(data: object) -> str:
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def dashboard_data(report: dict[str, object]) -> dict[str, object]:
    """The report minus what the page never reads."""
    keep = ("tool", "settings", "input", "summary", "tests", "runs", "history", "clusters",
            "signatures", "effects")
    data = {k: report[k] for k in keep if k in report}
    runs = []
    for r in report["runs"]:  # type: ignore[attr-defined]
        runs.append({k: r[k] for k in ("run_id", "attempt", "commit", "os", "job", "started",
                                       "mass_failure")})
    data["runs"] = runs
    return data


def render(report: dict[str, object], title: str = "flake-hunter report", head: str = "",
           description: str | None = None) -> str:
    summ = report["summary"]
    desc = description or (f"{summ['statuses']['flaky']} flaky tests across "  # type: ignore[index]
                           f"{summ['runs']} CI runs and {summ['tests']} tests.")  # type: ignore[index]
    page = _asset("dashboard.html")
    page = page.replace("{{TITLE}}", escape(title)).replace("{{DESCRIPTION}}", escape(desc))
    page = page.replace("{{HEAD}}", head).replace("{{CSS}}", _asset("dashboard.css"))
    page = page.replace("{{JS}}", _asset("dashboard.js"))
    return page.replace("{{DATA}}", embed_json(dashboard_data(report)))
