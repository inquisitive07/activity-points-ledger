"""Before/after tests of page preprocessing with the real PaddleOCR engine (no stubs).

Every document is generated (fictional names and USNs, tests/ocr_documents.py), damaged in one known way
(tests/ocr_defects.py), and read twice by the production PaddleExtractor: once with preprocessing off (the engine reads
the file as it always did) and once with it on. Each case asserts exactly one of:

  improves     preprocessing reads strictly more of the printed values correctly than no preprocessing;
  not worse    it reads at least as much (used where the engine already copes, so no gain may be claimed);
  identical    the page was already fine: nothing is applied and the output is the same.

Which cases are in which group is decided by measurement (scripts of this phase), not by hope: pale scans, blur and
sensor noise are "not worse" because the engine already reads them; sideways, upside-down, speckled and very faded
pages are "improves". Crooked pages were "improves" until the parser learned to follow the row tilt; they are now read
completely either way, and preprocessing still straightens them. Marked ocr_engine (slow: the Docker image is linux/amd64 and emulated on Apple
Silicon); run only these with `-m ocr_engine`, leave them out with `-m "not ocr_engine"`.
"""
import time

import pytest

import ocr_defects as dfx
import ocr_documents as docs
from app.ocr import ExtractionError
from app.ocr.validation import usn_format_ok
from test_ocr_engine import EDGE_ROWS, S, engine, expected, rejected, triples      # noqa: F401

pytestmark = pytest.mark.ocr_engine

PRINTED = {u: (n, p) for n, u, p in S}            # what the document says: usn -> (name, points)
RESULTS: dict[str, dict] = {}                      # case -> numbers, printed at the end with -s


def norm(text):
    return "".join(c for c in (text or "").lower() if c.isalnum())


def score(extraction):
    """How many of the printed students were read exactly (USN, name, points). An unreadable page scores 0."""
    if extraction is None:
        return {"rows": 0, "usn": 0, "name": 0, "points": 0}
    by_usn = {r.usn: r for r in extraction.rows if r.usn}
    return {"rows": len(extraction.rows), "usn": sum(u in by_usn for u in PRINTED),
            "name": sum(u in by_usn and norm(by_usn[u].name) == norm(n) for u, (n, p) in PRINTED.items()),
            "points": sum(u in by_usn and (by_usn[u].points or "").strip() == p for u, (n, p) in PRINTED.items())}


def total(s):
    return s["usn"] + s["name"] + s["points"]


def read(engine, data, mime, preprocess):
    engine.preprocess = preprocess
    started = time.perf_counter()
    try:
        return engine.extract(data, mime), time.perf_counter() - started
    except ExtractionError as exc:
        assert "No participant table" in str(exc) or "no participant rows" in str(exc), exc
        return None, time.perf_counter() - started
    finally:
        engine.preprocess = True


def compare(engine, name, data, mime="image/png"):
    if name not in RESULTS:
        off, off_s = read(engine, data, mime, False)
        on, on_s = read(engine, data, mime, True)
        RESULTS[name] = {"off": off, "on": on, "off_score": score(off), "on_score": score(on),
                         "off_s": off_s, "on_s": on_s}
    return RESULTS[name]


@pytest.fixture(scope="module")
def page():
    return dfx.page()


def operations(result):
    return result["on"].metadata["preprocessing"]["operations"]


# --- photographed pages: row tilt -----------------------------------------------------------------------------------

def test_a_photographed_page_with_keystone_tilt_keeps_every_usn_with_its_own_row(engine):
    """Rows rise 1.6 degrees at the top of the page and 0.6 at the bottom, as on a phone photo. That is more than half a
    line height across the table, so grouping text by plain height splits or mis-pairs rows; the parser follows the
    measured tilt instead. Checked with preprocessing off (the parser alone) and on (production): every printed USN is
    read with its own name and points, and no row has a structure problem."""
    dense = dfx.page(row_h=36)                    # printed as densely as the real list: pitch close to text height
    r = compare(engine, "keystone tilt 1.6/0.6 (photo)", dfx.png(dfx.keystone(dense, 1.6, 0.6)))
    perfect = {"rows": len(S), "usn": len(S), "name": len(S), "points": len(S)}
    for side in ("off", "on"):
        assert r[f"{side}_score"] == perfect, (side, r[f"{side}_score"])
        assert not [row.structure_issue for row in r[side].rows if row.structure_issue]
    assert r["off"].metadata["row_tilt_degrees"]["1"]                     # the tilt was measured and followed


# --- strict improvements --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, make, expect_op", [
    ("turned 90 clockwise", lambda p: dfx.turned(p, 90), "rotate_90"),
    ("turned 90 counter-clockwise", lambda p: dfx.turned(p, 270), "rotate_270"),
    ("upside down", lambda p: dfx.turned(p, 180), "rotate_180"),
])
def test_sideways_and_upside_down_pages_become_readable(engine, page, name, make, expect_op):
    r = compare(engine, name, dfx.png(make(page)))
    assert r["off"] is None                                                   # the engine alone finds no table at all
    assert operations(r) == [expect_op]
    assert r["on_score"] == {"rows": 13, "usn": 13, "name": 13, "points": 13}
    assert triples(r["on"]) == expected(S)


