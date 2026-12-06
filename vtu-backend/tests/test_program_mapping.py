"""PROGRAM ID -> department mapping: proposals in a file, Dean approvals in the append-only audit log.

Programme names, department codes and names are SYNTHETIC except where a test checks the shipped proposals file
(app/data/program_departments.json), which contains programme and department names only, no student data. All writes
are rolled back after each test.
"""
import json

import pytest
from sqlalchemy import select

from app.config import settings
from app.models import AuditLog, Department
from app.services import program_mapping as pm
from test_ocr import DEAN, HOD, ROBOTICS, AARAV, api, as_, fake  # noqa: F401
from test_student_import import ALPHA, ALPHA_VARIANT, BETA, GAMMA, GAMMA_DEPT, PROPOSALS, approve, csv, line, mapping, \
    preview  # noqa: F401


def listing(api, as_):
    r = api.get("/students/import/mappings", headers=as_(DEAN))
    assert r.status_code == 200, r.text
    return {p["program_id"]: p for p in r.json()["programs"]}


def write(path, proposals):
    path.write_text(json.dumps({"programs": proposals}))


def approve_raw(api, as_, program, digest, who=DEAN):
    return api.post("/students/import/mappings/approve", headers=as_(who),
                    json={"program_id": program, "proposal_digest": digest})


# --- review --------------------------------------------------------------------------------------------------------

def test_every_proposal_is_listed_with_its_state(api, as_, mapping):
    m = listing(api, as_)
    assert list(m) == [ALPHA, BETA, GAMMA, ALPHA_VARIANT]
    a, g, v = m[ALPHA], m[GAMMA], m[ALPHA_VARIANT]
    assert (a["status"], a["department_code"], a["department_name"], a["department_exists"], a["new_department"]) == \
           ("UNVERIFIED", "CS", "Computer Science and Engineering", True, False)
    assert a["registered_students"] >= 1 and a["roster_students"] is None and a["verified_by"] is None
    assert (g["status"], g["department_exists"], g["new_department"], g["creates_department"]) == \
           ("UNVERIFIED", False, True, False)
    assert g["registered_students"] == 0
    assert v["status"] == "NO_DEPARTMENT" and v["department_code"] is None


def test_roster_counts_are_shown_when_a_reference_roster_is_configured(api, as_, mapping, tmp_path, monkeypatch):
    roster = tmp_path / "roster.csv"
    roster.write_text("usn,name,program_id,admission_year\n"
                      f"1RV24XQ001,Synthetic One,{ALPHA},2024\n1RV24XQ002,Synthetic Two,{ALPHA},2024\n"
                      f"1RV24XQ003,Synthetic Three,{GAMMA},2024\n")
    monkeypatch.setattr(settings, "roster_csv_path", str(roster))
    m = listing(api, as_)
    assert (m[ALPHA]["roster_students"], m[GAMMA]["roster_students"], m[BETA]["roster_students"]) == (2, 1, 0)


# --- approval ------------------------------------------------------------------------------------------------------

def test_the_dean_approves_a_proposal_with_who_and_when(api, as_, db, mapping):
    digest = listing(api, as_)[ALPHA]["proposal_digest"]
    r = approve_raw(api, as_, ALPHA, digest)
    assert r.status_code == 200, r.text
    a = next(p for p in r.json()["programs"] if p["program_id"] == ALPHA)
    assert a["status"] == "VERIFIED" and a["verified_by"] == DEAN and a["verified_at"]
    entry = db.scalars(select(AuditLog).where(AuditLog.action == pm.VERIFIED_ACTION)).one()
    assert (entry.entity_type, entry.user_email) == ("program_mapping", DEAN)
    assert entry.new_values["program_id"] == ALPHA and entry.new_values["proposal_digest"] == digest


def test_approving_a_new_department_does_not_create_it(api, as_, db, mapping):
    approve(api, as_, GAMMA)
    g = listing(api, as_)[GAMMA]
    assert (g["status"], g["creates_department"]) == ("VERIFIED", True)
    assert db.get(Department, GAMMA_DEPT[0]) is None                     # created only by an import


