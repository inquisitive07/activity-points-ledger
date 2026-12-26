"""Manual event/club association, event/club detection, and bulk confirmation of OCR records (CLAUDE.md 9.3-9.5,
12.1-12.3).

Uses the fake extractor of test_ocr.py (no OCR model) and the seeded test database (vtu_ledger_test). Seed facts: the
Cloud Computing Workshop is a Coding Club event nobody has an award for; Blood Donation Drive is a non-club event;
Aarav (1RV22CS001) holds an ACTIVE RoboWars award.
"""
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, Club, Document, Event, OcrRecord
from app.ocr.association import compare, extract_candidates, name_key
from test_ocr import (AARAV_USN, CLOUD, CLOUD_TITLE, DEAN, HOD, AARAV, ISHITA, KARTHIK, NEHA, ROBOTICS, ROBOWARS,  # noqa: F401
                      FakeExtractor, api, as_, audits, batch, by_usn, checked_points, event_id, fake, good_rows, official_state,
                      records, row, signed_list)

DIYA = "1RV22IS014"
BLOOD = "Blood Donation Drive"
REASON = "Checked against the club's request letter; the list belongs to this event"
# The opening of the real Rush Hours 6.0 letter, as OCR read it (batch 13 of the development data).
RUSH_LINES = [
    "ROTARACT CLUB OF RVCE", "(Sponsored by Rotary Bangalore South)", "R.I. District - 3191",
    "RV College Of Engineering", "Rtr. Pratham M Pimpalshende Date: 11th March 2026",
    "Subject: Request for AICTE Activity Points for our event RUSH HOURS",
    "We request activity points for the participants of Rush Hours 6.0 which was a 5 day long event.",
    "Rtr. Amitansh Gupta Rotaract Club of R.V.C.E.", "Rush Hours 6.0", "Event Overview",
    "Rush Hours 6.0, organised by the Rotaract Club of R.V. College of Engineering (RVCE)", "Rush Hours 6.0",
]


def with_lines(fake: FakeExtractor, lines: list[str]) -> None:
    """Make the fake extractor return these title lines, as the real table parser does."""
    fake.title = " ".join(lines)
    original = FakeExtractor.extract

    def extract(data, mime_type, progress=None):
        ex = original(fake, data, mime_type, progress)
        ex.metadata = {**ex.metadata, "title_lines": lines}
        return ex
    fake.extract = extract


def start(api, as_, document_id, association=None, expect=202, who=DEAN):
    body = {"document_id": document_id, **({"association": association} if association is not None else {})}
    r = api.post("/ocr/batches", headers=as_(who), json=body)
    assert r.status_code == expect, r.text
    return r.json()


def run(api, as_, db, event=CLOUD, association=None):
    created = start(api, as_, signed_list(api, as_, db, event), association)
    return batch(api, as_, created["ocr_batch_id"]), records(api, as_, created["ocr_batch_id"])


def manual(event_name="Rush Hours 6.0", club=None):
    a = {"event_mode": "MANUAL", "manual_event_name": event_name}
    if club:
        a.update(club_mode="MANUAL", manual_club_name=club)
    return a


def counts_of(db):
    return db.scalar(select(func.count(Event.event_id))), db.scalar(select(func.count(Club.club_id)))


def club_id(db, name):
    return db.scalar(select(Club.club_id).where(Club.club_name == name))


# --- name comparison and candidate extraction (pure functions) ------------------------------------------------------

@pytest.mark.parametrize("a, b, level", [
    ("Rotaract Club of R.V.C.E.", "rotaract club of rvce", "EXACT"),
    ("Rotaract Club of R.V. College of Engineering", "Rotaract Club of RVCE", "EXACT"),
    ("  Rush   Hours, 6.0 ", "rush hours 6.0", "EXACT"),
    ("Rush Hours 6.0", "RUSH HOURS", "PARTIAL"),                     # edition differs
    ("Campus Clean-up Drive 10301632", "Campus Clean-up Drive", "PARTIAL"),
    ("Rotaract Club", "Rotaract Club of RVCE", "PARTIAL"),            # one inside the other
    ("NSS", "National Service Scheme", "PARTIAL"),                    # abbreviation
    ("Campus Clean-up Drive", "Rush Hours 6.0", None),
    ("Robotics Club", "Coding Club", None),                           # "club" alone identifies nothing
    ("Bot Sumo 10301644", "RoboWars 2026", None),
])
def test_compare_levels(a, b, level):
    got = compare(a, b)
    assert (got[0] if got else None) == level
    if got:
        assert got[1]                                                 # always a reason, never a score


