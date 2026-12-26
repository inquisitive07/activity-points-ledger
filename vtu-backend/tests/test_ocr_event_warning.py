"""Batch-level event warnings and their acknowledgment (CLAUDE.md 9.3, 9.4, 9.5, 12.3).

An event/club mismatch between the signed list's title and the event it is tagged to is ONE fact about the batch. It
is stored once (extracted_metadata.batch_warnings), shown once, and must be acknowledged by the Dean with a reason
before any record is confirmed or the batch committed. It is never copied onto the participant rows, and
acknowledging it never makes an invalid row valid or skips a per-row or commit check.

Uses the fake extractor of test_ocr.py (no OCR model). Seed facts: Aarav (1RV22CS001) and Diya (1RV22IS014) hold
ACTIVE RoboWars awards; nobody holds a Cloud Computing Workshop award; that workshop is a Coding Club event.
"""
from decimal import Decimal

from sqlalchemy import func, select

from app.models import Document, OcrBatch, OcrRecord, PointLedger
from app.ocr.validation import batch_warnings, reason_problem, unacknowledged_warnings
from test_ocr import (AARAV_USN, CLOUD, CLOUD_TITLE, DEAN, ISHITA, KARTHIK, NEHA, ROBOTICS, ROBOWARS, ROBO_TITLE,  # noqa: F401
                      api, as_, audits, batch, by_usn, commit, counts, event_id, fake, good_rows, official_state,
                      records, row, run)

DIYA = "1RV22IS014"
MISMATCH_TITLE = "RoboWars 2026 - Coding Club - Activity Points List"   # names another event, but the right club
REASON = "OCR misread the title; the list was checked against the club's request letter"


def mismatched(api, as_, db, fake, rows=None, title=MISMATCH_TITLE, event=CLOUD):
    fake.rows, fake.title = rows if rows is not None else good_rows(), title
    return run(api, as_, db, event)


def acknowledge(api, as_, batch_id, reason=REASON, expect=200, who=DEAN):
    r = api.post(f"/ocr/batches/{batch_id}/acknowledge-event-mismatch", headers=as_(who), json={"reason": reason})
    assert r.status_code == expect, r.text
    return r.json()


def confirm_record(api, as_, record_id, expect=200):
    r = api.post(f"/ocr/records/{record_id}/confirm", headers=as_(DEAN))
    assert r.status_code == expect, r.text
    return r.json()


def confirm_valid(api, as_, batch_id, expect=200):
    r = api.post(f"/ocr/batches/{batch_id}/confirm-valid", headers=as_(DEAN))
    assert r.status_code == expect, r.text
    return r.json()


# --- matching and mismatching titles -------------------------------------------------------------------------------

def test_matching_title_has_no_warning_and_needs_no_acknowledgment(api, as_, db, fake):
    b, recs = run(api, as_, db)
    assert b["batch_warnings"] == [] and b["event_acknowledgment"] is None
    assert b["event_acknowledgment_required"] is False
    r = acknowledge(api, as_, b["ocr_batch_id"], expect=409)
    assert "no event warning" in r["detail"]
    assert audits(db, "OCR_EVENT_MISMATCH_ACKNOWLEDGED") == []
    assert confirm_record(api, as_, recs[0]["ocr_record_id"])["validation_status"] == "CONFIRMED"   # no gate


