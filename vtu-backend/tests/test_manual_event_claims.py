"""Student claims for an activity that is not a registered event (owner-approved 2026-11-29, migration v2_0002).

A NEW_ACTIVITY claim may carry the event name the student typed (claimed_event_name) instead of a registered
event_id. The name is stored as typed, never creates an EVENT and is never matched to one. Such a claim has no club,
so it goes to the Dean, who must link it to a registered event to approve it (the award needs an event); the typed
name is kept. Against the seeded vtu_ledger_test database.
"""
import pytest
from sqlalchemy import func, select

from app.models import Event, PointLedger, PointRequest
from test_workflow import (AARAV, DEAN, DIYA, HOD_CS, HOD_EC, ROBOTICS, as_, audits, claim, event_id,  # noqa: F401
                           last_audit_id, ledger_count)

RUSH = "Rush Hours 6.0"


def manual(client, h, name=RUSH, points=10, kind="NEW_ACTIVITY", reason="I took part in this event.", **extra):
    return client.post("/requests", headers=h, json={"claimed_event_name": name, "request_type": kind,
                                                      "claimed_points": points, "reason": reason, **extra})


def event_total(db):
    return db.scalar(select(func.count()).select_from(Event))


def dean(client, h, rid, action, comment=None, **extra):
    return client.post(f"/requests/{rid}/dean-review", headers=h, json={"action": action, "comment": comment, **extra})


def test_manual_event_claim_is_stored_and_goes_to_the_dean(client, db, as_):
    events, start = event_total(db), last_audit_id(db)
    r = manual(client, as_(AARAV), name="  Rush   Hours 6.0 ")
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["event_id"], out["event_name"], out["claimed_event_name"]) == (None, None, RUSH)
    assert out["status"] == "PENDING_DEAN" and out["club_id"] is None and out["request_type"] == "NEW_ACTIVITY"
    assert event_total(db) == events                                        # no EVENT is created
    stored = db.get(PointRequest, out["request_id"])
    assert stored.event_id is None and stored.claimed_event_name == RUSH
    [entry] = audits(db, start, "REQUEST_SUBMITTED")
    assert entry.new_values["event_id"] is None and entry.new_values["claimed_event_name"] == RUSH
    # the student sees it in their history with the typed name
    mine = client.get("/requests", headers=as_(AARAV)).json()
    assert [x["claimed_event_name"] for x in mine if x["request_id"] == out["request_id"]] == [RUSH]


@pytest.mark.parametrize("body, why", [
    ({"claimed_event_name": ""}, "empty"),
    ({"claimed_event_name": "   "}, "blank"),
    ({"claimed_event_name": "ab"}, "too short"),
    ({"claimed_event_name": "x" * 201}, "too long"),
    ({}, "neither an event nor a name"),
])
def test_manual_event_name_is_validated(client, db, as_, body, why):
    r = client.post("/requests", headers=as_(AARAV), json={"request_type": "NEW_ACTIVITY", "claimed_points": 5,
                                                            "reason": "I took part.", **body})
    assert r.status_code == 422, why


def test_a_registered_event_and_a_name_are_exclusive_and_new_activity_only(client, db, as_):
    blood = event_id(db, "Blood Donation Drive")
    assert manual(client, as_(AARAV), event_id=blood).status_code == 422                 # both
    assert manual(client, as_(AARAV), kind="MISSING_FROM_LIST").status_code == 422
    assert manual(client, as_(AARAV), kind="CORRECTION", correction_of_ledger_id=1).status_code == 422


def test_a_typed_name_is_never_matched_to_a_registered_event(client, db, as_):
    r = manual(client, as_(AARAV), name="Cloud Computing Workshop")                       # a registered event's name
    assert r.status_code == 201 and r.json()["event_id"] is None and r.json()["status"] == "PENDING_DEAN"


