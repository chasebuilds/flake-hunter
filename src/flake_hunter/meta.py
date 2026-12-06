"""Run metadata: which commit, branch, runner OS, job, start time and attempt a report belongs to.

Sources, strongest first (a field set by a stronger source is never overwritten):

1. A sidecar runs.csv (--runs). Each row names a report file, a directory or a glob in the
   `file` column, relative to the CSV's own folder.
2. A regex with named groups (--name-pattern) matched against the report's path relative
   to the input directory, with forward slashes.
3. key=value segments anywhere in that relative path: directory names, or filename parts
   split on `__` or `,`. Example: `run=812/os=windows/attempt=2/junit.xml`.
4. <property name="..." value="..."> elements inside the report.
5. Fallbacks: the run id is the first directory under the input directory (or the file
   name without its extension), attempt 1, everything else unknown.
"""

from __future__ import annotations

import csv
import fnmatch
import re
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from .model import RunMeta

ALIASES: dict[str, str] = {
    "run": "run_id", "run_id": "run_id", "runid": "run_id", "build": "run_id",
    "build_id": "run_id", "pipeline": "run_id", "workflow_run": "run_id",
    "commit": "commit", "sha": "commit", "git_sha": "commit", "revision": "commit",
    "rev": "commit", "git_commit": "commit",
    "branch": "branch", "ref": "branch", "git_branch": "branch",
    "os": "os", "runner_os": "os", "platform": "os", "runner": "os",
    "job": "job", "job_name": "job", "workflow_job": "job",
    "started": "started", "started_at": "started", "start": "started", "start_time": "started",
    "timestamp": "started", "time": "started", "created_at": "started",
    "attempt": "attempt", "run_attempt": "attempt", "retry": "attempt",
}
FIELDS = ("run_id", "commit", "branch", "os", "job", "started", "attempt")
_SEG = re.compile(r"^([A-Za-z_][\w-]*)=(.+)$")
_OS_WORDS = {"windows": "windows", "win": "windows", "linux": "linux", "ubuntu": "linux",
             "macos": "macos", "mac": "macos", "darwin": "macos", "osx": "macos"}


class MetaError(ValueError):
    """A runs.csv or name pattern could not be used."""


def parse_time(raw: str) -> datetime | None:
    """ISO 8601 (with Z or an offset) or epoch seconds/milliseconds; naive means UTC."""
    s = raw.strip()
    if not s:
        return None
    if re.fullmatch(r"\d{9,13}(\.\d+)?", s):
        v = float(s)
        if v > 1e11:
            v /= 1000.0
        return datetime.fromtimestamp(v, UTC)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def norm_os(raw: str) -> str:
    s = raw.strip().lower()
    for word, canon in _OS_WORDS.items():
        if s == word or s.startswith(word + "-") or s.startswith(word + "_"):
            return canon
    return s


def _set(meta: dict[str, str], key: str, value: str) -> None:
    field = ALIASES.get(key.strip().lower().replace("-", "_").replace(".", "_"))
    value = value.strip()
    if field and value and field not in meta:
        meta[field] = value


def from_segments(rel: str) -> dict[str, str]:
    """key=value parts of a relative path (dirs, and the file stem split on __ or ,)."""
    out: dict[str, str] = {}
    parts = PurePosixPath(rel).parts
    pieces: list[str] = list(parts[:-1])
    if parts:
        stem = parts[-1].rsplit(".", 1)[0]
        pieces.extend(p for chunk in stem.split("__") for p in chunk.split(","))
    for piece in reversed(pieces):  # the deepest segment wins
        for sub in piece.split(","):
            m = _SEG.match(sub)
            if m:
                _set(out, m.group(1), m.group(2))
    return out


def from_pattern(pattern: re.Pattern[str] | None, rel: str) -> dict[str, str]:
    if pattern is None:
        return {}
    m = pattern.search(rel)
    if not m:
        return {}
    out: dict[str, str] = {}
    for key, value in m.groupdict().items():
        if value is not None:
            _set(out, key, value)
    return out


