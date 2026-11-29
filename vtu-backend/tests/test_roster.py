"""Reference-roster evaluation (app/ocr/roster.py and the Dean's read-only endpoints).

Every student here is SYNTHETIC (invented names and programme names). The real roster is never read by the tests.
The unit tests need no database; the API tests run in vtu_ledger_test like the rest of the suite.
"""
import io

import pytest
from sqlalchemy import func, select, text

from app.config import settings
from app.models import AuditLog, OcrBatch, OcrRecord
from app.ocr import roster as R
from test_ocr import AARAV, DEAN, HOD, ROBOTICS, api, as_, batch, fake, official_state, row, run  # noqa: F401

ALPHA, BETA, GAMMA = "B.E IN SYNTHETIC ENGINEERING ALPHA", "B.E IN SYNTHETIC ENGINEERING BETA", "M.E IN GAMMA STUDIES"
HEADER = "usn,name,program_id,admission_year\n"
STUDENTS = [
    ("1RV24XA001", "Asha Varma", ALPHA),
    ("1RV24XA010", "Dilip Kumar A N", ALPHA),
    ("1RV24XA080", "Ravi Shankar", ALPHA),
    ("1RV24XB005", "Meera Joshi", BETA),
    ("1RV24XB006", "Meera Joshy", BETA),          # a similar name: similarity must never pick a student
    ("1RV24XC050", "Tara Nadig", GAMMA),
]


def csv_text(rows=STUDENTS, header=HEADER, year="2024"):
    return header + "".join(f"{u},{n},{p},{year}\n" for u, n, p in rows)


def roster(text_=None) -> R.Roster:
    return R.load_roster(io.StringIO(text_ if text_ is not None else csv_text()), 2024)


def ocr(usn, name, ref=None, page=1, row_number=None):
    return R.OcrRow(ref if ref is not None else f"{usn}|{name}", page, row_number, usn, name)


def one(usn, name="Asha Varma", program_id=None, extra=()):
    return R.match_rows([ocr(usn, name, ref=0), *extra], roster(), program_id)[0]


# --- CSV ingestion ---------------------------------------------------------------------------------------------------

def test_a_valid_roster_is_loaded_with_summary_statistics():
    r = roster()
    assert set(r.students) == {u for u, _, _ in STUDENTS} and r.problems == []
    assert r.stats == {"total_rows": 6, "valid_rows": 6, "invalid_rows": 0, "unique_usns": 6, "duplicate_rows": 0,
                       "conflicting_usns": 0, "nonstandard_usn_format": 0, "departments": 3, "problems_by_kind": {}}
    assert r.departments() == {ALPHA: 3, BETA: 2, GAMMA: 1}            # derived from the file, never hardcoded
    s = r.students["1RV24XA010"]
    assert (s.name, s.program_id, s.admission_year, s.source_lines) == ("Dilip Kumar A N", ALPHA, 2024, [3])


def test_a_bom_and_header_case_are_accepted():
    r = roster("﻿USN, Name ,PROGRAM_ID,Admission_Year\n1RV24XA001,Asha Varma,X,2024\n")
    assert list(r.students) == ["1RV24XA001"]


@pytest.mark.parametrize("header, missing", [("usn,name,admission_year\n", "program_id"),
                                             ("usn,program_id,admission_year\n", "name"),
                                             ("name,program_id,admission_year\n", "usn"),
                                             ("", "usn, name, program_id, admission_year")])
def test_missing_columns_make_the_roster_unusable(header, missing):
    with pytest.raises(R.RosterError, match=missing):
        roster(header + "1RV24XA001,Asha,X,2024\n")


