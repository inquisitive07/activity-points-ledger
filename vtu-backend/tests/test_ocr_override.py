"""Dean override of OCR record warnings (CLAUDE.md 3.3, 9.5, 12.3).

A record with only reviewable warnings (validation.OVERRIDABLE_ISSUES) can be confirmed by the Dean as an explicit
override: override=true, the acknowledged warnings equal to the record's current warnings, and a reason. A record
with a blocking issue (validation.BLOCKING_ISSUES: no student identity, no valid points, a duplicate row, an existing
award) must be resolved first; no override bypasses it. Confirming is never awarding.

Uses the fake extractor of test_ocr.py and the seeded test database (vtu_ledger_test).
"""
import json
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, OcrRecord
from app.ocr.validation import BLOCKING_ISSUES, ISSUE_PREFIXES, OVERRIDABLE_ISSUES, confirm_mode
from test_ocr import (AARAV, AARAV_USN, DEAN, HOD, ISHITA, NEHA, ROBOTICS, ROBOWARS, api, as_, audits, by_usn,  # noqa: F401
                      batch, commit, fake, official_state, override, records, row, run, signed_list, start)

DIYA = "1RV22IS014"


def confirm(api, as_, record_id, body=None, expect=200, who=DEAN):
    r = api.post(f"/ocr/records/{record_id}/confirm", headers=as_(who), json=body)
    assert r.status_code == expect, r.text
    return r.json()


def stored(db, record_id):
    db.expire_all()
    r = db.get(OcrRecord, record_id)
    return r.validation_status, r.matched_student_usn, r.extracted_points


def audit_total(db):
    return db.scalar(select(func.count(AuditLog.audit_id)))


# --- classification -------------------------------------------------------------------------------------------------

def test_every_issue_code_is_classified_exactly_once():
    codes = {code for _, code in ISSUE_PREFIXES} | {"OTHER"}
    assert codes <= OVERRIDABLE_ISSUES | BLOCKING_ISSUES
    assert not OVERRIDABLE_ISSUES & BLOCKING_ISSUES
    assert confirm_mode("EXCEPTION", ["BRAND_NEW_CODE"]) == ("BLOCKED", ["BRAND_NEW_CODE"])   # unknown: blocking
    assert confirm_mode("VALID", []) == ("NORMAL", [])
    assert confirm_mode("EXCEPTION", ["NAME_MISMATCH", "LOW_CONFIDENCE"]) == ("OVERRIDE", [])
    assert confirm_mode("CONFIRMED", ["NAME_MISMATCH"]) == ("DECIDED", [])


def test_records_carry_their_confirm_mode(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil", number=1), row(DIYA, "Diya Nairr", number=2),
                 row("1RV99XX001", "Nobody", number=3)]
    _, recs = run(api, as_, db)
    got = {r["row_number"]: (r["confirm_mode"], r["blocking_issues"]) for r in recs}
    assert got == {1: ("NORMAL", []), 2: ("OVERRIDE", []), 3: ("BLOCKED", ["UNKNOWN_USN"])}


# --- normal confirmation and overrides ------------------------------------------------------------------------------

