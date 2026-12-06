"""Run metadata sources and file discovery."""

from datetime import UTC, datetime

import pytest

from flake_hunter import meta
from flake_hunter.loader import find_reports, load, natural_key

XML = '<testsuite name="s"><testcase classname="c" name="{n}"{extra}/></testsuite>'


def write(path, name="a", extra=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(XML.format(n=name, extra=extra), encoding="utf-8")
    return path


# ---- parse_time ----

@pytest.mark.parametrize("raw,want", [
    ("2026-09-01T12:00:00Z", datetime(2026, 9, 1, 12, tzinfo=UTC)),
    ("2026-09-01T12:00:00+02:00", datetime(2026, 9, 1, 10, tzinfo=UTC)),
    ("2026-09-01 12:00:00", datetime(2026, 9, 1, 12, tzinfo=UTC)),
    ("2026-09-01", datetime(2026, 9, 1, tzinfo=UTC)),
    ("2026-09-01T12:00:00.250z", datetime(2026, 9, 1, 12, 0, 0, 250000, tzinfo=UTC)),
    ("1788264000", datetime(2026, 9, 1, 12, tzinfo=UTC)),
    ("1788264000000", datetime(2026, 9, 1, 12, tzinfo=UTC)),
    ("", None), ("yesterday", None), ("2026-13-45", None),
])
def test_parse_time(raw, want):
    assert meta.parse_time(raw) == want


@pytest.mark.parametrize("raw,want", [("ubuntu-latest", "linux"), ("Windows", "windows"),
                                      ("windows-2022", "windows"), ("macOS-14", "macos"),
                                      ("darwin", "macos"), ("linux", "linux"),
                                      ("freebsd", "freebsd"), ("", ""), ("win", "windows"),
                                      ("winter", "winter")])
def test_norm_os(raw, want):
    assert meta.norm_os(raw) == want


# ---- path segments ----

@pytest.mark.parametrize("rel,want", [
    ("run=812/os=windows/attempt=2/junit.xml", {"run_id": "812", "os": "windows",
                                                "attempt": "2"}),
    ("sha=abc123__os=linux__junit.xml", {"commit": "abc123", "os": "linux"}),
    ("run=1,sha=ff,branch=main/r.xml", {"run_id": "1", "commit": "ff", "branch": "main"}),
    ("plain/dir/report.xml", {}),
    ("job=unit (3.12)/r.xml", {"job": "unit (3.12)"}),
    ("os=linux/os=windows/r.xml", {"os": "windows"}),
    ("unknown=1/r.xml", {}),
    ("started_at=2026-09-01T10:00:00Z/r.xml", {"started": "2026-09-01T10:00:00Z"}),
    ("Runner-OS=macos/r.xml", {"os": "macos"}),
])
def test_from_segments(rel, want):
    assert meta.from_segments(rel) == want


def test_pattern_groups():
    pat = meta.compile_pattern(r"(?P<run>\d+)-(?P<attempt>\d+)/(?P<os>\w+)-junit\.xml$")
    assert meta.from_pattern(pat, "812-2/windows-junit.xml") == {
        "run_id": "812", "attempt": "2", "os": "windows"}
    assert meta.from_pattern(pat, "nope.xml") == {}
    assert meta.from_pattern(None, "x") == {}


@pytest.mark.parametrize("raw,match", [("(", "bad --name-pattern"), (r"\d+", "named groups"),
                                       (r"(?P<color>\w+)", "not understood")])
def test_pattern_errors(raw, match):
    with pytest.raises(meta.MetaError, match=match):
        meta.compile_pattern(raw)


def test_empty_pattern_is_none():
    assert meta.compile_pattern(None) is None and meta.compile_pattern("") is None


# ---- resolve ----

def test_resolve_precedence_and_defaults():
    m, problems = meta.resolve("812/r.xml", [{"os": "windows"}, {"os": "linux", "commit": "c1"}])
    assert (m.run_id, m.os, m.commit, m.attempt, m.started) == ("812", "windows", "c1", 1, None)
    assert problems == []


def test_resolve_file_at_root_uses_stem():
    m, _ = meta.resolve("nightly-7.xml", [])
    assert m.run_id == "nightly-7"


@pytest.mark.parametrize("layer,problem", [({"started": "soon"}, "start time"),
                                           ({"attempt": "two"}, "attempt")])
def test_resolve_reports_bad_values(layer, problem):
    m, problems = meta.resolve("r.xml", [layer])
    assert any(problem in p for p in problems)
    assert m.attempt == 1


def test_attempt_floor_is_one():
    m, _ = meta.resolve("r.xml", [{"attempt": "0"}])
    assert m.attempt == 1


def test_describe_formats_time():
    m, _ = meta.resolve("r.xml", [{"started": "2026-09-01T10:00:00Z"}])
    assert meta.describe(m)["started"] == "2026-09-01T10:00:00Z"


# ---- runs.csv ----

def test_runs_table_matching(tmp_path):
    (tmp_path / "runs.csv").write_text(
        "file,run_id,sha,runner_os,started_at,attempt,extra\n"
        "a/exact.xml,1,c1,ubuntu-22.04,2026-09-01T10:00:00Z,1,x\n"
        "b,2,c2,windows,2026-09-01T11:00:00Z,2,y\n"
        "c/*.xml,3,c3,macos,,1,z\n", encoding="utf-8")
    t = meta.RunsTable(tmp_path / "runs.csv")
    assert len(t) == 3
    assert t.lookup(tmp_path / "a" / "exact.xml")["commit"] == "c1"
    assert t.lookup(tmp_path / "b" / "deep" / "r.xml")["run_id"] == "2"
    assert t.lookup(tmp_path / "c" / "x.xml")["os"] == "macos"
    assert t.lookup(tmp_path / "zzz.xml") == {}


def test_runs_table_longest_dir_wins(tmp_path):
    (tmp_path / "runs.csv").write_text("file,run_id\nh,outer\nh/inner,inner\n", encoding="utf-8")
    t = meta.RunsTable(tmp_path / "runs.csv")
    assert t.lookup(tmp_path / "h" / "inner" / "r.xml")["run_id"] == "inner"
    assert t.lookup(tmp_path / "h" / "r.xml")["run_id"] == "outer"


def test_runs_table_bom_and_backslashes(tmp_path):
    (tmp_path / "runs.csv").write_bytes("﻿file,commit\nd\\e,c9\n".encode())
    t = meta.RunsTable(tmp_path / "runs.csv")
    assert t.lookup(tmp_path / "d" / "e" / "r.xml")["commit"] == "c9"


@pytest.mark.parametrize("text,match", [("", "empty"), ("run_id,commit\n1,c\n", "'file' column"),
                                        ("file,commit\n,c\n", "empty 'file'")])
def test_runs_table_errors(tmp_path, text, match):
    (tmp_path / "runs.csv").write_text(text, encoding="utf-8")
    with pytest.raises(meta.MetaError, match=match):
        meta.RunsTable(tmp_path / "runs.csv")


def test_runs_table_missing_file(tmp_path):
    with pytest.raises(meta.MetaError, match="cannot read"):
        meta.RunsTable(tmp_path / "nope.csv")


# ---- discovery and loading ----

@pytest.mark.parametrize("names,want", [(["r10", "r9", "r1"], ["r1", "r9", "r10"]),
                                        (["b", "A", "c"], ["A", "b", "c"])])
def test_natural_key(names, want):
    assert sorted(names, key=natural_key) == want


def test_find_reports_dedups_and_sorts(tmp_path):
    for n in ("run10/a.xml", "run9/a.xml", "run9/notes.txt"):
        write(tmp_path / n) if n.endswith(".xml") else (tmp_path / n).write_text("x")
    pairs = find_reports([tmp_path, tmp_path / "run9" / "a.xml"])
    assert [p.relative_to(tmp_path).as_posix() for _, p in pairs] == ["run9/a.xml",
                                                                       "run10/a.xml"]


def test_find_reports_missing_path(tmp_path):
    with pytest.raises(FileNotFoundError):
        find_reports([tmp_path / "missing"])


def test_load_groups_shards_into_runs(tmp_path):
    write(tmp_path / "run=1,sha=c1,os=linux" / "unit.xml", "a")
    write(tmp_path / "run=1,sha=c1,os=linux" / "integ.xml", "b")
    write(tmp_path / "run=2,sha=c1,os=linux" / "unit.xml", "a")
    loaded = load([tmp_path])
    assert loaded.files == 3 and loaded.records == 3
    assert [len(r.cases) for r in loaded.runs] == [2, 1]
    assert {c.file_key.split(":", 1)[1] for c in loaded.runs[0].cases} == {
        "run=1,sha=c1,os=linux/unit.xml", "run=1,sha=c1,os=linux/integ.xml"}


def test_load_attempts_are_separate_runs(tmp_path):
    write(tmp_path / "run=5,attempt=1" / "r.xml")
    write(tmp_path / "run=5,attempt=2" / "r.xml")
    assert [r.meta.attempt for r in load([tmp_path]).runs] == [1, 2]


def test_load_skips_bad_files_and_strict_raises(tmp_path):
    write(tmp_path / "good" / "r.xml")
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "r.xml").write_text("<testsuite>", encoding="utf-8")
    loaded = load([tmp_path])
    assert loaded.files == 1 and loaded.skipped[0]["file"] == "bad/r.xml"
    with pytest.raises(Exception, match="not well-formed"):
        load([tmp_path], strict=True)


