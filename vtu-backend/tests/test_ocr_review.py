"""The Dean's further review actions (services/ocr_review.py, services/ledger.py) and suggestions (ocr/suggest.py)."""
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.models import Event, OcrBatch, OcrRecord, PointLedger, PointRequest, Student
from tests.test_ocr import (AARAV, AARAV_USN, CLOUD, DEAN, HOD, ISHITA, KARTHIK, NEHA, ROBOTICS, ROBOWARS, api, as_, audits,  # noqa: F401
                            batch, by_usn, commit, event_id, fake, good_rows, official_state, records, reviewed, row, run,
                            signed_list, start)

WHY = "Checked by hand against the signed paper"
BOX = {"box": [100, 100, 300, 130], "confidence": 0.5, "text": "x"}


def scanned(usn, name, points="10", confidence=0.98, **kw):
    r = row(usn, name, points, confidence, **kw)
    r.raw["cells"] = [{**BOX, "confidence": confidence, "text": usn or ""}]
    return r


def post(api, as_, path, expect=200, user=DEAN, **body):
    r = api.post(path, headers=as_(user), json=body)
    assert r.status_code == expect, r.text
    return r.json()


def add_student(db, usn, name, **kw):
    like = db.get(Student, NEHA)
    db.add(Student(**{"usn": usn, "name": name, "email": f"{usn.lower()}@students.invalid", "entry_type": "REGULAR",
                      "department_code": like.department_code, "admission_year": 2022, "current_semester": 5,
                      "student_status": "ACTIVE", **kw}))
    db.commit()                     # inside the test's transaction: a refused request must not undo it


# --- suggestions ----------------------------------------------------------------------------------------------------

def test_missing_characters_are_suggested_when_the_name_agrees(api, as_, db, fake):
    add_student(db, "1RV24IS024", "Lakshmi Example")
    add_student(db, "1RV24CS024", "Someone Else")               # as near, but another person
    fake.rows = [scanned("lRV24024", "Lakshmi Example", confidence=0.7), scanned("lRV24024", "", confidence=0.7)]
    _, (r, unnamed) = run(api, as_, db)
    assert r["extracted_usn"] == "lRV24024" and r["matched_student_usn"] is None
    [s] = r["suggested_students"]
    assert s["usn"] == "1RV24IS024" and s["one_click"] and "'IS' missing" in s["why"] and "name matches" in s["why"]
    assert unnamed["suggested_students"] == []                   # two characters off and no name: too many IDs fit


def test_the_matching_name_comes_first(api, as_, db, fake):
    add_student(db, "1RV24IS021", "Asha Example")
    add_student(db, "1RV24IS02", "Asha Exampel")
    fake.rows = [scanned("1RV24IS0211", "Asha Example")]
    _, (r,) = run(api, as_, db)
    assert r["suggested_students"][0]["usn"] == "1RV24IS021"


def test_neighbours_of_a_well_formed_unknown_id_are_not_suggested(api, as_, db, fake):
    fake.rows = [scanned("1RV22CD034", "Sanjay K"), scanned("1RV22CD035", "Neha Patil"), scanned("1RV19ME001", "Ishita Rao")]
    _, (other, near, name_only) = run(api, as_, db)
    assert other["suggested_students"] == []
    assert [(s["usn"], s["one_click"]) for s in near["suggested_students"]] == [(NEHA, True)]
    assert [(s["usn"], s["one_click"]) for s in name_only["suggested_students"]] == [(ISHITA, False)]


def test_a_registered_id_read_with_low_confidence_is_suggested(api, as_, db, fake):
    fake.rows = [scanned(NEHA, "Neha Patil", confidence=0.8954)]
    _, (r,) = run(api, as_, db)
    assert [s["usn"] for s in r["suggested_students"]] == [NEHA]
    assert "0.89, below 0.90" in r["validation_message"]


# --- accept ---------------------------------------------------------------------------------------------------------