def test_mismatching_title_is_one_batch_level_warning(api, as_, db, fake):
    b, recs = mismatched(api, as_, db, fake)
    assert [w["code"] for w in b["batch_warnings"]] == ["EVENT_MISMATCH"]
    assert b["batch_warnings"][0]["acknowledgeable"] is True
    assert "tagged to 'Cloud Computing Workshop'" in b["batch_warnings"][0]["message"]
    assert b["event_acknowledgment_required"] is True and b["event_acknowledgment"] is None
    assert b["extracted_metadata"]["event_check"]["event_status"] == "MISMATCH"
    assert "batch_problems" not in b["extracted_metadata"]           # replaced by the structured warnings
    # No participant row carries the event text, none is an exception because of it.
    assert all(r["validation_status"] == "VALID" and r["validation_message"] is None and r["issues"] == []
               for r in recs)
    assert b["record_counts"]["EXCEPTION"] == 0 and b["issue_counts"] == {}
    assert (b["valid_records"], b["exception_count"]) == (3, 0)
    ready = audits(db, "OCR_BATCH_REVIEW_READY", b["ocr_batch_id"])[0]
    assert ready.new_values["batch_warning_codes"] == ["EVENT_MISMATCH"]


def test_mismatch_over_many_rows_adds_no_per_record_error(api, as_, db, fake):
    rows = [row(f"1RV99XX{n:03d}", f"Person {n}", number=n) for n in range(1, 151)]       # 150 unknown students
    b, recs = mismatched(api, as_, db, fake, rows=rows)
    assert len(recs) == 150 and len(b["batch_warnings"]) == 1
    assert all(r["issues"] == ["UNKNOWN_USN"] for r in recs)          # each row: its own single problem only
    assert all("mismatch" not in r["validation_message"].lower() for r in recs)
    assert b["issue_counts"] == {"UNKNOWN_USN": 150}                  # no EVENT_MISMATCH counter at all


def test_acknowledgeable_warning_kinds(api, as_, db, fake):
    b, _ = mismatched(api, as_, db, fake, title="Activity Points List")                  # event not found in the text
    assert [w["code"] for w in b["batch_warnings"]] == ["UNMATCHED_EVENT"] and b["event_acknowledgment_required"]
    b, _ = mismatched(api, as_, db, fake, title="RoboWars 2026 - Robotics Club")          # wrong event and wrong club
    assert sorted(w["code"] for w in b["batch_warnings"]) == ["CLUB_MISMATCH", "EVENT_MISMATCH"]
    ack = acknowledge(api, as_, b["ocr_batch_id"])
    assert ack["event_acknowledgment"]["warning_codes"] == ["CLUB_MISMATCH", "EVENT_MISMATCH"]
    assert ack["event_acknowledgment_required"] is False


# --- acknowledging: reason ------------------------------------------------------------------------------------------

def test_acknowledgment_needs_a_meaningful_reason(api, as_, db, fake):
    b, _ = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    for reason in ["", "   ", "ok", "fine", "same as before", "yes yes yes yes yes yes yes", "x" * 5, None]:
        r = api.post(f"/ocr/batches/{bid}/acknowledge-event-mismatch", headers=as_(DEAN), json={"reason": reason})
        assert r.status_code == 422, (reason, r.text)
    assert api.post(f"/ocr/batches/{bid}/acknowledge-event-mismatch", headers=as_(DEAN), json={}).status_code == 422
    assert api.post(f"/ocr/batches/{bid}/acknowledge-event-mismatch", headers=as_(DEAN),
                    json={"reason": REASON, "extra": 1}).status_code == 422
    assert api.post(f"/ocr/batches/{bid}/acknowledge-event-mismatch", headers=as_(DEAN),
                    json={"reason": REASON + " x" * 600}).status_code == 422          # too long
    after = batch(api, as_, bid)
    assert after["event_acknowledgment"] is None and after["event_acknowledgment_required"] is True
    assert audits(db, "OCR_EVENT_MISMATCH_ACKNOWLEDGED") == []


def test_reason_rules():
    assert reason_problem(REASON) is None
    assert reason_problem("Title read wrongly by the scanner") is None
    assert all(reason_problem(r) for r in (None, "", "short one", "aaaa aaaa aaaa aaaa", "no no no no no no no no"))


# --- acknowledging: audit and persistence -------------------------------------------------------------------------

