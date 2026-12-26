"""OCR and the student registry: a USN matches only a registered `student` row, the reason for every exception is
reported separately, and the USN syntax policy is isolated (app/ocr/usn_policy.py).

All students are SYNTHETIC (department codes XA/XB are not RVCE programmes). They are added directly to the test
database, rolled back after each test.
"""
import pytest

from app.models import Student, UserAccount
from app.ocr import usn_policy
from app.ocr.validation import REASON_GROUPS, issue_codes, issue_details, normalize_usn, reason_groups
from test_ocr import CLOUD, DEAN, HOD, NEHA, api, as_, by_usn, fake, official_state, row, run  # noqa: F401

NEW = "1RV24XA101"


def register(db, usn=NEW, name="Synthetic Learner", department="CS"):
    db.add(Student(usn=usn, name=name, email=f"{usn.lower()}@example.invalid", department_code=department,
                   entry_type="REGULAR", admission_year=2024, current_semester=3, student_status="ACTIVE"))
    db.flush()


# --- registry matching ---------------------------------------------------------------------------------------------

def test_an_unregistered_well_formed_usn_is_not_a_registered_student(api, as_, db, fake):
    fake.rows = [row(NEW, "Synthetic Learner", number=1)]
    _, recs = run(api, as_, db)
    r = recs[0]
    assert r["validation_status"] == "EXCEPTION" and r["issues"] == ["UNKNOWN_USN"]
    assert r["matched_student_usn"] is None and r["matched_student_department"] is None
    assert r["issue_details"] == [{"code": "UNKNOWN_USN", "message": f"Unknown USN: {NEW} is not a registered student"}]


def test_once_registered_the_same_usn_is_matched_with_its_department(api, as_, db, fake):
    register(db)
    fake.rows = [row(NEW, "Synthetic Learner", number=1)]
    before = official_state(db)
    _, recs = run(api, as_, db)
    r = recs[0]
    assert r["validation_status"] == "VALID" and r["issues"] == [] and r["issue_details"] == []
    assert (r["matched_student_usn"], r["matched_student_name"]) == (NEW, "Synthetic Learner")
    assert (r["matched_student_department"], r["matched_student_department_name"]) == \
           ("CS", "Computer Science and Engineering")
    assert official_state(db) == before                         # matched, not awarded: no ledger row, no confirmation


def test_a_registered_student_still_gets_the_name_check(api, as_, db, fake):
    register(db)
    fake.rows = [row(NEW, "Someone Else", number=1)]
    r = run(api, as_, db)[1][0]
    assert r["matched_student_usn"] == NEW and r["issues"] == ["NAME_MISMATCH"]
    assert r["issue_details"][0]["message"].startswith("Name mismatch: the list says 'Someone Else'")


def test_registering_a_student_creates_no_login_account(db):
    register(db)
    assert db.query(UserAccount).filter(UserAccount.student_usn == NEW).count() == 0


def test_a_registered_student_follows_hod_department_isolation(api, as_, db):
    register(db, department="CS")
    assert api.get(f"/students/{NEW}", headers=as_(HOD)).status_code == 200                 # CS HOD
    assert api.get(f"/students/{NEW}", headers=as_("hod.ece@vtu.edu.in")).status_code == 404
    assert NEW not in [s["usn"] for s in api.get("/students", headers=as_("hod.ece@vtu.edu.in")).json()]
    assert NEW in [s["usn"] for s in api.get("/students", headers=as_(DEAN)).json()]


# --- every reason separately -----------------------------------------------------------------------------------------

