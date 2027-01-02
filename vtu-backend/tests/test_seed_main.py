"""scripts/seed_main.py: the presentation database, on a synthetic roll (department codes are real, people are not)."""
import os
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.models import (AuditLog, Document, Event, OcrBatch, OcrRecord, PointLedger, PointLedgerDocument, PointRequest,
                        PointRequestDocument, Student, UserAccount, student_point_summary)
from app.storage import get_storage
from scripts import new_real_database as base
from scripts import seed_main

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "synthetic-pass-1"
CODES = ["AI", "AS", "BT", "CD", "CH", "CS", "CV", "CY", "EC", "EE", "ET", "IM", "IS", "ME"]
RESERVED = ["1RV24IS901", "1RV24IS902"]


def roll():
    people = []
    for code in CODES:
        for n in range(1, 31):
            lateral = n > 27
            usn = f"RVCE25B{code}{n:03d}" if lateral else f"1RV24{code}{n:03d}"
            people.append(dict(usn=usn, name=f"Person {chr(64 + n % 26 + 1)} {code}{'abcdefghij'[n % 10]}", email=f"{'demo.student.' if n % 9 == 0 else ''}{usn.lower()}@example.invalid",
                               department_code=code, entry_type="LATERAL" if lateral else "REGULAR", current_semester=3,
                               admission_year=2025 if lateral else 2024, student_status="INACTIVE" if n == 5 else "ACTIVE", admission_number=None))
    people += [dict(people[0], usn=u, name=f"Reserved {u[-1]}", email=f"{u.lower()}@example.invalid", department_code="IS") for u in RESERVED]
    return [tuple(p[c] for c in base.COLUMNS) for p in people]


DEPARTMENTS = [(c, f"Department {c}") for c in [*CODES, "EI"]]


@pytest.fixture
def filled(db):
    db.execute(text("TRUNCATE department, club, point_requirement CASCADE"))
    db.expire_all()
    db.info["counts"] = seed_main.fill(db, DEPARTMENTS, roll(), PASSWORD, RESERVED, date.today())
    yield db
    for key in db.scalars(select(Document.storage_key)):
        get_storage().discard(key)


