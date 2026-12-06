"""Find report files, parse them, attach run metadata and group files into runs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import junit, meta
from .model import Run

_NATURAL = re.compile(r"(\d+)")


def natural_key(s: str) -> tuple[object, ...]:
    return tuple(int(p) if p.isdigit() else p.lower() for p in _NATURAL.split(s))


@dataclass
class Loaded:
    runs: list[Run]
    files: int = 0
    records: int = 0
    skipped: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    filtered_runs: int = 0


def find_reports(inputs: list[str | Path]) -> list[tuple[Path, Path]]:
    """(input root, report file) pairs, sorted, deduplicated. A file input is its own root."""
    seen: set[Path] = set()
    out: list[tuple[Path, Path]] = []
    for raw in inputs:
        root = Path(raw)
        if root.is_file():
            candidates = [root]
            base = root.parent
        elif root.is_dir():
            candidates = sorted((p for p in root.rglob("*.xml") if p.is_file()),
                                key=lambda p: natural_key(p.relative_to(root).as_posix()))
            base = root
        else:
            raise FileNotFoundError(f"no such file or directory: {raw}")
        for p in candidates:
            key = p.resolve()
            if key not in seen:
                seen.add(key)
                out.append((base, p))
    return out


def load(inputs: list[str | Path], runs_csv: str | Path | None = None,
         name_pattern: str | None = None, *, since: datetime | None = None,
         branch: str | None = None, strict: bool = False,
         max_bytes: int = junit.MAX_BYTES) -> Loaded:
    table = meta.RunsTable(runs_csv) if runs_csv else None
    pattern = meta.compile_pattern(name_pattern)
    pairs = find_reports(inputs)
    loaded = Loaded(runs=[])
    by_key: dict[str, Run] = {}
    unmatched = 0
    for base, path in pairs:
        rel = path.relative_to(base).as_posix() if path.is_relative_to(base) else path.name
        try:
            parsed = junit.parse_file(path, rel, max_bytes=max_bytes)
        except (junit.JUnitError, OSError) as exc:
            if strict:
                raise junit.JUnitError(f"{rel}: {exc}") from None
            loaded.skipped.append({"file": rel, "reason": str(exc)})
            continue
        loaded.files += 1
        csv_layer = table.lookup(path) if table else {}
        if table and not csv_layer:
            unmatched += 1
        props: dict[str, str] = {}
        for k, v in parsed.properties.items():
            meta._set(props, k, v)
        run_meta, problems = meta.resolve(rel, [csv_layer, meta.from_pattern(pattern, rel),
                                                meta.from_segments(rel), props])
        loaded.warnings.extend(problems)
        key = f"{run_meta.run_id}#{run_meta.attempt}|{run_meta.job}|{run_meta.os}"
        run = by_key.get(key)
        if run is None:
            run = Run(key=key, meta=run_meta)
            by_key[key] = run
        elif run.meta.commit and run_meta.commit and run.meta.commit != run_meta.commit:
            loaded.warnings.append(
                f"{rel}: run {run_meta.run_id} already has commit {run.meta.commit}, "
                f"file says {run_meta.commit}; kept the first")
        else:
            for name in ("commit", "branch"):
                if not getattr(run.meta, name):
                    setattr(run.meta, name, getattr(run_meta, name))
            earlier = run_meta.started and run.meta.started and run_meta.started < run.meta.started
            if run.meta.started is None or earlier:
                run.meta.started = run_meta.started or run.meta.started
        file_key = f"{len(run.files)}:{rel}"
        for case in parsed.cases:
            case.file_key = file_key
        run.files.append(rel)
        run.cases.extend(parsed.cases)
        loaded.records += len(parsed.cases)
    if unmatched:
        loaded.warnings.append(f"{unmatched} report file(s) matched no row in the runs table")
    runs = list(by_key.values())
    kept = [r for r in runs
            if (since is None or (r.meta.started is not None and r.meta.started >= since))
            and (branch is None or r.meta.branch == branch)]
    loaded.filtered_runs = len(runs) - len(kept)
    kept.sort(key=lambda r: (r.meta.started is None,
                             r.meta.started.timestamp() if r.meta.started else 0.0,
                             natural_key(r.meta.run_id), r.meta.attempt, r.meta.job, r.meta.os))
    no_commit = sum(1 for r in kept if not r.meta.commit)
    if no_commit:
        loaded.warnings.append(f"{no_commit} run(s) have no commit SHA; same-commit evidence "
                               "is unavailable for them")
    no_time = sum(1 for r in kept if r.meta.started is None)
    if no_time:
        loaded.warnings.append(f"{no_time} run(s) have no start time; they sort by run id "
                               "and are left out of hour and weekday effects")
    loaded.runs = kept
    return loaded
