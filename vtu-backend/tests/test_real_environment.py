"""The scripts that prepare the real database: scripts/new_real_database.py and scripts/create_dean.py."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.models import AuditLog, Club, Department, Event, PointLedger, Student, UserAccount
from scripts import create_dean, new_real_database, seed
from test_auth import DEAN, HOD_CS, login

ROOT = Path(__file__).resolve().parent.parent
OWN = "a phrase of my own 1"
PEOPLE = [dict(usn="1RV31CS901", admission_number="RVCE31BCS901", name="Synthetic One", email="one@example.invalid",
               department_code="CS", entry_type="REGULAR", admission_year=2031, current_semester=1, student_status="ACTIVE")]


@pytest.fixture
def empty(db):
    """The test database without its seed rows (rolled back afterwards, like everything in `db`)."""
    db.execute(text("TRUNCATE department, club, point_requirement CASCADE"))
    db.expire_all()
    return db


def test_an_empty_database_gets_students_and_clubs_and_nothing_else(empty):
    rows = [tuple(p[c] for c in new_real_database.COLUMNS) for p in PEOPLE]
    counts = new_real_database.fill(empty, [("CS", "Computer Science")], rows)
    clubs = json.loads((ROOT / "app/data/clubs.json").read_text())["clubs"]
    assert counts == {"departments": 1, "students": 1, "clubs": len(clubs)}
    count = lambda model: empty.scalar(select(func.count()).select_from(model))
    assert (count(Student), count(Department), count(Club)) == (1, 1, len(clubs))
    assert (count(Event), count(PointLedger), count(UserAccount)) == (0, 0, 0)
    one = empty.get(Student, "1RV31CS901")
    assert {c: getattr(one, c) for c in new_real_database.COLUMNS} == PEOPLE[0]
    assert not empty.scalars(select(Club.club_email).where(Club.club_email.like("%@vtu.edu.in"))).all()


def test_fictional_students_are_recognised():
    assert new_real_database.FICTIONAL == {usn for usn, *_ in seed.STUDENTS} and len(new_real_database.FICTIONAL) == 7


def test_create_the_dean_and_choose_a_new_password_later(client, db):
    assert create_dean.save(db, "new.dean@example.invalid", OWN) == "created"
    r = login(client, "new.dean@example.invalid", OWN)
    assert r.status_code == 200 and r.json()["user"]["role"] == "DEAN" and not r.json()["user"]["must_change_password"]
    old = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert create_dean.save(db, "new.dean@example.invalid", OWN + "2") == "has a new password"
    assert client.get("/auth/me", headers=old).status_code == 401
    assert login(client, "new.dean@example.invalid", OWN + "2").status_code == 200
    audited = str([e.new_values for e in db.scalars(select(AuditLog).order_by(AuditLog.audit_id.desc()).limit(4))])
    assert OWN not in audited
    with pytest.raises(ValueError):
        create_dean.save(db, HOD_CS, OWN)
    assert login(client, DEAN).status_code == 200


@pytest.mark.parametrize("script", ["create_dean.py", "new_real_database.py"])
def test_scripts_refuse_the_wrong_place(db_engine, script):
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / script)], stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, env={"DATABASE_URL": db_engine.url.render_as_string(hide_password=False), "PATH": ""})
    assert r.returncode == 2 and r.stderr