def test_presentation_data(filled, client):
    """One build, many checks: building it takes a few seconds."""
    db = filled
    department = dict(db.execute(select(Student.usn, Student.department_code)).all())
    summary = {r.usn: r for r in db.execute(select(student_point_summary))}

    # every HOD page
    with_points, reached, asked = Counter(), Counter(), Counter()
    for usn, r in summary.items():
        with_points[department[usn]] += r.earned_points > 0
        reached[department[usn]] += r.target_reached
    asked.update(department[u] for u in db.scalars(select(PointRequest.usn)))
    for code in CODES:
        assert with_points[code] >= 15 and 2 <= reached[code] <= 5 and asked[code] >= 10, (code, with_points[code], reached[code], asked[code])
    assert with_points["EI"] == 0
    assert not db.scalars(select(Student.usn).where(Student.email.ilike("%demo%"))).all()
    assert db.scalar(select(func.count()).select_from(Student).where(Student.email.like("%@students.invalid"))) == 3 * len(CODES)

    # club pages and the Dean's queue
    rows = db.execute(select(PointRequest, Event.club_id).outerjoin(Event, Event.event_id == PointRequest.event_id)).all()
    waiting, reviewed = Counter(), Counter()
    for r, club_id in rows:
        waiting[club_id] += r.status == "PENDING_CLUB"
        reviewed[club_id] += r.club_reviewed_at is not None
    leads = db.scalars(select(UserAccount).where(UserAccount.role == "CLUB_LEAD")).all()
    assert len(leads) == 6
    for lead in leads:
        assert waiting[lead.club_id] >= 12 and reviewed[lead.club_id] >= 10
        statuses = Counter(db.scalars(select(Event.event_status).where(Event.club_id == lead.club_id)))
        assert sum(statuses.values()) >= 6 and {"DRAFT", "PUBLISHED", "COMPLETED", "CLOSED"} <= set(statuses)
    assert not db.scalar(text("SELECT count(*) FROM club c WHERE NOT EXISTS (SELECT 1 FROM event e WHERE e.club_id = c.club_id)"))
    status = Counter(r.status for r, _ in rows)
    assert status["PENDING_DEAN"] >= 12 and set(status) == {"PENDING_CLUB", "PENDING_DEAN", "APPROVED", "REJECTED", "RESOLVED", "WITHDRAWN"}

    # signed lists
    lists = Counter(db.scalars(select(OcrBatch.status)))
    assert lists["REVIEW"] == 3 and lists["FAILED"] == 1 and lists["COMMITTED"] >= 6 and set(lists) == {"REVIEW", "FAILED", "COMMITTED"}
    review = {b.ocr_batch_id: b for b in db.scalars(select(OcrBatch).where(OcrBatch.status == "REVIEW"))}
    states = defaultdict(Counter)
    for b, s in db.execute(select(OcrRecord.ocr_batch_id, OcrRecord.validation_status).where(OcrRecord.ocr_batch_id.in_(review))):
        states[b][s] += 1
    assert all(12 <= sum(c.values()) <= 15 for c in states.values())
    assert sum(set(c) == {"CONFIRMED"} for c in states.values()) == 1                       # one is ready to commit
    assert sum(c["EXCEPTION"] >= 5 for c in states.values()) == 1
    assert sum(bool(b.extracted_metadata["batch_warnings"]) for b in review.values()) == 1

    # every award has a document, and only one is active per student and event
    linked = set(db.scalars(select(PointLedgerDocument.ledger_id)))
    awards = db.scalars(select(PointLedger)).all()
    assert len(awards) < 400 and all(a.ledger_id in linked for a in awards)
    active = Counter((a.usn, a.event_id) for a in awards if a.status == "ACTIVE")
    assert max(active.values()) == 1
    assert any(a.status == "SUPERSEDED" for a in awards) and all(a.award_date <= date.today() for a in awards)

    # files exist, are marked as sample, and nothing else is
    for d in db.scalars(select(Document)):
        assert d.storage_key.startswith(seed_main.PREFIX)
        with get_storage().open(d.storage_key) as f:
            data = f.read()
        assert data.startswith(b"%PDF-") and len(data) == d.file_size_bytes and seed_main.ORIGIN.encode() in data
    assert all(b.extracted_metadata["origin"] == seed_main.ORIGIN for b in db.scalars(select(OcrBatch)))
    entries = db.scalars(select(AuditLog).order_by(AuditLog.audit_id)).all()
    assert all(e.new_values["origin"] == seed_main.ORIGIN for e in entries)
    assert [e.created_at for e in entries] == sorted(e.created_at for e in entries)
    assert not any("demo" in str(e.new_values).lower() or "demo" in e.action.lower() for e in entries)

    # reserved for genuine uploads
    assert not db.scalars(select(Event.event_id).where(Event.event_name.ilike("%rush hours%"))).all()
    for usn in RESERVED:
        email = db.scalar(select(UserAccount.email).where(UserAccount.student_usn == usn))
        assert summary[usn].earned_points == 0
        assert not db.scalar(select(func.count()).select_from(PointRequest).where(PointRequest.usn == usn))
        assert not db.scalar(select(func.count()).select_from(PointLedger).where(PointLedger.usn == usn))
        assert not db.scalar(select(func.count()).select_from(OcrRecord).where(OcrRecord.matched_student_usn == usn))
        assert not db.scalar(select(func.count()).select_from(Document).where(Document.uploaded_by == email))

    # every listed login works; nobody else can use the shared password
    from app import ratelimit
    data = seed_main.sample_logins(db, PASSWORD, RESERVED)
    groups = {g["title"]: g["logins"] for g in data["groups"]}
    assert {k: len(v) for k, v in groups.items()} == {"Students": 10, "Dean": 1, "Heads of department": 14, "Clubs": 6}
    assert [s["id"] for s in groups["Students"][:2]] == RESERVED and "no points yet" in groups["Students"][0]["detail"]
    kinds = Counter((s["detail"].split(" · ")[0], s["detail"].split(" · ")[1], s["detail"].split(" · ")[2].split(" (")[0]) for s in groups["Students"][2:])
    assert kinds == Counter({(c, e, t): 1 for c in ("CS", "IS") for e in ("Regular entry", "Lateral entry") for t in ("target reached", "in progress")})
    tokens = {}
    for entry in (e for g in groups.values() for e in g):
        ratelimit.clear()
        r = client.post("/auth/login", json={"email": entry["id"], "password": PASSWORD})
        assert r.status_code == 200 and not r.json()["user"]["must_change_password"], entry
        tokens[entry["id"]] = {"Authorization": f"Bearer {r.json()['access_token']}"}
    for s in groups["Students"][2:]:
        states = {r.status for r, _ in rows if r.usn == s["id"]}
        assert {"APPROVED", "PENDING_CLUB", "PENDING_DEAN", "REJECTED"} <= states
    other = db.scalars(select(UserAccount.student_usn).where(UserAccount.student_usn.is_not(None),
                                                             UserAccount.student_usn.not_in([s["id"] for s in groups["Students"]]))).first()
    ratelimit.clear()
    assert client.post("/auth/login", json={"email": other, "password": PASSWORD}).status_code == 401

    # the scanned row can be shown for every record waiting for review
    dean = tokens["dean@vtu.edu.in"]
    from app.ocr import preprocess
    for batch_id in review if preprocess.cv2 is not None else ():           # the OCR packages are not installed in CI
        for rid in db.scalars(select(OcrRecord.ocr_record_id).where(OcrRecord.ocr_batch_id == batch_id)):
            r = client.get(f"/ocr/records/{rid}/image", headers=dean)
            assert r.status_code == 200 and r.headers["X-Evidence"] == "row"

    # a genuine claim afterwards is told apart from the sample ones
    student = tokens[RESERVED[0]]
    event_id = db.scalar(select(Event.event_id).where(Event.event_name == "Code Sprint"))
    r = client.post("/requests", headers=student, json={"event_id": event_id, "request_type": "NEW_ACTIVITY", "claimed_points": 20,
                                                        "reason": "I took part in this event."})
    assert r.status_code == 201 and r.json()["status"] == "PENDING_CLUB"
    newest = db.scalars(select(AuditLog).order_by(AuditLog.audit_id.desc())).first()
    assert newest.action == "REQUEST_SUBMITTED" and "origin" not in newest.new_values
    assert db.scalar(select(func.count()).select_from(PointRequestDocument)) > 100


