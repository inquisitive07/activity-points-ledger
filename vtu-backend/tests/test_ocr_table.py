"""Table reconstruction from positioned text lines (app/ocr/table.py), independent of any OCR engine and database.

Two layouts are supported and tested:
    USN | NAME | POINTS             the first layout the project handled
    Sl No | Name | USN | Points     the real RVCE signed lists (audit section 9.3)
plus the things that surround the table on a real scan: dates, signature numbers, page numbers, addresses, letterhead
text, continuation pages without a header, missing cells and misread USNs. A USN is never corrected by the parser.

tests/fixtures/rvce_signed_list_lines.json is a real signed list (anonymised: names and the digits of every USN are
replaced, geometry, confidences and layout are the engine's own). It is checked in test_real_layout_fixture.
"""
import json
import math
from pathlib import Path

import pytest

from app.ocr import ExtractionError
from app.ocr.usn_policy import OFFICIAL_1RV
from app.ocr.table import TextLine, header_order, parse_row, rows_from_lines
from app.ocr.validation import usn_format_ok

FIXTURE = Path(__file__).parent / "fixtures" / "rvce_signed_list_lines.json"

# column left edges
RVCE = {"serial": 60, "name": 140, "usn": 640, "points": 820}
USN_FIRST = {"usn": 60, "name": 260, "points": 460}


WIDTH = {"serial": 30, "name": 160, "usn": 125, "points": 40}        # roughly the widths of the real cells


def cell(text, x, y, page=1, w=110, conf=0.99):
    return TextLine(page, text, conf, (x, y, x + w, y + 24))


def header(cols, page=1, y=150):
    labels = {"serial": "Sl No", "name": "Name", "usn": "USN", "points": "Points"}
    return [cell(labels[role], x, y, page, w=WIDTH[role]) for role, x in cols.items()]


def table_row(cols, y, page=1, shift=0, conf=0.99, **values):
    """One printed row: one cell per column that has a value (a missing cell is simply absent)."""
    return [cell(str(values[role]), x + shift, y, page, w=WIDTH[role], conf=conf) for role, x in cols.items()
            if values.get(role) is not None]


def rvce_rows(rows, page=1, y0=200, shift=0):
    lines = []
    for i, (serial, name, usn, points) in enumerate(rows):
        lines += table_row(RVCE, y0 + 40 * i, page, shift, serial=serial, name=name, usn=usn, points=points)
    return lines


def usn_first_rows(rows, page=1, y0=200):
    lines = []
    for i, (usn, name, points) in enumerate(rows):
        lines += table_row(USN_FIRST, y0 + 40 * i, page, usn=usn, name=name, points=points)
    return lines


CLEAN = [(1, "Kavitha R", "1RV23EC981", "15"), (2, "Tarunesh BL", "1RV24CI919", "15"),
         (3, "Suhasan Kolkere", "1RV24IM931", "10"), (4, "Zareena Usmaan", "1RV24CS985", "7.5")]


def one(ex, usn):
    return next(r for r in ex.rows if r.usn == usn)


# --- A / B: the two layouts ---------------------------------------------------------------------------------------

def test_usn_name_points_layout_still_works():                                   # A
    lines = (header(USN_FIRST) + usn_first_rows([("1RV22CS001", "Aarav Sharma", "10"), ("1RV22IS014", "Diya Nair", "7.5"),
                                                  ("1RV22EC008", "Ishita Rao", "5"), ("1RV23EI419", "Karthik Bhat", "10")]))
    ex = rows_from_lines(lines, 1)
    assert ex.metadata["column_order"] == ["usn", "name", "points"]
    assert [(r.usn, r.name, r.points, r.structure_issue) for r in ex.rows] == [
        ("1RV22CS001", "Aarav Sharma", "10", None), ("1RV22IS014", "Diya Nair", "7.5", None),
        ("1RV22EC008", "Ishita Rao", "5", None), ("1RV23EI419", "Karthik Bhat", "10", None)]
    assert ex.metadata["row_methods"] == {"geometry": 4, "tokens": 0}


def test_real_rvce_layout_sl_no_name_usn_points():                               # B
    ex = rows_from_lines(header(RVCE) + rvce_rows(CLEAN), 1)
    assert ex.metadata["column_order"] == ["serial", "name", "usn", "points"]
    assert [(r.usn, r.name, r.points) for r in ex.rows] == [(u, n, p) for _, n, u, p in CLEAN]
    assert all(r.structure_issue is None and r.raw["method"] == "geometry" for r in ex.rows)
    assert [r.row_number for r in ex.rows] == [1, 2, 3, 4]