@pytest.mark.parametrize("angle", [2.0, -3.0])
def test_a_crooked_page_is_straightened_and_read_completely(engine, page, angle):
    """Preprocessing straightens the page. Since the parser follows the row tilt (app/ocr/table.py), the crooked page
    is also read completely without preprocessing, so this case is "not worse" rather than "improves"."""
    r = compare(engine, f"skewed {angle}", dfx.png(dfx.skewed(page, angle)))
    assert total(r["on_score"]) >= total(r["off_score"])
    assert r["on_score"] == r["off_score"] == {"rows": 13, "usn": 13, "name": 13, "points": 13}
    assert operations(r) == ["deskew"]
    assert r["on"].metadata["preprocessing"]["pages"][0]["skew_degrees"] == pytest.approx(-angle, abs=0.3)


def test_a_very_faded_copy_is_read_more_accurately(engine, page):
    r = compare(engine, "faded 18 %", dfx.png(dfx.faded(page, 0.18)))
    assert r["on_score"]["points"] > r["off_score"]["points"]                # the engine alone misreads points here
    assert all(r["on_score"][k] >= r["off_score"][k] for k in ("usn", "name", "points"))
    assert r["on_score"] == {"rows": 13, "usn": 13, "name": 13, "points": 13}
    assert operations(r) == ["contrast_clahe"]


def test_speckle_on_full_size_text_is_read_more_accurately(engine, page):
    r = compare(engine, "speckle 3 %", dfx.png(dfx.speckled(page, 0.03)))
    assert r["on_score"]["name"] > r["off_score"]["name"]                    # the engine alone misreads a name here
    assert all(r["on_score"][k] >= r["off_score"][k] for k in ("usn", "name", "points"))
    assert r["on_score"] == {"rows": 13, "usn": 13, "name": 13, "points": 13}
    assert operations(r) == ["despeckle"]


def test_heavy_speckle_on_full_size_text_is_read_more_completely(engine, page):
    r = compare(engine, "speckle 8 %", dfx.png(dfx.speckled(page, 0.08)))
    assert total(r["on_score"]) > total(r["off_score"])                      # the engine alone drops a row at 8 %
    assert r["on_score"]["rows"] >= r["off_score"]["rows"]
    assert operations(r) == ["despeckle"]


def test_a_sideways_crooked_faded_noisy_page(engine, page):
    bad = dfx.gaussian_noise(dfx.faded(dfx.skewed(dfx.turned(page, 90), 2.0), 0.35), 15)
    r = compare(engine, "everything at once", dfx.png(bad))
    assert r["off"] is None
    assert {"rotate_90", "deskew"} <= set(operations(r))
    assert r["on_score"] == {"rows": 13, "usn": 13, "name": 13, "points": 13}


# --- not worse (the engine already copes, so no improvement is claimed) ------------------------------------------------

@pytest.mark.parametrize("name, make", [
    ("skew 0.8", lambda p: dfx.skewed(p, 0.8)),
    ("blur sigma 2", lambda p: dfx.blurred(p, 2.0)),
    ("blur sigma 3", lambda p: dfx.blurred(p, 3.0)),
    ("grain sigma 25", lambda p: dfx.gaussian_noise(p, 25)),
    ("grain sigma 40", lambda p: dfx.gaussian_noise(p, 40)),
    ("faded 30 %", lambda p: dfx.faded(p, 0.3)),
    ("small, 35 % size", lambda p: dfx.rescaled(p, 0.35)),
    ("large, 200 % size", lambda p: dfx.rescaled(p, 2.0)),
])
def test_defects_the_engine_tolerates_are_not_made_worse(engine, page, name, make):
    r = compare(engine, name, dfx.png(make(page)))
    assert r["on_score"]["rows"] == r["off_score"]["rows"] == 13
    for key in ("usn", "points"):
        assert r["on_score"][key] >= r["off_score"][key], (name, r["off_score"], r["on_score"])
    # Known cost, measured: enlarging the 35 % page turns one "i" into "l" in one name. The Dean sees it as a name
    # difference. Nothing more than one letter in one name is accepted, and only for that page.
    allowed = 1 if name == "small, 35 % size" else 0
    assert r["on_score"]["name"] >= r["off_score"]["name"] - allowed, (name, r["off_score"], r["on_score"])
    if allowed:
        for row in r["on"].rows:
            read_name, printed = norm(row.name), norm(PRINTED[row.usn][0])
            assert len(read_name) == len(printed) and sum(x != y for x, y in zip(read_name, printed)) <= 1


def test_a_poor_jpeg_scan_is_not_made_worse(engine, page):
    pil = docs.render_page(docs.rows_of(S), "rvce", docs.TITLE)
    r = compare(engine, "poor jpeg scan", dfx.jpeg(dfx.bgr(docs.degrade(pil)), quality=35), "image/jpeg")
    assert total(r["on_score"]) >= total(r["off_score"]), (r["off_score"], r["on_score"])
    assert r["on"] is not None and len(r["on"].rows) == 13                  # no rows invented or dropped


