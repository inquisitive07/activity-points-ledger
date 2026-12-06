"""Dean-only bulk student import (app/services/student_import.py, /students/import/preview and /commit).

Every student, programme and department here is SYNTHETIC: USNs use the department letters XQ/XR (not RVCE
programmes), names are invented, emails end in .invalid, and programme names are ALPHA/BETA/... The mapping proposals
are a temporary file written by the fixture, and approvals go through the API as the Dean. The real roster is never
read. All writes are rolled back after each test.
"""
import json
from datetime import date

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models import AuditLog, Department, Student, UserAccount
from app.services import student_import as svc
from test_ocr import DEAN, HOD, ROBOTICS, AARAV, api, as_, fake, official_state, row, run  # noqa: F401

HEADER = "usn,name,program_id,admission_year,email,entry_type,student_status,current_semester"
ALPHA, BETA, GAMMA, DELTA = ("B.E IN ALPHA ENGINEERING", "B.E IN BETA ENGINEERING", "B.E IN GAMMA ENGINEERING",
                             "B.E IN DELTA ENGINEERING")
ALPHA_VARIANT = "AL- Alpha Engineering"            # like 'ME- Mechanical Engineering': a different PROGRAM ID
GAMMA_DEPT = ("XQ", "Synthetic Quantum Engineering")


def line(n, program=ALPHA, name=None, email=None, year="2024", entry="REGULAR", status="ACTIVE", sem="3", usn=None,
         letters="XQ"):
    usn = usn if usn is not None else f"1RV24{letters}{n:03d}"
    name = name if name is not None else f"Synthetic Person {letters}{n}"
    email = email if email is not None else f"person.{letters.lower()}{n}@example.invalid"
    return f"{usn},{name},{program},{year},{email},{entry},{status},{sem}"


def csv(*lines, header=HEADER) -> bytes:
    return ("\n".join([header, *lines]) + "\n").encode()


PROPOSALS = [
    {"program_id": ALPHA, "department_code": "CS", "new_department": False},
    {"program_id": BETA, "department_code": "EC", "new_department": False},
    {"program_id": GAMMA, "department_code": GAMMA_DEPT[0], "department_name": GAMMA_DEPT[1], "new_department": True},
    {"program_id": ALPHA_VARIANT, "department_code": None, "new_department": False},
]


@pytest.fixture
def mapping(tmp_path, monkeypatch):
    path = tmp_path / "programs.json"
    path.write_text(json.dumps({"programs": PROPOSALS}))
    monkeypatch.setattr(settings, "student_import_mapping_path", str(path))
    return path


def approve(api, as_, *programs):
    listing = {p["program_id"]: p for p in api.get("/students/import/mappings", headers=as_(DEAN)).json()["programs"]}
    for program in programs:
        r = api.post("/students/import/mappings/approve", headers=as_(DEAN),
                     json={"program_id": program, "proposal_digest": listing[program]["proposal_digest"]})
        assert r.status_code == 200, r.text


@pytest.fixture
def approved(api, as_, mapping):
    """ALPHA (existing CS) and GAMMA (new XQ) approved; BETA left unverified; the variant cannot be approved."""
    approve(api, as_, ALPHA, GAMMA)


def preview(api, as_, data, who=DEAN):
    return api.post("/students/import/preview", headers=as_(who), files={"file": ("students.csv", data, "text/csv")})


def commit(api, as_, data, p=None, who=DEAN, acknowledge=False, sha=None, digest=None):
    p = p if p is not None else preview(api, as_, data).json()
    return api.post("/students/import/commit", headers=as_(who), files={"file": ("students.csv", data, "text/csv")},
                    data={"file_sha256": sha or p["file_sha256"], "preview_digest": digest or p["preview_digest"],
                          "acknowledge_excluded": "true" if acknowledge else "false"})


def counts(db):
    return tuple(db.scalar(select(func.count()).select_from(t)) for t in (Student, Department, AuditLog, UserAccount))