def test_one_open_claim_per_typed_name(client, db, as_):
    first = manual(client, as_(AARAV)).json()
    assert manual(client, as_(AARAV), name="rush hours 6.0").status_code == 409          # case-insensitive
    assert manual(client, as_(DIYA)).status_code == 201                                   # another student
    assert client.post(f"/requests/{first['request_id']}/withdraw", headers=as_(AARAV)).status_code == 200
    assert manual(client, as_(AARAV)).status_code == 201


def test_who_sees_a_manual_event_claim(client, db, as_):
    rid = manual(client, as_(AARAV)).json()["request_id"]                                 # Aarav is a CS student
    for who in (DEAN, HOD_CS, AARAV):
        r = client.get(f"/requests/{rid}", headers=as_(who))
        assert r.status_code == 200 and r.json()["claimed_event_name"] == RUSH, who
    for who in (HOD_EC, ROBOTICS, DIYA):           # other department; club leads review only their clubs' events
        assert client.get(f"/requests/{rid}", headers=as_(who)).status_code == 404, who
    assert rid in [x["request_id"] for x in client.get("/requests", headers=as_(DEAN)).json()]


def test_dean_approves_only_by_linking_a_registered_event(client, db, as_):
    rid = manual(client, as_(AARAV)).json()["request_id"]
    events, awards, start = event_total(db), ledger_count(db), last_audit_id(db)
    r = dean(client, as_(DEAN), rid, "APPROVE")
    assert r.status_code == 422 and "Select the registered event" in r.json()["detail"]
    assert dean(client, as_(DEAN), rid, "APPROVE", event_id=event_id(db, "Robo Soccer Trials")).status_code == 409
    assert dean(client, as_(DEAN), rid, "APPROVE", event_id=event_id(db, "RoboWars 2026")).status_code == 409
    assert dean(client, as_(DEAN), rid, "APPROVE", event_id=999999).status_code == 404
    db.expire_all()
    assert db.get(PointRequest, rid).status == "PENDING_DEAN" and ledger_count(db) == awards   # refusals: no change

    blood = event_id(db, "Blood Donation Drive")
    r = dean(client, as_(DEAN), rid, "APPROVE", comment="Same drive, registered under the official name", event_id=blood)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "APPROVED" and out["event_id"] == blood and out["event_name"] == "Blood Donation Drive"
    assert out["claimed_event_name"] == RUSH                                   # what the student typed is kept
    award = db.get(PointLedger, out["ledger_id"])
    assert (award.event_id, award.source_type, award.source_request_id) == (blood, "INDIVIDUAL_CLAIM", rid)
    assert event_total(db) == events
    [entry] = audits(db, start, "REQUEST_APPROVED")
    assert entry.old_values["event_id"] is None
    assert entry.new_values["event_id"] == blood and entry.new_values["claimed_event_name"] == RUSH


def test_dean_rejects_without_linking(client, db, as_):
    rid = manual(client, as_(AARAV)).json()["request_id"]
    blood = event_id(db, "Blood Donation Drive")
    assert dean(client, as_(DEAN), rid, "REJECT", comment="No proof", event_id=blood).status_code == 422
    r = dean(client, as_(DEAN), rid, "REJECT", comment="No such activity was approved")
    assert r.status_code == 200 and r.json()["status"] == "REJECTED" and r.json()["event_id"] is None


def test_registered_event_claims_cannot_be_relinked(client, db, as_):
    rid = claim(client, as_(AARAV), event_id(db, "Blood Donation Drive")).json()["request_id"]
    other = event_id(db, "HackRVCE 24h")
    assert dean(client, as_(DEAN), rid, "APPROVE", event_id=other).status_code == 422
    r = dean(client, as_(DEAN), rid, "APPROVE")                                # the existing flow is unchanged
    assert r.status_code == 200 and r.json()["event_id"] == event_id(db, "Blood Donation Drive")
    assert r.json()["claimed_event_name"] is None