def test_one_click_accepts_a_misread_id(api, as_, db, fake):
    before = official_state(db)
    fake.rows = [scanned("1RV22CDO33", "Neha Patil", confidence=0.6)]
    _, (r,) = run(api, as_, db)
    out = post(api, as_, f"/ocr/records/{r['ocr_record_id']}/accept", matched_student_usn=NEHA)
    assert out["validation_status"] == "CONFIRMED" and out["matched_student_usn"] == NEHA
    assert out["extracted_usn"] == "1RV22CDO33"
    assert out["decision"]["by"] == DEAN and out["decision"]["how"] == "scan-check"
    [a] = audits(db, "OCR_RECORD_CONFIRMED", r["ocr_record_id"])
    assert a.old_values["matched_student_usn"] is None and a.new_values["ocr_read"] == "1RV22CDO33"
    assert set(a.new_values["override"]["warnings_overridden"]) == {"LOW_CONFIDENCE", "SELECTED_STUDENT_DIFFERS"}
    post(api, as_, f"/ocr/records/{r['ocr_record_id']}/accept", 409, matched_student_usn=NEHA)       # a second click
    assert official_state(db) == before


def test_one_click_confirms_a_ready_row_normally(api, as_, db, fake):
    fake.rows = [scanned(NEHA, "Neha Patil")]
    _, (r,) = run(api, as_, db)
    out = post(api, as_, f"/ocr/records/{r['ocr_record_id']}/accept")
    assert out["validation_status"] == "CONFIRMED" and out["decision"]["how"] is None


@pytest.mark.parametrize("read, name, student, box, says", [
    ("1RV22CDO33", "Totally Different", NEHA, True, "NAME_MISMATCH"),           # another warning
    ("1RV19ME001", "Ishita Rao", ISHITA, True, "not close"),                    # a student chosen by name only
    ("1RV22CDO33", "Neha Patil", NEHA, False, "not stored"),                    # nothing to check against
])
def test_what_the_scan_cannot_settle_needs_a_typed_reason(api, as_, db, fake, read, name, student, box, says):
    fake.rows = [(scanned if box else row)(read, name)]
    _, (r,) = run(api, as_, db)
    path = f"/ocr/records/{r['ocr_record_id']}/accept"
    assert says in post(api, as_, path, 422, matched_student_usn=student)["detail"]
    fresh = records(api, as_, r["ocr_batch_id"])[0]
    assert fresh["matched_student_usn"] is None and fresh["validation_status"] == "EXCEPTION"       # rolled back
    post(api, as_, path, 422, matched_student_usn=student, comment="ok")
    assert post(api, as_, path, matched_student_usn=student, comment=WHY)["decision"]["reason"] == WHY


def test_accept_never_bypasses_a_blocking_problem(api, as_, db, fake):
    fake.rows = [scanned("1RV22CDO33", "Neha Patil", None), scanned(ISHITA, "Ishita Rao"), scanned("1RV22ECOO8", "Ishita Rao")]
    _, (no_points, _, twice) = run(api, as_, db)
    assert "MISSING_POINTS" in post(api, as_, f"/ocr/records/{no_points['ocr_record_id']}/accept", 422, matched_student_usn=NEHA)["detail"]
    assert "DUPLICATE_ROW" in post(api, as_, f"/ocr/records/{twice['ocr_record_id']}/accept", 422, matched_student_usn=ISHITA, comment=WHY)["detail"]
    post(api, as_, f"/ocr/records/{no_points['ocr_record_id']}/accept", 422, matched_student_usn="1RV00XX000")
    post(api, as_, f"/ocr/records/{no_points['ocr_record_id']}/accept", 422)


# --- rejecting ------------------------------------------------------------------------------------------------------

def test_rejecting_needs_a_reason_and_works_on_a_confirmed_row(api, as_, db, fake):
    b, recs = run(api, as_, db)
    path = f"/ocr/records/{recs[0]['ocr_record_id']}"
    post(api, as_, path + "/dismiss", 422)
    post(api, as_, path + "/dismiss", 422, reason="OTHER")
    post(api, as_, path + "/dismiss", 422, reason="BECAUSE")
    post(api, as_, path + "/confirm")
    out = post(api, as_, path + "/dismiss", reason="NOT_ELIGIBLE", comment="Name struck out")
    assert out["validation_status"] == "DISMISSED"
    assert (out["decision"]["reason"], out["decision"]["comment"], out["decision"]["by"]) == ("NOT_ELIGIBLE", "Name struck out", DEAN)
    post(api, as_, path + "/dismiss", 409, reason="NOT_ELIGIBLE")