def actions(body):
    return {r["line"]: r["action"] for r in body["rows"]}


def codes(body, line_no):
    return [p["code"] for p in next(r for r in body["rows"] if r["line"] == line_no)["problems"]]


# --- the file --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("data, message", [
    (b"", "empty"),
    (csv(), "no student rows"),
    (csv(line(1), header="usn,name,program_id,admission_year"), "email, entry_type, student_status"),
    ("usn,name\n1RV24XQ001,Caf\xe9\n".encode("latin-1"), "UTF-8"),
    (csv(line(1) + ",extra"), "more values than there are columns"),
    (csv(line(1), header=HEADER + ",email"), "more than once"),
    (b"usn,name\x00", "not a text CSV"),
])
def test_unusable_files_are_refused(api, as_, approved, data, message):
    r = preview(api, as_, data)
    assert r.status_code == 422 and message in r.json()["detail"], r.text


def test_the_original_four_roster_columns_are_refused(api, as_, approved):
    """The 2024 roster CSV has only usn,name,program_id,admission_year: email, entry type and status are not invented."""
    r = preview(api, as_, f"usn,name,program_id,admission_year\n1RV24XQ001,Synthetic Person,{ALPHA},2024\n".encode())
    assert r.status_code == 422 and "email" in r.json()["detail"]