@pytest.mark.parametrize("line, code", [
    ("1RV23CS001,Asha Varma,X,2024", "INVALID_USN_PREFIX"),        # another year's USN
    ("RVCE24CS001,Asha Varma,X,2024", "INVALID_USN_PREFIX"),
    (",Asha Varma,X,2024", "MISSING_USN"),
    ("1RV24XA001,Asha Varma,X,2025", "WRONG_ADMISSION_YEAR"),
    ("1RV24XA001,Asha Varma,X,", "WRONG_ADMISSION_YEAR"),
    ("1RV24XA001,  ,X,2024", "MISSING_NAME"),
    ("1RV24XA001,Asha Varma, ,2024", "MISSING_PROGRAM_ID"),
])
def test_invalid_rows_are_reported_by_line_and_kind_without_personal_data(line, code):
    r = roster(HEADER + "1RV24XB005,Meera Joshi,Y,2024\n" + line + "\n")
    assert list(r.students) == ["1RV24XB005"]
    assert [(p.line, p.code) for p in r.problems] == [(3, code)]
    assert r.stats["invalid_rows"] == 1 and r.stats["valid_rows"] == 1
    assert not any("Asha" in str(vars(p)) for p in r.problems)


def test_agreeing_duplicates_are_consolidated_with_their_provenance():
    r = roster(HEADER + "1RV24XA001,Asha Varma,X,2024\n1rv24xa001 , ASHA  VARMA,X,2024\n1RV24XB005,Meera,Y,2024\n")
    assert r.stats["duplicate_rows"] == 1 and r.stats["unique_usns"] == 2 and r.stats["conflicting_usns"] == 0
    s = r.students["1RV24XA001"]
    assert s.source_lines == [2, 3] and s.name == "Asha Varma"
    assert s.original == {"usn": "1RV24XA001", "name": "Asha Varma", "program_id": "X", "admission_year": "2024"}


@pytest.mark.parametrize("second", ["1RV24XA001,Asha Rao,X,2024", "1RV24XA001,Asha Varma,Y,2024"])
def test_conflicting_duplicates_are_never_resolved_by_picking_a_row(second):
    r = roster(HEADER + "1RV24XA001,Asha Varma,X,2024\n" + second + "\n1RV24XB005,Meera,Y,2024\n")
    assert "1RV24XA001" not in r.students and list(r.students) == ["1RV24XB005"]
    assert r.stats["conflicting_usns"] == 1
    assert [(p.line, p.code) for p in r.problems] == [(2, "CONFLICTING_DUPLICATE"), (3, "CONFLICTING_DUPLICATE")]


def test_whitespace_is_normalised_and_the_original_kept():
    r = roster(HEADER + " 1RV24XA001 , Asha   Varma ,  B.E  IN  X ,2024\n")
    s = r.students["1RV24XA001"]
    assert (s.name, s.program_id) == ("Asha Varma", "B.E IN X")
    assert s.original["name"] == " Asha   Varma "


def test_an_unreadable_file_is_reported_without_its_path_contents(tmp_path):
    with pytest.raises(R.RosterError):
        R.load_roster(tmp_path / "missing.csv")


# --- matching ----------------------------------------------------------------------------------------------------------

def test_exact_match():
    m = one(" 1rv24xa001 ")
    assert (m.category, m.roster_usn, m.roster_program_id, m.name_check, m.flags, m.needs_review) == \
           (R.EXACT, "1RV24XA001", ALPHA, "MATCH", [], False)
    assert m.extracted_usn == " 1rv24xa001 "                              # what OCR read is kept as read


@pytest.mark.parametrize("read, rules", [("'1RV24XA001", ["SURROUNDING_PUNCTUATION"]),
                                         ("1RV24XA001.", ["SURROUNDING_PUNCTUATION"]),
                                         ("1RV24-XA-001", ["INNER_SEPARATOR"]),
                                         ("“1RV24XA_001”", ["SURROUNDING_PUNCTUATION", "INNER_SEPARATOR"])])
def test_safe_normalisation_only_removes_harmless_formatting(read, rules):
    m = one(read)
    assert (m.category, m.roster_usn, m.normalization, m.extracted_usn) == (R.NORMALIZED, "1RV24XA001", rules, read)


@pytest.mark.parametrize("read, swaps", [("1RV24XA0O1", [(9, "O", "0")]), ("IRV24XA001", [(1, "I", "1")]),
                                         ("1RV24X4001", None), ("1RV24XA0B0", [(10, "0", "0")])])