def test_candidates_of_the_rush_hours_letter():
    found = extract_candidates(RUSH_LINES)
    assert found["events"][0]["text"] == "Rush Hours 6.0"
    assert found["events"][0]["mentions"] >= 4
    assert any("our event" in e for e in found["events"][0]["evidence"])
    assert name_key(found["clubs"][0]["text"]) == "rotaract club of rvce"      # any of its spellings
    assert any("letterhead" in e for e in found["clubs"][0]["evidence"])
    assert any("organiser" in e for e in found["clubs"][0]["evidence"])
    # the sponsor and the institution are never taken for the organising club
    excluded = {e["text"]: e["role"] for e in found["excluded"]}
    assert excluded.get("Rotary Bangalore South") == "SPONSOR"
    assert "INSTITUTION" in excluded.values()
    assert all("rotary" not in name_key(c["text"]) for c in found["clubs"])
    assert all(name_key(c["text"]) != "rvce" for c in found["clubs"])


def test_generic_titles_give_no_candidates():
    assert extract_candidates(["Activity Points List", "Sl No Name USN Points"])["events"] == []
    assert extract_candidates([])["events"] == [] and extract_candidates([])["clubs"] == []


def test_quoted_title_over_a_line_break_and_organiser_without_club_word():
    found = extract_candidates(['Subject: Request for Activity Points for Participants of the Event -', '"Unchained"',
                                'participants of the event "Unchained" organized by the RAAG in collaboration with',
                                'The RAAG Club volunteers'])
    assert found["events"][0]["text"] == "Unchained"
    assert found["clubs"][0]["text"] == "RAAG Club"


# --- association at batch creation ----------------------------------------------------------------------------------

def test_existing_event_selection_is_stored_and_matched(api, as_, db, fake):
    b, _ = run(api, as_, db, association={"event_mode": "EXISTING"})
    assert b["association"]["event_mode"] == "EXISTING" and b["association"]["set_by"] == DEAN
    check = b["extracted_metadata"]["event_check"]
    assert check["version"] == 2 and check["event"]["mode"] == "EXISTING"
    assert check["event"]["match"] == "MATCHED" and check["event_status"] == "MATCHED"
    assert check["club"]["mode"] == "EVENT" and check["club"]["name"] == "Coding Club"
    assert check["club"]["match"] == "MATCHED" and b["batch_warnings"] == []
    created = audits(db, "OCR_BATCH_CREATED", b["ocr_batch_id"])[0]
    assert created.new_values["association"]["event_mode"] == "EXISTING"


def test_batch_without_association_behaves_as_before(api, as_, db, fake):
    b, _ = run(api, as_, db)
    assert b["association"] is None
    assert b["extracted_metadata"]["event_check"]["event"]["match"] == "MATCHED"


def test_manual_event_and_club_entry(api, as_, db, fake):
    before = counts_of(db)
    with_lines(fake, RUSH_LINES)
    b, recs = run(api, as_, db, event=None, association=manual(club="Rotaract Club of RVCE"))
    assert b["event_id"] is None and b["event_name"] is None             # no event record, none created
    assert b["association"]["manual_event_name"] == "Rush Hours 6.0"
    assert b["association"]["manual_club_name"] == "Rotaract Club of RVCE"
    check = b["extracted_metadata"]["event_check"]
    assert check["event_status"] == "NO_EVENT_TAG"
    assert check["event"]["mode"] == "MANUAL" and check["event"]["match"] == "MATCHED"
    assert check["event"]["candidates"][0]["text"] == "Rush Hours 6.0"
    assert check["event"]["candidates"][0]["registered_matches"] == []    # not a registered event
    assert check["club"]["mode"] == "MANUAL" and check["club"]["match"] == "MATCHED"
    assert {"text": "Rotary Bangalore South", "role": "SPONSOR"}.items() <= \
        next(e for e in check["club"]["excluded"] if e["role"] == "SPONSOR").items()
    [warning] = b["batch_warnings"]
    assert warning["acknowledgeable"] is False and "manually entered name 'Rush Hours 6.0'" in warning["message"]
    # A manual name is a reference only: nothing of this list can be confirmed or committed.
    bid = b["ocr_batch_id"]
    r = api.post(f"/ocr/records/{recs[0]['ocr_record_id']}/confirm", headers=as_(DEAN))
    assert r.status_code == 422 and "not tagged to an event" in r.json()["detail"]
    assert api.post(f"/ocr/batches/{bid}/confirm-valid", headers=as_(DEAN)).status_code == 422
    assert api.post(f"/ocr/batches/{bid}/acknowledge-event-mismatch", headers=as_(DEAN),
                    json={"reason": REASON}).status_code == 409
    assert api.post(f"/ocr/batches/{bid}/commit", headers=as_(DEAN)).status_code == 422
    assert counts_of(db) == before
    assert db.scalar(select(Document.event_id).where(Document.document_id == b["document_id"])) is None