def test_acknowledgment_is_stored_audited_and_persists(api, as_, db, fake):
    b, recs = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    out = acknowledge(api, as_, bid, reason=f"  {REASON}  ")
    ack = out["event_acknowledgment"]
    assert ack["acknowledged_by"] == DEAN and ack["reason"] == REASON and ack["acknowledged_at"]
    assert ack["event_id"] == event_id(db, CLOUD) and ack["warning_codes"] == ["EVENT_MISMATCH"]
    assert ack["warnings"] == [w["message"] for w in out["batch_warnings"]]
    assert out["event_acknowledgment_required"] is False and out["status"] == "REVIEW"

    entries = audits(db, "OCR_EVENT_MISMATCH_ACKNOWLEDGED", bid)
    assert len(entries) == 1
    e = entries[0]
    assert (e.user_email, e.entity_type, e.entity_id) == (DEAN, "ocr_batch", bid)
    assert e.old_values == {"event_acknowledgment": None}
    assert e.new_values["event_acknowledgment"]["reason"] == REASON
    assert e.new_values["event_acknowledgment"]["warning_codes"] == ["EVENT_MISMATCH"]

    # Persisted in the batch row itself, so it survives a refresh, a re-read and the list endpoint.
    stored = db.get(OcrBatch, bid).extracted_metadata["event_acknowledgment"]
    assert stored == ack
    assert batch(api, as_, bid)["event_acknowledgment"] == ack
    listed = next(x for x in api.get("/ocr/batches", headers=as_(DEAN)).json() if x["ocr_batch_id"] == bid)
    assert listed["event_acknowledgment"] == ack and listed["event_acknowledgment_required"] is False

    # ... and across later review operations.
    first, second = recs[0]["ocr_record_id"], recs[1]["ocr_record_id"]
    confirm_record(api, as_, first)
    assert api.post(f"/ocr/records/{second}/dismiss", headers=as_(DEAN), json={"reason": "NOT_A_PARTICIPANT"}).status_code == 200
    assert api.post(f"/ocr/records/{second}/reopen", headers=as_(DEAN)).status_code == 200
    assert api.patch(f"/ocr/records/{second}", headers=as_(DEAN), json={"extracted_points": "12"}).status_code == 200
    after = batch(api, as_, bid)
    assert after["event_acknowledgment"] == ack and after["event_acknowledgment_required"] is False


def test_acknowledgment_cannot_be_given_twice_or_edited(api, as_, db, fake):
    b, _ = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    first = acknowledge(api, as_, bid)["event_acknowledgment"]
    r = acknowledge(api, as_, bid, reason="A different explanation of the same warning", expect=409)
    assert "already been acknowledged" in r["detail"]
    assert batch(api, as_, bid)["event_acknowledgment"] == first
    assert len(audits(db, "OCR_EVENT_MISMATCH_ACKNOWLEDGED", bid)) == 1


def test_only_the_dean_can_acknowledge_and_only_during_review(api, as_, db, fake):
    b, _ = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    acknowledge(api, as_, bid, expect=403, who=ROBOTICS)
    assert api.post(f"/ocr/batches/{bid}/acknowledge-event-mismatch", json={"reason": REASON}).status_code == 401
    acknowledge(api, as_, 999999, expect=404)
    assert batch(api, as_, bid)["event_acknowledgment"] is None
    # Not in REVIEW (committed): the stored state is final.
    done, recs = mismatched(api, as_, db, fake, event=CLOUD)
    acknowledge(api, as_, done["ocr_batch_id"])
    confirm_valid(api, as_, done["ocr_batch_id"])
    commit(api, as_, done["ocr_batch_id"])
    r = acknowledge(api, as_, done["ocr_batch_id"], expect=409)
    assert "COMMITTED" in r["detail"]