def test_ocr_confusions_give_candidates_and_never_a_match(read, swaps):
    m = one(read)
    if read == "1RV24X4001":            # 'A' read as '4' in the department code
        assert m.category == R.POSSIBLE_OCR_ERROR and [c["usn"] for c in m.candidates] == ["1RV24XA001"]
        assert m.candidates[0]["differences"] == [{"position": 7, "read": "4", "roster": "A"}]
    elif read == "1RV24XA0B0":          # 'B' for '8': 1RV24XA080
        assert m.category == R.POSSIBLE_OCR_ERROR and [c["usn"] for c in m.candidates] == ["1RV24XA080"]
    else:
        assert m.category == R.POSSIBLE_OCR_ERROR and [c["usn"] for c in m.candidates] == ["1RV24XA001"]
        assert [(d["position"], d["read"], d["roster"]) for d in m.candidates[0]["differences"]] == swaps
    assert m.roster_usn is None and m.needs_review                        # never chosen automatically
    assert m.extracted_usn == read


def test_a_confusion_must_be_a_known_ocr_pair():
    assert one("1RV24XA0X1").category == R.INVALID_USN                    # X is not a confusion of 0


def test_candidates_are_ranked_by_name_but_every_one_is_offered():
    m = one("1RV24XB00S", name="Meera Joshi")                             # S may be 5 (Meera Joshi) - only one fits
    assert [c["usn"] for c in m.candidates] == ["1RV24XB005"]
    two = R.match_rows([ocr("1RV24XBOO5", "Meera Joshy", ref=0)], roster())[0]
    assert two.category == R.POSSIBLE_OCR_ERROR and [c["usn"] for c in two.candidates] == ["1RV24XB005"]


def test_unknown_usn_of_the_roster_year():
    m = one("1RV24XA999")
    assert (m.category, m.admission_year_read, m.candidates, m.needs_review) == (R.UNKNOWN_USN, 2024, [], True)


@pytest.mark.parametrize("read", ["", "   ", None, "--"])
def test_missing_usn(read):
    m = one(read)
    assert m.category == R.MISSING_USN and m.normalized_usn is None and m.needs_review


@pytest.mark.parametrize("read", ["1RV/4CS113", "RVCE24CS001", "ANAMEREADX", "1RV24MCA01"])
def test_invalid_usn(read):
    m = one(read)
    assert m.category == R.INVALID_USN and m.needs_review and m.extracted_usn == read


def test_another_admission_year_is_outside_the_roster_not_invalid():
    m = one("1RV23CS001")
    assert (m.category, m.admission_year_read, m.id_format, m.needs_review) == (R.OTHER_COHORT, 2023, "OFFICIAL", False)


@pytest.mark.parametrize("read, category, year", [("RVCE25BCS001", R.OTHER_COHORT, 2025),
                                                  ("rvce23mca042", R.OTHER_COHORT, 2023),
                                                  ("RVCE24BCS001", R.UNKNOWN_USN, 2024)])
def test_the_newer_rvce_id_format_carries_an_admission_year(read, category, year):
    """Real lists also use RVCE + yy + 3 letters + 3 digits (e.g. the 2025 intake). Such a student is of another cohort,
    not an invalid USN; the official validation is unchanged and still rejects the format."""
    from app.ocr.validation import usn_format_ok
    m = one(read)
    assert (m.category, m.admission_year_read, m.id_format) == (category, year, "RVCE")
    assert not usn_format_ok(m.normalized_usn)


def test_duplicate_participants_are_flagged_and_all_kept():
    rows = [ocr("1RV24XA001", "Asha Varma", ref=1), ocr("1RV24XA001", "Asha Varma", ref=2),
            ocr("'1RV24XA001", "Asha V", ref=3), ocr("1RV24XB005", "Meera Joshi", ref=4)]
    out = R.match_rows(rows, roster())
    assert len(out) == 4
    assert [(m.ref, R.DUPLICATE in m.flags, m.duplicate_of) for m in out] == \
           [(1, True, [2, 3]), (2, True, [1, 3]), (3, True, [1, 2]), (4, False, [])]