def test_existing_club_selection_for_a_non_club_event(api, as_, db, fake):
    fake.title = "Blood Donation Drive - NSS Unit - Activity Points List"
    nss = club_id(db, "NSS Unit")
    b, _ = run(api, as_, db, event=BLOOD, association={"event_mode": "EXISTING", "club_mode": "EXISTING",
                                                       "club_id": nss})
    assert b["association"]["club_id"] == nss and b["association"]["club_name"] == "NSS Unit"
    club = b["extracted_metadata"]["event_check"]["club"]
    assert (club["mode"], club["name"], club["match"]) == ("EXISTING", "NSS Unit", "MATCHED")
    assert b["batch_warnings"] == []


def test_manual_club_on_a_non_club_event_that_names_another_club(api, as_, db, fake):
    fake.title = "Blood Donation Drive - Robotics Club - Activity Points List"
    b, _ = run(api, as_, db, event=BLOOD, association={"event_mode": "EXISTING", "club_mode": "MANUAL",
                                                       "manual_club_name": "Red Cross Society"})
    club = b["extracted_metadata"]["event_check"]["club"]
    assert (club["mode"], club["match"]) == ("MANUAL", "MISMATCH")
    msg = {w["code"]: w["message"] for w in b["batch_warnings"]}["CLUB_MISMATCH"]
    assert "you associated 'Red Cross Society'" in msg and "'Robotics Club'" in msg


def test_club_of_a_club_event_comes_from_the_event(api, as_, db, fake):
    doc = signed_list(api, as_, db, CLOUD)
    r = start(api, as_, doc, {"event_mode": "EXISTING", "club_mode": "EXISTING",
                              "club_id": club_id(db, "Robotics Club")}, expect=422)
    assert "its club comes from the event record" in r["detail"]
    start(api, as_, doc, {"event_mode": "EXISTING", "club_mode": "MANUAL", "manual_club_name": "Anything"},
          expect=422)
    b = start(api, as_, doc, {"event_mode": "EXISTING", "club_mode": "EXISTING",
                              "club_id": club_id(db, "Coding Club")})
    assert b["association"]["club_name"] == "Coding Club"


def test_association_must_fit_the_document(api, as_, db, fake):
    untagged, tagged = signed_list(api, as_, db, None), signed_list(api, as_, db, CLOUD)
    before = (counts_of(db), db.scalar(select(func.count(AuditLog.audit_id))))
    assert "not tagged to an event" in start(api, as_, untagged, {"event_mode": "EXISTING"}, expect=422)["detail"]
    assert "tagged to the event" in start(api, as_, tagged, manual(), expect=422)["detail"]
    for bad in ({"event_mode": "MANUAL"}, {"event_mode": "MANUAL", "manual_event_name": "   "},
                {"event_mode": "EXISTING", "manual_event_name": "X"},
                {"event_mode": "EXISTING", "club_mode": "EXISTING"},
                {"event_mode": "EXISTING", "club_mode": "MANUAL"},
                {"event_mode": "EXISTING", "club_mode": "UNSPECIFIED", "club_id": 1},
                {"event_mode": "SOMETHING"}, {"event_mode": "EXISTING", "create_event": True}):
        start(api, as_, tagged, bad, expect=422)
    start(api, as_, tagged, {"event_mode": "EXISTING", "club_mode": "EXISTING", "club_id": 999999}, expect=404)
    assert counts_of(db) == before[0]
    assert db.scalar(select(func.count(AuditLog.audit_id))) == before[1]           # refused: nothing audited