def test_a_missing_reserved_student_stops_the_setup(db):
    with pytest.raises(SystemExit, match="RESERVED_USNS"):
        seed_main.fill(db, DEPARTMENTS, roll(), PASSWORD, ["1RV24IS999"])


def test_reserved_events_are_never_sample_events():
    names = [n for _, past, nxt, draft in seed_main.CLUBS.values() for n, _ in [*past, nxt, draft]]
    names += [v[0] for v in seed_main.OTHER_EVENTS.values()] + [v[0] for v in seed_main.OPEN_EVENTS]
    assert len(names) == len(set(names)) and not [n for n in names if any(r in n.lower() for r in seed_main.RESERVED_EVENTS)]


def test_a_filled_database_is_left_alone(db, monkeypatch, capsys):
    """main() on a database that has students adds nothing (the test database stands in for vtu_ledger_main)."""
    from contextlib import nullcontext
    monkeypatch.setattr(seed_main, "TARGET", db.execute(text("SELECT current_database()")).scalar())
    monkeypatch.setattr(seed_main, "SessionLocal", lambda: nullcontext(db))
    monkeypatch.setenv("SAMPLE_PASSWORD", PASSWORD)
    monkeypatch.setattr(sys, "argv", ["seed_main.py"])
    before = db.scalar(select(func.count()).select_from(AuditLog))
    assert seed_main.main() == 0 and "nothing added" in capsys.readouterr().out
    assert db.scalar(select(func.count()).select_from(AuditLog)) == before


def test_any_other_database_is_refused(db_engine):
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "seed_main.py")], capture_output=True, text=True,
                       env={"DATABASE_URL": db_engine.url.render_as_string(hide_password=False), "PATH": os.environ.get("PATH", ""),
                            "SAMPLE_PASSWORD": PASSWORD})
    assert r.returncode == 2 and "Refusing" in r.stderr