def test_normal_confirmation_without_warnings(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil")]
    _, recs = run(api, as_, db)
    rid = recs[0]["ocr_record_id"]
    assert "no warnings" in confirm(api, as_, rid, override([]), expect=422)["detail"]     # nothing to override
    assert confirm(api, as_, rid)["validation_status"] == "CONFIRMED"
    entry = audits(db, "OCR_RECORD_CONFIRMED", rid)[0]
    assert "override" not in entry.new_values


def test_name_mismatch_override(api, as_, db, fake):
    fake.rows = [row(DIYA, "Diya Nairr")]
    _, recs = run(api, as_, db)
    rid = recs[0]["ocr_record_id"]
    assert recs[0]["issues"] == ["NAME_MISMATCH"]
    n = audit_total(db)
    # not silently, not without a reason, not for warnings other than the record's own
    assert "confirm with an override" in confirm(api, as_, rid, expect=422)["detail"]
    assert "reason" in confirm(api, as_, rid, override(["NAME_MISMATCH"], reason=""), expect=422)["detail"]
    assert "reason" in confirm(api, as_, rid, override(["NAME_MISMATCH"], reason="ok ok ok"), expect=422)["detail"]
    assert "not what was acknowledged" in confirm(api, as_, rid, override([]), expect=409)["detail"]
    assert "not what was acknowledged" in confirm(api, as_, rid, override(["LOW_CONFIDENCE"]), expect=409)["detail"]
    assert stored(db, rid)[0] == "EXCEPTION" and audit_total(db) == n                          # refusals change nothing

    out = confirm(api, as_, rid, override(["NAME_MISMATCH"], reason="Spelling error on the list; verified the ID card"))
    assert out["validation_status"] == "CONFIRMED"
    assert out["issues"] == ["NAME_MISMATCH"]                                  # the warning stays as review history
    [entry] = audits(db, "OCR_RECORD_CONFIRMED", rid)
    assert entry.user_email == DEAN and entry.created_at is not None
    assert entry.old_values["validation_status"] == "EXCEPTION" and entry.new_values["validation_status"] == "CONFIRMED"
    assert entry.new_values["confirmed_with"] == "override"
    ov = entry.new_values["override"]
    assert ov == {"warnings_overridden": ["NAME_MISMATCH"], "acknowledged_by": DEAN,
                  "reason": "Spelling error on the list; verified the ID card"}
    assert "Diya" not in json.dumps(ov)                                        # codes and reason only, no names


def test_override_of_several_warnings(api, as_, db, fake):
    fake.rows = [row(DIYA, "Diya Nairr", confidence=0.5)]
    _, recs = run(api, as_, db)
    rid = recs[0]["ocr_record_id"]
    assert recs[0]["confirm_mode"] == "BLOCKED"                                # low confidence: no student matched
    fixed = api.patch(f"/ocr/records/{rid}", headers=as_(DEAN), json={"matched_student_usn": DIYA}).json()
    assert sorted(fixed["issues"]) == ["LOW_CONFIDENCE", "NAME_MISMATCH"] and fixed["confirm_mode"] == "OVERRIDE"
    confirm(api, as_, rid, override(["NAME_MISMATCH"]), expect=409)            # every warning must be acknowledged
    confirm(api, as_, rid, override(["LOW_CONFIDENCE", "NAME_MISMATCH"]))
    ov = audits(db, "OCR_RECORD_CONFIRMED", rid)[0].new_values["override"]
    assert sorted(ov["warnings_overridden"]) == ["LOW_CONFIDENCE", "NAME_MISMATCH"]


@pytest.mark.parametrize("who", [HOD, ROBOTICS, AARAV])
def test_only_the_dean_can_override(api, as_, db, fake, who):
    fake.rows = [row(DIYA, "Diya Nairr")]
    _, recs = run(api, as_, db)
    rid = recs[0]["ocr_record_id"]
    confirm(api, as_, rid, override(["NAME_MISMATCH"]), expect=403, who=who)
    assert stored(db, rid)[0] == "EXCEPTION"


def test_cancelled_override_changes_nothing(api, as_, db, fake):
    """Opening and cancelling the dialog sends no request: the record and the audit log stay as they were."""
    fake.rows = [row(DIYA, "Diya Nairr")]
    _, recs = run(api, as_, db)
    rid = recs[0]["ocr_record_id"]
    before, n = stored(db, rid), audit_total(db)
    records(api, as_, recs[0]["ocr_batch_id"])                                 # what the dialog reads
    assert stored(db, rid) == before and audit_total(db) == n


# --- fundamental failures cannot be overridden ----------------------------------------------------------------------

@pytest.mark.parametrize("bad, code", [
    (row("1RV99XX001", "Nobody"), "UNKNOWN_USN"),                              # USN of no existing student
    (row("IRV22CS001", "Aarav Sharma"), "INVALID_USN"),
    (row(None, "No Usn"), "MISSING_USN"),                                      # no identity at all
    (row(NEHA, "Neha Patil", confidence=0.5), "UNMATCHED_LOW_CONFIDENCE"),     # uncertain identity: never matched
    (row(NEHA, "Neha Patil", "ten"), "INVALID_POINTS"),
    (row(NEHA, "Neha Patil", None), "MISSING_POINTS"),
])
def test_blocking_issues_cannot_be_overridden(api, as_, db, fake, bad, code):
    fake.rows = [bad]
    _, recs = run(api, as_, db)
    rec = recs[0]
    assert code in rec["issues"] and code in rec["blocking_issues"] and rec["confirm_mode"] == "BLOCKED"
    n = audit_total(db)
    for body in (None, override(rec["issues"])):
        r = confirm(api, as_, rec["ocr_record_id"], body, expect=422)
        assert "cannot be overridden" in r["detail"]
    assert stored(db, rec["ocr_record_id"])[0] == "EXCEPTION" and audit_total(db) == n


def test_nonexistent_student_cannot_be_selected(api, as_, db, fake):
    fake.rows = [row("1RV99XX001", "Nobody")]
    _, recs = run(api, as_, db)
    r = api.patch(f"/ocr/records/{recs[0]['ocr_record_id']}", headers=as_(DEAN),
                  json={"matched_student_usn": "1RV99XX001"})
    assert r.status_code == 422 and "No student has the USN" in r.json()["detail"]


def test_corrected_points_make_the_record_confirmable(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil", "ten")]
    _, recs = run(api, as_, db)
    rid = recs[0]["ocr_record_id"]
    out = api.patch(f"/ocr/records/{rid}", headers=as_(DEAN), json={"extracted_points": "10"}).json()
    assert out["confirm_mode"] == "NORMAL"
    confirm(api, as_, rid)


def test_duplicate_participant_cannot_be_overridden(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil", number=1), row(NEHA, "Neha Patil", number=2)]
    _, recs = run(api, as_, db)
    for r in recs:
        assert r["blocking_issues"] == ["DUPLICATE_ROW"]
        confirm(api, as_, r["ocr_record_id"], override(["DUPLICATE_ROW"]), expect=422)


def test_existing_award_cannot_be_overridden(api, as_, db, fake):
    fake.rows = [row(AARAV_USN, "Aarav Sharm")]                         # also a name mismatch
    fake.title = "RoboWars 2026 - Robotics Club - Activity Points List"
    _, recs = run(api, as_, db, event=ROBOWARS)
    rec = recs[0]
    assert "POSSIBLE_DUPLICATE_AWARD" in rec["blocking_issues"]
    r = confirm(api, as_, rec["ocr_record_id"], override(rec["issues"]), expect=409)
    assert "never replaces" in r["detail"]


# --- the final commit -----------------------------------------------------------------------------------------------

def test_overridden_record_is_awarded_only_by_the_commit(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil", number=1), row(DIYA, "Diya Nairr", "12.5", number=2)]
    b, recs = run(api, as_, db)
    official = official_state(db)
    confirm(api, as_, by_usn(recs, NEHA)["ocr_record_id"])
    confirm(api, as_, by_usn(recs, DIYA)["ocr_record_id"], override(["NAME_MISMATCH"]))
    assert official_state(db) == official                                      # confirming is not awarding
    out = commit(api, as_, b["ocr_batch_id"])
    assert out["awards_created"] == 2
    from app.models import PointLedger
    award = db.scalar(select(PointLedger).where(PointLedger.ledger_id.in_(out["ledger_ids"]), PointLedger.usn == DIYA))
    assert award.points_awarded == Decimal("12.50") and award.source_type == "BULK_APPROVAL"


# --- the same file uploaded twice -----------------------------------------------------------------------------------

def test_reuploaded_file_names_the_earlier_batch(api, as_, db, fake):
    """Uploading an identical signed list again creates a new batch (not blocked), but its detail names the earlier
    batch of the same file so the Dean reviews only one of them. Other files and other batches are not listed."""
    fake.rows = [row(NEHA, "Neha Patil")]
    first = start(api, as_, signed_list(api, as_, db))["ocr_batch_id"]
    second = start(api, as_, signed_list(api, as_, db))["ocr_batch_id"]
    other = start(api, as_, signed_list(api, as_, db, label="a different list"))["ocr_batch_id"]
    assert [o["ocr_batch_id"] for o in batch(api, as_, second)["same_file_batches"]] == [first]
    assert [o["ocr_batch_id"] for o in batch(api, as_, first)["same_file_batches"]] == [second]
    assert batch(api, as_, other)["same_file_batches"] == []
    listed = api.get("/ocr/batches", headers=as_(DEAN)).json()
    listed = listed["items"] if isinstance(listed, dict) else listed
    assert all(b.get("same_file_batches") is None for b in listed)      # only the single-batch view computes it


# --- bulk confirmation with overrides -------------------------------------------------------------------------------

from test_ocr_association_bulk import REASON as ACK_REASON, preview, state  # noqa: E402

BULK_REASON = "Spellings on the signed list differ; each student checked against the register"


def bulk_body(ids, overrides=(), recs=None, reason=BULK_REASON, acknowledged=None):
    by_id = {r["ocr_record_id"]: r for r in (recs or [])}
    ack = acknowledged if acknowledged is not None else {str(i): by_id[i]["issues"] for i in overrides}
    return {"record_ids": list(ids), "override_record_ids": list(overrides), "acknowledged_warnings": ack,
            "override_reason": reason}


def bulk_post(api, as_, batch_id, body, expect=200, who=DEAN):
    r = api.post(f"/ocr/batches/{batch_id}/bulk-confirm", headers=as_(who), json=body)
    assert r.status_code == expect, r.text
    return r.json()


def warning_batch(api, as_, db, fake):
    """Neha clean, Diya name mismatch, Ishita read with low confidence and then identified by the Dean (so only
    LOW_CONFIDENCE remains), and an unknown USN."""
    fake.rows = [row(NEHA, "Neha Patil", number=1), row(DIYA, "Diya Nairr", number=2),
                 row(ISHITA, "Ishita Rao", confidence=0.5, number=3), row("1RV99XX001", "Nobody", number=4)]
    b, recs = run(api, as_, db)
    ishita = by_usn(recs, ISHITA)["ocr_record_id"]
    fixed = api.patch(f"/ocr/records/{ishita}", headers=as_(DEAN), json={"matched_student_usn": ISHITA})
    assert fixed.status_code == 200 and fixed.json()["issues"] == ["LOW_CONFIDENCE"], fixed.text
    return b["ocr_batch_id"], records(api, as_, b["ocr_batch_id"])


def test_bulk_preview_separates_normal_override_and_blocked(api, as_, db, fake):
    bid, recs = warning_batch(api, as_, db, fake)
    p = preview(api, as_, bid, [r["ocr_record_id"] for r in recs])
    assert [e["extracted_usn"] for e in p["eligible"]] == [NEHA]
    over = {e["extracted_usn"]: e for e in p["override_required"]}
    assert over[DIYA]["issues"] == ["NAME_MISMATCH"] and over[ISHITA]["issues"] == ["LOW_CONFIDENCE"]
    assert all(e["warnings"] and e["confirm_mode"] == "OVERRIDE" for e in over.values())
    [unknown] = p["excluded"]
    assert unknown["category"] == "IDENTITY" and unknown["reasons"][0]["code"] == "UNKNOWN_USN"
    assert p["summary"]["eligible"] == 1 and p["summary"]["override_required"] == 2 and p["summary"]["IDENTITY"] == 1


def test_mixed_bulk_confirmation_with_overrides(api, as_, db, fake):
    bid, recs = warning_batch(api, as_, db, fake)
    neha, diya, ishita = (by_usn(recs, u)["ocr_record_id"] for u in (NEHA, DIYA, ISHITA))
    unknown = by_usn(recs, "1RV99XX001")["ocr_record_id"]
    official = official_state(db)
    out = bulk_post(api, as_, bid, bulk_body([neha, diya, ishita], [diya, ishita], recs))
    assert sorted(out["confirmed_record_ids"]) == sorted([neha, diya, ishita])
    after = state(db, bid)
    assert after[unknown][0] == "EXCEPTION"                                      # never selected, never touched
    # one audit entry per record: the normal one plain, the overridden ones with their own warnings and the reason
    entries = {e.entity_id: e.new_values for e in audits(db, "OCR_RECORD_CONFIRMED")}
    assert entries[neha]["confirmed_with"] == "bulk-confirm" and "override" not in entries[neha]
    for rid, codes in ((diya, ["NAME_MISMATCH"]), (ishita, ["LOW_CONFIDENCE"])):
        assert entries[rid]["confirmed_with"] == "bulk-override"
        assert entries[rid]["override"] == {"warnings_overridden": codes, "reason": BULK_REASON, "acknowledged_by": DEAN}
    [batch_entry] = audits(db, "OCR_BATCH_BULK_CONFIRMED", bid)
    assert sorted(batch_entry.new_values["overridden_record_ids"]) == sorted([diya, ishita])
    assert batch_entry.new_values["override_reason"] == BULK_REASON
    assert "Diya" not in json.dumps(batch_entry.new_values) + json.dumps(entries[diya]["override"])
    # confirming is not awarding: the ledger changes only with the separate commit (after the unknown row is dismissed)
    assert official_state(db) == official
    assert api.post(f"/ocr/records/{unknown}/dismiss", headers=as_(DEAN), json={"reason": "NOT_A_PARTICIPANT"}).status_code == 200
    assert commit(api, as_, bid)["awards_created"] == 3


def test_bulk_override_refusals_confirm_nothing(api, as_, db, fake):
    bid, recs = warning_batch(api, as_, db, fake)
    neha, diya, ishita = (by_usn(recs, u)["ocr_record_id"] for u in (NEHA, DIYA, ISHITA))
    unknown = by_usn(recs, "1RV99XX001")["ocr_record_id"]
    before, n = state(db, bid), audit_total(db)
    # a warning record sent without an override
    assert "confirm with an override" in bulk_post(api, as_, bid, bulk_body([neha, diya]), 409)["detail"]
    # no reason / a meaningless reason for the overrides
    assert "reason" in bulk_post(api, as_, bid, bulk_body([neha, diya], [diya], recs, reason=""), 422)["detail"]
    assert "reason" in bulk_post(api, as_, bid, bulk_body([diya], [diya], recs, reason="ok ok ok"), 422)["detail"]
    # warnings acknowledged that are not the record's own
    assert "not what was acknowledged" in bulk_post(
        api, as_, bid, bulk_body([neha, diya], [diya], acknowledged={str(diya): ["LOW_CONFIDENCE"]}), 409)["detail"]
    # an override for a record that is not selected
    assert "not selected" in bulk_post(api, as_, bid, bulk_body([neha], [diya], recs), 422)["detail"]
    # a clean record sent as an override
    assert "without an override" in bulk_post(
        api, as_, bid, bulk_body([neha], [neha], acknowledged={str(neha): []}), 409)["detail"]
    # a record that needs identity resolution can never be overridden, even next to good ones
    out = bulk_post(api, as_, bid, bulk_body([neha, diya, unknown], [diya, unknown], recs), 409)
    assert "cannot be overridden" in out["detail"] and f"#{unknown}" in out["detail"]
    assert state(db, bid) == before and audit_total(db) == n
    # not the Dean (their logins are audited, so only the records are compared here)
    for who in (HOD, ROBOTICS, AARAV):
        bulk_post(api, as_, bid, bulk_body([neha, diya], [diya], recs), 403, who=who)
    assert state(db, bid) == before


def test_bulk_override_waits_for_the_event_acknowledgment(api, as_, db, fake):
    fake.title = "RoboWars 2026 - Coding Club - Activity Points List"            # does not name the tagged event
    fake.rows = [row(NEHA, "Neha Patil", number=1), row(DIYA, "Diya Nairr", number=2)]
    b, recs = run(api, as_, db)
    bid = b["ocr_batch_id"]
    neha, diya = by_usn(recs, NEHA)["ocr_record_id"], by_usn(recs, DIYA)["ocr_record_id"]
    p = preview(api, as_, bid, [neha, diya])
    assert p["summary"]["PAUSED"] == 2 and not p["eligible"] and not p["override_required"]
    assert "not acknowledged" in bulk_post(api, as_, bid, bulk_body([neha, diya], [diya], recs), 409)["detail"]
    assert api.post(f"/ocr/batches/{bid}/acknowledge-event-mismatch", headers=as_(DEAN),
                    json={"reason": ACK_REASON}).status_code == 200
    p = preview(api, as_, bid, [neha, diya])
    assert len(p["eligible"]) == 1 and len(p["override_required"]) == 1
    assert bulk_post(api, as_, bid, bulk_body([neha, diya], [diya], recs))["records_confirmed"] == 2