def test_only_the_dean_can_start_ocr_with_an_association(api, as_, db, fake):
    doc = signed_list(api, as_, db, None)
    for who in (HOD, ROBOTICS, AARAV):
        start(api, as_, doc, manual(), expect=403, who=who)


def test_missing_event_and_missing_club(api, as_, db, fake):
    fake.title = "Activity Points List"
    b, _ = run(api, as_, db, event=None, association=manual("Inter-College Quiz"))
    check = b["extracted_metadata"]["event_check"]
    assert check["event"]["match"] == "NOT_DETECTED" and check["event"]["candidates"] == []
    assert (check["club"]["mode"], check["club"]["match"]) == ("UNSPECIFIED", "NOT_DETECTED")


def test_rush_hours_list_tagged_to_an_unrelated_event_is_a_mismatch(api, as_, db, fake):
    """The earlier demonstration: a Rush Hours 6.0 list (Rotaract Club of RVCE) uploaded for another event."""
    with_lines(fake, RUSH_LINES)
    b, recs = run(api, as_, db, event=BLOOD)
    check = b["extracted_metadata"]["event_check"]
    assert check["event_status"] == "MISMATCH" and check["event"]["candidates"][0]["text"] == "Rush Hours 6.0"
    warnings = {w["code"]: w for w in b["batch_warnings"]}
    assert set(warnings) == {"EVENT_MISMATCH", "CLUB_MISMATCH"}
    assert "appears to name 'Rush Hours 6.0'" in warnings["EVENT_MISMATCH"]["message"]
    assert "(not a registered event)" in warnings["EVENT_MISMATCH"]["message"]
    assert "non-club event" in warnings["CLUB_MISMATCH"]["message"]
    assert "'Rotaract Club of R" in warnings["CLUB_MISMATCH"]["message"]
    assert "(not a registered club)" in warnings["CLUB_MISMATCH"]["message"]
    assert all(w["acknowledgeable"] for w in warnings.values()) and b["event_acknowledgment_required"]
    assert all(r["validation_message"] is None for r in recs)            # never copied onto the rows


def test_partial_event_match_needs_acknowledgment(api, as_, db, fake):
    fake.title = "RoboWars - Robotics Club - Activity Points List"         # registered as "RoboWars 2026"
    b, recs = run(api, as_, db, event=ROBOWARS)
    check = b["extracted_metadata"]["event_check"]
    assert check["event_status"] == "PARTIAL" and check["event"]["requires_review"] is True
    assert "not the full name 'RoboWars 2026'" in check["event"]["explanation"]
    [w] = b["batch_warnings"]
    assert w["code"] == "PARTIAL_EVENT_MATCH" and w["acknowledgeable"] is True
    r = api.post(f"/ocr/records/{by_usn(recs, NEHA)['ocr_record_id']}/confirm", headers=as_(DEAN))
    assert r.status_code == 409 and "not acknowledged" in r.json()["detail"]


def test_ambiguous_event_and_club_candidates_stay_suggestions(api, as_, db, fake):
    db.add_all([Event(event_name="RoboWars 2025", club_id=club_id(db, "Robotics Club"), event_date="2025-03-14",
                      academic_year="2024-25", event_status="COMPLETED", created_by=DEAN),
                Club(club_name="Rotaract Club"), Club(club_name="Rotaract")])
    db.flush()
    before = counts_of(db)
    with_lines(fake, ["Rotaract Club of RVCE", "Subject: Activity points for our event RoboWars",
                      "The participants of RoboWars took part"])
    b, _ = run(api, as_, db, event=CLOUD)
    check = b["extracted_metadata"]["event_check"]
    robo = next(c for c in check["event"]["candidates"] if c["text"] == "RoboWars")
    assert robo["ambiguous"] is True
    assert {m["event_name"] for m in robo["registered_matches"]} == {"RoboWars 2025", ROBOWARS}
    rotaract = check["club"]["candidates"][0]
    assert rotaract["ambiguous"] is True and len(rotaract["registered_matches"]) == 2
    # suggestions only: the tagged event is unchanged, nothing was created or selected, the Dean must acknowledge
    assert b["event_id"] == event_id(db, CLOUD) and counts_of(db) == before
    assert check["event_status"] == "MISMATCH" and b["event_acknowledgment_required"]


