"""The JUnit reader: dialects, odd variants, hostile input, limits."""

import time
from pathlib import Path

import pytest

from flake_hunter import junit
from flake_hunter.model import FAIL, PASS, RETRIED, SKIP

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = ROOT / "examples" / "variants"


def parse(xml: str | bytes, **kw):
    data = xml.encode("utf-8") if isinstance(xml, str) else xml
    return junit.parse_bytes(data, "t.xml", **kw)


def cases(xml, **kw):
    return {c.test_id: c for c in parse(xml, **kw).cases}


def suite(body: str) -> str:
    return f'<?xml version="1.0"?><testsuites><testsuite name="s">{body}</testsuite></testsuites>'


# ---- the committed dialect samples ----

def test_pytest_sample():
    c = cases((VARIANTS / "pytest.xml").read_bytes())
    assert c["tests.test_api::test_list_users"].outcome == PASS
    f = c["tests.test_api::test_create_user[admin]"]
    assert f.outcome == FAIL and f.kind == "failure"
    assert f.message == "AssertionError: assert 500 == 201"
    assert c["tests.test_api::test_delete_user"].outcome == SKIP
    e = c["tests.test_db::test_migrations"]
    assert e.outcome == FAIL and e.kind == "error" and "connection refused" in e.message
    assert c["tests.test_db::test_rollback"].outcome == PASS
    assert f.time == pytest.approx(0.044)


def test_jest_sample_uses_the_name_once():
    c = cases((VARIANTS / "jest-junit.xml").read_bytes())
    assert set(c) == {"Cart adds an item", "Cart applies a coupon", "Cart removes an item",
                      "Cart totals"}
    f = c["Cart applies a coupon"]
    assert f.outcome == FAIL
    assert f.message.startswith("Error: expect(received).toBe(expected)")
    assert c["Cart removes an item"].outcome == SKIP


def test_surefire_sample_reruns():
    p = parse((VARIANTS / "surefire.xml").read_bytes())
    c = {x.test_id: x for x in p.cases}
    flaky = c["com.example.OrderServiceTest::cancelsOrder"]
    assert flaky.outcome == RETRIED and flaky.retries == 1
    assert flaky.message == "expected: <CANCELLED> but was: <PENDING>"
    failed = c["com.example.OrderServiceTest::refundsOrder"]
    assert failed.outcome == FAIL and failed.retries == 1
    assert c["com.example.OrderServiceTest::listsOrders"].outcome == SKIP
    assert p.properties["sha"] == "5e0c1d2a9b7f" and p.properties["branch"] == "main"
    assert p.suites == 1


def test_gotestsum_sample_skips_generic_message():
    c = cases((VARIANTS / "gotestsum.xml").read_bytes())
    f = c["example.com/shop/cache::TestExpiry/short_ttl"]
    assert f.outcome == FAIL
    assert f.message == "cache_test.go:48: entry still present after 512ms"
    assert c["example.com/shop/cache::TestRedis"].outcome == SKIP
    assert c["example.com/shop/cache::TestGet"].time == 0.0


def test_nunit_converted_sample():
    c = cases((VARIANTS / "nunit-converted.xml").read_bytes())
    assert c["Shop.Tests.Inventory::Reserve"].outcome == PASS
    f = c["Shop.Tests.Inventory::Release"]
    assert f.outcome == FAIL and f.message == "Expected: 3 But was: 2"
    assert f.time == pytest.approx(0.75)  # "0,750" with a decimal comma
    assert c["Shop.Tests.Inventory::Restock"].outcome == SKIP


@pytest.mark.parametrize("name", sorted(p.name for p in VARIANTS.glob("*.xml")))
def test_every_sample_parses_with_positions_in_order(name):
    p = junit.parse_file(VARIANTS / name)
    assert p.cases
    assert [c.position for c in p.cases] == list(range(len(p.cases)))


# ---- outcomes ----