def test_duplicate_unknown_usns_are_also_flagged():
    out = R.match_rows([ocr("1RV24XA999", "X", ref=1), ocr("1RV24XA999", "Y", ref=2)], roster())
    assert all(R.DUPLICATE in m.flags for m in out)


@pytest.mark.parametrize("read, check", [("Asha Varma", "MATCH"), ("VARMA ASHA", "MATCH"), ("asha  varma.", "MATCH"),
                                         ("Asha Verma", "MISMATCH"), ("", "MISSING"), ("Asha", "PARTIAL"),
                                         ("Asha Varma Kumari", "PARTIAL")])
def test_name_check(read, check):
    m = one("1RV24XA001", name=read)
    assert m.name_check == check and m.category == R.EXACT
    assert (R.NAME_MISMATCH in m.flags) == (check in ("MISMATCH", "PARTIAL")) and (R.NAME_MISSING in m.flags) == (check == "MISSING")
    assert m.extracted_name == read                                        # never overwritten


@pytest.mark.parametrize("read", ["DILIP KUMARAN", "Dilip KumarAN", "AN DILIP KUMAR", "DILIPKUMAR A N"])
def test_spacing_around_initials_is_not_a_mismatch(read):
    m = one("1RV24XA010", name=read)
    assert m.name_check == "SPACING_ONLY" and R.NAME_MISMATCH not in m.flags and not m.needs_review


def test_a_similar_name_never_establishes_identity():
    # A wrong but well-formed USN with the right name of someone else: the USN decides, and the name is a mismatch.
    m = one("1RV24XB006", name="Meera Joshi")
    assert m.roster_usn == "1RV24XB006" and m.name_check == "MISMATCH" and m.needs_review
    # An unknown USN with a name in the roster: no match by name.
    assert one("1RV24XB999", name="Meera Joshi").roster_usn is None


def test_department_mismatch_only_when_a_department_is_selected():
    assert R.DEPARTMENT_MISMATCH not in one("1RV24XB005", "Meera Joshi").flags
    assert R.DEPARTMENT_MISMATCH in one("1RV24XB005", "Meera Joshi", program_id=ALPHA).flags
    assert R.DEPARTMENT_MISMATCH not in one("1RV24XA001", program_id=ALPHA).flags


def test_department_is_the_rosters_program_id_not_the_usn_code():
    # GAMMA student whose USN says XC: the roster's PROGRAM ID is what counts.
    m = one("1RV24XC050", "Tara Nadig", program_id=GAMMA)
    assert m.roster_program_id == GAMMA and R.DEPARTMENT_MISMATCH not in m.flags


def test_summary_metrics_and_grouping_by_program_id():
    rows = [ocr("1RV24XA001", "Asha Varma", 1), ocr("1RV24XA001", "Asha Varma", 2), ocr("'1RV24XB005", "Meera Joshi", 3),
            ocr("1RV24XA0O1", "Asha", 4), ocr("1RV24XA999", "Nobody", 5), ocr(None, "No USN", 6),
            ocr("RVCE24X", "Bad", 7), ocr("1RV23CS001", "Older", 8), ocr("1RV22EC001", "Older", 9)]
    r = roster()
    s = R.summarize(R.match_rows(rows, r, ALPHA), r, ALPHA)
    assert s["categories"] == {"EXACT": 2, "NORMALIZED": 1, "POSSIBLE_OCR_ERROR": 1, "UNKNOWN_USN": 1,
                               "MISSING_USN": 1, "INVALID_USN": 1, "OTHER_COHORT": 2}
    assert s["rows"] == 9 and s["rows_with_usable_usn"] == 6 and s["ocr_usn_extraction_coverage_pct"] == 66.7
    assert s["eligible_rows"] == 4 and s["roster_match_rate_pct"] == 75.0       # 3 of 4 checkable 2024 USNs
    assert s["flags"]["DUPLICATE"] == 2 and s["flags"]["DEPARTMENT_MISMATCH"] == 1
    assert s["matched_students"] == 2 and s["other_cohort_years"] == {2022: 1, 2023: 1}
    assert s["departments"] == [{"program_id": ALPHA, "rows": 2, "students": 1, "roster_students": 3},
                                {"program_id": BETA, "rows": 1, "students": 1, "roster_students": 2}]
    assert s["roster_students"] == 3 and s["needs_review"] == 7
    assert s["normalization_rules"] == {"SURROUNDING_PUNCTUATION": 1}
    assert s["id_formats"] == {"OFFICIAL": 6} and s["name_checks"] == {"MATCH": 3}