def test_rerun_and_retry_keep_the_association(api, as_, db, fake):
    with_lines(fake, RUSH_LINES)
    b, _ = run(api, as_, db, event=None, association=manual(club="Rotaract Club of RVCE"))
    again = start(api, as_, b["document_id"])                              # re-run without an association
    assert again["association"]["manual_event_name"] == "Rush Hours 6.0"
    assert again["association"]["manual_club_name"] == "Rotaract Club of RVCE"


def test_old_batch_gets_a_display_only_live_report(api, as_, db, fake):
    with_lines(fake, RUSH_LINES)
    b, _ = run(api, as_, db, event=BLOOD)
    from app.models import OcrBatch
    stored = db.get(OcrBatch, b["ocr_batch_id"])
    old_meta = dict(stored.extracted_metadata)
    old_meta["event_check"] = {"event_status": "NOT_DETECTED", "club_status": "NOT_DETECTED",
                               "detected_text": old_meta["title_text"]}                       # a v1 report
    stored.extracted_metadata = old_meta
    db.flush()
    out = batch(api, as_, b["ocr_batch_id"])
    assert out["extracted_metadata"]["event_check"]["event_status"] == "NOT_DETECTED"        # stored: unchanged
    assert out["event_check_live"]["event"]["candidates"][0]["text"] == "Rush Hours 6.0"
    assert out["batch_warnings"] == b["batch_warnings"]                                      # gates unchanged
    listed = api.get("/ocr/batches", headers=as_(DEAN)).json()
    assert all(x["event_check_live"] is None for x in listed)


# --- bulk confirmation ----------------------------------------------------------------------------------------------

def mixed_rows():
    return [row(NEHA, "Neha Patil", number=1),                             # eligible
            row(ISHITA, "Ishita Rao", number=2),                           # eligible
            row(DIYA, "Diya Nairr", number=3),                             # name mismatch
            row(AARAV_USN, "Aarav Sharma", "ten", number=4),               # invalid points
            row("1RV99XX001", "Nobody", number=5),                         # unknown USN
            row("IRV22CS001", "Aarav Sharma", number=6),                   # invalid USN format
            row(KARTHIK, "Karthik Bhat", number=7), row(KARTHIK, "Karthik Bhat", number=8)]   # duplicate


def preview(api, as_, batch_id, ids, expect=200, who=DEAN):
    r = api.post(f"/ocr/batches/{batch_id}/bulk-confirm/preview", headers=as_(who), json={"record_ids": ids})
    assert r.status_code == expect, r.text
    return r.json()


def bulk(api, as_, batch_id, ids, expect=200, who=DEAN, comment=None):
    r = api.post(f"/ocr/batches/{batch_id}/bulk-confirm", headers=as_(who),
                 json={"record_ids": ids, **({"comment": comment} if comment else {})})
    assert r.status_code == expect, r.text
    return r.json()


def state(db, batch_id):
    db.expire_all()
    return {r.ocr_record_id: (r.validation_status, r.validation_message, r.matched_student_usn, r.extracted_points)
            for r in db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == batch_id))}


def audit_count(db):
    return db.scalar(select(func.count(AuditLog.audit_id)))


def test_bulk_confirm_all_eligible(api, as_, db, fake):
    b, recs = run(api, as_, db)
    bid, ids = b["ocr_batch_id"], [r["ocr_record_id"] for r in recs]
    official = official_state(db)
    p = preview(api, as_, bid, ids)
    assert p["batch_blocker"] is None and p["excluded"] == [] and p["override_required"] == []
    assert p["summary"] == {"eligible": 3, "override_required": 0, "IDENTITY": 0, "INTEGRITY": 0, "UNAVAILABLE": 0, "PAUSED": 0}
    assert [e["ocr_record_id"] for e in p["eligible"]] == ids
    out = bulk(api, as_, bid, ids, comment="Checked against the signed list")
    assert out["records_confirmed"] == 3 and sorted(out["confirmed_record_ids"]) == sorted(ids)
    assert out["batch"]["status"] == "REVIEW" and out["batch"]["record_counts"]["CONFIRMED"] == 3
    # record-level audit for every record, plus one batch entry naming them
    entries = audits(db, "OCR_RECORD_CONFIRMED")
    assert sorted(e.entity_id for e in entries) == sorted(ids)
    assert all(e.new_values["confirmed_with"] == "bulk-confirm" and e.user_email == DEAN
               and e.old_values["validation_status"] == "VALID" and e.new_values["validation_status"] == "CONFIRMED"
               and e.new_values["comment"] == "Checked against the signed list" for e in entries)
    [batch_entry] = audits(db, "OCR_BATCH_BULK_CONFIRMED", bid)
    assert sorted(batch_entry.new_values["confirmed_record_ids"]) == sorted(ids)
    # confirming is not awarding: the ledger and requests are unchanged until the separate commit
    assert official_state(db) == official
    commit = api.post(f"/ocr/batches/{bid}/commit", headers=as_(DEAN), json=checked_points(api, as_, bid))
    assert commit.status_code == 200 and commit.json()["awards_created"] == 3
    assert official_state(db) != official