def test_a_file_over_the_upload_limit_is_refused(api, as_, approved, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_bytes", 100)
    assert preview(api, as_, csv(line(1), line(2), line(3))).status_code == 413


def test_a_large_file_is_previewed_and_imported_in_one_transaction(api, as_, db, approved):
    data = csv(*[line(n, letters=letters) for letters in ("XQ", "XR") for n in range(1, 800)])
    p = preview(api, as_, data).json()
    assert p["counts"]["total_rows"] == 1598 and p["counts"]["ready"] == 1598
    r = commit(api, as_, data, p)
    assert r.status_code == 200, r.text
    assert r.json()["students_created"] == 1598
    assert db.scalar(select(func.count()).select_from(Student).where(Student.usn.like("1RV24X_%"))) == 1598


# --- preview -------------------------------------------------------------------------------------------------------

def test_preview_reports_and_writes_nothing(api, as_, db, approved):
    before = counts(db)
    r = preview(api, as_, csv(line(1), line(2), line(3, program=GAMMA)))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["counts"]["NEW"] == body["counts"]["ready"] == 3 and body["counts"]["total_rows"] == 3
    assert body["departments_to_create"] == [{"department_code": "XQ", "department_name": GAMMA_DEPT[1]}]
    assert {p["program_id"]: (p["status"], p["department_exists"], p["creates_department"]) for p in body["programs"]} \
        == {ALPHA: ("VERIFIED", True, False), GAMMA: ("VERIFIED", False, True)}
    assert len(body["file_sha256"]) == 64 and len(body["preview_digest"]) == 64
    assert counts(db) == before
    again = preview(api, as_, csv(line(1), line(2), line(3, program=GAMMA))).json()
    assert again["preview_digest"] == body["preview_digest"]                     # deterministic


def test_invalid_values_are_reported_per_row(api, as_, approved):
    future = str(date.today().year + 1)
    body = preview(api, as_, csv(
        line(1, usn="RVCE24XQR001"),            # 2: proposed format, not approved
        line(2, usn="1RV24XQ0O2"),              # 3: letter O
        line(3, usn=""),                        # 4
        line(4, email=""),                      # 5
        line(5, email="not-an-email"),          # 6
        line(6, entry=""),                      # 7
        line(7, entry="DIRECT"),                # 8
        line(8, status=""),                     # 9
        line(9, status="ENROLLED"),             # 10
        line(10, sem="9"),                      # 11
        line(11, sem="0"),                      # 12
        line(12, year="24"),                    # 13
        line(13, year=future),                  # 14
        line(14, year=""),                      # 15
        line(15, name=""),                      # 16
        line(16, program=""),                   # 17
        line(17, sem=""),                       # 18: semester is optional
    )).json()
    expected = {2: "INVALID_USN", 3: "INVALID_USN", 4: "MISSING_USN", 5: "MISSING_EMAIL", 6: "INVALID_EMAIL",
                7: "MISSING_ENTRY_TYPE", 8: "INVALID_ENTRY_TYPE", 9: "MISSING_STUDENT_STATUS",
                10: "INVALID_STUDENT_STATUS", 11: "INVALID_SEMESTER", 12: "INVALID_SEMESTER",
                13: "INVALID_ADMISSION_YEAR", 14: "INVALID_ADMISSION_YEAR", 15: "MISSING_ADMISSION_YEAR",
                16: "MISSING_NAME", 17: "MISSING_PROGRAM_ID"}
    for line_no, code in expected.items():
        assert actions(body)[line_no] == "INVALID" and code in codes(body, line_no), (line_no, codes(body, line_no))
    assert actions(body)[18] == "NEW"
    assert body["counts"]["INVALID"] == 16 and body["counts"]["rejected"] == 16


def test_a_usn_year_that_differs_from_the_admission_year_is_shown(api, as_, approved):
    body = preview(api, as_, csv(line(1, year="2023"))).json()
    r = body["rows"][0]
    assert r["action"] == "NEW" and [w["code"] for w in r["warnings"]] == ["USN_YEAR_DIFFERS"]
    assert body["counts"]["rows_with_warnings"] == 1


def test_duplicate_rows_collapse_and_conflicting_rows_are_all_held(api, as_, approved):
    body = preview(api, as_, csv(line(1), line(1), line(2), line(2, name="Different Person"))).json()
    assert actions(body) == {2: "NEW", 3: "DUPLICATE", 4: "CONFLICT", 5: "CONFLICT"}
    assert "CONFLICTING_ROWS" in codes(body, 4)


def test_unmapped_and_unverified_programmes_are_not_imported(api, as_, approved):
    body = preview(api, as_, csv(line(1, program=BETA), line(2, program=DELTA), line(3, program=ALPHA_VARIANT),
                                 line(4, program="b.e  in   alpha engineering"))).json()
    status = {p["program_id"]: p["status"] for p in body["programs"]}
    assert status[BETA] == "UNVERIFIED" and status[DELTA] == "NOT_IN_MAPPING" and status[ALPHA_VARIANT] == "NO_DEPARTMENT"
    assert [actions(body)[n] for n in (2, 3, 4)] == ["UNVERIFIED", "UNMAPPED", "UNMAPPED"]
    assert codes(body, 2) == ["UNVERIFIED_MAPPING"] and codes(body, 3) == ["UNMAPPED_PROGRAM_ID"]
    assert actions(body)[5] == "NEW"                     # whitespace and case only: still ALPHA
    assert (body["counts"]["unverified_programs"], body["counts"]["unmapped_programs"]) == (1, 2)


def test_a_variant_programme_is_never_merged_with_the_main_one(api, as_, approved):
    body = preview(api, as_, csv(line(1), line(2, program=ALPHA_VARIANT))).json()
    rows = {r["line"]: r for r in body["rows"]}
    assert rows[2]["department_code"] == "CS" and rows[3]["department_code"] is None
    assert len(body["programs"]) == 2


def test_an_unapproved_new_department_is_never_created(api, as_, db, mapping):
    approve(api, as_, ALPHA)                                             # GAMMA (new XQ) stays unverified
    data = csv(line(1), line(2, program=GAMMA))
    p = preview(api, as_, data).json()
    assert p["departments_to_create"] == [] and actions(p)[3] == "UNVERIFIED"
    assert commit(api, as_, data, p, acknowledge=True).json()["departments_created"] == []
    assert db.get(Department, "XQ") is None and db.get(Student, "1RV24XQ002") is None


def test_existing_students_are_reported_and_never_overwritten(api, as_, db, approved):
    db.add(Student(usn="1RV24XQ001", name="Synthetic Person XQ1", email="person.xq1@example.invalid",
                   department_code="CS", entry_type="REGULAR", admission_year=2024, current_semester=3,
                   student_status="ACTIVE"))
    db.add(Student(usn="1RV24XQ002", name="Old Name", email="old2@example.invalid", department_code="CS",
                   entry_type="REGULAR", admission_year=2024, current_semester=5, student_status="GRADUATED"))
    db.commit()             # as registered data would be: a refused commit below rolls back only its own savepoint
    data = csv(line(1), line(2), line(3))
    body = preview(api, as_, data).json()
    assert actions(body) == {2: "EXISTING_SAME", 3: "EXISTING_DIFFERENT", 4: "NEW"}
    assert set(next(r for r in body["rows"] if r["line"] == 3)["differences"]) == \
           {"name", "email", "student_status", "current_semester"}
    assert commit(api, as_, data, body).status_code == 409                # the difference must be acknowledged
    out = commit(api, as_, data, body, acknowledge=True).json()
    assert (out["students_created"], out["existing_skipped"]) == (1, 2)
    db.expire_all()
    s = db.get(Student, "1RV24XQ002")
    assert (s.name, s.email, s.student_status, s.current_semester) == ("Old Name", "old2@example.invalid", "GRADUATED", 5)


def test_an_email_already_used_is_refused_case_insensitively(api, as_, db, approved):
    db.add(Student(usn="1RV24XR001", name="Holder", email="Taken@Example.invalid", department_code="CS",
                   entry_type="REGULAR", admission_year=2024, student_status="ACTIVE"))
    db.flush()
    body = preview(api, as_, csv(line(1, email="taken@example.INVALID"), line(2, email="shared@example.invalid"),
                                 line(3, email="Shared@example.invalid"))).json()
    assert actions(body) == {2: "EMAIL_IN_USE", 3: "EMAIL_IN_USE", 4: "EMAIL_IN_USE"}


# --- commit ----------------------------------------------------------------------------------------------------------

def test_commit_imports_creates_approved_departments_and_audits_counts_only(api, as_, db, approved):
    before = official_state(db)
    users_before = db.scalar(select(func.count()).select_from(UserAccount))
    data = csv(line(1), line(2, program=GAMMA, sem=""), line(3, program=BETA), line(4, usn="bad"))
    p = preview(api, as_, data).json()
    r = commit(api, as_, data, p, acknowledge=True)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["students_created"], out["rows_rejected"], out["departments_created"]) == (2, 2, ["XQ"])
    assert out["students_created_by_department"] == {"CS": 1, "XQ": 1}
    s = db.get(Student, "1RV24XQ002")
    assert (s.department_code, s.entry_type, s.student_status, s.current_semester, s.email) == \
           ("XQ", "REGULAR", "ACTIVE", None, "person.xq2@example.invalid")
    assert db.get(Department, "XQ").department_name == GAMMA_DEPT[1]
    assert db.get(Student, "1RV24XQ003") is None                                    # unverified programme
    entry = db.get(AuditLog, out["import_id"])
    assert (entry.action, entry.user_email, entry.entity_type) == ("STUDENTS_IMPORTED", DEAN, "student")
    assert entry.new_values["file_sha256"] == out["file_sha256"] and entry.new_values["counts"]["NEW"] == 2
    dumped = json.dumps(entry.new_values)
    assert "1RV24XQ" not in dumped and "Synthetic Person" not in dumped and "example.invalid" not in dumped
    assert db.scalar(select(func.count()).select_from(UserAccount)) == users_before   # no login accounts
    assert official_state(db) == before                                              # no ledger or request change