def test_the_usn_is_never_swallowed_into_the_name():
    """The audit's defect: 'Name USN Points' order produced name='Kavitha R 1RV23EC981' and no USN."""
    for rows in (CLEAN, CLEAN[:2]):          # 4 rows learn the columns from geometry, 2 rows fall back to tokens
        ex = rows_from_lines(header(RVCE) + rvce_rows(rows), 1)
        assert all(r.usn and r.usn not in (r.name or "") for r in ex.rows)
        assert [r.usn for r in ex.rows] == [u for _, _, u, _ in rows]


def test_merged_single_line_rows_use_the_header_order():
    lines = [cell("Sl No Name USN Points", 60, 150, w=800)] + [
        cell(f"{s} {n} {u} {p}", 60, 200 + 40 * i, w=800) for i, (s, n, u, p) in enumerate(CLEAN)]
    ex = rows_from_lines(lines, 1)
    assert ex.metadata["column_order"] == ["serial", "name", "usn", "points"]
    assert [(r.usn, r.name, r.points) for r in ex.rows] == [(u, n, p) for _, n, u, p in CLEAN]
    assert ex.metadata["row_methods"] == {"geometry": 0, "tokens": 4}


# --- C / D: names ---------------------------------------------------------------------------------------------------

NAMES = ["Kushaal Raghav Benakur", "Omkara B", "Sanjana Krithvi B N", "K.Lokeswar Naiduu", "K Harimanasa", "B K Tejus",
         "HARI MOHAN BT", "Vinod S. Kulal"]


@pytest.mark.parametrize("merged", [False, True])
def test_multi_word_names_and_initials_are_kept_whole(merged):                   # C, D
    rows = [(i + 1, name, f"1RV22CS{100 + i}", "15") for i, name in enumerate(NAMES)]
    if merged:
        lines = [cell("Sl No Name USN Points", 60, 150, w=800)] + [
            cell(" ".join(map(str, r)), 60, 200 + 40 * i, w=800) for i, r in enumerate(rows)]
    else:
        lines = header(RVCE) + rvce_rows(rows)
    ex = rows_from_lines(lines, 1)
    assert [r.name for r in ex.rows] == NAMES
    assert [r.usn for r in ex.rows] == [r[2] for r in rows]


# --- E / F: serial numbers ------------------------------------------------------------------------------------------

def test_rows_with_and_without_serial_numbers():                                 # E, F
    rows = rvce_rows(CLEAN)
    rows += table_row(RVCE, 360, name="No Serial Student", usn="1RV22CS150", points="10")      # serial cell absent
    ex = rows_from_lines(header(RVCE) + rows, 1)
    assert [r.usn for r in ex.rows][-1] == "1RV22CS150" and len(ex.rows) == 5
    last = ex.rows[-1]
    assert (last.name, last.points, last.structure_issue) == ("No Serial Student", "10", None)
    assert last.raw["serial"] is None and ex.rows[0].raw["serial"] == "1"


def test_header_without_a_serial_column_never_treats_a_name_digit_as_serial():
    lines = header(USN_FIRST) + usn_first_rows([("1RV22CS001", "Aarav", "10"), ("1RV22CS002", "Diya", "10"),
                                                 ("1RV22CS003", "Ishita", "10")])
    assert [r.raw["serial"] for r in rows_from_lines(lines, 1).rows] == [None, None, None]


# --- G / H / I: lines that are not participants ----------------------------------------------------------------------

JUNK = [("27/10/25", 690), ("23/0/", 840), ("2x/i0/5", 840),                              # footer dates (misread too)
        ("2a.34", 880), ("70.14", 895), ("4.9.4", 887), ("2040", 880),                    # signature numbers
        ("Page 2 of 15", 450), ("2", 470), ("- 3 -", 470),                                # page numbers
        ("Bengaluru - 560 059", 600), ("Dean Student Affairs", 560),                      # address, designation
        ("Wew wew wo Weow 855O5", 150), ("RV TRUST", 100)]                                # letterhead garble