def test_load_with_runs_csv_and_pattern(tmp_path):
    write(tmp_path / "h" / "812-windows.xml")
    (tmp_path / "runs.csv").write_text("file,commit,started_at\nh/812-windows.xml,cafe01,"
                                       "2026-09-02T03:00:00Z\n", encoding="utf-8")
    loaded = load([tmp_path / "h"], tmp_path / "runs.csv",
                  r"(?P<run>\d+)-(?P<os>[a-z]+)\.xml")
    (run,) = loaded.runs
    assert (run.meta.run_id, run.meta.os, run.meta.commit) == ("812", "windows", "cafe01")
    assert run.meta.started == datetime(2026, 9, 2, 3, tzinfo=UTC)


def test_load_properties_layer(tmp_path):
    (tmp_path / "r.xml").write_text(
        '<testsuite name="s"><properties><property name="git.commit" value="beef"/>'
        '<property name="runner.os" value="Windows"/></properties><testcase name="a"/>'
        '</testsuite>', encoding="utf-8")
    (run,) = load([tmp_path]).runs
    assert run.meta.commit == "beef" and run.meta.os == "windows"


def test_load_warns_about_missing_metadata(tmp_path):
    write(tmp_path / "r.xml")
    loaded = load([tmp_path])
    assert any("no commit" in w for w in loaded.warnings)
    assert any("no start time" in w for w in loaded.warnings)