def test_untagged_list_cannot_be_acknowledged(api, as_, db, fake):
    b, recs = run(api, as_, db, event=None)
    assert b["batch_warnings"][0]["acknowledgeable"] is False and b["event_acknowledgment_required"] is False
    r = acknowledge(api, as_, b["ocr_batch_id"], expect=409)
    assert "not tagged to an event" in r["detail"]
    confirm_record(api, as_, recs[0]["ocr_record_id"], expect=422)
    assert "not tagged" in confirm_valid(api, as_, b["ocr_batch_id"], expect=422)["detail"]
    assert commit(api, as_, b["ocr_batch_id"], expect=422)["detail"]


# --- the gate: nothing proceeds without the acknowledgment --------------------------------------------------------

def test_cannot_confirm_or_commit_without_acknowledgment(api, as_, db, fake):
    b, recs = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    before = official_state(db)
    r = confirm_record(api, as_, recs[0]["ocr_record_id"], expect=409)
    assert "not acknowledged" in r["detail"] and "Event mismatch" in r["detail"]
    assert "not acknowledged" in confirm_valid(api, as_, bid, expect=409)["detail"]
    assert "not acknowledged" in commit(api, as_, bid, expect=409)["detail"]
    # Dismissing and correcting do not move a record toward an award, so they stay available.
    assert api.post(f"/ocr/records/{recs[2]['ocr_record_id']}/dismiss", headers=as_(DEAN), json={"reason": "NOT_A_PARTICIPANT"}).status_code == 200
    assert api.patch(f"/ocr/records/{recs[1]['ocr_record_id']}", headers=as_(DEAN),
                     json={"extracted_points": "11"}).status_code == 200
    after = records(api, as_, bid)
    assert [r["validation_status"] for r in after] == ["VALID", "VALID", "DISMISSED"]      # nothing was confirmed
    assert official_state(db) == before and audits(db, "OCR_RECORD_CONFIRMED", recs[0]["ocr_record_id"]) == []


def test_after_acknowledgment_the_normal_flow_commits(api, as_, db, fake):
    b, _ = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    before = official_state(db)
    acknowledge(api, as_, bid)
    assert official_state(db) == before                              # acknowledging awards nothing
    assert confirm_valid(api, as_, bid)["records_confirmed"] == 3
    out = commit(api, as_, bid)
    assert out["awards_created"] == 3 and out["batch"]["status"] == "COMMITTED"
    assert out["batch"]["event_acknowledgment"]["reason"] == REASON       # kept on the committed batch
    commit(api, as_, bid, expect=409)                                      # a second commit is still refused


def test_acknowledgment_is_bound_to_the_event_it_was_given_for(api, as_, db, fake):
    b, recs = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    acknowledge(api, as_, bid)
    db.get(Document, b["document_id"]).event_id = event_id(db, ROBOWARS)      # the tag changed after the Dean agreed
    db.commit()                      # committed (like test_ocr.tamper): a refused request rolls back the session
    now = batch(api, as_, bid)
    assert now["event_acknowledgment_required"] is True
    assert "not acknowledged" in confirm_record(api, as_, recs[0]["ocr_record_id"], expect=409)["detail"]
    assert "not acknowledged" in commit(api, as_, bid, expect=409)["detail"]


# --- the acknowledgment bypasses nothing --------------------------------------------------------------------------

def invalid_rows():
    return [row(NEHA, "Neha Patil", number=1),                                 # valid
            row(DIYA, "Diya Nair", number=2),                                  # valid
            row(ISHITA, "Someone Else", number=3),                             # name mismatch
            row("1RV99ZZ001", "Nobody Known", number=4),                       # unknown student
            row("1RV22CS00O", "Bad Usn", number=5),                            # invalid USN format (letter O)
            row(None, "No Usn", number=6),                                     # missing USN
            row(KARTHIK, "Karthik Bhat", points="", number=7),                 # missing points
            row(AARAV_USN, "Aarav Sharma", number=8),                          # duplicate rows
            row(AARAV_USN, "Aarav Sharma", number=9)]


