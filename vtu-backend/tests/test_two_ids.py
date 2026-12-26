"""One student, two IDs: the VTU USN and the college admission number (CLAUDE.md 18.5, 2026-12-26).

Either identifies the student at login, in search, in OCR matching and in imports; two IDs of two students are never
resolved automatically; assigning the USN later keeps everything the student has. All data is synthetic.
"""
import pytest
from sqlalchemy import func, select

from app.models import AuditLog, PointLedger, PointRequest, Student, UserAccount
from app.ocr.table import TextLine, rows_from_lines
from app.ocr.usn_policy import approved_format, usn_format_ok
from app.security import hash_password
from app.student_ids import find_student
from scripts.backfill_admission_numbers import backfill
from test_ocr import (AARAV, AARAV_USN, CLOUD, DEAN, HOD, ISHITA, KARTHIK, NEHA, PW, api, as_, event_id, fake,  # noqa: F401
                      official_state, row, run)
from test_student_import import ALPHA, approved, commit, csv, mapping, preview  # noqa: F401

NEHA_NO, FRESHER = "RVCE22BCD901", "RVCE25BCS901"


@pytest.fixture
def two_ids(db):
    """Neha has both IDs; a new student has only an admission number, and an account."""
    db.get(Student, NEHA).admission_number = NEHA_NO
    db.add(Student(usn=FRESHER, admission_number=FRESHER, name="Synthetic Fresher", email="fresher@example.invalid",
                   department_code="CS", entry_type="LATERAL", admission_year=2025, student_status="ACTIVE"))
    db.flush()
    db.add(UserAccount(email="fresher@example.invalid", password_hash=hash_password(PW), role="STUDENT",
                       account_status="ACTIVE", student_usn=FRESHER))
    db.flush()


def codes(r):
    return r["issues"]


def with_alt(r, alt):
    r.alt_id = alt
    return r


def test_both_formats_are_approved_and_know_their_year():
    assert usn_format_ok("RVCE25BCS401") and approved_format("RVCE25BCS401").admission_year("RVCE25BCS401") == 2025
    assert usn_format_ok("1RV24CS001") and not usn_format_ok("RVCE25BCS40") and not usn_format_ok("RVCE25BC5401")


# --- OCR matching: the rule table ----------------------------------------------------------------------------------

@pytest.mark.parametrize("first,second,student", [
    (NEHA, None, NEHA), (NEHA_NO, None, NEHA), (FRESHER, None, FRESHER),        # one ID, registered
    (NEHA, "RVCE22BCD999", NEHA), ("1RV22CD999", NEHA_NO, NEHA),                 # two IDs, one registered
    (NEHA, NEHA_NO, NEHA), (NEHA_NO, NEHA, NEHA),                                # two IDs, the same student
])
def test_whichever_id_is_registered_identifies_the_student(api, as_, db, fake, two_ids, first, second, student):
    name = "Synthetic Fresher" if student == FRESHER else "Neha Patil"
    fake.rows = [with_alt(row(first, name), second)]
    _, (r,) = run(api, as_, db)
    assert (r["matched_student_usn"], r["validation_status"], r["issues"]) == (student, "VALID", [])
    assert r["extracted_usn"] == first and r["raw_extraction"].get("alt_id") == second       # as read


def test_two_ids_of_two_students_are_left_to_the_dean(api, as_, db, fake, two_ids):
    fake.rows = [with_alt(row(ISHITA, "Ishita Rao"), NEHA_NO)]
    _, (r,) = run(api, as_, db)
    assert r["matched_student_usn"] is None and codes(r) == ["CONFLICTING_IDS"] and r["confirm_mode"] == "BLOCKED"
    r = api.patch(f"/ocr/records/{r['ocr_record_id']}", headers=as_(DEAN), json={"matched_student_usn": ISHITA}).json()
    assert r["matched_student_usn"] == ISHITA and codes(r) == ["SELECTED_STUDENT_DIFFERS"]            # stays visible


def test_unregistered_and_low_confidence_ids_are_not_matched(api, as_, db, fake, two_ids):
    fake.rows = [with_alt(row("1RV22CD999", "Nobody"), "RVCE22BCD999"), row(NEHA_NO, "Neha Patil", confidence=0.6)]
    _, (unknown, low) = run(api, as_, db)
    assert unknown["matched_student_usn"] is None and codes(unknown) == ["UNKNOWN_USN"]
    assert low["matched_student_usn"] is None and "UNMATCHED_LOW_CONFIDENCE" in codes(low)


def test_one_person_listed_under_each_id_is_a_duplicate(api, as_, db, fake, two_ids):
    fake.rows = [row(NEHA, "Neha Patil"), row(NEHA_NO, "Neha Patil")]
    _, recs = run(api, as_, db)
    assert all("DUPLICATE_ROW" in codes(r) for r in recs)