def test_load_warns_about_unmatched_csv(tmp_path):
    write(tmp_path / "x" / "r.xml")
    (tmp_path / "runs.csv").write_text("file,commit\nother,c\n", encoding="utf-8")
    loaded = load([tmp_path / "x"], tmp_path / "runs.csv")
    assert any("matched no row" in w for w in loaded.warnings)


def test_load_conflicting_commit_warns(tmp_path):
    write(tmp_path / "run=1,sha=aa" / "r.xml")
    write(tmp_path / "x" / "run=1,sha=bb.xml", "b")
    loaded = load([tmp_path])
    assert any("already has commit" in w for w in loaded.warnings)


def test_since_and_branch_filters(tmp_path):
    write(tmp_path / "run=1,branch=main,started=2026-09-01" / "r.xml")
    write(tmp_path / "run=2,branch=dev,started=2026-09-05" / "r.xml")
    write(tmp_path / "run=3,branch=main,started=2026-09-09" / "r.xml")
    write(tmp_path / "run=4,branch=main" / "r.xml")
    since = datetime(2026, 9, 4, tzinfo=UTC)
    assert [r.meta.run_id for r in load([tmp_path], since=since).runs] == ["2", "3"]
    got = load([tmp_path], branch="main")
    assert [r.meta.run_id for r in got.runs] == ["1", "3", "4"] and got.filtered_runs == 1


def test_runs_sorted_by_time_then_id(tmp_path):
    write(tmp_path / "run=b,started=2026-09-02" / "r.xml")
    write(tmp_path / "run=a,started=2026-09-03" / "r.xml")
    write(tmp_path / "run=c" / "r.xml")
    assert [r.meta.run_id for r in load([tmp_path]).runs] == ["b", "a", "c"]


def test_file_input_is_its_own_root(tmp_path):
    f = write(tmp_path / "deep" / "sha=c1__os=linux.xml")
    (run,) = load([f]).runs
    assert run.meta.commit == "c1" and run.meta.run_id == "sha=c1__os=linux"


def test_bad_start_time_becomes_a_warning(tmp_path):
    write(tmp_path / "run=1,started=garbage" / "r.xml")
    loaded = load([tmp_path])
    assert any("not understood" in w for w in loaded.warnings)

