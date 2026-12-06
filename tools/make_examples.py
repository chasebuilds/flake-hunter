"""Regenerate examples/demo/** and docs/index.html from the seeded synthetic history.

    python tools/make_examples.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from flake_hunter.showcase import build  # noqa: E402

if __name__ == "__main__":
    report = build(ROOT)
    print(f"wrote examples/demo and docs/index.html: {report['summary']['statuses']}")