def test_bulk_mixed_selection(api, as_, db, fake):
    fake.rows = mixed_rows()
    b, recs = run(api, as_, db)
    bid, ids = b["ocr_batch_id"], [r["ocr_record_id"] for r in recs]
    p = preview(api, as_, bid, ids)
    assert p["total_selected"] == 8 and p["batch_blocker"] is None
    assert p["summary"] == {"eligible": 2, "override_required": 1, "IDENTITY": 2, "INTEGRITY": 3, "UNAVAILABLE": 0,
                            "PAUSED": 0, "INVALID_POINTS": 1, "NOT_REGISTERED": 1, "INVALID_USN": 1, "DUPLICATE": 2}
    # the name mismatch is a reviewable warning: offered for an override, with every warning shown
    [diya] = p["override_required"]
    assert diya["extracted_usn"] == DIYA and diya["issues"] == ["NAME_MISMATCH"]
    assert diya["warnings"][0]["message"].startswith("Name mismatch")
    category = {e["extracted_usn"] + str(e["row_number"]): e["category"] for e in p["excluded"]}
    assert category == {f"{AARAV_USN}4": "INTEGRITY", "1RV99XX0015": "IDENTITY", "IRV22CS0016": "IDENTITY",
                        f"{KARTHIK}7": "INTEGRITY", f"{KARTHIK}8": "INTEGRITY"}
    eligible = [e["ocr_record_id"] for e in p["eligible"]]
    assert eligible == [by_usn(recs, NEHA)["ocr_record_id"], by_usn(recs, ISHITA)["ocr_record_id"]]
    reasons = {e["extracted_usn"] + str(e["row_number"]): e["reasons"][0]["message"] for e in p["excluded"]}
    assert reasons[f"{AARAV_USN}4"].startswith("Invalid points")
    assert reasons["1RV99XX0015"].startswith("Unknown USN")
    assert reasons["IRV22CS0016"].startswith("Invalid USN format")
    assert reasons[f"{KARTHIK}7"].startswith("Duplicate row")
    before = state(db, bid)
    bulk(api, as_, bid, eligible)
    after = state(db, bid)
    assert {i for i in after if after[i][0] == "CONFIRMED"} == set(eligible)
    assert {i: v for i, v in after.items() if i not in eligible} == \
        {i: v for i, v in before.items() if i not in eligible}                # the rest exactly as they were


def test_unselected_records_are_never_touched(api, as_, db, fake):
    b, recs = run(api, as_, db)
    bid, neha = b["ocr_batch_id"], by_usn(recs, NEHA)["ocr_record_id"]
    before = state(db, bid)
    bulk(api, as_, bid, [neha])
    after = state(db, bid)
    assert after[neha][0] == "CONFIRMED"
    assert {i: v for i, v in after.items() if i != neha} == {i: v for i, v in before.items() if i != neha}


def test_bulk_confirm_refuses_any_ineligible_record_and_confirms_nothing(api, as_, db, fake):
    fake.rows = mixed_rows()
    b, recs = run(api, as_, db)
    bid = b["ocr_batch_id"]
    before, n = state(db, bid), audit_count(db)
    for usn in (DIYA, AARAV_USN, "1RV99XX001", "IRV22CS001", KARTHIK):           # each kind of exception
        r = bulk(api, as_, bid, [by_usn(recs, NEHA)["ocr_record_id"], by_usn(recs, usn)["ocr_record_id"]],
                 expect=409)
        assert "no longer eligible" in r["detail"] and "nothing was confirmed" in r["detail"]
        assert f"#{by_usn(recs, usn)['ocr_record_id']}" in r["detail"]
    assert state(db, bid) == before and audit_count(db) == n


