"""Failure message normalization and signature ids."""

import pytest

from flake_hunter.signatures import MAX_LEN, normalize, sig_id

BS = chr(92)


@pytest.mark.parametrize("raw,want", [
    ("progress callback fired after 87 ms, deadline 50 ms",
     "progress callback fired after <n> ms, deadline <n> ms"),
    ('connection to server at "127.0.0.1", port 54321 failed',
     'connection to server at "<ip>", port <n> failed'),
    ("Timeout at 2026-09-01T10:00:00Z in /srv/proj/a.py", "Timeout at <time> in <path>"),
    ("built 2026-09-01 ok", "built <date> ok"),
    ("at 12:30:45.123 worker 7 died", "at <time> worker <n> died"),
    ("id 3f2a9c1b8e7d6f50 and 0xDEADBEEF", "id <hex> and <hex>"),
    ("uuid 123e4567-e89b-12d3-a456-426614174000 failed", "uuid <uuid> failed"),
    ("GET https://api.example.org:8443/v1/items?x=1 -> 503",
     "GET https://api.example.org/<path> -> <n>"),
    ("see src/app/main.py for details", "see <path> for details"),
    ("values [1, 2, 3] != [1, 2]", "values [<n>] != [<n>]"),
    ("assert 1.5e-3 < 1e-4", "assert <n> < <n>"),
    ("assert -4 == +4", "assert <n> == <n>"),
    ("expected: <CANCELLED> but was: <PENDING>", "expected: <CANCELLED> but was: <PENDING>"),
    ("KeyError: 'user_id'", "KeyError: 'user_id'"),
    ("  lots   of\tspace \n here ", "lots of space here"),
    ("", "(no message)"),
    ("   ", "(no message)"),
    ("worker gw3 crashed", "worker gw3 crashed"),
    ("TestExpiry/short_ttl failed", "TestExpiry/short_ttl failed"),
    ("deadbeef is not a number", "deadbeef is not a number"),
    ("commit abc1234 broke it", "commit <hex> broke it"),
    ("pytest-of-runner/pytest-12 missing", "<tmp>/<tmp> missing"),
])
def test_normalize(raw, want):
    assert normalize(raw) == want


def test_windows_path_keeps_file_name():
    raw = f"at Foo() in C:{BS}work{BS}proj{BS}file.cs:line 41"
    assert normalize(raw) == "at Foo() in <path>/file.cs:line <n>"


@pytest.mark.parametrize("a,b", [
    ("took 87 ms", "took 112 ms"),
    ("port 54001 refused", "port 54999 refused"),
    ("at 2026-09-01T10:00:00Z", "at 2026-10-12T23:59:59+02:00"),
    ("/tmp/a1/x/y.json missing", "/tmp/b7/x/y.json missing"),
    ("object at 0x7f3a2c", "object at 0x10ab"),
    ("request 9f8e7d6c5b4a failed", "request 0a1b2c3d4e5f failed"),
])
def test_varying_parts_share_a_signature(a, b):
    assert normalize(a) == normalize(b)
    assert sig_id(normalize(a)) == sig_id(normalize(b))


@pytest.mark.parametrize("a,b", [
    ("assert 'hit' == 'miss'", "assert 'miss' == 'hit'"),
    ("ConnectionError", "ReadTimeout"),
    ("KeyError: 'a'", "KeyError: 'b'"),
])
def test_different_shapes_stay_apart(a, b):
    assert normalize(a) != normalize(b)


def test_length_cap():
    assert len(normalize("word " * 500)) == MAX_LEN


def test_sig_id_is_stable_hex_of_8():
    sid = sig_id("AssertionError: boom")
    assert len(sid) == 8 and int(sid, 16) >= 0
    assert sid == sig_id("AssertionError: boom")
    assert sid != sig_id("AssertionError: bang")


def test_sig_id_known_value():
    # BLAKE2b with a 4-byte digest; fixed so ids never change between releases
    assert sig_id("(no message)") == sig_id(normalize(""))
    assert sig_id("x") == "b1ba07e5"


def test_normalize_is_idempotent():
    for raw in ("took 87 ms at 2026-09-01", "port 5432 at 10.0.0.1", "/a/b/c failed 3 times"):
        once = normalize(raw)
        assert normalize(once) == once
