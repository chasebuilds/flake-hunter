"""Repository hygiene: what a public repo must not contain, and what it must."""

import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest

from flake_hunter import __version__

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".venv", "venv", ".git", ".pytest_cache", ".ruff_cache", "__pycache__", "build",
             "dist", "flake-report", "flake-demo"}
TEXT = {".py", ".md", ".toml", ".yml", ".yaml", ".json", ".csv", ".xml", ".html", ".css",
        ".js", ".mjs", ".svg", ".txt", ""}
BINARY = {".png", ".gif"}


def repo_files():
    out = []
    for p in ROOT.rglob("*"):
        rel = p.relative_to(ROOT)
        if p.is_file() and not (set(rel.parts) & SKIP_DIRS) and not any(
                part.endswith(".egg-info") for part in rel.parts):
            out.append(p)
    return sorted(out)


FILES = repo_files()
TEXT_FILES = [p for p in FILES if p.suffix in TEXT]
PY_FILES = [p for p in FILES if p.suffix == ".py"]
SRC_FILES = sorted((ROOT / "src" / "flake_hunter").glob("*.py"))
IDS = [p.relative_to(ROOT).as_posix() for p in TEXT_FILES]


def text(p):
    return p.read_text(encoding="utf-8")


def test_inventory():
    names = {p.relative_to(ROOT).as_posix() for p in FILES}
    for need in ("README.md", "LICENSE", "pyproject.toml", ".gitignore", ".gitattributes",
                 ".github/workflows/ci.yml", "docs/index.html", "docs/og.png",
                 "docs/favicon.svg", "docs/media/hero.gif", "tools/bench.py",
                 "tools/make_examples.py", "tools/capture.mjs"):
        assert need in names
    assert {p.suffix for p in FILES} <= TEXT | BINARY


@pytest.mark.parametrize("path", TEXT_FILES, ids=IDS)
def test_text_file_is_clean(path):
    raw = path.read_bytes()
    body = raw.decode("utf-8")  # every text file is UTF-8
    assert chr(0x2014) not in body, "em dash"
    assert b"\r" not in raw, "CR line ending"
    assert not raw.startswith(b"\xef\xbb\xbf"), "byte order mark"
    ctrl = [c for c in body if ord(c) < 32 and c not in "\n\t"]
    assert ctrl == [], "control characters"
    assert raw.endswith(b"\n") or not raw, "missing final newline"


@pytest.mark.parametrize("path", TEXT_FILES, ids=IDS)
def test_no_local_paths_or_personal_info(path):
    body = text(path)
    assert not re.search(r"\b[A-Za-z]:[\\/]+(Users|Documents and Settings)[\\/]", body)
    assert not re.search(r"(?<![\w.])/(Users|home)/[A-Za-z][\w.-]+/", body)
    for word in ("App" + "Data", "One" + "Drive"):
        assert word not in body
    home = Path.home().name
    if len(home) >= 4 and home.lower() != "runner":
        assert home.lower() not in body.lower()
    emails = re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", body)
    assert [e for e in emails if not e.endswith(("example.org", "example.com"))] == []


# A secret scanner flags long hex and base64 runs; generated data stays below these lengths.
HEX_RUN = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}(?![0-9a-fA-F])")
B64_RUN = re.compile(r"[A-Za-z0-9+/]{48,}={0,2}")


@pytest.mark.parametrize("path", TEXT_FILES, ids=IDS)
def test_no_secret_like_literals(path):
    body = text(path)
    assert [r for r in HEX_RUN.findall(body) if len(set(r.lower())) >= 6] == []
    runs = [r for r in B64_RUN.findall(body) if len(set(r)) >= 16]
    assert runs == []


@pytest.mark.parametrize("path", PY_FILES, ids=[p.relative_to(ROOT).as_posix() for p in PY_FILES])
def test_no_builtin_hash_or_global_random(path):
    tree = ast.parse(text(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            assert not (isinstance(f, ast.Name) and f.id == "hash"), "hash() is salted per run"
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) \
                    and f.value.id == "random":
                assert f.attr == "Random", f"module-level random.{f.attr}()"


@pytest.mark.parametrize("path", SRC_FILES, ids=[p.name for p in SRC_FILES])
def test_source_module_rules(path):
    tree = ast.parse(text(path))
    assert ast.get_docstring(tree) or path.name in ("__init__.py", "__main__.py")
    if path.name not in ("__init__.py", "__main__.py"):
        future = [n for n in tree.body if isinstance(n, ast.ImportFrom)
                  and n.module == "__future__"]
        assert future, "from __future__ import annotations"
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            mods = [node.module]
        for m in mods:
            top = m.split(".")[0]
            assert top in sys.stdlib_module_names or top == "flake_hunter", m


def test_generator_seeds_its_own_rng():
    body = text(ROOT / "src/flake_hunter/synth.py")
    assert "rng = random.Random(seed)" in body
    assert "random.seed(" not in body


def test_pyproject_identity():
    meta = tomllib.loads(text(ROOT / "pyproject.toml"))
    proj = meta["project"]
    assert proj["name"] == "flake-hunter"
    assert proj["version"] == __version__
    assert proj["requires-python"] == ">=3.11"
    assert proj["license"] == "MIT"
    assert proj["authors"] == [{"name": "chasebuilds"}]
    assert proj.get("dependencies", []) == []
    assert proj["scripts"] == {"flake-hunter": "flake_hunter.cli:main"}
    assert set(proj["optional-dependencies"]["dev"]) >= {"pytest", "ruff"} or all(
        any(d.startswith(n) for d in proj["optional-dependencies"]["dev"])
        for n in ("pytest", "ruff"))
    assert meta["tool"]["ruff"]["target-version"] == "py311"
    assert proj["urls"]["Homepage"] == "https://github.com/chasebuilds/flake-hunter"


def test_license_text():
    lic = text(ROOT / "LICENSE")
    assert lic.startswith("MIT License\n\nCopyright (c) 2026 chasebuilds\n")
    assert "WITHOUT WARRANTY OF ANY KIND" in lic


def test_ci_workflow():
    ci = text(ROOT / ".github/workflows/ci.yml")
    assert "os: [ubuntu-latest, windows-latest]" in ci
    assert 'python: ["3.11", "3.14"]' in ci
    assert "ruff check ." in ci and "python -m pytest" in ci
    assert "permissions:\n  contents: read" in ci
    assert "GITHUB_STEP_SUMMARY" in ci and "flake-hunter scan" in ci
    assert "pip install -e \".[dev]\"" in ci


def test_gitignore():
    ignored = set(text(ROOT / ".gitignore").split())
    assert {".venv/", "__pycache__/", ".pytest_cache/", ".ruff_cache/", "*.egg-info/",
            "flake-report/"} <= ignored


def test_gitattributes_pins_line_endings():
    attrs = text(ROOT / ".gitattributes")
    assert attrs.startswith("* text=auto eol=lf\n")
    assert "*.png binary" in attrs and "*.gif binary" in attrs


def test_version_matches_everywhere():
    assert f"flake-hunter {__version__}" in text(ROOT / "examples/demo/out/summary.md")