def test_preview_and_cancel_write_nothing(api, as_, db, fake):
    fake.rows = mixed_rows()
    b, recs = run(api, as_, db)
    bid = b["ocr_batch_id"]
    before, n, official = state(db, bid), audit_count(db), official_state(db)
    preview(api, as_, bid, [r["ocr_record_id"] for r in recs])
    preview(api, as_, bid, [recs[0]["ocr_record_id"]])
    # "Cancel" in the dialog sends nothing further; nothing changed
    assert state(db, bid) == before and audit_count(db) == n and official_state(db) == official


def test_record_that_changed_after_the_preview_is_not_confirmed(api, as_, db, fake):
    b, recs = run(api, as_, db)
    bid, neha, ishita = b["ocr_batch_id"], by_usn(recs, NEHA), by_usn(recs, ISHITA)
    assert len(preview(api, as_, bid, [neha["ocr_record_id"]])["eligible"]) == 1
    # meanwhile, another record is corrected to the same student: Neha's row becomes a duplicate
    r = api.patch(f"/ocr/records/{ishita['ocr_record_id']}", headers=as_(DEAN), json={"matched_student_usn": NEHA})
    assert r.status_code == 200
    before = state(db, bid)
    out = bulk(api, as_, bid, [neha["ocr_record_id"]], expect=409)
    assert "Duplicate row" in out["detail"]
    assert state(db, bid) == before


def test_low_confidence_and_existing_award_need_individual_review(api, as_, db, fake):
    fake.rows = [row(NEHA, "Neha Patil", confidence=0.5, number=1), row(AARAV_USN, "Aarav Sharma", number=2),
                 row(ISHITA, "Ishita Rao", number=3)]
    fake.title = "RoboWars 2026 - Robotics Club - Activity Points List"
    b, recs = run(api, as_, db, event=ROBOWARS)                 # Aarav already holds a RoboWars award
    p = preview(api, as_, b["ocr_batch_id"], [r["ocr_record_id"] for r in recs])
    assert [e["extracted_usn"] for e in p["eligible"]] == [ISHITA]
    why = {e["extracted_usn"]: e for e in p["excluded"]}
    assert why[NEHA]["groups"] == ["LOW_CONFIDENCE"]            # a look-alike match is never accepted in bulk
    assert why[NEHA]["category"] == "IDENTITY" and why[AARAV_USN]["category"] == "INTEGRITY"
    assert why[NEHA]["matched_student_usn"] is None
    assert any(d["code"] == "POSSIBLE_DUPLICATE_AWARD" for d in why[AARAV_USN]["reasons"])


def test_bulk_needs_the_event_warning_acknowledged(api, as_, db, fake):
    fake.title = "RoboWars 2026 - Coding Club - Activity Points List"
    b, recs = run(api, as_, db)
    bid, ids = b["ocr_batch_id"], [r["ocr_record_id"] for r in recs]
    p = preview(api, as_, bid, ids)
    assert p["batch_blocker"].startswith("Acknowledge") and p["eligible"] == []
    assert p["summary"] == {"eligible": 0, "override_required": 0, "IDENTITY": 0, "INTEGRITY": 0, "UNAVAILABLE": 0,
                            "PAUSED": 3, "BATCH_BLOCKED": 3}
    assert all(e["category"] == "PAUSED" for e in p["excluded"])
    assert "not acknowledged" in bulk(api, as_, bid, ids, expect=409)["detail"]
    assert api.post(f"/ocr/batches/{bid}/acknowledge-event-mismatch", headers=as_(DEAN),
                    json={"reason": REASON}).status_code == 200
    assert len(preview(api, as_, bid, ids)["eligible"]) == 3
    assert bulk(api, as_, bid, ids)["records_confirmed"] == 3


def test_bulk_on_a_manual_event_batch_is_refused(api, as_, db, fake):
    b, recs = run(api, as_, db, event=None, association=manual("Cloud Computing Workshop"))
    bid, ids = b["ocr_batch_id"], [r["ocr_record_id"] for r in recs]
    assert "not tagged to an event record" in preview(api, as_, bid, ids)["batch_blocker"]
    assert bulk(api, as_, bid, ids, expect=422)
    assert all(v[0] == "VALID" for v in state(db, bid).values())