def test_the_dean_may_select_by_admission_number(api, as_, db, fake, two_ids):
    fake.rows = [row("1RV22CD999", "Neha Patil")]
    _, (r,) = run(api, as_, db)
    r = api.patch(f"/ocr/records/{r['ocr_record_id']}", headers=as_(DEAN), json={"matched_student_usn": NEHA_NO.lower()}).json()
    assert r["matched_student_usn"] == NEHA


# --- suggestions ----------------------------------------------------------------------------------------------------

def test_misread_ids_get_suggestions_but_no_match(api, as_, db, fake, two_ids):
    fake.rows = [row("1RV22CD0E3", "X"), row("1RV22CDO33", "Neha Patil"), row("RVCE22BCD9O1", "Neha Patil")]
    _, (none, usn, number) = run(api, as_, db)
    assert none["suggested_students"] == []
    for r in (usn, number):
        assert r["matched_student_usn"] is None and r["validation_status"] == "EXCEPTION"
        assert [s["usn"] for s in r["suggested_students"]] == [NEHA]


# --- the list's columns ---------------------------------------------------------------------------------------------

def table(head, *rows):
    xs = [60, 140, 520, 760, 1000]
    return [TextLine(1, str(t), 0.99, (xs[i], 100 + 40 * y, xs[i] + 10 * len(str(t)), 124 + 40 * y))
            for y, cells in enumerate([head, *rows]) for i, t in enumerate(cells) if t is not None]


def test_a_list_with_only_an_admission_number_column():
    for heading in ("SIN", "Admission No", "Admission Number", "USN / Admission No"):
        ex = rows_from_lines(table(["Sl No", "Name", heading, "Points"],
                                   *[[i, f"Person {c}", f"RVCE25BCS40{i}", 10] for i, c in enumerate("ABCD", 1)]), 1)
        assert [(r.usn, r.alt_id) for r in ex.rows] == [(f"RVCE25BCS40{i}", None) for i in range(1, 5)], heading


def test_a_list_with_both_columns_keeps_both_ids():
    ex = rows_from_lines(table(["Sl No", "Name", "USN", "SIN", "Points"],
                               [1, "Person A", "1RV24CS001", "RVCE24BCS101", 10],
                               [2, "Person B", "1RV24CS002", "RVCE24BCS102", 10],
                               [3, "Person C", "1RV24CS003", "RVCE24BCS103", 10],
                               [4, "Person D", None, "RVCE24BCS104", 10]), 1)
    assert [(r.usn, r.alt_id, r.points) for r in ex.rows] == [
        ("1RV24CS001", "RVCE24BCS101", "10"), ("1RV24CS002", "RVCE24BCS102", "10"),
        ("1RV24CS003", "RVCE24BCS103", "10"), ("RVCE24BCS104", None, "10")]
    assert not any(r.structure_issue for r in ex.rows)


def test_two_ids_in_one_cell_are_separated():
    rows = [[i, f"Person {c}", u, 10] for i, (c, u) in enumerate(
        [("A", "1RV24CS001"), ("B", "1RV24CS002"), ("C", "1RV24CS003"), ("D", "RVCE24BCS104/1RV24CS004")], 1)]
    assert [(r.usn, r.alt_id) for r in rows_from_lines(table(["Sl No", "Name", "USN", "Points"], *rows), 1).rows][-1] == \
        ("RVCE24BCS104", "1RV24CS004")                                                       # by column position
    r = rows_from_lines(table(["Sl No", "Name", "USN", "Points"], rows[3]), 1).rows[0]       # too few rows: by tokens
    assert (r.usn, r.alt_id, r.name, r.points) == ("RVCE24BCS104", "1RV24CS004", "Person D", "10")


# --- login, search, assignment ----------------------------------------------------------------------------------------

def login(api, who):
    return api.post("/auth/login", json={"email": who, "password": PW})


def test_sign_in_with_either_id(api, db, two_ids):
    for who in (NEHA, NEHA_NO, NEHA_NO.lower(), FRESHER):
        assert login(api, who).status_code == 200, who
    assert login(api, "RVCE22BCD999").status_code == 401


def test_search_profile_and_year_filter(api, as_, two_ids):
    get = lambda path, who=DEAN: api.get(path, headers=as_(who))
    assert [s["usn"] for s in get(f"/students?q={NEHA_NO}").json()] == [NEHA]
    assert get(f"/students/{NEHA_NO}").json()["usn"] == NEHA
    assert [s["usn"] for s in get("/students?admission_year=2025").json()] == [FRESHER]
    assert get(f"/students/{NEHA_NO}", HOD).status_code == 404                                 # other department