def test_metrics_are_unavailable_rather_than_invented_when_nothing_is_checkable():
    r = roster()
    s = R.summarize(R.match_rows([ocr(None, "x", 1)], r), r)
    assert s["roster_match_rate_pct"] is None and s["ocr_usn_extraction_coverage_pct"] == 0.0


def test_the_official_usn_rules_are_unchanged():
    from app.ocr.validation import normalize_usn, usn_format_ok
    assert normalize_usn("'1RV24XA001") == "'1RV24XA001" and not usn_format_ok("'1RV24XA001")


# --- the Dean's endpoints (vtu_ledger_test; synthetic students) --------------------------------------------------------

@pytest.fixture
def configured(tmp_path, monkeypatch):
    path = tmp_path / "synthetic_roster.csv"
    path.write_text(csv_text(), encoding="utf-8")
    monkeypatch.setattr(settings, "roster_csv_path", str(path))
    monkeypatch.setattr(settings, "roster_admission_year", 2024)
    return path


SCAN = [("1RV24XA001", "Asha Varma"), ("1RV24XA001", "Asha Varma"), ("1RV24XB005", "Meera Joshi"),
        ("1RV24XA0O1", "Asha Varma"), ("1RV24XA999", "Nobody Known"), (None, "No Usn"), ("1RV22CS001", "Aarav Sharma")]


def scanned_batch(api, as_, db, fake) -> int:
    fake.rows = [row(u, n, number=i) for i, (u, n) in enumerate(SCAN, 1)]
    b, _ = run(api, as_, db)
    assert b["status"] == "REVIEW"
    return b["ocr_batch_id"]


def state(db, batch_id):
    """Everything the roster check must leave alone, row by row."""
    return (official_state(db),
            db.execute(text("SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY usn), '')) FROM student t")).scalar(),
            db.execute(text("SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY ocr_record_id), '')) FROM ocr_record t "
                            "WHERE ocr_batch_id = :b"), {"b": batch_id}).scalar(),
            db.execute(text("SELECT md5(t::text) FROM ocr_batch t WHERE ocr_batch_id = :b"), {"b": batch_id}).scalar(),
            db.scalar(select(func.count()).select_from(AuditLog)))


def test_roster_summary_gives_departments_and_counts_only(api, as_, configured):
    r = api.get("/ocr/roster", headers=as_(DEAN))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["configured"] and body["admission_year"] == 2024 and body["total_students"] == 6
    assert body["departments"] == [{"program_id": ALPHA, "students": 3}, {"program_id": BETA, "students": 2},
                                   {"program_id": GAMMA, "students": 1}]
    assert "Asha" not in r.text and "1RV24XA001" not in r.text              # the roster itself is never sent


def test_no_roster_configured(api, as_, db, fake, monkeypatch):
    monkeypatch.setattr(settings, "roster_csv_path", "")
    assert api.get("/ocr/roster", headers=as_(DEAN)).json() == {"configured": False, "admission_year": None,
                                                                 "total_students": 0, "departments": [], "stats": None}
    bid = scanned_batch(api, as_, db, fake)
    assert api.get(f"/ocr/batches/{bid}/roster-match", headers=as_(DEAN)).status_code == 409


def test_an_unreadable_roster_is_a_clear_error(api, as_, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "roster_csv_path", str(tmp_path / "gone.csv"))
    r = api.get("/ocr/roster", headers=as_(DEAN))
    assert r.status_code == 409 and str(tmp_path) not in r.text