def test_dates_signature_numbers_page_numbers_and_letterhead_are_not_participants():     # G, H, I
    lines = header(RVCE) + rvce_rows(CLEAN)
    for i, (text, x) in enumerate(JUNK):
        lines.append(cell(text, x, 400 + 40 * i, w=90))
    ex = rows_from_lines(lines, 1)
    assert [r.usn for r in ex.rows] == [u for _, _, u, _ in CLEAN]                        # no record created from junk
    rejected = {u["text"]: u["reason"] for u in ex.metadata["unparsed_lines"]}
    assert set(rejected) == {text for text, _ in JUNK}                                    # all kept, none dropped
    assert all("not a participant row" in why for why in rejected.values())
    assert all(u["page_number"] == 1 for u in ex.metadata["unparsed_lines"])


def test_junk_between_rows_does_not_disturb_row_numbering_or_columns():
    lines = header(RVCE) + rvce_rows(CLEAN[:2]) + [cell("27/10/25", 700, 280)] + rvce_rows(CLEAN[2:], y0=320)
    ex = rows_from_lines(lines, 1)
    assert [(r.row_number, r.usn) for r in ex.rows] == [(1, "1RV23EC981"), (2, "1RV24CI919"), (3, "1RV24IM931"),
                                                         (4, "1RV24CS985")]


# --- J: continuation pages ------------------------------------------------------------------------------------------

def test_continuation_pages_without_a_header_use_the_column_order_and_their_own_column_positions():   # J
    page2 = [(5, "Omkara B", "1RV22ME035", "15"), (6, "Pallavi BG", "1RV22CS134", "15"),
             (7, "Dakshak Pradeep", "1RV23CV017", "12"), (8, "Rohan Das", "1RV22CS011", "5")]
    lines = header(RVCE) + rvce_rows(CLEAN) + [cell("List of Students", 60, 100, page=1, w=300)]
    lines += rvce_rows(page2, page=2, shift=-35)                    # a scan that is shifted on the second page
    lines += [cell("27/10/25", 700, 500, page=2)]
    ex = rows_from_lines(lines, 2)
    assert [(r.page_number, r.row_number, r.usn, r.name) for r in ex.rows[4:]] == [
        (2, i + 1, u, n) for i, (_, n, u, _) in enumerate(page2)]
    assert [r.points for r in ex.rows[4:]] == ["15", "15", "12", "5"]
    assert ex.metadata["header"] == "Sl No Name USN Points"


def test_a_repeated_header_on_a_later_page_is_not_a_row():
    lines = header(RVCE) + rvce_rows(CLEAN) + header(RVCE, page=2) + rvce_rows(CLEAN[:3], page=2)
    ex = rows_from_lines(lines, 2)
    assert len(ex.rows) == 7 and ex.metadata["unparsed_lines"] == []


# --- K / L / M: missing and invalid values ---------------------------------------------------------------------------

def test_missing_usn_cell_keeps_the_row_for_the_dean():                          # K
    rows = rvce_rows(CLEAN[:3])
    rows += table_row(RVCE, 340, serial=97, name="BASAVRAJ HULLEPPANUR", points="15")
    ex = rows_from_lines(header(RVCE) + rows, 1)
    last = ex.rows[-1]
    assert (last.usn, last.name, last.points) == (None, "BASAVRAJ HULLEPPANUR", "15")
    assert "2 value(s)" in last.structure_issue


def test_missing_usn_in_a_merged_line():
    lines = [cell("Sl No Name USN Points", 60, 150, w=800), cell("97 BASAVRAJ HULLEPPANUR 15", 60, 200, w=800)]
    last = rows_from_lines(lines, 1).rows[0]
    assert (last.usn, last.name, last.points) == (None, "BASAVRAJ HULLEPPANUR", "15")


def test_missing_points_cell_keeps_the_row_for_the_dean():                       # L
    rows = rvce_rows(CLEAN[:3]) + table_row(RVCE, 340, serial=4, name="Nikhil Mahesh Bangeri", usn="1RV24AS904")
    ex = rows_from_lines(header(RVCE) + rows, 1)
    last = ex.rows[-1]
    assert (last.usn, last.name, last.points) == ("1RV24AS904", "Nikhil Mahesh Bangeri", None)