def test_acknowledgment_does_not_make_invalid_records_valid(api, as_, db, fake):
    b, _ = mismatched(api, as_, db, fake, rows=invalid_rows())
    bid = b["ocr_batch_id"]
    expected = {1: [], 2: [], 3: ["NAME_MISMATCH"], 4: ["UNKNOWN_USN"], 5: ["INVALID_USN"], 6: ["MISSING_USN"],
                7: ["MISSING_POINTS"], 8: ["DUPLICATE_ROW"], 9: ["DUPLICATE_ROW"]}

    def state():
        return {r["row_number"]: (r["validation_status"], r["issues"]) for r in records(api, as_, bid)}
    want = {n: ("EXCEPTION" if codes else "VALID", codes) for n, codes in expected.items()}
    assert state() == want
    issues_before = batch(api, as_, bid)["issue_counts"]
    assert "EVENT_MISMATCH" not in issues_before

    acknowledge(api, as_, bid)
    assert state() == want                                                    # nothing flipped
    assert batch(api, as_, bid)["issue_counts"] == issues_before

    # The per-record refusals are the same as without a mismatch.
    recs = {r["row_number"]: r["ocr_record_id"] for r in records(api, as_, bid)}
    assert "Select the matched student" in confirm_record(api, as_, recs[4], expect=422)["detail"]
    assert "Select the matched student" in confirm_record(api, as_, recs[5], expect=422)["detail"]
    assert "Select the matched student" in confirm_record(api, as_, recs[6], expect=422)["detail"]
    assert "Enter the points" in confirm_record(api, as_, recs[7], expect=422)["detail"]
    # confirm-valid takes only the two clean rows; every exception still needs its own decision.
    assert sorted(confirm_valid(api, as_, bid)["confirmed_record_ids"]) == sorted([recs[1], recs[2]])
    assert state()[3] == ("EXCEPTION", ["NAME_MISMATCH"])
    # The batch cannot be committed while exceptions are undecided.
    assert "have not been reviewed" in commit(api, as_, bid, expect=409)["detail"]
    for n in (3, 4, 5, 6, 7, 8, 9):
        assert api.post(f"/ocr/records/{recs[n]}/dismiss", headers=as_(DEAN), json={"reason": "NOT_A_PARTICIPANT"}).status_code == 200
    out = commit(api, as_, bid)
    assert out["awards_created"] == 2 and out["records_dismissed"] == 7
    assert {r.matched_student_usn for r in db.scalars(select(OcrRecord).where(
        OcrRecord.ocr_batch_id == bid, OcrRecord.validation_status == "CONFIRMED"))} == {NEHA, DIYA}


def test_acknowledgment_does_not_bypass_duplicate_award_detection(api, as_, db, fake):
    rows = [row(AARAV_USN, "Aarav Sharma", number=1), row(NEHA, "Neha Patil", number=2)]
    b, recs = mismatched(api, as_, db, fake, rows=rows, title=CLOUD_TITLE, event=ROBOWARS)    # list for RoboWars
    bid = b["ocr_batch_id"]
    assert sorted(w["code"] for w in b["batch_warnings"]) == ["CLUB_MISMATCH", "EVENT_MISMATCH"]
    acknowledge(api, as_, bid)
    aarav, neha = by_usn(records(api, as_, bid), AARAV_USN), by_usn(records(api, as_, bid), NEHA)
    assert aarav["validation_status"] == "EXCEPTION" and aarav["issues"] == ["POSSIBLE_DUPLICATE_AWARD"]
    assert neha["validation_status"] == "VALID"
    assert "never replaces" in confirm_record(api, as_, aarav["ocr_record_id"], expect=409)["detail"]
    assert confirm_valid(api, as_, bid)["confirmed_record_ids"] == [neha["ocr_record_id"]]