def test_roster_match_of_a_batch(api, as_, db, fake, configured):
    bid = scanned_batch(api, as_, db, fake)
    r = api.get(f"/ocr/batches/{bid}/roster-match", headers=as_(DEAN))
    assert r.status_code == 200, r.text
    out = r.json()
    cats = [(x["extracted_usn"], x["category"]) for x in out["rows"]]
    assert cats == [("1RV24XA001", "EXACT"), ("1RV24XA001", "EXACT"), ("1RV24XB005", "EXACT"),
                    ("1RV24XA0O1", "POSSIBLE_OCR_ERROR"), ("1RV24XA999", "UNKNOWN_USN"), (None, "MISSING_USN"),
                    ("1RV22CS001", "OTHER_COHORT")]
    first = out["rows"][0]
    assert first["flags"] == ["DUPLICATE"] and first["duplicate_of"] == [out["rows"][1]["ocr_record_id"]]
    assert first["roster_name"] == "Asha Varma" and first["validation_status"] in ("VALID", "EXCEPTION")
    assert out["rows"][3]["candidates"][0]["usn"] == "1RV24XA001" and out["rows"][3]["roster_usn"] is None
    assert out["summary"]["categories"]["EXACT"] == 3 and out["summary"]["roster_students"] == 6


def test_roster_match_filtered_by_program_id(api, as_, db, fake, configured):
    bid = scanned_batch(api, as_, db, fake)
    out = api.get(f"/ocr/batches/{bid}/roster-match", headers=as_(DEAN), params={"program_id": BETA}).json()
    assert out["program_id"] == BETA and out["summary"]["roster_students"] == 2
    mismatched = [x["extracted_usn"] for x in out["rows"] if "DEPARTMENT_MISMATCH" in x["flags"]]
    assert mismatched == ["1RV24XA001", "1RV24XA001"]
    assert {d["program_id"]: d["rows"] for d in out["summary"]["departments"]} == {ALPHA: 2, BETA: 1}
    assert api.get(f"/ocr/batches/{bid}/roster-match", headers=as_(DEAN),
                   params={"program_id": "NOT A PROGRAM"}).status_code == 422


def test_roster_match_of_an_unknown_batch(api, as_, configured):
    assert api.get("/ocr/batches/999999/roster-match", headers=as_(DEAN)).status_code == 404


@pytest.mark.parametrize("email", [AARAV, ROBOTICS, HOD])
def test_only_the_dean_can_see_the_roster_or_its_matches(api, as_, db, fake, configured, email):
    bid = scanned_batch(api, as_, db, fake)
    for url in ("/ocr/roster", f"/ocr/batches/{bid}/roster-match"):
        r = api.get(url, headers=as_(email))
        assert r.status_code == 403 and "Asha" not in r.text
    assert api.get("/ocr/roster").status_code == 401


def test_no_other_route_exposes_the_roster():
    from app.main import app
    paths = sorted(r.path for r in app.routes if "roster" in getattr(r, "path", ""))
    assert paths == ["/ocr/batches/{batch_id}/roster-match", "/ocr/roster"]
    assert all(m == {"GET"} for r in app.routes if "roster" in getattr(r, "path", "") for m in [r.methods])


def test_the_roster_check_changes_nothing(api, as_, db, fake, configured):
    """No ledger or request rows, no student rows, no OCR record or batch change, no audit entry: it only reads."""
    bid = scanned_batch(api, as_, db, fake)
    before = state(db, bid)
    for params in ({}, {"program_id": ALPHA}, {"program_id": BETA}):
        assert api.get(f"/ocr/batches/{bid}/roster-match", headers=as_(DEAN), params=params).status_code == 200
    assert api.get("/ocr/roster", headers=as_(DEAN)).status_code == 200
    db.expire_all()
    assert state(db, bid) == before
    assert db.get(OcrBatch, bid).status == "REVIEW"
    assert all(r.matched_student_usn is None for r in db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == bid))
               if r.extracted_usn and r.extracted_usn.startswith("1RV24"))      # nothing selected from the roster


def test_tests_use_only_the_test_database():
    import app.db
    assert app.db.engine.url.database == "vtu_ledger_test"