def test_missing_name_cell_keeps_the_row_for_the_dean():
    rows = rvce_rows(CLEAN[:3]) + table_row(RVCE, 340, serial=91, usn="1RV22CS187", points="15")
    last = rows_from_lines(header(RVCE) + rows, 1).rows[-1]
    assert (last.usn, last.name, last.points) == ("1RV22CS187", None, "15")


MISREAD = ["1rvcs24113", "IRV24CS093", "'1RV24EI400", "1RV24C1058", "1RV22MEO83", "1RV/4CS113", "1RV24BCS231",
           "RVCE25BBT4O1", "Irv22cv015"]


def test_invalid_and_misread_usns_are_passed_on_exactly_as_read():              # M
    rows = [(i + 1, f"Student {chr(65 + i)}", usn, "15") for i, usn in enumerate(MISREAD)]
    ex = rows_from_lines(header(RVCE) + rvce_rows(rows), 1)
    assert [r.usn for r in ex.rows] == MISREAD                       # no 'I'->'1', 'O'->'0', quote or case fix
    assert not any(usn_format_ok(r.usn) for r in ex.rows)            # so validation will flag every one of them


def test_a_phone_number_or_a_name_in_the_usn_cell_stays_in_the_usn_column():
    rows = rvce_rows(CLEAN[:3]) + table_row(RVCE, 340, serial=586, name="Tejas K N", usn="9000000001", points="15")
    rows += table_row(RVCE, 380, serial=235, name="Sumathee KR", usn="Sumathee KR", points="15")
    ex = rows_from_lines(header(RVCE) + rows, 1)
    phone, twin = ex.rows[-2:]
    assert (phone.usn, phone.name) == ("9000000001", "Tejas K N")
    assert (twin.usn, twin.name) == ("Sumathee KR", "Sumathee KR")


def test_handwriting_read_between_columns_is_kept_out_of_the_usn_and_stays_in_the_raw_cells():
    rows = rvce_rows(CLEAN[:3]) + table_row(RVCE, 340, serial=28, name="Vijeth G", usn="1RV22IS078", points="15")
    rows.append(cell("0-0n", 520, 340, w=60))                        # signature scribble just left of the USN column
    last = rows_from_lines(header(RVCE) + rows, 1).rows[-1]
    assert last.usn == "1RV22IS078" and last.name == "Vijeth G"
    assert last.raw["columns"]["stray"] == ["0-0n"]
    assert "0-0n" in [c["text"] for c in last.raw["cells"]]


# --- N: points ---------------------------------------------------------------------------------------------------------

def test_rows_with_different_point_values_keep_each_value():                     # N
    rows = [(1, "A One", "1RV22CS101", "15"), (2, "B Two", "1RV22CS102", "10"), (3, "C Three", "1RV22CS103", "7.5"),
            (4, "D Four", "1RV22CS104", "0"), (5, "E Five", "1RV22CS101", "5"), (6, "F Six", "1RV22CS106", "1O")]
    ex = rows_from_lines(header(RVCE) + rvce_rows(rows), 1)
    assert [r.points for r in ex.rows] == ["15", "10", "7.5", "0", "5", "1O"]   # even a misread value is kept as read
    assert [r.usn for r in ex.rows].count("1RV22CS101") == 2                   # a repeated USN is validation's business


# --- raw data, header parsing, unusable documents ------------------------------------------------------------------------

def test_raw_text_cells_and_coordinates_are_preserved():
    ex = rows_from_lines(header(RVCE) + rvce_rows(CLEAN), 1)
    first = ex.rows[0]
    assert first.raw["text"] == "1 Kavitha R 1RV23EC981 15"
    assert [(c["text"], c["box"][0]) for c in first.raw["cells"]] == [("1", 60.0), ("Kavitha R", 140.0),
                                                                       ("1RV23EC981", 640.0), ("15", 820.0)]
    assert all(len(c["box"]) == 4 and c["confidence"] == 0.99 for c in first.raw["cells"])
    assert first.raw["columns"] == {"serial": "1", "name": "Kavitha R", "usn": "1RV23EC981", "points": "15"}
    assert first.confidence == 0.99


def test_row_confidence_is_the_lowest_cell_confidence():
    lines = header(RVCE) + rvce_rows(CLEAN[:3]) + table_row(RVCE, 340, conf=0.99, serial=4, name="X Y",
                                                             usn="1RV22CS010", points="15")
    lines[-2] = cell("1RV22CS010", 640, 340, conf=0.41)
    assert rows_from_lines(lines, 1).rows[-1].confidence == 0.41


