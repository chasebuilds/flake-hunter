"""Text outputs: JSON report, quarantine list (YAML and JSON), Markdown summary, SVG badge."""

from __future__ import annotations

import json
from collections.abc import Iterable
from xml.sax.saxutils import escape as xml_escape

Report = dict[str, object]

STATUS_WORD = {"flaky": "flaky", "fixed": "likely fixed", "suspect": "suspect",
               "broken": "broken", "stable": "stable", "insufficient": "too few runs"}


def dump_json(data: object) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n"


def pct(x: object, nd: int = 1) -> str:
    if x is None:
        return "n/a"
    v = float(x) * 100  # type: ignore[arg-type]
    if 0 < v < 0.1:
        return "<0.1%"
    return f"{v:.{nd}f}%"


def plural(n: object, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _tests(report: Report) -> list[dict[str, object]]:
    return report["tests"]  # type: ignore[return-value]


def _sig_index(report: Report) -> dict[str, dict[str, object]]:
    return {str(s["id"]): s for s in report["signatures"]}  # type: ignore[attr-defined]


def effect_phrase(e: dict[str, object]) -> str:
    f, lv = e["factor"], e["level"]
    a = f"{pct(e['rate'], 0)} ({e['k']}/{e['n']})"
    b = f"{pct(e['rest_rate'], 0)} ({e['rest_k']}/{e['rest_n']})"
    where = {"os": f"on {lv}", "job": f"in job {lv}", "hour": f"in the {lv} UTC hour",
             "weekday": f"on {lv}", "load": f"in {lv}s", "order": f"when it runs {lv}",
             "after": f"when it runs after {lv}"}.get(str(f), f"at {lv}")
    return f"flakes {a} {where}, {b} otherwise"


def reason(t: dict[str, object], sigs: dict[str, dict[str, object]]) -> str:
    parts = []
    if t["retry_flips"]:
        parts.append(f"passed and failed on the same commit in the same OS and job "
                     f"{plural(t['retry_flips'], 'time')}")
    elif t["flip_commits"]:
        parts.append(f"passed and failed on {plural(t['flip_commits'], 'commit')}")
    if t["retried_passes"]:
        parts.append(f"needed an in-run retry in {plural(t['retried_passes'], 'run')}")
    if t["status"] == "suspect":
        parts.append(f"{t['blips']} isolated failures between passes on other commits "
                     "(weaker evidence)")
    eff = [e for e in t.get("effects", []) if e["significant"]]  # type: ignore[attr-defined]
    if eff:
        parts.append(effect_phrase(eff[0]))
    sl = t["signatures"]
    if sl:
        top = sigs.get(str(sl[0]["id"]))  # type: ignore[index]
        if top:
            parts.append(f"top failure: {top['pattern']}")
    return "; ".join(parts)


def quarantine(report: Report) -> list[dict[str, object]]:
    sigs = _sig_index(report)
    out = []
    for t in _tests(report):
        if t["status"] != "flaky":
            continue
        out.append({
            "test": t["id"], "flake_score": t["score"], "credible_interval": t["ci"],
            "evidence": t["evidence"], "reason": reason(t, sigs),
            "runs": t["scored_runs"], "flakes": t["flakes"],
            "same_commit_flips": t["flip_commits"], "first_seen": t["first_flake"],
            "last_seen": t["last_flake"], "example_commits": t["example_commits"],
            "signature": t["signatures"][0]["id"] if t["signatures"] else None,  # type: ignore[index]
        })
    return out


def quarantine_json(report: Report) -> str:
    return dump_json({"tool": report["tool"], "quarantine": quarantine(report)})


def _yaml_scalar(v: object) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return json.dumps(v)
    return json.dumps(str(v), ensure_ascii=True)  # a JSON string is a valid YAML scalar


def _yaml_value(key: str, v: object, indent: str) -> Iterable[str]:
    if isinstance(v, list):
        if not v:
            yield f"{indent}{key}: []"
        elif all(not isinstance(x, (dict, list)) for x in v):
            yield f"{indent}{key}: [{', '.join(_yaml_scalar(x) for x in v)}]"
        else:
            yield f"{indent}{key}:"
            for item in v:
                yield from _yaml_item(item, indent + "  ")
    elif isinstance(v, dict):
        yield f"{indent}{key}:"
        for k2, v2 in v.items():
            yield from _yaml_value(str(k2), v2, indent + "  ")
    else:
        yield f"{indent}{key}: {_yaml_scalar(v)}"


def _yaml_item(item: object, indent: str) -> Iterable[str]:
    if not isinstance(item, dict):
        yield f"{indent}- {_yaml_scalar(item)}"
        return
    first = True
    for k, v in item.items():
        lines = list(_yaml_value(str(k), v, indent + "  "))
        if first:
            lines[0] = f"{indent}- " + lines[0][len(indent) + 2:]
            first = False
        yield from lines


def quarantine_yaml(report: Report) -> str:
    items = quarantine(report)
    tool = report["tool"]
    count = plural(len(items), "flaky test")
    head = [f"# flake-hunter {tool['version']} quarantine list: {count}.",  # type: ignore[index]
            "# Each entry passed and failed on the same commit. Skip or retry these while you",
            "# fix them; the reason and evidence say why each one is here.",
            "version: 1"]
    if not items:
        return "\n".join(head + ["quarantine: []"]) + "\n"
    body = ["quarantine:"]
    for item in items:
        body.extend(_yaml_item(item, "  "))
    return "\n".join(head + body) + "\n"


def _md_escape(s: str) -> str:
    """Escape for Markdown prose and table cells."""
    return s.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def _code(s: str) -> str:
    """An inline code span; entities are not decoded inside one, so only | and ` matter."""
    return "`" + s.replace("`", "'").replace("|", "\\|") + "`"


def _name(test_id: str) -> str:
    return test_id.rsplit("::", 1)[-1]


def shorten(test_id: str, n: int = 70) -> str:
    return test_id if len(test_id) <= n else "..." + test_id[-(n - 3):]


def markdown(report: Report, new_flakes: list[str] | None = None, top: int = 15,
             dashboard_url: str | None = None) -> str:
    summ = report["summary"]
    st = summ["statuses"]  # type: ignore[index]
    tests = _tests(report)
    sigs = _sig_index(report)
    flaky = [t for t in tests if t["status"] == "flaky"]
    lines = ["## flake-hunter", ""]
    lines.append(f"**{st['flaky']} flaky** · {st['fixed']} likely fixed · {st['suspect']} "
                 f"suspect · {st['broken']} broken · {summ['tests']} tests over "
                 f"{summ['runs']} runs and {summ['commits']} commits")
    if summ["first_run"]:
        lines[-1] += f" ({str(summ['first_run'])[:10]} to {str(summ['last_run'])[:10]})"
    lines.append("")
    if new_flakes:
        lines.append(f"> **{plural(len(new_flakes), 'new flaky test')}** not in the baseline: "
                     + ", ".join(_code(shorten(t, 60)) for t in new_flakes[:10]))
        lines.append("")
    if flaky:
        lines += ["| Test | Flake score (90% CI) | Flakes / runs | Evidence | Strongest effect |",
                  "| --- | --- | --- | --- | --- |"]
        for t in flaky[:top]:
            eff = [e for e in t["effects"] if e["significant"]]  # type: ignore[attr-defined]
            ci = t["ci"]
            lines.append(
                f"| {_code(shorten(str(t['id'])))} | {pct(t['score'])} "
                f"({pct(ci[0])} to {pct(ci[1])}) | {t['flakes']} / {t['scored_runs']} | "  # type: ignore[index]
                f"{t['evidence']}, {plural(t['flip_commits'], 'commit')} | "
                f"{_md_escape(effect_phrase(eff[0])) if eff else 'none found'} |")
        if len(flaky) > top:
            lines.append(f"\n{len(flaky) - top} more in the full report.")
        lines.append("")
    else:
        lines += ["No test both passed and failed on the same commit. Nothing to quarantine.",
                  ""]
    broken = [t for t in tests if t["status"] == "broken"]
    if broken:
        lines.append("**Broken, not flaky** (fails consistently; fix it, do not quarantine it):")
        for t in broken[:10]:
            since = t["broken_since"]
            where = (f"since {since['commit'] or 'an unknown commit'} "  # type: ignore[index]
                     f"({str(since['date'])[:10]})" if since  # type: ignore[index]
                     else "on " + ", ".join(t["broken_envs"]))  # type: ignore[arg-type]
            lines.append(f"- {_code(shorten(str(t['id'])))} {_md_escape(where)}")
        lines.append("")
    fixed = [t for t in tests if t["status"] == "fixed"]
    if fixed:
        lines.append("**Likely fixed** (no flakes since, and a clean streak that long would be "
                     "unlikely by chance):")
        for t in fixed[:10]:
            fa = t["fixed_after"]
            lines.append(f"- {_code(shorten(str(t['id'])))}: 0 flakes in "
                         f"{fa['clean_runs']} runs since {str(fa['date'])[:10]}, old rate "  # type: ignore[index]
                         f"{pct(fa['old_rate'])}")  # type: ignore[index]
        lines.append("")
    clusters = report["clusters"]
    if clusters:
        lines.append("**Fail together** (likely one shared cause):")
        for c in clusters[:5]:  # type: ignore[index]
            sig = sigs.get(c["shared_signatures"][0]) if c["shared_signatures"] else None
            names = ", ".join(_code(_name(m)) for m in c["members"][:6])
            more = f" and {c['size'] - 6} more" if c["size"] > 6 else ""
            lines.append(f"- {c['id']}: {names}{more}; Jaccard {c['mean_jaccard']:.2f}, "
                         f"{c['runs_all']} runs where all failed"
                         + (f"; shared failure {_code(str(sig['pattern'])[:120])}"
                            if sig else ""))
        lines.append("")
    mass = summ["mass_failure_runs"]
    if mass:
        lines.append(f"{plural(len(mass), 'run')} where most tests failed at once "  # type: ignore[arg-type]
                     f"{'was' if len(mass) == 1 else 'were'} set aside as outages, not flakes.")  # type: ignore[arg-type]
        lines.append("")
    skipped = report["input"]["skipped_files"]  # type: ignore[index]
    if skipped:
        lines.append(f"{plural(len(skipped), 'report file')} could not be read; see the JSON "  # type: ignore[arg-type]
                     "report.")
        lines.append("")
    if dashboard_url:
        lines.append(f"[Open the dashboard]({dashboard_url})")
        lines.append("")
    lines.append(f"<sub>flake-hunter {report['tool']['version']}. Flake score: posterior mean "  # type: ignore[index]
                 f"of the per-run flake rate, Beta({report['settings']['prior_a']:g}, "  # type: ignore[index]
                 f"{report['settings']['prior_b']:g}) prior.</sub>")  # type: ignore[index]
    return "\n".join(lines) + "\n"


# Verdana 11px advance widths (the font shields.io measures with), in tenths of a pixel
_W = {" ": 39, "!": 47, "(": 50, ")": 50, ",": 40, "-": 47, ".": 40, ":": 50,
      "0": 70, "1": 70, "2": 70, "3": 70, "4": 70, "5": 70, "6": 70, "7": 70, "8": 70, "9": 70,
      "a": 67, "b": 69, "c": 58, "d": 69, "e": 66, "f": 39, "g": 69, "h": 70, "i": 30,
      "j": 38, "k": 65, "l": 30, "m": 107, "n": 70, "o": 67, "p": 69, "q": 69, "r": 47,
      "s": 58, "t": 43, "u": 70, "v": 65, "w": 90, "x": 65, "y": 65, "z": 58}


def text_width(s: str) -> int:
    return round(sum(_W.get(ch, 75) for ch in s) / 10)


def badge_color(count: int) -> str:
    return ("#4c1" if count == 0 else "#dfb317" if count <= 3 else "#fe7d37" if count <= 10
            else "#e05d44")


def badge(count: int, label: str = "flaky") -> str:
    value = str(count)
    color = badge_color(count)
    lw, vw = text_width(label) + 10, text_width(value) + 10
    w = lw + vw
    lab = xml_escape(label, {'"': "&quot;"})
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" role="img" '
        f'aria-label="{lab}: {value}"><title>{lab}: {value}</title>'
        '<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" '
        'stop-opacity=".1"/><stop offset="1" stop-opacity=".1"/></linearGradient>'
        f'<clipPath id="r"><rect width="{w}" height="20" rx="3" fill="#fff"/></clipPath>'
        f'<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="#555"/>'
        f'<rect x="{lw}" width="{vw}" height="20" fill="{color}"/>'
        f'<rect width="{w}" height="20" fill="url(#s)"/></g>'
        '<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,'
        'sans-serif" font-size="11">'
        f'<text x="{lw / 2:.1f}" y="15" fill="#010101" fill-opacity=".3">{lab}</text>'
        f'<text x="{lw / 2:.1f}" y="14">{lab}</text>'
        f'<text x="{lw + vw / 2:.1f}" y="15" fill="#010101" fill-opacity=".3">{value}</text>'
        f'<text x="{lw + vw / 2:.1f}" y="14">{value}</text></g></svg>\n')