def test_bulk_records_of_another_batch_and_repeated_ids(api, as_, db, fake):
    b1, r1 = run(api, as_, db)
    b2, r2 = run(api, as_, db)
    other = r2[0]["ocr_record_id"]
    p = preview(api, as_, b1["ocr_batch_id"], [r1[0]["ocr_record_id"], other])
    assert p["summary"]["NOT_IN_BATCH"] == 1 and len(p["eligible"]) == 1
    assert "not in batch" in bulk(api, as_, b1["ocr_batch_id"], [r1[0]["ocr_record_id"], other], expect=422)["detail"]
    assert all(v[0] == "VALID" for v in state(db, b2["ocr_batch_id"]).values())
    out = bulk(api, as_, b1["ocr_batch_id"], [r1[0]["ocr_record_id"]] * 3)           # duplicates collapse
    assert out["confirmed_record_ids"] == [r1[0]["ocr_record_id"]]


def test_bulk_limits_and_already_decided_records(api, as_, db, fake):
    b, recs = run(api, as_, db)
    bid = b["ocr_batch_id"]
    preview(api, as_, bid, [], expect=422)
    preview(api, as_, bid, list(range(1, 502)), expect=422)
    neha, ishita = by_usn(recs, NEHA)["ocr_record_id"], by_usn(recs, ISHITA)["ocr_record_id"]
    bulk(api, as_, bid, [neha])
    assert api.post(f"/ocr/records/{ishita}/dismiss", headers=as_(DEAN), json={"reason": "NOT_A_PARTICIPANT"}).status_code == 200
    p = preview(api, as_, bid, [neha, ishita])
    assert p["summary"] == {"eligible": 0, "override_required": 0, "IDENTITY": 0, "INTEGRITY": 0, "UNAVAILABLE": 2,
                            "PAUSED": 0, "ALREADY_CONFIRMED": 1, "DISMISSED": 1}
    bulk(api, as_, bid, [neha], expect=409)                                           # never confirmed twice


@pytest.mark.parametrize("who", [HOD, ROBOTICS, AARAV])
def test_only_the_dean_can_bulk_review(api, as_, db, fake, who):
    b, recs = run(api, as_, db)
    ids = [r["ocr_record_id"] for r in recs]
    preview(api, as_, b["ocr_batch_id"], ids, expect=403, who=who)
    bulk(api, as_, b["ocr_batch_id"], ids, expect=403, who=who)
    assert all(v[0] == "VALID" for v in state(db, b["ocr_batch_id"]).values())


def test_bulk_confirmed_points_are_what_the_records_say(api, as_, db, fake):
    b, recs = run(api, as_, db)
    bulk(api, as_, b["ocr_batch_id"], [r["ocr_record_id"] for r in recs])
    karthik = db.scalar(select(OcrRecord).where(OcrRecord.ocr_record_id == by_usn(recs, KARTHIK)["ocr_record_id"]))
    assert karthik.extracted_points == Decimal("7.50") and karthik.matched_student_usn == KARTHIK


@pytest.mark.parametrize("title, event, club", [
    ("Rush Hours 6.0 - Rotaract Club of RVCE - Activity Points List", "Rush Hours 6.0", "rotaract club of rvce"),
    ("Cloud Computing Workshop - Coding Club - Activity Points List", "Cloud Computing Workshop", "coding club"),
    ("TEDxRVCE 2026 – Participants List", "TEDxRVCE 2026", None),
])
def test_list_title_names_the_event(title, event, club):
    """Found in E2E browser testing: a 'Event - Club - Activity Points List' title produced no event candidate, so the
    review said 'no other event name was detected' although the title names one."""
    found = extract_candidates([title, "Sl No Name USN Points"])
    assert [c["text"] for c in found["events"]][:1] == [event]
    if club:
        assert [name_key(c["text"]) for c in found["clubs"]][:1] == [club]


def test_list_title_without_an_event_part_adds_nothing():
    for title in ("Rotaract Club of RVCE - Activity Points List", "Activity Points List", "Sl No - Name - USN"):
        assert extract_candidates([title])["events"] == []