@pytest.mark.parametrize("texts, order", [
    (["USN", "NAME", "POINTS"], ["usn", "name", "points"]),
    (["Sl No", "Name", "USN", "Points"], ["serial", "name", "usn", "points"]),
    (["S.No", "USN", "Student Name", "Activity Points"], ["serial", "usn", "name", "points"]),
    (["Sl.", "NAME", "POINTS", "USN"], ["serial", "name", "points", "usn"]),
    (["Sr No USN Name Points"], ["serial", "usn", "name", "points"]),
    (["Serial No.", "Name", "USN", "Activity Points", "Category"], ["serial", "name", "usn", "points", "other"]),
    (["Serial No. Name USN Activity Points Category"], ["serial", "name", "usn", "points", "other"]),
    (["Serial No. Name", "USN", "Activity Points Category"], ["serial", "name", "usn", "points", "other"]),
    (["USN", "Name", "Dept.", "Points", "Signature"], ["usn", "name", "other", "points", "other_2"]),
    (["Team Name", "Student Name", "USN", "Points"], ["other", "name", "usn", "points"]),
    (["Team Name", "USN", "Points"], ["name", "usn", "points"]),                      # the only name there is
    (["Name (TEDx Members)", "USN", "Activity Points"], ["name", "usn", "points"]),
])
def test_header_order(texts, order):
    visual = [cell(t, 60 + 200 * i, 100, w=150) for i, t in enumerate(texts)]
    assert list(header_order(visual)) == order


def test_points_before_name_layout_is_read_with_its_own_order():
    cols = {"usn": 60, "points": 300, "name": 450}
    lines = header(cols) + [c for i, (u, p, n) in enumerate([("1RV22CS001", "10", "Aarav Sharma"),
                                                              ("1RV22CS002", "5", "Diya Nair"),
                                                              ("1RV22CS003", "7", "Ishita Rao")])
                            for c in table_row(cols, 200 + 40 * i, usn=u, points=p, name=n)]
    assert [(r.usn, r.name, r.points) for r in rows_from_lines(lines, 1).rows] == [
        ("1RV22CS001", "Aarav Sharma", "10"), ("1RV22CS002", "Diya Nair", "5"), ("1RV22CS003", "Ishita Rao", "7")]


def test_parse_row_uses_the_given_column_order():
    assert parse_row(["Kavitha", "R", "1RV23EC981", "15"], ("serial", "name", "usn", "points")) == (
        "1RV23EC981", "Kavitha R", "15", None)
    assert parse_row(["1", "Kavitha", "R", "1RV23EC981", "15"], ("serial", "name", "usn", "points")) == (
        "1RV23EC981", "Kavitha R", "15", None)
    assert parse_row(["1RV23EC981", "Kavitha", "R", "15"]) == ("1RV23EC981", "Kavitha R", "15", None)
    assert parse_row(["Kavitha", "R", "15"]) == (None, "Kavitha R", "15", None)       # 3 values: no structure issue
    assert parse_row(["27/10/25"]) == (None, "27/10/25", None, "Row has 1 value(s); expected USN, NAME and POINTS")


def test_unusable_documents_still_fail_with_the_same_messages():
    with pytest.raises(ExtractionError, match="No participant table"):
        rows_from_lines(rvce_rows(CLEAN), 1)                         # rows but no header row
    with pytest.raises(ExtractionError, match="no participant rows"):
        rows_from_lines(header(RVCE) + [cell("27/10/25", 700, 300), cell("2a.34", 880, 340)], 1)


# --- the real document (anonymised) ---------------------------------------------------------------------------------------

def _fixture():
    data = json.loads(FIXTURE.read_text())
    lines = [TextLine(l["page"], l["text"], l["conf"], tuple(l["box"])) for l in data["lines"]]
    return data, lines


