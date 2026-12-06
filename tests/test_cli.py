"""The command line: outputs, formats, baselines and exit codes."""

import json
import subprocess
import sys

import pytest

from flake_hunter import __version__
from flake_hunter.cli import main

XML = '<testsuite name="s"><testcase classname="c" name="{n}">{body}</testcase></testsuite>'


def flaky_dir(tmp_path, flaky=True):
    """Six commits, two attempts each; c::flaky fails on attempt 1 of even commits."""
    root = tmp_path / "reports"
    for c in range(6):
        for attempt in (1, 2):
            d = root / f"run={c},sha=c{c},attempt={attempt},os=linux"
            d.mkdir(parents=True)
            fail = flaky and attempt == 1 and c % 2 == 0
            body = '<failure message="boom"/>' if fail else ""
            (d / "r.xml").write_text(XML.format(n="flaky", body=body), encoding="utf-8")
    return root


def run(*args):
    return main([str(a) for a in args])


def test_scan_writes_every_format(tmp_path, capsys):
    out = tmp_path / "out"
    assert run("scan", flaky_dir(tmp_path), "--out", out) == 0
    names = sorted(p.name for p in out.iterdir())
    assert names == ["badge.svg", "quarantine.json", "quarantine.yaml", "report.html",
                     "report.json", "summary.md"]
    text = capsys.readouterr().out
    assert "1 flaky" in text and "c::flaky" in text and "wrote" in text


@pytest.mark.parametrize("fmt,files", [("json", ["report.json"]), ("md", ["summary.md"]),
                                       ("yaml", ["quarantine.json", "quarantine.yaml"]),
                                       ("badge", ["badge.svg"]), ("html", ["report.html"]),
                                       ("md,badge", ["badge.svg", "summary.md"]),
                                       (" JSON , html ", ["report.html", "report.json"])])
def test_format_selection(tmp_path, fmt, files):
    out = tmp_path / "out"
    assert run("scan", flaky_dir(tmp_path), "--out", out, "--format", fmt, "--quiet") == 0
    assert sorted(p.name for p in out.iterdir()) == files


def test_format_all(tmp_path):
    out = tmp_path / "out"
    assert run("scan", flaky_dir(tmp_path), "--out", out, "--format", "all", "--quiet") == 0
    assert len(list(out.iterdir())) == 6


def test_fail_on_new_flakes_without_baseline(tmp_path, capsys):
    rc = run("scan", flaky_dir(tmp_path), "--out", tmp_path / "o", "--fail-on-new-flakes")
    assert rc == 1 and "exiting 1" in capsys.readouterr().out


def test_fail_on_new_flakes_clean_history(tmp_path):
    rc = run("scan", flaky_dir(tmp_path, flaky=False), "--out", tmp_path / "o",
             "--fail-on-new-flakes", "--quiet")
    assert rc == 0


def test_baseline_quarantine_json_suppresses_known(tmp_path):
    src = flaky_dir(tmp_path)
    run("scan", src, "--out", tmp_path / "a", "--quiet")
    rc = run("scan", src, "--out", tmp_path / "b", "--baseline", tmp_path / "a" / "quarantine.json",
             "--fail-on-new-flakes", "--quiet")
    assert rc == 0
    rep = json.loads((tmp_path / "b" / "report.json").read_text(encoding="utf-8"))
    assert rep["new_flakes"] == []


def test_baseline_report_json_and_new_flake_listed(tmp_path):
    src = flaky_dir(tmp_path)
    base = tmp_path / "base.json"
    base.write_text(json.dumps({"tests": [{"id": "other::t", "status": "flaky"}]}), "utf-8")
    rc = run("scan", src, "--out", tmp_path / "b", "--baseline", base, "--fail-on-new-flakes",
             "--quiet")
    assert rc == 1
    md = (tmp_path / "b" / "summary.md").read_text(encoding="utf-8")
    assert "1 new flaky test**" in md and "`c::flaky`" in md


@pytest.mark.parametrize("content", ["not json", '{"x": 1}', "[1, 2]"])
def test_bad_baseline_is_usage_error(tmp_path, content, capsys):
    base = tmp_path / "b.json"
    base.write_text(content, encoding="utf-8")
    assert run("scan", flaky_dir(tmp_path), "--baseline", base, "--out", tmp_path / "o") == 2
    assert "baseline" in capsys.readouterr().err


def test_missing_input_is_usage_error(tmp_path, capsys):
    assert run("scan", tmp_path / "nope") == 2
    assert "no such file" in capsys.readouterr().err


def test_no_reports_is_usage_error(tmp_path, capsys):
    (tmp_path / "empty").mkdir()
    assert run("scan", tmp_path / "empty") == 2
    assert "no *.xml" in capsys.readouterr().err


def test_all_unreadable_is_exit_3(tmp_path, capsys):
    (tmp_path / "r.xml").write_text("<testsuite>", encoding="utf-8")
    assert run("scan", tmp_path, "--out", tmp_path / "o") == 3
    assert "could be read" in capsys.readouterr().err


def test_strict_turns_a_bad_file_into_exit_2(tmp_path):
    src = flaky_dir(tmp_path)
    (src / "bad.xml").write_text("<testsuite>", encoding="utf-8")
    assert run("scan", src, "--out", tmp_path / "o", "--quiet") == 0
    assert run("scan", src, "--out", tmp_path / "o", "--strict") == 2