def test_rows_left_out_must_be_acknowledged(api, as_, db, approved):
    data = csv(line(1), line(2, email=""))
    p = preview(api, as_, data).json()
    r = commit(api, as_, data, p)
    assert r.status_code == 409 and "acknowledge" in r.json()["detail"]
    assert db.get(Student, "1RV24XQ001") is None
    assert commit(api, as_, data, p, acknowledge=True).json()["students_created"] == 1


def test_importing_the_same_file_again_creates_nothing(api, as_, db, approved):
    data = csv(line(1), line(2, program=GAMMA))
    assert commit(api, as_, data).json()["students_created"] == 2
    again = preview(api, as_, data).json()
    assert again["counts"]["NEW"] == 0 and again["counts"]["EXISTING_SAME"] == 2
    before = counts(db)
    r = commit(api, as_, data, again)
    assert r.status_code == 409 and "Nothing to import" in r.json()["detail"]
    assert counts(db) == before


def test_a_repeated_confirmation_of_the_same_preview_is_refused(api, as_, db, approved):
    data = csv(line(1))
    p = preview(api, as_, data).json()
    assert commit(api, as_, data, p).status_code == 200
    r = commit(api, as_, data, p)                                       # double click / retry
    assert r.status_code == 409 and "out of date" in r.json()["detail"]
    assert db.scalar(select(func.count()).select_from(Student).where(Student.usn == "1RV24XQ001")) == 1