@pytest.mark.parametrize("body,want", [
    ('<testcase classname="a" name="t"/>', PASS),
    ('<testcase classname="a" name="t"><failure/></testcase>', FAIL),
    ('<testcase classname="a" name="t"><error/></testcase>', FAIL),
    ('<testcase classname="a" name="t"><skipped/></testcase>', SKIP),
    ('<testcase classname="a" name="t"><ignored/></testcase>', SKIP),
    ('<testcase classname="a" name="t"><disabled/></testcase>', SKIP),
    ('<testcase classname="a" name="t"><skipped/><failure/></testcase>', FAIL),
    ('<testcase classname="a" name="t"><failure/><skipped/></testcase>', FAIL),
    ('<testcase classname="a" name="t"><flakyFailure/></testcase>', RETRIED),
    ('<testcase classname="a" name="t"><flakyError/><flakyError/></testcase>', RETRIED),
    ('<testcase classname="a" name="t"><failure/><rerunFailure/></testcase>', FAIL),
    ('<testcase classname="a" name="t"><system-out>x</system-out></testcase>', PASS),
    ('<testcase classname="a" name="t"><system-err>boom</system-err></testcase>', PASS),
    ('<testcase classname="a" name="t" status="Failed"/>', FAIL),
    ('<testcase classname="a" name="t" result="Passed"/>', PASS),
    ('<testcase classname="a" name="t" result="NotExecuted"/>', SKIP),
    ('<testcase classname="a" name="t" result="Inconclusive"/>', SKIP),
    ('<testcase classname="a" name="t" status="timed_out"/>', FAIL),
    ('<testcase classname="a" name="t" status="weird-value"/>', PASS),
    ('<testcase classname="a" name="t" status="run"/>', PASS),
])
def test_outcome(body, want):
    (c,) = parse(suite(body)).cases
    assert c.outcome == want


def test_retry_counts():
    body = ('<testcase classname="a" name="t"><flakyFailure message="x"/><flakyFailure/>'
            '<flakyError/></testcase>')
    (c,) = parse(suite(body)).cases
    assert c.retries == 3 and c.message == "x"


# ---- names ----

@pytest.mark.parametrize("cls,name,suite_,file,want", [
    ("tests.test_x", "test_a", "", "", "tests.test_x::test_a"),
    ("", "test_a", "pytest", "", "pytest::test_a"),
    ("", "test_a", "", "tests/test_x.py", "tests/test_x.py::test_a"),
    ("", "", "", "", "(unnamed)"),
    ("Cart", "Cart adds", "", "", "Cart adds"),
    ("Cart adds", "Cart adds", "", "", "Cart adds"),
    ("A.B", "A.B.C", "", "", "A.B::C"),
    ("A.B", "A.B.", "", "", "A.B::A.B."),
    ("  pkg  ", "  t   x ", "", "", "pkg::t x"),
    ("pkg", "TestX/sub_case", "", "", "pkg::TestX/sub_case"),
    ("pkg", "test[1-2]", "", "", "pkg::test[1-2]"),
])
def test_make_test_id(cls, name, suite_, file, want):
    assert junit.make_test_id(cls, name, suite_, file) == want


def test_test_id_is_capped():
    tid = junit.make_test_id("c" * 1000, "n" * 1000, "", "")
    assert len(tid) <= 300 + 2 + 400


def test_suite_name_used_when_classname_missing():
    xml = '<testsuites><testsuite name="outer"><testcase name="t"/></testsuite></testsuites>'
    assert [c.test_id for c in parse(xml).cases] == ["outer::t"]


def test_nested_suites_use_innermost_name():
    xml = ('<testsuites><testsuite name="outer"><testsuite name="inner"><testcase name="a"/>'
           '</testsuite><testcase name="b"/></testsuite></testsuites>')
    assert [c.test_id for c in parse(xml).cases] == ["inner::a", "outer::b"]


def test_bare_testsuite_root():
    assert len(parse('<testsuite name="x"><testcase name="a"/></testsuite>').cases) == 1


def test_bare_testcase_root():
    assert parse('<testcase classname="c" name="a"/>').cases[0].test_id == "c::a"


def test_namespaced_elements():
    xml = ('<j:testsuites xmlns:j="urn:x"><j:testsuite name="s"><j:testcase classname="c" '
           'name="a"><j:failure message="m"/></j:testcase></j:testsuite></j:testsuites>')
    (c,) = parse(xml).cases
    assert c.outcome == FAIL and c.message == "m"


def test_default_namespace():
    xml = ('<testsuites xmlns="urn:junit"><testsuite name="s"><testcase classname="c" name="a"/>'
           '</testsuite></testsuites>')
    assert parse(xml).cases[0].test_id == "c::a"


def test_testcase_nested_in_testcase_is_ignored():
    xml = suite('<testcase classname="c" name="a"><testcase classname="c" name="b"/></testcase>')
    assert [c.test_id for c in parse(xml).cases] == ["c::a"]


