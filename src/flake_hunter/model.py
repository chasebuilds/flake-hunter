"""Plain data types shared by the parser, the metadata layer and the analysis."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

PASS = "P"
FAIL = "F"
SKIP = "S"
RETRIED = "R"  # passed in the end, but failed at least one in-run attempt first


@dataclass(slots=True)
class Case:
    """One test result from one report file."""

    test_id: str
    outcome: str
    time: float | None = None
    message: str = ""
    kind: str = ""  # failure | error | "" for passes and skips
    retries: int = 0  # failed in-run attempts (Surefire flakyFailure, rerunFailure, ...)
    file_key: str = ""  # report file this came from, for order analysis
    position: int = 0  # document order inside that file, from 0


@dataclass(slots=True)
class RunMeta:
    """Where and when a CI run happened. Empty strings mean unknown."""

    run_id: str = ""
    commit: str = ""
    branch: str = ""
    os: str = ""
    job: str = ""
    started: datetime | None = None
    attempt: int = 1


@dataclass(slots=True)
class Run:
    key: str
    meta: RunMeta
    files: list[str] = field(default_factory=list)
    cases: list[Case] = field(default_factory=list)


@dataclass(slots=True)
class ParsedFile:
    path: str
    cases: list[Case]
    properties: dict[str, str]
    suites: int