def test_bulk_reject_and_reopen(api, as_, db, fake):
    b, recs = run(api, as_, db)
    ids, path = [r["ocr_record_id"] for r in recs], f"/ocr/batches/{b['ocr_batch_id']}"
    post(api, as_, f"/ocr/records/{ids[0]}/confirm")
    post(api, as_, path + "/bulk-dismiss", 422, record_ids=[ids[0], 999999], reason="NOT_REGISTERED")
    assert batch(api, as_, b["ocr_batch_id"])["record_counts"]["DISMISSED"] == 0
    out = post(api, as_, path + "/bulk-dismiss", record_ids=ids[:2], reason="NOT_REGISTERED")
    assert out["records_changed"] == 2 and out["batch"]["record_counts"] == {"VALID": 1, "EXCEPTION": 0, "CONFIRMED": 0, "DISMISSED": 2}
    assert len(audits(db, "OCR_RECORD_DISMISSED", ids[1])) == 1 and len(audits(db, "OCR_BATCH_BULK_DISMISSED", b["ocr_batch_id"])) == 1
    post(api, as_, path + "/bulk-dismiss", 409, record_ids=ids, reason="NOT_REGISTERED")          # two already are
    assert batch(api, as_, b["ocr_batch_id"])["record_counts"]["VALID"] == 1
    post(api, as_, path + "/bulk-reopen", 409, record_ids=ids)
    out = post(api, as_, path + "/bulk-reopen", record_ids=ids[:2])
    assert out["batch"]["record_counts"]["VALID"] == 3
    assert all(r["decision"] is None for r in records(api, as_, b["ocr_batch_id"]))


# --- recheck, add, attach -------------------------------------------------------------------------------------------

def test_recheck_matches_students_registered_later(api, as_, db, fake):
    fake.rows = [row("1RV22CD777", "Late Comer"), row("1RV22CD778", "Low One", confidence=0.5), row(NEHA, "Neha Patil")]
    b, recs = run(api, as_, db)
    neha = by_usn(recs, NEHA)["ocr_record_id"]
    r = api.patch(f"/ocr/records/{neha}", headers=as_(DEAN), json={"matched_student_usn": None})        # the Dean's choice
    assert r.json()["issues"] == ["NOT_MATCHED_YET"]
    add_student(db, "1RV22CD777", "Late Comer"); add_student(db, "1RV22CD778", "Low One")
    path = f"/ocr/batches/{b['ocr_batch_id']}"
    assert batch(api, as_, b["ocr_batch_id"])["rematch_count"] == 1
    out = post(api, as_, path + "/recheck")
    assert (out["records_matched"], out["records_now_ready"], out["batch"]["rematch_count"]) == (1, 1, 0)
    late, low, cleared = records(api, as_, b["ocr_batch_id"])
    assert late["matched_student_usn"] == "1RV22CD777" and late["validation_status"] == "VALID"
    assert low["matched_student_usn"] is None and cleared["matched_student_usn"] is None
    assert post(api, as_, path + "/recheck")["records_matched"] == 0


def test_a_missed_row_is_added_and_awarded(api, as_, db, fake):
    fake.rows = good_rows()[:2]
    b, recs = run(api, as_, db)
    stored = db.get(OcrBatch, b["ocr_batch_id"])
    stored.extracted_metadata = {**stored.extracted_metadata, "unparsed_lines": [{"page_number": 1, "text": "3 Karthik 7.5", "reason": "x"}]}
    db.commit()
    path, body = f"/ocr/batches/{b['ocr_batch_id']}/records", {"matched_student_usn": KARTHIK, "extracted_points": "7.5", "reason": WHY}
    post(api, as_, path, 422, **{**body, "reason": "missed"})
    post(api, as_, path, 422, **body, page_number=2)
    post(api, as_, path, 422, **body, line_index=5)
    post(api, as_, path, 422, **{**body, "matched_student_usn": "1RV00XX000"})
    r = post(api, as_, path, 201, **body, line_index=0)
    assert r["validation_status"] == "VALID" and r["extracted_usn"] is None and r["confidence_score"] is None
    assert r["raw_extraction"]["added_by"] == DEAN and r["raw_extraction"]["text"] == "3 Karthik 7.5"
    post(api, as_, path, 409, **body, line_index=0)                                    # the same line again
    again = post(api, as_, path, 201, **{**body, "matched_student_usn": NEHA})         # already on the list
    assert "DUPLICATE_ROW" in again["issues"] and again["confirm_mode"] == "BLOCKED"
    post(api, as_, f"/ocr/records/{again['ocr_record_id']}/dismiss", reason="DUPLICATE")
    post(api, as_, f"/ocr/batches/{b['ocr_batch_id']}/confirm-valid")
    assert commit(api, as_, b["ocr_batch_id"])["awards_created"] == 3