def test_acknowledged_batch_keeps_the_commit_safeguards(api, as_, db, fake):
    """An ACTIVE award that appears after confirmation still aborts the whole commit, acknowledged or not."""
    b, _ = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    acknowledge(api, as_, bid)
    confirm_valid(api, as_, bid)
    db.add(PointLedger(usn=NEHA, event_id=event_id(db, CLOUD), points_awarded=Decimal(10), award_date=func.current_date(),
                       source_type="BULK_APPROVAL", source_ocr_batch_id=bid, approved_by=DEAN,
                       approved_at=func.now(), status="ACTIVE"))
    db.commit()
    before = counts(db)
    r = commit(api, as_, bid, expect=409)
    assert f"{NEHA} already has an ACTIVE award for '{CLOUD}'" in r["detail"]
    assert counts(db) == before                                                # all or nothing: no other award added
    assert batch(api, as_, bid)["status"] == "REVIEW"


# --- batches processed before this change -------------------------------------------------------------------------

def test_legacy_batch_with_event_text_on_every_record(api, as_, db, fake):
    """An older batch stored the warning as sentences (batch_problems) and copied it onto every row."""
    b, recs = mismatched(api, as_, db, fake)
    bid = b["ocr_batch_id"]
    ob = db.get(OcrBatch, bid)
    meta = dict(ob.extracted_metadata)
    sentences = [w["message"] for w in meta.pop("batch_warnings")]
    ob.extracted_metadata = {**meta, "batch_problems": sentences}
    for rec in db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == bid)):
        rec.validation_status, rec.validation_message = "EXCEPTION", "; ".join(sentences)
    db.commit()                      # committed (like test_ocr.tamper): a refused request rolls back the session

    legacy = batch(api, as_, bid)
    assert [(w["code"], w["acknowledgeable"]) for w in legacy["batch_warnings"]] == [("EVENT_MISMATCH", True)]
    assert legacy["event_acknowledgment_required"] is True and legacy["issue_counts"] == {"EVENT_MISMATCH": 3}
    assert "not acknowledged" in confirm_valid(api, as_, bid, expect=409)["detail"]

    acknowledge(api, as_, bid)                   # re-validation drops the copied sentence; own problems would stay
    after = records(api, as_, bid)
    assert [(r["validation_status"], r["validation_message"]) for r in after] == [("VALID", None)] * 3
    assert audits(db, "OCR_EVENT_MISMATCH_ACKNOWLEDGED", bid)[0].new_values["revalidated_records"]


# --- unit level --------------------------------------------------------------------------------------------------

def test_warning_helpers():
    ack = {"event_id": 7, "warning_codes": ["EVENT_MISMATCH"]}
    warn = {"batch_warnings": [{"code": "EVENT_MISMATCH", "message": "m", "acknowledgeable": True}]}
    assert unacknowledged_warnings(warn, 7) == warn["batch_warnings"]
    assert unacknowledged_warnings({**warn, "event_acknowledgment": ack}, 7) == []
    assert unacknowledged_warnings({**warn, "event_acknowledgment": ack}, 8) == warn["batch_warnings"]
    more = {"batch_warnings": warn["batch_warnings"] + [{"code": "CLUB_MISMATCH", "message": "c", "acknowledgeable": True}],
            "event_acknowledgment": ack}
    assert [w["code"] for w in unacknowledged_warnings(more, 7)] == ["EVENT_MISMATCH", "CLUB_MISMATCH"]
    assert unacknowledged_warnings({"batch_warnings": [{"code": "UNMATCHED_EVENT", "message": "u",
                                                        "acknowledgeable": False}]}, None) == []
    assert unacknowledged_warnings(None, None) == [] and batch_warnings(None) == []
    legacy = {"batch_problems": ["Event mismatch: a", "Club mismatch: b"], "event_check": {"event_status": "MISMATCH"}}
    assert [w["code"] for w in batch_warnings(legacy)] == ["EVENT_MISMATCH", "CLUB_MISMATCH"]
    untagged = {"batch_problems": ["Unmatched event: not tagged"], "event_check": {"event_status": "NO_EVENT_TAG"}}
    assert batch_warnings(untagged)[0]["acknowledgeable"] is False