def test_real_layout_fixture():
    data, lines = _fixture()
    ex = rows_from_lines(lines, data["pages"])
    expect = data["expected"]
    assert ex.pages_processed == data["pages"] and ex.metadata["column_order"] == ["serial", "name", "usn", "points"]
    assert len(ex.rows) == expect["rows"]
    assert sum(1 for r in ex.rows if r.usn) == expect["rows_with_usn"]
    ids = ["".join((r.usn or "").upper().split()) for r in ex.rows]
    assert sum(bool(OFFICIAL_1RV.pattern.fullmatch(i)) for i in ids) == expect["rows_official_usn"]
    assert sum(map(usn_format_ok, ids)) == expect["rows_official_usn"] + 6            # and six admission numbers
    assert sum(1 for r in ex.rows if r.points) == expect["rows_with_points"]
    assert sum(1 for r in ex.rows if r.name) == expect["rows_with_name"]
    assert len(ex.metadata["unparsed_lines"]) == expect["rejected_lines"]
    assert ex.metadata["row_methods"]["geometry"] == expect["rows"]
    # the defect of the audit: no USN inside any name, and every USN that the engine read is in the USN field
    assert not any(usn_format_ok("".join(r.usn.upper().split())) and r.name and r.usn in r.name
                   for r in ex.rows if r.usn)
    assert not any(any(ch.isdigit() for ch in (r.name or "")) for r in ex.rows)
    # nothing that is not a participant became a record
    for r in ex.rows:
        assert r.usn is None or "/" not in r.usn
    rejected = [u["text"] for u in ex.metadata["unparsed_lines"]]
    assert all(len(t) < 40 for t in rejected)
    for known in expect["rejected_examples"]:
        assert known in rejected
    # rows the engine itself flagged are still there, as exceptions for the Dean
    assert {r.usn for r in ex.rows if r.usn} >= set(expect["kept_as_read"])
    assert [r.row_number for r in ex.rows if r.page_number == 2] == list(range(1, expect["page2_rows"] + 1))


def test_real_photo_tilt_keeps_every_row_together():
    """Page 4 of the real list is a phone photo whose rows rise about 1.4 degrees to the right at the top (more than
    half a line height across the table). Grouping by plain y used to put each serial number with the USN of the next
    row (5 rows silently mis-paired, 3 rows split into fragments, 1 row without a serial). Every printed row must now
    be one record with all four columns, and the serial numbers must run on without gaps or repeats."""
    data, lines = _fixture()
    ex = rows_from_lines(lines, data["pages"])
    assert not [r for r in ex.rows if r.structure_issue]
    serials = [int(r.raw["serial"].rstrip(".")) for r in ex.rows]
    for page in sorted({r.page_number for r in ex.rows}):
        on_page = [int(r.raw["serial"].rstrip(".")) for r in ex.rows if r.page_number == page]
        assert on_page == list(range(on_page[0], on_page[0] + len(on_page))), page
    assert len(serials) == len(set(serials))
    low, high = ex.metadata["row_tilt_degrees"]["4"]
    assert -1.6 < low < -1.1 and -0.9 < high < -0.3          # the tilt that was followed is recorded, per page
    # only marks between the columns (no value) had low confidence, so no row is low-confidence because of them
    assert sum(1 for r in ex.rows if r.confidence < 0.90) <= 1


# --- row tilt and keystone ----------------------------------------------------------------------------------------

def tilted(rows, slope, keystone=0.0, y0=220, pitch=28, height=27):
    """An RVCE table photographed at an angle: each row rises `slope` px per px to the right (plus `keystone` more per
    px further down the page), like a phone photo. Returns header + rows as text lines."""
    lines = []
    for i, values in enumerate([("Sl No", "Name", "USN", "Points")] + list(rows)):
        y = y0 + pitch * i
        s = slope + keystone * (y - y0)
        for (role, x), text in zip(RVCE.items(), values):
            dy = -s * (x - RVCE["serial"])
            lines.append(TextLine(1, str(text), 0.99, (x, y + dy, x + WIDTH[role], y + dy + height)))
    return lines


TILT_ROWS = [(i, f"Student Number{i}", f"1RV23CS{i:03d}", "15") for i in range(1, 21)]


@pytest.mark.parametrize("degrees, keystone", [(1.2, 0.0), (-1.3, 0.0), (2.0, 0.0), (1.4, -0.000025)])
def test_tilted_rows_are_grouped_along_the_tilt(degrees, keystone):
    """Rows that rise or fall more than half a line height across the table, with and without keystone."""
    slope = math.tan(math.radians(degrees))
    assert abs(slope) * (RVCE["points"] - RVCE["serial"]) > 27 / 2      # plain-y grouping cannot work here
    ex = rows_from_lines(tilted(TILT_ROWS, slope, keystone), 1)
    got = [(int(r.raw["serial"]), r.name, r.usn, r.points, r.structure_issue) for r in ex.rows]
    assert got == [(s, n, u, p, None) for s, n, u, p in TILT_ROWS]
    assert ex.metadata["row_tilt_degrees"]["1"]


