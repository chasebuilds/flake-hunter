"""Streaming, hardened JUnit XML reader.

Reads the common superset of JUnit-style reports (testsuites / testsuite / testcase with
failure, error, skipped, system-out, system-err and time) as written by pytest, Jest
(jest-junit), Maven Surefire and Failsafe, Go gotestsum, and NUnit or xUnit converters.

Safety, in the spirit of defusedxml: the file is parsed with the expat parser that
xml.etree uses under the hood, driven directly so the safety handlers can be installed.
Any DOCTYPE, entity declaration or external entity reference is refused before it is
expanded, so billion-laughs and XXE payloads fail with UnsafeXMLError instead of
expanding. Parameter entities are never parsed. File size, nesting depth and the amount of
failure text kept per test are capped.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import BinaryIO
from xml.parsers import expat

from .model import FAIL, PASS, RETRIED, SKIP, Case, ParsedFile

MAX_BYTES = 512 * 1024 * 1024
MAX_DEPTH = 256
MAX_TEXT = 4096
CHUNK = 1 << 20

_FAIL_TAGS = {"failure": "failure", "error": "error"}
_RERUN_TAGS = {"flakyFailure", "flakyError", "rerunFailure", "rerunError"}
_SKIP_TAGS = {"skipped", "ignored", "disabled"}
_GENERIC = {"", "failed", "failure", "error", "fail", "test failed", "assertionerror"}
_NOISE_LINE = re.compile(r"^\s*(=== (RUN|PAUSE|CONT|NAME)|--- (FAIL|PASS|SKIP):|Traceback \(most)")
_WS = re.compile(r"\s+")
_STATUS = {
    "passed": PASS, "pass": PASS, "success": PASS, "succeeded": PASS, "ok": PASS,
    "failed": FAIL, "fail": FAIL, "failure": FAIL, "error": FAIL, "errored": FAIL,
    "broken": FAIL, "timeout": FAIL, "timedout": FAIL,
    "skipped": SKIP, "skip": SKIP, "ignored": SKIP, "notexecuted": SKIP, "notrun": SKIP,
    "disabled": SKIP, "pending": SKIP, "inconclusive": SKIP, "excluded": SKIP,
}


class JUnitError(ValueError):
    """The file could not be read as a JUnit report."""


class UnsafeXMLError(JUnitError):
    """The file uses XML features that are refused (DTDs, entities)."""


def _refuse(what: str):
    def handler(*_args: object) -> None:
        raise UnsafeXMLError(f"refused: {what} (DTDs and entities are not allowed)")
    return handler


def _clean(text: str, limit: int = 500) -> str:
    return _WS.sub(" ", text).strip()[:limit]


def parse_float(raw: str | None) -> float | None:
    """Parse a duration attribute; tolerates '1,234.5', '1,5' and junk (returns None)."""
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    s = s.rstrip("sS")
    try:
        v = float(s)
    except ValueError:
        return None
    if v != v or v < 0 or v == float("inf"):
        return None
    return v


def first_line(message: str, body: str) -> str:
    """The most useful one-line description of a failure."""
    msg = message.strip()
    if msg.lower().rstrip(".:") not in _GENERIC:
        return _clean(msg.splitlines()[0] if msg.splitlines() else msg)
    for line in body.splitlines():
        if line.strip() and not _NOISE_LINE.match(line):
            return _clean(line)
    return _clean(msg)


@functools.lru_cache(maxsize=65536)
def make_test_id(classname: str, name: str, suite: str, file: str) -> str:
    name = _clean(name, 400)
    owner = _clean(classname, 300) or _clean(file, 300) or _clean(suite, 300)
    if not name:
        name = "(unnamed)"
    if not owner or name == owner or name.startswith(owner + " "):
        return name  # Jest puts the describe title in both attributes
    if name.startswith(owner + ".") and len(name) > len(owner) + 1:
        name = name[len(owner) + 1:]  # NUnit and xUnit repeat the class in the name
    return f"{owner}::{name}"


def _local(tag: str) -> str:
    """Tag name without a namespace URI or prefix."""
    if "}" in tag:
        tag = tag.rsplit("}", 1)[1]
    return tag.rsplit(":", 1)[1] if ":" in tag else tag


class _Reader:
    def __init__(self, file_key: str) -> None:
        self.file_key = file_key
        self.cases: list[Case] = []
        self.properties: dict[str, str] = {}
        self.suites = 0
        self.depth = 0
        self.suite_stack: list[tuple[str, str]] = []
        self.case: dict[str, object] | None = None
        self.capture: list[str] | None = None
        self.capture_len = 0
        self.capture_depth = 0
        self.in_props = 0

    # case attributes live in a dict while the element is open
    def start(self, tag: str, attrs: dict[str, str]) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise JUnitError(f"nesting deeper than {MAX_DEPTH}")
        local = _local(tag)
        if self.case is not None:
            self._case_child(local, attrs)
            return
        if local == "testsuite":
            self.suites += 1
            self.suite_stack.append((attrs.get("name", ""), attrs.get("file", "")))
        elif local == "testsuites":
            pass
        elif local == "properties":
            self.in_props += 1
        elif local == "property" and self.in_props:
            name = attrs.get("name", "").strip()
            if name and name not in self.properties:
                self.properties[name] = attrs.get("value", "").strip()
        elif local == "testcase":
            suite, sfile = self.suite_stack[-1] if self.suite_stack else ("", "")
            self.case = {
                "id": make_test_id(attrs.get("classname", "") or attrs.get("class", ""),
                                   attrs.get("name", ""), suite,
                                   attrs.get("file", "") or sfile),
                "time": parse_float(attrs.get("time") or attrs.get("duration")),
                "status": (attrs.get("status") or attrs.get("result") or "").strip().lower(),
                "outcome": None, "kind": "", "message": "", "body": "", "retries": 0,
                "depth": self.depth,
            }

    def _case_child(self, local: str, attrs: dict[str, str]) -> None:
        case = self.case
        assert case is not None
        if self.capture is not None:
            return
        if local in _FAIL_TAGS and case["outcome"] != FAIL:
            case["outcome"] = FAIL
            case["kind"] = _FAIL_TAGS[local]
            case["message"] = attrs.get("message", "") or attrs.get("type", "")
            self._begin_capture()
        elif local in _RERUN_TAGS:
            case["retries"] = int(case["retries"]) + 1  # type: ignore[call-overload]
            if not case["message"]:
                case["message"] = attrs.get("message", "") or attrs.get("type", "")
                self._begin_capture()
        elif local in _SKIP_TAGS and case["outcome"] is None:
            case["outcome"] = SKIP

    def _begin_capture(self) -> None:
        self.capture = []
        self.capture_len = 0
        self.capture_depth = self.depth

    def data(self, text: str) -> None:
        if self.capture is not None and self.capture_len < MAX_TEXT:
            piece = text[: MAX_TEXT - self.capture_len]
            self.capture.append(piece)
            self.capture_len += len(piece)

    def end(self, tag: str) -> None:
        if self.capture is not None and self.depth == self.capture_depth:
            assert self.case is not None
            if not self.case["body"]:
                self.case["body"] = "".join(self.capture)
            self.capture = None
        local = _local(tag)
        case = self.case
        if case is not None and self.depth == case["depth"]:
            self._finish(case)
            self.case = None
        elif case is None:
            if local == "testsuite" and self.suite_stack:
                self.suite_stack.pop()
            elif local == "properties" and self.in_props:
                self.in_props -= 1
        self.depth -= 1

    def _finish(self, case: dict[str, object]) -> None:
        outcome = case["outcome"]
        if outcome is None:
            outcome = _STATUS.get(str(case["status"]).replace(" ", "").replace("_", ""), PASS)
        retries = int(case["retries"])  # type: ignore[call-overload]
        if outcome == PASS and retries:
            outcome = RETRIED
        message = ""
        if outcome in (FAIL, RETRIED):
            message = first_line(str(case["message"]), str(case["body"]))
            if not message and outcome == FAIL and case["status"]:
                message = str(case["status"])
        self.cases.append(Case(
            test_id=str(case["id"]), outcome=str(outcome),
            time=case["time"],  # type: ignore[arg-type]
            message=message, kind=str(case["kind"] or ("failure" if outcome == FAIL else "")),
            retries=retries, file_key=self.file_key, position=len(self.cases)))


def _make_parser(reader: _Reader) -> expat.XMLParserType:
    p = expat.ParserCreate()
    p.buffer_text = True
    p.ordered_attributes = False
    p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    p.StartDoctypeDeclHandler = _refuse("DOCTYPE")
    p.EntityDeclHandler = _refuse("entity declaration")
    p.UnparsedEntityDeclHandler = _refuse("unparsed entity")
    p.ExternalEntityRefHandler = _refuse("external entity")
    p.StartElementHandler = reader.start
    p.EndElementHandler = reader.end
    p.CharacterDataHandler = reader.data
    return p


def parse_stream(fh: BinaryIO, name: str = "<stream>", max_bytes: int = MAX_BYTES
                 ) -> ParsedFile:
    reader = _Reader(name)
    parser = _make_parser(reader)
    seen = 0
    try:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            seen += len(chunk)
            if seen > max_bytes:
                raise JUnitError(f"larger than the {max_bytes:,} byte limit")
            parser.Parse(chunk, False)
        parser.Parse(b"", True)
    except expat.ExpatError as exc:
        raise JUnitError(f"not well-formed XML: {expat.errors.messages.get(exc.code, exc)} "
                         f"at line {exc.lineno}, column {exc.offset}") from None
    except RecursionError:
        raise JUnitError("nesting too deep") from None
    if reader.suites == 0 and not reader.cases:
        raise JUnitError("no testsuite or testcase elements (not a JUnit report?)")
    return ParsedFile(path=name, cases=reader.cases, properties=reader.properties,
                      suites=reader.suites)


def parse_bytes(data: bytes, name: str = "<bytes>", max_bytes: int = MAX_BYTES) -> ParsedFile:
    import io

    return parse_stream(io.BytesIO(data), name, max_bytes)


def parse_file(path: str | Path, name: str | None = None, max_bytes: int = MAX_BYTES
               ) -> ParsedFile:
    p = Path(path)
    size = p.stat().st_size
    if size > max_bytes:
        raise JUnitError(f"larger than the {max_bytes:,} byte limit")
    with p.open("rb") as fh:
        return parse_stream(fh, name or p.as_posix(), max_bytes)