def test_attaching_an_event_makes_the_list_usable(api, as_, db, fake):
    doc = signed_list(api, as_, db, event=None)
    r = api.post("/ocr/batches", headers=as_(DEAN), json={"document_id": doc, "association": {
        "event_mode": "MANUAL", "manual_event_name": "Cloud thing"}})
    bid = r.json()["ocr_batch_id"]
    post(api, as_, f"/ocr/batches/{bid}/confirm-valid", 422)
    post(api, as_, f"/ocr/batches/{bid}/attach-event", 404, event_id=999999)
    out = post(api, as_, f"/ocr/batches/{bid}/attach-event", event_id=event_id(db, CLOUD))
    assert out["event_name"] == CLOUD and out["batch_warnings"] == [] and out["association"]["event_mode"] == "EXISTING"
    post(api, as_, f"/ocr/batches/{bid}/attach-event", 409, event_id=event_id(db, ROBOWARS))
    assert audits(db, "OCR_EVENT_ATTACHED", bid)[0].new_values["event_id"] == event_id(db, CLOUD)
    post(api, as_, f"/ocr/batches/{bid}/confirm-valid")
    assert commit(api, as_, bid)["awards_created"] == 3


def test_attaching_the_wrong_event_still_needs_the_acknowledgment(api, as_, db, fake):
    doc = signed_list(api, as_, db, event=None)
    bid = start(api, as_, doc)["ocr_batch_id"]
    out = post(api, as_, f"/ocr/batches/{bid}/attach-event", event_id=event_id(db, ROBOWARS))
    assert out["event_acknowledgment_required"]
    post(api, as_, f"/ocr/batches/{bid}/confirm-valid", 409)


# --- points, discard ------------------------------------------------------------------------------------------------