# What the real engine read from the generated low-quality scan of tests/test_ocr_engine.py (degraded_jpeg: fictional
# students, shrunk, blurred, noisy, turned 0.8 degree): a noise speck between rows 3 and 4 was read as '3' (7 px tall).
SPECK_PAGE = [
    ("Cioud Computing Workshop - Coding Club - Activity Points List", 0.98, (30, 43, 586, 78)),
    ("Name", 1.0, (102, 124, 160, 146)), ("USN", 1.0, (407, 118, 456, 145)), ("Points", 1.0, (593, 116, 655, 142)),
    ("Sl No", 0.85, (30, 126, 100, 148)),
    ("Neha Patil", 0.98, (106, 158, 196, 183)), ("1RV22CD033", 1.0, (409, 153, 528, 178)), ("10", 1.0, (595, 152, 624, 179)),
    ("Ishita Rao", 0.98, (105, 194, 197, 220)), ("1RV22EC008", 1.0, (408, 187, 528, 217)), ("10", 1.0, (594, 186, 628, 215)),
    ("Karthik Bhat", 1.0, (106, 229, 214, 256)), ("1RV23EI419", 0.98, (412, 226, 520, 251)), ("7.5", 1.0, (594, 224, 631, 252)),
    ("1RV22CS001", 1.0, (411, 259, 526, 287)), ("15", 1.0, (595, 258, 627, 288)), ("3", 0.24, (607, 255, 618, 262)),
    ("Aarav Sharma", 1.0, (105, 264, 228, 293)),
    ("Diya Nair", 0.98, (105, 302, 190, 330)), ("1RV22IS014", 0.99, (411, 296, 522, 324)), ("5", 1.0, (597, 298, 618, 322)),
    ("Kushaal Raghav Benakur", 0.97, (108, 335, 330, 365)), ("1RV23ME041", 1.0, (411, 331, 532, 360)),
    ("15", 1.0, (596, 331, 629, 361)),
    ("K.Lokeswar Naiduu", 1.0, (109, 373, 273, 401)), ("1RV24CS066", 1.0, (413, 366, 529, 395)), ("10", 1.0, (597, 368, 627, 393)),
    ("27/10/25", 0.95, (522, 420, 608, 452)), ("24.34", 1.0, (521, 456, 582, 485)),
    ("Dean Student Affairs", 0.97, (464, 493, 643, 520)),
]


def test_a_speck_between_rows_never_anchors_a_row():
    """Along the page's tilt the speck lies within half a line height of row 4. It must not start a row that row 4's
    cells then join (which made '3' the points and pushed '15' into the name); it is rejected on its own."""
    ex = rows_from_lines([TextLine(1, t, c, tuple(float(v) for v in b)) for t, c, b in SPECK_PAGE], 1)
    assert ("1RV22CS001", "Aarav Sharma", "15") in [(r.usn, r.name, r.points) for r in ex.rows]
    assert [(r.usn, r.points) for r in ex.rows] == [("1RV22CD033", "10"), ("1RV22EC008", "10"), ("1RV23EI419", "7.5"),
                                                    ("1RV22CS001", "15"), ("1RV22IS014", "5"), ("1RV23ME041", "15"),
                                                    ("1RV24CS066", "10")]
    assert "3" in [u["text"] for u in ex.metadata["unparsed_lines"]]


def test_a_level_page_is_grouped_exactly_as_before():
    ex = rows_from_lines(header(RVCE) + rvce_rows(CLEAN), 1)
    assert [r.usn for r in ex.rows] == [u for _, _, u, _ in CLEAN]
    assert ex.metadata["row_tilt_degrees"] == {}               # nothing measured, nothing followed


def test_too_few_rows_to_measure_a_tilt_are_grouped_by_height():
    ex = rows_from_lines(tilted(TILT_ROWS[:3], math.tan(math.radians(0.5))), 1)
    assert [r.usn for r in ex.rows] == [u for _, _, u, _ in TILT_ROWS[:3]]
    assert ex.metadata["row_tilt_degrees"] == {}