def test_properties_first_value_wins_and_outside_props_ignored():
    xml = ('<testsuite name="s"><properties><property name="sha" value="aa"/>'
           '<property name="sha" value="bb"/><property name=" " value="x"/></properties>'
           '<property name="branch" value="nope"/><testcase name="t"/></testsuite>')
    p = parse(xml)
    assert p.properties == {"sha": "aa"}


# ---- messages ----

@pytest.mark.parametrize("message,body,want", [
    ("boom", "", "boom"),
    ("Failed", "=== RUN TestX\n    x_test.go:9: bad\n--- FAIL: TestX", "x_test.go:9: bad"),
    ("", "\n\n  real reason  \n", "real reason"),
    ("error", "Traceback (most recent call last):\nValueError: v", "ValueError: v"),
    ("AssertionError", "assert 1 == 2", "assert 1 == 2"),
    ("line one\nline two", "", "line one"),
    ("  spaced   out  ", "", "spaced out"),
    ("", "", ""),
])
def test_first_line(message, body, want):
    assert junit.first_line(message, body) == want


def test_message_from_type_when_no_message():
    body = '<testcase classname="c" name="a"><failure type="TimeoutError"/></testcase>'
    assert parse(suite(body)).cases[0].message == "TimeoutError"


def test_cdata_failure_text():
    body = ('<testcase classname="c" name="a"><failure><![CDATA[<<weird>> & text]]></failure>'
            '</testcase>')
    assert parse(suite(body)).cases[0].message == "<<weird>> & text"


def test_failure_text_capped():
    body = (f'<testcase classname="c" name="a"><failure>{"x" * 1_000_000}</failure>'
            '</testcase>')
    c = parse(suite(body)).cases[0]
    assert c.outcome == FAIL and len(c.message) <= 500


def test_status_used_as_message_when_nothing_else():
    (c,) = parse(suite('<testcase classname="c" name="a" status="failed"/>')).cases
    assert c.message == "failed"


def test_passing_case_has_no_message():
    (c,) = parse(suite('<testcase classname="c" name="a"><system-out>hi</system-out></testcase>'
                       )).cases
    assert c.message == "" and c.kind == ""


# ---- durations ----

@pytest.mark.parametrize("raw,want", [
    ("1.5", 1.5), ("0", 0.0), ("1,234.5", 1234.5), ("1,5", 1.5), ("2s", 2.0), (" 3 ", 3.0),
    ("", None), (None, None), ("abc", None), ("-1", None), ("nan", None), ("inf", None),
    ("1e3", 1000.0),
])
def test_parse_float(raw, want):
    assert junit.parse_float(raw) == want


def test_duration_attribute_alias():
    (c,) = parse(suite('<testcase classname="c" name="a" duration="0.25"/>')).cases
    assert c.time == 0.25


# ---- hostile and broken input ----

BILLION_LAUGHS = """<?xml version="1.0"?>
<!DOCTYPE lolz [
 <!ENTITY lol "lol">
 <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
 <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
]>
<testsuite name="&lol3;"><testcase name="a"/></testsuite>"""

XXE_FILE = """<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<testsuite name="s"><testcase name="&xxe;"/></testsuite>"""

XXE_PARAM = """<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY % remote SYSTEM "http://127.0.0.1:9/evil.dtd"> %remote;]>
<testsuite name="s"><testcase name="a"/></testsuite>"""

EXTERNAL_DTD = """<?xml version="1.0"?>
<!DOCTYPE testsuite SYSTEM "http://127.0.0.1:9/junit.dtd">
<testsuite name="s"><testcase name="a"/></testsuite>"""

PLAIN_DOCTYPE = """<?xml version="1.0"?><!DOCTYPE testsuite><testsuite name="s"/>"""


@pytest.mark.parametrize("xml", [BILLION_LAUGHS, XXE_FILE, XXE_PARAM, EXTERNAL_DTD,
                                 PLAIN_DOCTYPE],
                         ids=["billion-laughs", "xxe-file", "xxe-param", "external-dtd",
                              "plain-doctype"])
def test_dtds_and_entities_are_refused(xml):
    with pytest.raises(junit.UnsafeXMLError, match="refused"):
        parse(xml)


def test_unsafe_error_is_a_junit_error():
    assert issubclass(junit.UnsafeXMLError, junit.JUnitError)


def test_undeclared_entity_is_an_error_not_an_expansion():
    with pytest.raises(junit.JUnitError, match="not well-formed"):
        parse('<testsuite name="&nope;"><testcase name="a"/></testsuite>')