# --- already fine: nothing happens --------------------------------------------------------------------------------------

@pytest.mark.parametrize("layout, students", [("rvce", S), ("usn_first", S[:5])])
def test_a_clean_page_is_untouched_and_reads_identically(engine, layout, students, monkeypatch):
    monkeypatch.setattr("app.config.settings.ocr_second_read", False)     # it runs only with preprocessing on, and may
                                                                          # raise a confidence; tests/test_second_read.py
    img = dfx.page(students, layout)
    r = compare(engine, f"clean {layout}", dfx.png(img))
    assert operations(r) == [] and r["on"].metadata["preprocessing"]["pages_changed"] == 0
    assert r["on"].metadata["preprocessing"]["pages"][0]["skipped"] == []
    assert [(x.usn, x.name, x.points, x.confidence) for x in r["on"].rows] == \
           [(x.usn, x.name, x.points, x.confidence) for x in r["off"].rows]       # the very same engine input
    assert triples(r["on"]) == expected(students)


# --- multi-page PDF with signatures and footers -------------------------------------------------------------------------

def test_a_mixed_pdf_reads_every_page_and_never_turns_footers_into_rows(engine):
    """Page 1 is fine, page 2 was scanned sideways, page 3 is crooked. Each page carries the footer date, the signature
    number and the designation. They must stay rejected lines, and every printed student must still be read."""
    pages = [dfx.page(S[:6], "rvce", docs.TITLE),
             dfx.turned(dfx.page(S[6:11], "rvce", None, header=False, first_serial=7), 90),
             dfx.skewed(dfx.page(S[11:], "rvce", None, header=False, first_serial=12), 2.0)]
    r = compare(engine, "mixed pdf", dfx.pdf(pages), "application/pdf")
    on = r["on"]
    record = on.metadata["preprocessing"]
    assert on.pages_processed == 3 and [p["page"] for p in record["pages"]] == [1, 2, 3]
    assert [p["applied"] for p in record["pages"]] == [[], ["rotate_90"], ["deskew"]]    # the fine page is left alone
    assert r["on_score"]["usn"] == 13 and r["on_score"]["points"] == 13 and r["on_score"]["name"] >= 12
    assert total(r["on_score"]) > total(r["off_score"])                                  # page 2 is lost without it
    assert [row.page_number for row in on.rows] == [1] * 6 + [2] * 5 + [3] * 2
    footer = {docs.FOOTER[0], docs.SIGNATURE_NUMBERS[0], docs.FOOTER[1]}
    assert footer <= rejected(on)                                                        # footers rejected, as before
    assert not any(footer & {row.usn, row.name, row.points} for row in on.rows)
    assert {p["page_number"] for p in on.metadata["unparsed_lines"]} == {1, 2, 3}        # on every page, incl. the turned one


# --- the engine's output is never repaired -------------------------------------------------------------------------------

def test_uncertain_usns_stay_exactly_as_read_on_a_turned_page(engine):
    r = compare(engine, "edge cases turned", dfx.png(dfx.turned(dfx.bgr(
        docs.render_page(EDGE_ROWS, "rvce", docs.TITLE)), 90)))
    by_name = {row.name: row for row in r["on"].rows}
    assert operations(r) == ["rotate_90"] and len(r["on"].rows) == 7
    assert by_name["Misread Student"].usn == "1RV2CS0099"                    # the short number is not repaired
    assert by_name["Foreign Id"].usn == "IRV22CS001"                          # 'I' is not turned into '1'
    assert by_name["Tejas K N"].usn == "9000000001"                           # a phone number is not guessed into a USN
    assert by_name["Basavraj Hulleppanur"].usn is None and by_name["Nikhil Mahesh Bangeri"].points is None
    assert not any(usn_format_ok(by_name[n].usn) for n in ("Misread Student", "Foreign Id", "Tejas K N"))
    assert (by_name["Neha Patil"].usn, by_name["Karthik Bhat"].points) == ("1RV22CD033", "7.5")


# --- cost ---------------------------------------------------------------------------------------------------------------

def test_preprocessing_is_a_small_part_of_the_time(engine):
    cases = {k: v for k, v in RESULTS.items() if v["on"] is not None}
    assert cases, "run this module as a whole"
    for name, r in cases.items():
        prep = r["on"].metadata["preprocessing"]["seconds"]
        assert prep < 0.25 * r["on_s"], (name, prep, r["on_s"])


def test_report_table(engine, capsys):
    """Printed with -s: the before/after numbers this module is built on."""
    with capsys.disabled():
        print("\n  case                          off (usn/name/pts)   on (usn/name/pts)   ops")
        for name, r in RESULTS.items():
            f = lambda s: f"{s['usn']}/{s['name']}/{s['points']}"                    # noqa: E731
            ops = r["on"].metadata["preprocessing"]["operations"] if r["on"] else "-"
            print(f"  {name:30s}{f(r['off_score']):>16}{f(r['on_score']):>20}   {ops}")