def test_unusual_points_must_be_acknowledged(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil", "15"), row(ISHITA, "Ishita Rao", "059"), row(KARTHIK, "Karthik Bhat", "15")]
    db.get(Event, event_id(db, CLOUD)).standard_points = Decimal(15)
    b, recs = run(api, as_, db)
    path = f"/ocr/batches/{b['ocr_batch_id']}"
    check = api.get(path + "/points-check", headers=as_(DEAN)).json()
    assert [(Decimal(g["points"]), g["count"], g["flags"], g["read_as"]) for g in check] == [
        (15, 2, [], []), (59, 1, ["ODD_READING", "ABOVE_STANDARD"], ["059"])]
    post(api, as_, path + "/confirm-valid")
    before = official_state(db)
    assert "59" in post(api, as_, path + "/commit", 409)["detail"]
    post(api, as_, path + "/commit", 409, acknowledged_points=["15"])
    assert official_state(db) == before
    post(api, as_, path + "/commit", acknowledged_points=["59.00"])
    assert audits(db, "OCR_BATCH_COMMITTED", b["ocr_batch_id"])[0].new_values["acknowledged_points"] == ["59.00"]


def test_correcting_an_odd_value_clears_it(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil", "010")]
    db.get(Event, event_id(db, CLOUD)).standard_points = None
    b, (r,) = run(api, as_, db)
    get = lambda: api.get(f"/ocr/batches/{b['ocr_batch_id']}/points-check", headers=as_(DEAN)).json()
    assert get()[0]["flags"] == ["ODD_READING"]
    api.patch(f"/ocr/records/{r['ocr_record_id']}", headers=as_(DEAN), json={"extracted_points": "9"})
    assert get()[0]["flags"] == []


def test_rare_values_on_a_long_list(api, as_, db, fake):
    fake.rows = [row(f"1RV22CD{i:03}", f"P {i}", "40" if i == 510 else "5") for i in range(500, 540)]
    b, _ = run(api, as_, db)
    check = api.get(f"/ocr/batches/{b['ocr_batch_id']}/points-check", headers=as_(DEAN)).json()
    assert ["RARE" in g["flags"] for g in check] == [False, True]


def test_discarding_closes_the_batch_and_keeps_it(api, as_, db, fake):
    before = official_state(db)
    b, recs = run(api, as_, db)
    path = f"/ocr/batches/{b['ocr_batch_id']}"
    post(api, as_, path + "/discard", 422, reason="dup")
    out = post(api, as_, path + "/discard", reason="Uploaded twice by mistake")
    assert out["status"] == "DISCARDED" and out["extracted_metadata"]["discarded"]["by"] == DEAN
    assert len(records(api, as_, b["ocr_batch_id"])) == 3 and official_state(db) == before
    commit(api, as_, b["ocr_batch_id"], 409)
    post(api, as_, path + "/discard", 409, reason="Uploaded twice by mistake")
    post(api, as_, f"/ocr/records/{recs[0]['ocr_record_id']}/confirm", 409)
    assert start(api, as_, b["document_id"])["status"] == "QUEUED"               # the list can be read again


# --- revoking an award ----------------------------------------------------------------------------------------------

def active(db, usn, event):
    return db.scalar(select(PointLedger).where(PointLedger.usn == usn, PointLedger.event_id == event_id(db, event),
                                               PointLedger.status == "ACTIVE"))


def earned(db, usn):
    return db.scalar(text("SELECT earned_points FROM student_point_summary WHERE usn = :u"), {"u": usn})


def test_revoking_an_award(api, as_, db):
    award, total = active(db, AARAV_USN, ROBOWARS), earned(db, AARAV_USN)
    path = f"/ledger/{award.ledger_id}/revoke"
    db.query(PointRequest).filter(PointRequest.correction_of_ledger_id == award.ledger_id).update({"status": "REJECTED"})
    for who in (AARAV, HOD, ROBOTICS):
        post(api, as_, path, 403, user=who, reason=WHY)
    post(api, as_, path, 422, reason="no")
    post(api, as_, "/ledger/999999/revoke", 404, reason=WHY)
    assert post(api, as_, path, reason=WHY)["status"] == "REVOKED"
    post(api, as_, path, 409, reason=WHY)
    db.expire_all()
    assert earned(db, AARAV_USN) == total - award.points_awarded and award.status == "REVOKED"
    [a] = audits(db, "LEDGER_AWARD_REVOKED", award.ledger_id)
    assert a.new_values["reason"] == WHY and a.old_values["status"] == "ACTIVE"


def test_an_award_under_correction_is_not_revoked(api, as_, db):
    award = active(db, AARAV_USN, ROBOWARS)
    if not db.scalar(select(PointRequest.request_id).where(PointRequest.correction_of_ledger_id == award.ledger_id,
                                                           PointRequest.status.in_(("PENDING_CLUB", "PENDING_DEAN")))):
        db.add(PointRequest(usn=AARAV_USN, event_id=award.event_id, request_type="CORRECTION", claimed_points=1, reason="x",
                            submitted_by=AARAV, correction_of_ledger_id=award.ledger_id, status="PENDING_CLUB"))
        db.flush()
    assert "decide it first" in post(api, as_, f"/ledger/{award.ledger_id}/revoke", 409, reason=WHY)["detail"]
    db.refresh(award)
    assert award.status == "ACTIVE"


# --- students registered after the commit ---------------------------------------------------------------------------

LATE, LATE2 = "1RV22CD777", "1RV22CD778"


def committed_with_late(api, as_, db, fake, reason="NOT_REGISTERED"):
    fake.rows = [row(NEHA, "Neha Patil"), row(LATE, "Late Comer"), row(LATE2, "Other Name"), row("1RV22CD779", "Never Came")]
    b, recs = run(api, as_, db)
    post(api, as_, f"/ocr/records/{recs[0]['ocr_record_id']}/confirm")
    post(api, as_, f"/ocr/batches/{b['ocr_batch_id']}/bulk-dismiss", record_ids=[r["ocr_record_id"] for r in recs[1:]], reason=reason)
    commit(api, as_, b["ocr_batch_id"])
    return b["ocr_batch_id"], [r["ocr_record_id"] for r in recs]


def test_late_registered_students_are_awarded_once(api, as_, db, fake):
    bid, ids = committed_with_late(api, as_, db, fake)
    late = lambda: api.get(f"/ocr/batches/{bid}/late-rows", headers=as_(DEAN)).json()
    assert late() == []
    rows = {r["ocr_record_id"]: r["award"] for r in api.get(f"/ocr/batches/{bid}/records", headers=as_(DEAN)).json()}
    assert rows[ids[0]]["status"] == "ACTIVE" and rows[ids[1]] is None       # a rejected row became no award
    add_student(db, LATE, "Late Comer"); add_student(db, LATE2, "Second Late")
    assert [(r["ocr_record_id"], r["confirm_mode"]) for r in late()] == [(ids[1], "NORMAL"), (ids[2], "OVERRIDE")]
    path, before = f"/ocr/batches/{bid}/late-awards", official_state(db)
    post(api, as_, path, 422, record_ids=ids[1:3])                       # a name mismatch needs a reason
    post(api, as_, path, 409, record_ids=[ids[1], ids[3]])               # not registered: nothing at all is awarded
    post(api, as_, path, 409, record_ids=[ids[0]])                       # already awarded
    assert official_state(db) == before
    out = post(api, as_, path, record_ids=ids[1:3], reason=WHY)
    assert out["awards_created"] == 2
    award = active(db, LATE, CLOUD)
    assert (award.source_type, award.source_ocr_batch_id, award.approved_by) == ("BULK_APPROVAL", bid, DEAN)
    assert late() == []
    post(api, as_, path, 409, record_ids=ids[1:3], reason=WHY)           # repeated: no second award
    assert db.scalar(text("SELECT count(*) FROM point_ledger WHERE usn = :u"), {"u": LATE}) == 1
    assert batch(api, as_, bid)["status"] == "COMMITTED" and len(audits(db, "OCR_BATCH_LATE_AWARDS", bid)) == 1


def test_only_rows_rejected_as_not_registered_are_late(api, as_, db, fake):
    bid, ids = committed_with_late(api, as_, db, fake, reason="NOT_ELIGIBLE")
    add_student(db, LATE, "Late Comer")
    assert api.get(f"/ocr/batches/{bid}/late-rows", headers=as_(DEAN)).json() == []
    post(api, as_, f"/ocr/batches/{bid}/late-awards", 409, record_ids=[ids[1]])


def test_a_late_student_awarded_another_way_is_not_awarded_twice(api, as_, db, fake):
    bid, ids = committed_with_late(api, as_, db, fake)
    add_student(db, LATE, "Late Comer")
    model = active(db, NEHA, CLOUD)
    db.add(PointLedger(usn=LATE, event_id=model.event_id, points_awarded=1, award_date=model.award_date, source_type="BULK_APPROVAL",
                       source_ocr_batch_id=bid, approved_by=DEAN, approved_at=model.approved_at, status="ACTIVE"))
    db.commit()
    [r] = api.get(f"/ocr/batches/{bid}/late-rows", headers=as_(DEAN)).json()
    assert r["confirm_mode"] == "BLOCKED" and "POSSIBLE_DUPLICATE_AWARD" in r["issues"]
    post(api, as_, f"/ocr/batches/{bid}/late-awards", 409, record_ids=[ids[1]], reason=WHY)


# --- who may do this ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("email", [AARAV, ROBOTICS, HOD])
def test_only_the_dean(api, as_, db, email):
    b, recs = run(api, as_, db)
    rid, path = recs[0]["ocr_record_id"], f"/ocr/batches/{b['ocr_batch_id']}"
    for p, body in [(f"/ocr/records/{rid}/accept", {}), (path + "/bulk-dismiss", {"record_ids": [rid], "reason": "DUPLICATE"}),
                    (path + "/bulk-reopen", {"record_ids": [rid]}), (path + "/recheck", {}),
                    (path + "/records", {"matched_student_usn": NEHA, "extracted_points": "1", "reason": WHY}),
                    (path + "/attach-event", {"event_id": 1}), (path + "/discard", {"reason": WHY}),
                    (path + "/late-awards", {"record_ids": [rid]})]:
        assert api.post(p, headers=as_(email), json=body).status_code == 403, p
    for p in (f"/ocr/records/{rid}/image", path + "/points-check", path + "/late-rows"):
        assert api.get(p, headers=as_(email)).status_code == 403, p
        assert api.get(p).status_code == 401, p


@pytest.mark.parametrize("action, body", [("bulk-dismiss", {"record_ids": [1], "reason": "DUPLICATE"}), ("bulk-reopen", {"record_ids": [1]}),
                                          ("recheck", {}), ("discard", {"reason": WHY}), ("attach-event", {"event_id": 1}),
                                          ("records", {"matched_student_usn": NEHA, "extracted_points": "1", "reason": WHY})])
def test_nothing_changes_outside_review(api, as_, db, action, body):
    bid = db.scalar(select(OcrBatch.ocr_batch_id).where(OcrBatch.status == "COMMITTED").limit(1))
    post(api, as_, f"/ocr/batches/{bid}/{action}", 409, **body)
    post(api, as_, f"/ocr/batches/999999/{action}", 404, **body)