@pytest.mark.parametrize("program, digest, status, message", [
    (ALPHA, "0" * 64, 409, "changed since you reviewed"),
    (ALPHA_VARIANT, None, 409, "no proposed department"),
    ("B.E IN NOT LISTED", "0" * 64, 404, "not in the mapping file"),
])
def test_approval_refusals(api, as_, mapping, program, digest, status, message):
    digest = digest or listing(api, as_)[program]["proposal_digest"]
    r = approve_raw(api, as_, program, digest)
    assert r.status_code == status and message in r.json()["detail"]


def test_an_approved_mapping_cannot_be_approved_twice(api, as_, mapping):
    approve(api, as_, ALPHA)
    r = approve_raw(api, as_, ALPHA, listing(api, as_)[ALPHA]["proposal_digest"])
    assert r.status_code == 409 and "already approved" in r.json()["detail"]


@pytest.mark.parametrize("who", [HOD, AARAV, ROBOTICS])
def test_only_the_dean_reviews_or_approves_mappings(api, as_, db, mapping, who):
    digest = listing(api, as_)[ALPHA]["proposal_digest"]
    assert api.get("/students/import/mappings", headers=as_(who)).status_code == 403
    assert approve_raw(api, as_, ALPHA, digest, who=who).status_code == 403
    assert api.post("/students/import/mappings/revoke", headers=as_(who),
                    json={"program_id": ALPHA, "reason": "x"}).status_code == 403
    assert not db.scalars(select(AuditLog).where(AuditLog.entity_type == "program_mapping")).all()


def test_editing_a_proposal_after_approval_makes_it_unverified(api, as_, mapping):
    approve(api, as_, ALPHA)
    write(mapping, [{**PROPOSALS[0], "department_code": "IS"}, *PROPOSALS[1:]])
    a = listing(api, as_)[ALPHA]
    assert (a["status"], a["approval_outdated"], a["department_code"]) == ("UNVERIFIED", True, "IS")


def test_changing_only_the_note_keeps_the_approval(api, as_, mapping):
    approve(api, as_, ALPHA)
    write(mapping, [{**PROPOSALS[0], "note": "reviewed"}, *PROPOSALS[1:]])
    assert listing(api, as_)[ALPHA]["status"] == "VERIFIED"


def test_revoking_stops_future_imports_only(api, as_, db, mapping):
    approve(api, as_, ALPHA)
    assert api.post("/students/import/mappings/revoke", headers=as_(DEAN),
                    json={"program_id": ALPHA, "reason": " "}).status_code == 422
    r = api.post("/students/import/mappings/revoke", headers=as_(DEAN),
                 json={"program_id": ALPHA, "reason": "Department to be confirmed"})
    assert r.status_code == 200, r.text
    assert listing(api, as_)[ALPHA]["status"] == "UNVERIFIED"
    entry = db.scalars(select(AuditLog).where(AuditLog.action == pm.REVOKED_ACTION)).one()
    assert entry.old_values["program_id"] == ALPHA and entry.new_values["reason"] == "Department to be confirmed"
    assert preview(api, as_, csv(line(1))).json()["rows"][0]["action"] == "UNVERIFIED"
    again = api.post("/students/import/mappings/revoke", headers=as_(DEAN), json={"program_id": ALPHA, "reason": "x"})
    assert again.status_code == 409


# --- conflicts -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("proposals, program, problem", [
    # an existing-department mapping to a department that does not exist
    ([{"program_id": "P1", "department_code": "ZZ", "new_department": False}], "P1", "does not exist"),
    # ET versus EI: a 'new' department whose code already exists under another name
    ([{"program_id": "P1", "department_code": "EI", "department_name": "Electronics and Telecommunication Engineering",
       "new_department": True}], "P1", "already exists as 'Electronics and Instrumentation Engineering'"),
    # a new code with the name of an existing department
    ([{"program_id": "P1", "department_code": "ET", "department_name": "Electronics and Instrumentation Engineering",
       "new_department": True}], "P1", "already belongs to department EI"),
    # two proposals creating one code with different names
    ([{"program_id": "P1", "department_code": "XQ", "department_name": "Synthetic A", "new_department": True},
      {"program_id": "P2", "department_code": "XQ", "department_name": "Synthetic B", "new_department": True}],
     "P1", "with a different name"),
    # two proposals creating one name with different codes
    ([{"program_id": "P1", "department_code": "XQ", "department_name": "Synthetic A", "new_department": True},
      {"program_id": "P2", "department_code": "XR", "department_name": "Synthetic A", "new_department": True}],
     "P2", "same department name"),
])
def test_conflicting_proposals_cannot_be_approved(api, as_, mapping, proposals, program, problem):
    write(mapping, proposals)
    p = listing(api, as_)[program]
    assert p["status"] == "CONFLICT" and any(problem in x for x in p["problems"]), p["problems"]
    r = approve_raw(api, as_, program, p["proposal_digest"])
    assert r.status_code == 409 and problem in r.json()["detail"]