def test_a_tilt_never_changes_what_was_read():
    """Following the tilt only decides which lines form a row: values, confidences and boxes are the engine's."""
    lines = tilted(TILT_ROWS, math.tan(math.radians(1.2)))
    ex = rows_from_lines(lines, 1)
    raw_boxes = {tuple(round(v, 1) for v in l.box) for l in lines}
    for r in ex.rows:
        assert all(tuple(c["box"]) in raw_boxes for c in r.raw["cells"])
        assert r.usn == r.raw["columns"]["usn"]


def test_row_confidence_ignores_cells_that_give_no_value():
    """A serial number or a mark between the columns (read with low confidence) does not lower the row's confidence;
    its own confidence stays in raw_extraction."""
    lines = header(RVCE) + rvce_rows(CLEAN[:3]) + table_row(RVCE, 340, serial=4, name="X Y", usn="1RV22CS010",
                                                             points="15")
    lines[-4] = cell("4", RVCE["serial"], 340, w=WIDTH["serial"], conf=0.52)
    lines.append(cell("√", 545, 340, w=20, conf=0.31))            # a tick in the margin of the name column
    row = rows_from_lines(lines, 1).rows[-1]
    assert row.usn == "1RV22CS010" and row.confidence == 0.99
    assert sorted(c["confidence"] for c in row.raw["cells"])[:2] == [0.31, 0.52]


# --- columns this project does not use -------------------------------------------------------------------------------

EXTRA = {"serial": 60, "name": 200, "usn": 640, "points": 900, "other": 1100}
PEOPLE = [("Aarav Sharma", "1RV22CS001"), ("Diya Nair", "1RV22CS002"), ("Ishita Rao", "1RV22CS003"),
          ("Sanjay Volunteer", "1RV22CS004")]                      # a surname that looks like a role


def names_of(lines):
    return [(r.name, r.points) for r in rows_from_lines(lines, 1).rows]


def extra_rows(word="Participant", merged_serial=False):
    out = []
    for i, (name, usn) in enumerate(PEOPLE):
        y = 200 + 40 * i
        values = {"name": f"{i + 1} {name}"} if merged_serial else {"serial": i + 1, "name": name}
        out += table_row({k: v for k, v in EXTRA.items() if k in values or k in ("usn", "points")} , y, **values,
                         usn=usn, points="15")
        if word:
            out.append(cell(word, EXTRA["other"], y))
    return out


def extra_header(last):
    texts = [("Sl No", "serial"), ("Name", "name"), ("USN", "usn"), ("Points", "points"), (last, "other")]
    return [cell(t, EXTRA[k], 100) for t, k in texts if t]


@pytest.mark.parametrize("merged_serial", [False, True])
@pytest.mark.parametrize("word", ["Participant", "ISE", None])
def test_a_named_extra_column_never_reaches_the_name(word, merged_serial):
    got = names_of(extra_header("Category") + extra_rows(word, merged_serial))
    assert got == [(name, "15") for name, _ in PEOPLE]


def test_a_mostly_empty_signature_column_keeps_the_column_positions():
    lines = extra_header("Signature") + extra_rows(None) + [cell("Aarav", EXTRA["other"], 200)]
    result = rows_from_lines(lines, 1)
    assert result.metadata["row_methods"] == {"geometry": 4, "tokens": 0}
    assert [r.name for r in result.rows] == [name for name, _ in PEOPLE]
    assert result.rows[0].raw["columns"]["other"] == "Aarav"


def test_a_role_word_is_left_out_only_from_its_own_cell_right_of_the_points():
    assert names_of(extra_header(None) + extra_rows("Participant", True)) == [(name, "15") for name, _ in PEOPLE]
    # not a role word: it stays, for the Dean to see
    assert names_of(extra_header(None) + extra_rows("Kumar", True))[0][0] == "Aarav Sharma Kumar"


def test_merged_rows_end_at_their_points_when_a_column_follows():
    lines = [cell("Sl No Name USN Points Category", 60, 100, w=900)] + [
        cell(f"{i + 1} {name} {usn} 15 Sem 3 Volunteer", 60, 200 + 40 * i, w=900) for i, (name, usn) in enumerate(PEOPLE)]
    assert names_of(lines) == [(name, "15") for name, _ in PEOPLE]