def test_predefined_and_numeric_entities_still_work():
    (c,) = parse(suite('<testcase classname="c" name="a&amp;b&#x41;&lt;"/>')).cases
    assert c.test_id == "c::a&bA<"


@pytest.mark.parametrize("data,match", [
    (b"", "not well-formed"),
    (b"   ", "not well-formed"),
    (b"<testsuite><testcase name='a'>", "not well-formed"),
    (b"<testsuite></testcase>", "not well-formed"),
    (b"not xml at all", "not well-formed"),
    (b"\x00\x01\x02\xff\xfe", "not well-formed"),
    (b"<html><body>404</body></html>", "no testsuite"),
    (b"<?xml version='1.0'?><root/>", "no testsuite"),
    (b"<testsuite name='a'><testcase name='x'/></testsuite><extra/>", "not well-formed"),
], ids=["empty", "blank", "truncated", "mismatched", "text", "binary", "html", "other-root",
        "two-roots"])
def test_broken_files_raise(data, match):
    with pytest.raises(junit.JUnitError, match=match):
        parse(data)


def test_error_names_line_and_column():
    with pytest.raises(junit.JUnitError, match=r"line 3, column"):
        parse(b"<testsuite>\n<testcase name='a'/>\n<oops></testsuite>")


def test_empty_suite_is_valid():
    p = parse('<testsuites><testsuite name="empty" tests="0"/></testsuites>')
    assert p.cases == [] and p.suites == 1


def test_deep_nesting_refused():
    xml = "<testsuites>" + "<x>" * 300 + "</x>" * 300 + "</testsuites>"
    with pytest.raises(junit.JUnitError, match="nesting"):
        parse(xml)


def test_size_limit(tmp_path):
    f = tmp_path / "big.xml"
    f.write_bytes(suite('<testcase classname="c" name="a"/>' * 200).encode())
    with pytest.raises(junit.JUnitError, match="byte limit"):
        junit.parse_file(f, max_bytes=100)
    with pytest.raises(junit.JUnitError, match="byte limit"):
        junit.parse_bytes(f.read_bytes(), max_bytes=100)


def test_utf16_with_bom():
    body = suite('<testcase classname="c" name="ü"/>')[21:]
    xml = '<?xml version="1.0" encoding="UTF-16"?>' + body
    p = parse(xml.encode("utf-16"))
    assert p.cases[0].test_id == "c::ü"


def test_utf8_bom():
    p = parse(b"\xef\xbb\xbf" + suite('<testcase classname="c" name="a"/>').encode())
    assert len(p.cases) == 1


def test_latin1_declared():
    xml = ('<?xml version="1.0" encoding="ISO-8859-1"?>'
           '<testsuite><testcase name="caf\xe9"/></testsuite>')
    assert parse(xml.encode("latin-1")).cases[0].test_id == "café"


def test_unicode_names_and_emoji_free_text():
    (c,) = parse(suite('<testcase classname="ü.ñ" name="测试"/>')).cases
    assert c.test_id == "ü.ñ::测试"


def test_comments_and_processing_instructions_are_fine():
    xml = ('<?xml version="1.0"?><!-- <!DOCTYPE in a comment --><?pi data?><testsuite name="s">'
           '<!-- c --><testcase name="a"/></testsuite>')
    assert len(parse(xml).cases) == 1


def test_huge_file_is_parsed_in_chunks_and_fast(tmp_path):
    n = 50_000
    body = "".join(f'<testcase classname="pkg.mod{i % 50}" name="test_{i}" time="0.001"/>'
                   for i in range(n))
    f = tmp_path / "huge.xml"
    f.write_bytes(suite(body).encode())
    assert f.stat().st_size > junit.CHUNK * 2
    t0 = time.perf_counter()
    p = junit.parse_file(f)
    elapsed = time.perf_counter() - t0
    assert len(p.cases) == n
    assert p.cases[-1].position == n - 1
    assert elapsed < 10


def test_parse_file_uses_given_name(tmp_path):
    f = tmp_path / "r.xml"
    f.write_text(suite('<testcase name="a"/>'), encoding="utf-8")
    assert junit.parse_file(f, "custom/name.xml").path == "custom/name.xml"


def test_file_key_set_on_cases():
    p = junit.parse_bytes(suite('<testcase name="a"/>').encode(), "k.xml")
    assert p.cases[0].file_key == "k.xml"