def test_strict_error_names_the_file(tmp_path, capsys):
    src = flaky_dir(tmp_path)
    (src / "bad.xml").write_text("<testsuite>", encoding="utf-8")
    assert run("scan", src, "--out", tmp_path / "o", "--strict") == 2
    err = capsys.readouterr().err
    assert "bad.xml:" in err and "not well-formed" in err


@pytest.mark.parametrize("mb", ["0", "-1"])
def test_max_file_mb_must_be_positive(tmp_path, capsys, mb):
    assert run("scan", flaky_dir(tmp_path), "--out", tmp_path / "o", "--max-file-mb", mb) == 2
    assert "--max-file-mb" in capsys.readouterr().err


def test_unwritable_out_is_exit_2_without_traceback(tmp_path, capsys):
    blocker = tmp_path / "taken"
    blocker.write_text("a file, not a directory", encoding="utf-8")
    assert run("scan", flaky_dir(tmp_path), "--out", blocker / "sub", "--quiet") == 2
    err = capsys.readouterr().err
    assert err.startswith("flake-hunter: ") and "Traceback" not in err


def test_unsafe_file_is_skipped_and_reported(tmp_path, capsys):
    src = flaky_dir(tmp_path)
    (src / "evil.xml").write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")
    assert run("scan", src, "--out", tmp_path / "o") == 0
    assert "refused" in capsys.readouterr().out
    rep = json.loads((tmp_path / "o" / "report.json").read_text(encoding="utf-8"))
    assert rep["input"]["skipped_files"][0]["file"] == "evil.xml"


def test_bad_runs_csv_is_usage_error(tmp_path, capsys):
    csv = tmp_path / "runs.csv"
    csv.write_text("commit\nx\n", encoding="utf-8")
    assert run("scan", flaky_dir(tmp_path), "--runs", csv) == 2
    assert "file" in capsys.readouterr().err


def test_bad_pattern_is_usage_error(tmp_path):
    assert run("scan", flaky_dir(tmp_path), "--name-pattern", "(") == 2


@pytest.mark.parametrize("args", [["--since", "someday"], ["--prior", "1"], ["--prior", "0,1"],
                                  ["--format", "pdf"], ["--min-runs", "x"], ["--format", ""]])
def test_argparse_errors_exit_2(tmp_path, args):
    with pytest.raises(SystemExit) as e:
        run("scan", tmp_path, *args)
    assert e.value.code == 2


def test_min_runs_must_be_positive(tmp_path):
    assert run("scan", flaky_dir(tmp_path), "--min-runs", "0") == 2


def test_since_and_branch(tmp_path):
    src = flaky_dir(tmp_path)
    assert run("scan", src, "--out", tmp_path / "o", "--branch", "nope", "--quiet") == 0
    rep = json.loads((tmp_path / "o" / "report.json").read_text(encoding="utf-8"))
    assert rep["summary"]["runs"] == 0 and rep["input"]["filtered_runs"] == 12


def test_prior_option(tmp_path):
    out = tmp_path / "o"
    run("scan", flaky_dir(tmp_path), "--out", out, "--prior", "1,1", "--quiet")
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert rep["settings"]["prior_a"] == 1.0
    assert rep["tests"][0]["score"] == pytest.approx((1 + 3) / (2 + 12), abs=1e-6)


def test_max_file_mb(tmp_path, capsys):
    assert run("scan", flaky_dir(tmp_path), "--out", tmp_path / "o", "--max-file-mb",
               "0.00001") == 3


def test_title_in_html(tmp_path):
    out = tmp_path / "o"
    run("scan", flaky_dir(tmp_path), "--out", out, "--title", "My <CI>", "--quiet",
        "--format", "html")
    assert "<title>My &lt;CI&gt;</title>" in (out / "report.html").read_text(encoding="utf-8")


def test_quiet_prints_nothing(tmp_path, capsys):
    run("scan", flaky_dir(tmp_path), "--out", tmp_path / "o", "--quiet")
    assert capsys.readouterr().out == ""


def test_demo_command(tmp_path, capsys):
    assert run("demo", tmp_path / "d", "--tests", "30", "--seed", "3") == 0
    out = capsys.readouterr().out
    assert "next: flake-hunter scan" in out
    assert (tmp_path / "d" / "runs.csv").is_file()
    assert run("scan", tmp_path / "d" / "history", "--runs", tmp_path / "d" / "runs.csv",
               "--out", tmp_path / "r", "--quiet") == 0


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0 and __version__ in capsys.readouterr().out


def test_no_command_is_an_error():
    with pytest.raises(SystemExit) as e:
        main([])
    assert e.value.code == 2


def test_module_entry_point(tmp_path):
    r = subprocess.run([sys.executable, "-m", "flake_hunter", "--version"],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "flake-hunter" in r.stdout


def test_summary_md_is_job_summary_ready(tmp_path):
    out = tmp_path / "o"
    run("scan", flaky_dir(tmp_path), "--out", out, "--quiet")
    md = (out / "summary.md").read_text(encoding="utf-8")
    assert md.startswith("## flake-hunter") and "\r" not in md
