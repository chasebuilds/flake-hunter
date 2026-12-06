"""Failure message fingerprints: strip the parts that change between runs, keep the shape.

`normalize` replaces, in order: URLs (host kept), UUIDs, timestamps, file paths (Windows
paths keep their last component; POSIX and relative paths with two or more slashes become
<path>), IPv4 addresses, hex ids and 0x addresses, temp names, and finally every remaining
number (a list of numbers becomes one <n>). What is left is the stable shape of the message, so
"took 87 ms" and "took 112 ms" share one signature.
"""

from __future__ import annotations

import hashlib
import re

_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(https?|wss?|ftp)://([A-Za-z0-9.-]+)(:\d+)?[^\s'\")]*"), r"\1://\2/<path>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
     "<uuid>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?"),
     "<time>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "<date>"),
    (re.compile(r"\b\d{1,2}:\d{2}:\d{2}(\.\d+)?\b"), "<time>"),
    (re.compile(r"\b[A-Za-z]:\\(?:[^\\\s:'\"]+\\)*([^\\\s:'\"]+)"), r"<path>/\1"),
    (re.compile(r"(?<![\w.<>])(?:/[\w.@+-]+){2,}"), "<path>"),
    (re.compile(r"(?<![\w.<>/:])[\w.@+-]+(?:/[\w.@+-]+){2,}"), "<path>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "<ip>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b(?=[0-9a-fA-F]*\d)(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{7,}\b"), "<hex>"),
    (re.compile(r"\b(tmp|temp|pytest-of-\w+|pytest-)\w*"), "<tmp>"),
    (re.compile(r"(?<![A-Za-z])[-+]?\d+(\.\d+)?(e[-+]?\d+)?"), "<n>"),
    (re.compile(r"<n>(?:\s*,\s*<n>)+"), "<n>"),
    (re.compile(r"\s+"), " "),
]
MAX_LEN = 200


def normalize(message: str) -> str:
    """The stable shape of a failure message (see the module docstring)."""
    s = message.strip()
    for rx, repl in _RULES:
        s = rx.sub(repl, s)
    s = s.strip()
    return s[:MAX_LEN] if s else "(no message)"


def sig_id(normalized: str) -> str:
    """An 8 character id for a normalized message (BLAKE2b, stable across runs and machines)."""
    return hashlib.blake2b(normalized.encode("utf-8"), digest_size=4).hexdigest()