def test_commit_requires_the_previewed_file_and_outcome(api, as_, db, approved):
    as_(DEAN)                                            # log in first: login writes its own audit entry
    before = counts(db)
    p = preview(api, as_, csv(line(1))).json()
    r = commit(api, as_, csv(line(1), line(2)), p)
    assert r.status_code == 409 and "not the one that was previewed" in r.json()["detail"]
    assert commit(api, as_, csv(line(1)), p, digest="0" * 64).status_code == 409
    assert counts(db) == before


def test_a_mapping_change_after_preview_makes_the_preview_out_of_date(api, as_, db, approved):
    data = csv(line(1), line(2, program=BETA))
    p = preview(api, as_, data).json()
    approve(api, as_, BETA)                                              # BETA rows would now be imported too
    r = commit(api, as_, data, p, acknowledge=True)
    assert r.status_code == 409 and "out of date" in r.json()["detail"]
    assert db.get(Student, "1RV24XQ001") is None


def test_a_failure_rolls_back_the_whole_import(api, as_, db, approved, monkeypatch):
    before = counts(db)

    def broken_audit(*args, **kwargs):
        raise RuntimeError("audit unavailable")
    data = csv(line(1), line(2, program=GAMMA))
    p = preview(api, as_, data).json()
    monkeypatch.setattr(svc, "audit", broken_audit)
    with pytest.raises(RuntimeError):
        commit(api, as_, data, p)
    db.expire_all()
    assert counts(db) == before
    assert db.get(Student, "1RV24XQ001") is None and db.get(Department, "XQ") is None


# --- access ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("who", [HOD, AARAV, ROBOTICS])
def test_only_the_dean_can_preview_or_import(api, as_, db, mapping, who):
    as_(who)
    before = counts(db)
    assert preview(api, as_, csv(line(1)), who=who).status_code == 403
    p = {"file_sha256": "0" * 64, "preview_digest": "0" * 64}
    assert commit(api, as_, csv(line(1)), p, who=who).status_code == 403
    assert counts(db) == before


@pytest.mark.parametrize("method, path", [
    ("post", "/students/import/preview"), ("post", "/students/import/commit"), ("get", "/students/import/mappings"),
    ("post", "/students/import/mappings/approve"), ("post", "/students/import/mappings/revoke"), ("get", "/departments"),
])
def test_import_endpoints_require_authentication(api, mapping, method, path):
    assert getattr(api, method)(path).status_code == 401


# --- after import ----------------------------------------------------------------------------------------------------