def test_two_programmes_may_map_to_one_existing_department_only_by_separate_approvals(api, as_, mapping):
    write(mapping, [{"program_id": "P1", "department_code": "CS", "new_department": False},
                    {"program_id": "P2", "department_code": "CS", "new_department": False}])
    approve(api, as_, "P1")
    m = listing(api, as_)
    assert (m["P1"]["status"], m["P2"]["status"]) == ("VERIFIED", "UNVERIFIED")


@pytest.mark.parametrize("proposals, message", [
    ([{"program_id": "P1", "department_code": "CS"}, {"program_id": " p1 ", "department_code": "IS"}], "repeats"),
    ([{"program_id": "P1", "department_code": "CS", "verified": True}], "'verified' field"),
    ([{"program_id": "P1", "department_code": "cs!"}], "invalid department_code"),
    ([{"program_id": "P1", "department_code": "XQ", "new_department": True}], "without a code and a name"),
    ([{"department_code": "CS"}], "no program_id"),
])
def test_a_malformed_proposals_file_is_refused(api, as_, mapping, proposals, message):
    write(mapping, proposals)
    r = api.get("/students/import/mappings", headers=as_(DEAN))
    assert r.status_code == 503 and message in r.json()["detail"]
    assert preview(api, as_, csv(line(1))).status_code == 503


# --- the shipped proposals file ----------------------------------------------------------------------------------------

def test_the_shipped_proposals_need_the_deans_approval(api, as_):
    m = listing(api, as_)                         # default file, against the seeded test departments
    assert len(m) == 15
    assert all(p["status"] != "VERIFIED" and p["verified_by"] is None for p in m.values())
    statuses = [p["status"] for p in m.values()]
    assert statuses == ["UNVERIFIED"] * 15                     # owner decisions recorded; the Dean still approves
    existing = {p["department_code"] for p in m.values() if p["status"] == "UNVERIFIED" and not p["new_department"]}
    new = {p["department_code"] for p in m.values() if p["new_department"]}
    assert existing == {"CS", "IS", "CY", "CD", "AI", "EC", "ME", "CV"}
    assert new == {"AS", "BT", "CH", "EE", "ET", "IM"} and not any(m[p]["department_exists"] for p in m
                                                                    if m[p]["new_department"])


def test_the_shipped_proposals_follow_the_owners_decisions(api, as_):
    m = listing(api, as_)
    variant, main = m["ME- Mechanical Engineering"], m["B.E IN MECHANICAL ENGINEERING"]
    assert variant["department_code"] == main["department_code"] == "ME"
    assert variant["proposal_digest"] != main["proposal_digest"]          # two PROGRAM IDs, two separate approvals
    assert pm.program_key("ME- Mechanical Engineering") != pm.program_key("B.E IN MECHANICAL ENGINEERING")
    aiml = m["BE IN COMPUTER SCIENCE AND ENGINEERING (AI&ML)"]
    assert aiml["department_code"] == "AI" and "CI" in aiml["note"]
    assert m["B.E IN COMPUTER SCIENCE & ENGINEERING(CYBER SECURITY)"]["department_code"] == "CY"
    et = m["B.E IN ELECTRONICS AND TELECOMMUNICATION"]
    assert et["department_code"] == "ET" and et["department_name"] != "Electronics and Instrumentation Engineering"
    assert "EI" in et["note"]


def test_approving_one_mechanical_programme_does_not_approve_the_other(api, as_):
    approve(api, as_, "B.E IN MECHANICAL ENGINEERING")
    m = listing(api, as_)
    assert m["B.E IN MECHANICAL ENGINEERING"]["status"] == "VERIFIED"
    assert m["ME- Mechanical Engineering"]["status"] == "UNVERIFIED"
