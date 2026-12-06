"""Shared fixtures: one seeded synthetic history per test session."""

import pytest

from flake_hunter import synth
from flake_hunter.analysis import analyze
from flake_hunter.loader import load


@pytest.fixture(scope="session")
def demo_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("demo")
    synth.generate(d, seed=7)
    return d


@pytest.fixture(scope="session")
def demo_report(demo_dir):
    return analyze(load([demo_dir / "history"], demo_dir / "runs.csv"))


@pytest.fixture(scope="session")
def demo_rows(demo_report):
    return {t["id"]: t for t in demo_report["tests"]}