def test_ocr_matches_an_imported_student_without_confirming_or_awarding(api, as_, db, fake, approved):
    assert commit(api, as_, csv(line(7), line(8, program=GAMMA))).json()["students_created"] == 2
    before = official_state(db)
    fake.rows = [row("1RV24XQ007", "Synthetic Person XQ7", number=1), row("1RV24XQ008", "Somebody Else", number=2),
                 row("1RV24XQ009", "Synthetic Person XQ9", number=3), row("RVCE24XQR007", "Synthetic Person", number=4)]
    batch, recs = run(api, as_, db)
    r = {x["row_number"]: x for x in recs}
    assert (r[1]["validation_status"], r[1]["matched_student_usn"], r[1]["matched_student_department"]) == \
           ("VALID", "1RV24XQ007", "CS")
    assert (r[2]["matched_student_department"], r[2]["matched_student_department_name"]) == GAMMA_DEPT
    assert r[2]["issues"] == ["NAME_MISMATCH"]                         # name mismatch stays visible
    assert r[3]["issues"] == ["UNKNOWN_USN"] and r[3]["matched_student_usn"] is None   # not imported: unknown
    assert r[4]["issues"] == ["INVALID_USN"]                           # unapproved format stays invalid
    assert batch["status"] == "REVIEW" and "CONFIRMED" not in {x["validation_status"] for x in recs}
    assert official_state(db) == before                                # no award, no request change


def test_a_reference_roster_entry_alone_does_not_register_a_student(api, as_, db, fake, tmp_path, monkeypatch):
    roster = tmp_path / "roster.csv"
    roster.write_text(f"usn,name,program_id,admission_year\n1RV24XQ050,Synthetic Person,{ALPHA},2024\n")
    monkeypatch.setattr(settings, "roster_csv_path", str(roster))
    fake.rows = [row("1RV24XQ050", "Synthetic Person", number=1)]
    r = run(api, as_, db)[1][0]
    assert r["issues"] == ["UNKNOWN_USN"] and r["matched_student_usn"] is None
    assert db.get(Student, "1RV24XQ050") is None


def test_imported_students_appear_in_the_directory_with_department_isolation(api, as_, db, approved):
    commit(api, as_, csv(line(1), line(2, program=GAMMA, sem="5")))
    cs_hod = [s["usn"] for s in api.get("/students", headers=as_(HOD)).json()]
    assert "1RV24XQ001" in cs_hod and "1RV24XQ002" not in cs_hod
    assert api.get("/students/1RV24XQ002", headers=as_(HOD)).status_code == 404
    detail = api.get("/students/1RV24XQ002", headers=as_(DEAN)).json()
    assert (detail["department_code"], detail["current_semester"], float(detail["earned_points"])) == ("XQ", 5, 0)
    xq = api.get("/students", headers=as_(DEAN), params={"department": "xq"}).json()
    assert [s["usn"] for s in xq] == ["1RV24XQ002"]
    assert api.get("/students", headers=as_(DEAN), params={"department": "XQ", "semester": 3}).json() == []
    assert api.get("/students", headers=as_(HOD), params={"department": "XQ"}).json() == []      # scope first


def test_department_counts_come_from_student_records(api, as_, db, approved):
    def dept_counts(who):
        return {d["department_code"]: d["students"] for d in api.get("/departments", headers=as_(who)).json()}
    before = dept_counts(DEAN)
    commit(api, as_, csv(line(1), line(2), line(3, program=GAMMA)))
    after = dept_counts(DEAN)
    assert after["CS"] == before["CS"] + 2 and after["XQ"] == 1
    assert after["CS"] == db.scalar(select(func.count()).select_from(Student).where(Student.department_code == "CS"))
    assert list(dept_counts(HOD)) == ["CS"]                                         # a HOD sees only their own
    assert api.get("/departments", headers=as_(AARAV)).status_code == 403