def test_each_exception_reason_is_reported_with_its_own_sentence(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil", "", number=1, confidence=0.5), row("IRV22CS001", "Bad Read", "x", number=2),
                 row(None, "No Usn", number=3), row(NEHA, "Neha Patil", number=4)]
    recs = run(api, as_, db)[1]
    first = next(r for r in recs if r["row_number"] == 1)
    assert [d["code"] for d in first["issue_details"]] == ["UNMATCHED_LOW_CONFIDENCE", "MISSING_POINTS", "LOW_CONFIDENCE",
                                                           "DUPLICATE_ROW"]
    bad = by_usn(recs, "IRV22CS001")
    assert [d["code"] for d in bad["issue_details"]] == ["INVALID_USN", "INVALID_POINTS"]
    # the continuation "; select the student if you can identify them" stays with its own sentence
    assert bad["issue_details"][0]["message"].endswith("select the student if you can identify them")
    assert next(r for r in recs if r["row_number"] == 3)["issues"] == ["MISSING_USN"]
    # per batch, each record counts once per reason group (low confidence is one group, not two)
    reasons = api.get(f"/ocr/batches/{first['ocr_batch_id']}", headers=as_(DEAN)).json()["reason_counts"]
    assert reasons == {"NOT_REGISTERED": 0, "NOT_MATCHED_YET": 0, "INVALID_USN": 1, "MISSING_USN": 1, "LOW_CONFIDENCE": 1,
                       "NAME_MISMATCH": 0, "INVALID_POINTS": 1, "MISSING_POINTS": 1, "DUPLICATE": 2, "OTHER": 0}


@pytest.mark.parametrize("message, expected", [
    (None, []),
    ("Unknown USN: X is not a registered student", [("UNKNOWN_USN", "Unknown USN: X is not a registered student")]),
    ("Missing USN; select the student if you can identify them; Low OCR confidence (0.50, below 0.90)",
     [("MISSING_USN", "Missing USN; select the student if you can identify them"),
      ("LOW_CONFIDENCE", "Low OCR confidence (0.50, below 0.90)")]),
    ("Some older text", [("OTHER", "Some older text")]),
])
def test_issue_details_split_and_rejoin(message, expected):
    assert [(d["code"], d["message"]) for d in issue_details(message)] == expected
    assert issue_codes(message) == list(dict.fromkeys(c for c, _ in expected))


# --- the USN syntax policy -------------------------------------------------------------------------------------------

def test_only_approved_formats_are_accepted_by_validation():
    assert [f.name for f in usn_policy.APPROVED_FORMATS] == ["OFFICIAL_1RV", "RVCE_ID"]
    assert usn_policy.usn_format_ok("1RV24XA101")
    assert usn_policy.usn_format_ok("RVCE25ABC067") and not usn_policy.usn_format_ok("RVCE25AB067")
    assert usn_policy.known_format("RVCE25ABC067") is usn_policy.RVCE_ID
    assert usn_policy.RVCE_ID.admission_year("RVCE25ABC067") == 2025
    assert usn_policy.OFFICIAL_1RV.admission_year("1RV24XA101") == 2024


def test_an_unregistered_admission_number_is_unknown_not_invalid(api, as_, db, fake):
    fake.rows = [row("RVCE25ABC067", "Nobody Registered", number=1)]
    r = run(api, as_, db)[1][0]
    assert r["issues"] == ["UNKNOWN_USN"] and r["matched_student_usn"] is None


def test_the_policy_is_the_only_place_that_decides_formats(monkeypatch):
    """Validation reads APPROVED_FORMATS; nothing else in the OCR code knows a format."""
    from app.ocr import validation
    monkeypatch.setattr(usn_policy, "APPROVED_FORMATS", (usn_policy.OFFICIAL_1RV,))
    assert not validation.usn_format_ok(normalize_usn(" rvce25abc067 "))


def test_every_issue_code_belongs_to_one_reason_group():
    from app.ocr.validation import ISSUE_PREFIXES
    grouped = [c for _, codes in REASON_GROUPS for c in codes]
    assert len(grouped) == len(set(grouped))
    assert reason_groups(["UNKNOWN_USN"]) == ["NOT_REGISTERED"]
    assert reason_groups(["LOW_CONFIDENCE", "UNMATCHED_LOW_CONFIDENCE"]) == ["LOW_CONFIDENCE"]
    assert reason_groups(["EVENT_MISMATCH", "STUDENT_NOT_ACTIVE", "OTHER"]) == ["OTHER"]
    assert {c for _, c in ISSUE_PREFIXES} >= set(grouped)