def test_assigning_the_usn_keeps_everything(api, as_, db, two_ids):
    fresher = {"Authorization": f"Bearer {login(api, FRESHER).json()['access_token']}"}
    r = api.post("/requests", headers=fresher, json={"event_id": event_id(db, CLOUD), "request_type": "NEW_ACTIVITY",
                                                     "claimed_points": 5, "reason": "Took part"})
    assert r.status_code == 201, r.text
    db.add(PointLedger(usn=FRESHER, event_id=event_id(db, "RoboWars 2026"), points_awarded=10, award_date=func.current_date(),
                       source_type="INDIVIDUAL_CLAIM", source_request_id=r.json()["request_id"], approved_by=DEAN,
                       approved_at=func.now(), status="ACTIVE"))
    db.flush()
    out = api.post(f"/students/{FRESHER}/assign-usn", headers=as_(DEAN), json={"new_usn": "1rv25cs901"})
    assert out.status_code == 200, out.text
    out = out.json()
    assert (out["usn"], out["admission_number"], out["earned_points"]) == ("1RV25CS901", FRESHER, "10.00")
    assert db.scalar(select(PointRequest.usn).where(PointRequest.request_id == r.json()["request_id"])) == "1RV25CS901"
    assert login(api, FRESHER).status_code == login(api, "1RV25CS901").status_code == 200
    entry = db.scalars(select(AuditLog).where(AuditLog.action == "STUDENT_USN_ASSIGNED")).one()
    assert entry.user_email == DEAN and entry.old_values["usn"] == FRESHER and entry.new_values["usn"] == "1RV25CS901"
    again = api.post("/students/1RV25CS901/assign-usn", headers=as_(DEAN), json={"new_usn": "1RV25CS902"})
    assert again.status_code == 409


@pytest.mark.parametrize("who,student,new,status", [
    (HOD, FRESHER, "1RV25CS901", 403), (AARAV, FRESHER, "1RV25CS901", 403), (DEAN, "RVCE25BCS999", "1RV25CS901", 404),
    (DEAN, FRESHER, "RVCE25BCS902", 422), (DEAN, FRESHER, "nonsense", 422), (DEAN, FRESHER, AARAV_USN, 409),
    (DEAN, NEHA, "1RV22CD034", 409)])
def test_assignment_is_refused(api, as_, db, two_ids, who, student, new, status):
    assert api.post(f"/students/{student}/assign-usn", headers=as_(who), json={"new_usn": new}).status_code == status
    assert db.get(Student, FRESHER) is not None


# --- import and backfill ------------------------------------------------------------------------------------------------

HEAD = "usn,admission_number,name,program_id,admission_year,email,entry_type,student_status"


def test_import_with_only_an_admission_number(api, as_, db, approved):
    data = csv(f",RVCE25BXQ401,New Person,{ALPHA},2025,n1@students.invalid,LATERAL,ACTIVE",
               f"1RV24XQ002,RVCE24BXQ002,Both Ids,{ALPHA},2024,n2@students.invalid,REGULAR,ACTIVE", header=HEAD)
    p = preview(api, as_, data).json()
    assert p["counts"]["ready"] == 2 and not any(r["warnings"] and r["line"] == 3 for r in p["rows"])
    assert commit(api, as_, data).status_code == 200
    new, both = find_student(db, "RVCE25BXQ401"), find_student(db, "RVCE24BXQ002")
    assert (new.usn, new.admission_number, new.entry_type) == ("RVCE25BXQ401", "RVCE25BXQ401", "LATERAL")
    assert both.usn == "1RV24XQ002"
    # The same person arriving later under the USN is recognised, not added twice.
    later = csv(f"1RV25XQ401,RVCE25BXQ401,New Person,{ALPHA},2025,n1@students.invalid,LATERAL,ACTIVE", header=HEAD)
    r = preview(api, as_, later).json()["rows"][0]
    assert r["action"] == "EXISTING_DIFFERENT" and "USN" in r["differences"]


def test_import_refuses_bad_or_shared_admission_numbers(api, as_, approved):
    p = preview(api, as_, csv(
        f"1RV24XQ001,NOPE,A,{ALPHA},2024,a@x.invalid,REGULAR,ACTIVE", f",,B,{ALPHA},2024,b@x.invalid,REGULAR,ACTIVE",
        f"1RV24XQ003,RVCE24BXQ003,C,{ALPHA},2024,c@x.invalid,REGULAR,ACTIVE",
        f"1RV24XQ004,RVCE24BXQ003,D,{ALPHA},2024,d@x.invalid,REGULAR,ACTIVE", header=HEAD)).json()
    assert [r["action"] for r in p["rows"]] == ["INVALID", "INVALID", "CONFLICT", "CONFLICT"]


def test_backfill_fills_only_empty_unambiguous_numbers(db, two_ids):
    data = (f"usn,admission_number\n{ISHITA},RVCE22BEC901\n{NEHA},RVCE22BCD902\n{KARTHIK},{NEHA_NO}\n"
            f"1RV22CS998,RVCE22BCS998\n{AARAV_USN},bad\n").encode()
    c = backfill(db, data)
    assert {k: v for k, v in c.items() if v} == {"filled": 1, "different_number_kept": 1, "number_in_use": 1,
                                                 "not_registered": 1, "invalid_format": 1}
    assert db.get(Student, NEHA).admission_number == NEHA_NO
    assert backfill(db, data)["filled"] == 0                                                    # repeatable