def compile_pattern(raw: str | None) -> re.Pattern[str] | None:
    if not raw:
        return None
    try:
        pattern = re.compile(raw)
    except re.error as exc:
        raise MetaError(f"bad --name-pattern: {exc}") from None
    unknown = [g for g in pattern.groupindex if ALIASES.get(g.lower()) is None]
    if unknown:
        raise MetaError(f"--name-pattern group(s) not understood: {', '.join(unknown)}; "
                        f"use {', '.join(FIELDS)}")
    if not pattern.groupindex:
        raise MetaError("--name-pattern needs named groups like (?P<commit>[0-9a-f]+)")
    return pattern


class RunsTable:
    """Rows of a runs.csv, matched against report paths."""

    def __init__(self, path: str | Path) -> None:
        self.base = Path(path).resolve().parent
        self.exact: dict[str, dict[str, str]] = {}
        self.dirs: list[tuple[str, dict[str, str]]] = []
        self.globs: list[tuple[str, dict[str, str]]] = []
        try:
            with Path(path).open(encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                if not reader.fieldnames:
                    raise MetaError(f"{path}: empty runs.csv")
                cols = [c.strip().lower() for c in reader.fieldnames]
                if "file" not in cols and "path" not in cols:
                    raise MetaError(f"{path}: runs.csv needs a 'file' column")
                for line, row in enumerate(reader, start=2):
                    clean = {(k or "").strip().lower(): (v or "").strip()
                             for k, v in row.items() if k is not None}
                    target = clean.get("file") or clean.get("path") or ""
                    if not target:
                        raise MetaError(f"{path}:{line}: empty 'file'")
                    meta: dict[str, str] = {}
                    for key, value in clean.items():
                        if key not in ("file", "path"):
                            _set(meta, key, value)
                    self._add(target.replace("\\", "/").strip("/"), meta)
        except OSError as exc:
            raise MetaError(f"cannot read {path}: {exc}") from None
        except csv.Error as exc:
            raise MetaError(f"{path}: bad CSV: {exc}") from None
        self.dirs.sort(key=lambda d: -len(d[0]))

    def _add(self, target: str, meta: dict[str, str]) -> None:
        if any(ch in target for ch in "*?["):
            self.globs.append((target, meta))
        elif target.lower().endswith(".xml"):
            self.exact[target] = meta
        else:
            self.dirs.append((target, meta))

    def lookup(self, file: Path) -> dict[str, str]:
        try:
            rel = file.resolve().relative_to(self.base).as_posix()
        except ValueError:
            rel = file.as_posix()
        if rel in self.exact:
            return self.exact[rel]
        for prefix, meta in self.dirs:
            if rel.startswith(prefix + "/"):
                return meta
        for pattern, meta in self.globs:
            if fnmatch.fnmatchcase(rel, pattern):
                return meta
        return {}

    def __len__(self) -> int:
        return len(self.exact) + len(self.dirs) + len(self.globs)


def resolve(rel: str, layers: list[dict[str, str]]) -> tuple[RunMeta, list[str]]:
    """Merge metadata layers (strongest first) into a RunMeta; returns problems found."""
    merged: dict[str, str] = {}
    for layer in layers:
        for key, value in layer.items():
            merged.setdefault(key, value)
    problems: list[str] = []
    parts = PurePosixPath(rel).parts
    run_id = merged.get("run_id") or (parts[0] if len(parts) > 1 else
                                      parts[-1].rsplit(".", 1)[0] if parts else "run")
    started = None
    if merged.get("started"):
        started = parse_time(merged["started"])
        if started is None:
            problems.append(f"{rel}: start time {merged['started']!r} not understood")
    attempt = 1
    if merged.get("attempt"):
        try:
            attempt = max(1, int(merged["attempt"]))
        except ValueError:
            problems.append(f"{rel}: attempt {merged['attempt']!r} is not a whole number")
    meta = RunMeta(run_id=run_id, commit=merged.get("commit", ""),
                   branch=merged.get("branch", ""), os=norm_os(merged.get("os", "")),
                   job=merged.get("job", ""), started=started, attempt=attempt)
    return meta, problems


def describe(meta: RunMeta) -> dict[str, object]:
    out: dict[str, object] = {}
    for f in fields(meta):
        v = getattr(meta, f.name)
        out[f.name] = v.isoformat().replace("+00:00", "Z") if isinstance(v, datetime) else v
    return out
