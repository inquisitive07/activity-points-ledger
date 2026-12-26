"""Sign-in by USN for student accounts, the demo login examples for each role, and the development-only demo student
accounts (app/services/demo_accounts.py).

Uses the seeded fictional accounts (password vtu@123, from scripts/seed.py) and SYNTHETIC students (department letters
XQ, emails ending in .invalid). All writes are rolled back after each test.
"""
import pytest
from sqlalchemy import func, select

from app.models import AuditLog, Event, Student, UserAccount
from app.services import demo_accounts
from test_auth import DEAN, HOD_CS, ROBOTICS, STUDENT

PW = "vtu@123"


def login(client, identifier, password=PW):
    return client.post("/auth/login", json={"email": identifier, "password": password})


# --- one working example per role (the demo login panel) ------------------------------------------------------------

@pytest.mark.parametrize("identifier, role, email", [
    ("1RV22CS001", "STUDENT", STUDENT),           # students: USN + the shared development password
    (ROBOTICS, "CLUB_LEAD", ROBOTICS),
    (HOD_CS, "HOD", HOD_CS),
    (DEAN, "DEAN", DEAN),
])
def test_each_demo_example_signs_in(client, identifier, role, email):
    r = login(client, identifier)
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert (user["role"], user["email"]) == (role, email)
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.status_code == 200 and me.json()["role"] == role


def test_the_demo_panel_examples_match_the_seeded_accounts():
    """vtu-ledger/src/dev/demoAccounts.js must show identifiers that really exist (checked as text, no JS runtime)."""
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "vtu-ledger" / "src" / "dev" / "demoAccounts.js"
    if not path.is_file():
        pytest.skip("the frontend is not mounted here (inside the API container); run this test from the repository")
    js = path.read_text()
    for identifier in ("1RV22CS001", ROBOTICS, HOD_CS, DEAN):
        assert f"'{identifier}'" in js
    assert f"DEMO_PASSWORD = '{PW}'" in js


# --- USN sign-in ---------------------------------------------------------------------------------------------------

def test_a_usn_is_normalised_and_the_token_names_the_account_email(client):
    r = login(client, " 1rv22cs001 ")
    assert r.status_code == 200 and r.json()["user"]["student_usn"] == "1RV22CS001"
    assert r.json()["user"]["email"] == STUDENT


@pytest.mark.parametrize("identifier, password", [
    ("1RV22CS001", "wrong"),                      # wrong password
    ("1RV24XQ999", PW),                           # no such student
    ("1RV22CS003", PW),                           # a registered student without a login account (or unknown)
    ("RVCE24XQR001", PW),                         # an admission number nobody has
    ("DEAN", PW),                                 # not an email and not a USN
])
def test_bad_usn_sign_ins_look_the_same(client, identifier, password):
    r = login(client, identifier, password)
    assert r.status_code == 401 and r.json()["detail"] == "Invalid email/USN or password"


def test_a_disabled_student_account_is_refused_by_usn_too(client):
    assert login(client, "1RV23CY402").status_code == 403


def test_a_usn_with_two_student_accounts_is_refused(client, db):
    db.add(UserAccount(email="second.account@example.invalid", password_hash=db.get(UserAccount, STUDENT).password_hash,
                       role="STUDENT", account_status="ACTIVE", student_usn="1RV22CS001"))
    db.flush()
    assert login(client, "1RV22CS001").status_code == 401
    assert login(client, STUDENT).status_code == 200                       # the email still identifies one account


def test_a_failed_usn_sign_in_does_not_record_the_typed_text(client, db):
    login(client, "1RV24XQ999")
    entry = db.scalars(select(AuditLog).where(AuditLog.action == "LOGIN_FAILED").order_by(AuditLog.audit_id.desc())).first()
    assert entry.user_email is None and "1RV24XQ999" not in str(entry.new_values)


# --- demo student accounts -------------------------------------------------------------------------------------------

def add_students(db, n=3, status="ACTIVE", year=2024, start=1):
    for i in range(start, start + n):
        db.add(Student(usn=f"1RV24XQ{i:03d}", name=f"Synthetic Person {i}", email=f"Person{i}@Example.invalid",
                       department_code="CS", entry_type="REGULAR", admission_year=year, student_status=status))
    db.flush()


def test_demo_accounts_let_imported_students_sign_in_by_usn(client, db):
    add_students(db, 3)
    add_students(db, 1, year=2023, start=50)                               # another year: untouched
    counts = demo_accounts.create(db, 2024, PW)
    assert counts["accounts_created"] == 3
    acc = db.get(UserAccount, "person1@example.invalid")
    assert (acc.role, acc.student_usn, acc.account_status) == ("STUDENT", "1RV24XQ001", "ACTIVE")
    assert acc.password_hash != PW and acc.password_hash.startswith("$2")    # bcrypt, never plaintext
    assert db.scalar(select(func.count()).select_from(UserAccount).where(UserAccount.student_usn == "1RV24XQ050")) == 0
    r = login(client, "1RV24XQ002")
    assert r.status_code == 200 and r.json()["user"]["display_name"] == "Synthetic Person 2"
    entry = db.scalars(select(AuditLog).where(AuditLog.action == "DEMO_STUDENT_ACCOUNTS_CREATED")).one()
    assert entry.new_values["accounts_created"] == 3 and "1RV24XQ" not in str(entry.new_values)


def test_demo_accounts_are_idempotent_and_never_change_existing_accounts(db):
    add_students(db, 2)
    assert demo_accounts.create(db, 2024, PW)["accounts_created"] == 2
    before = {a.email: a.password_hash for a in db.scalars(select(UserAccount))}
    again = demo_accounts.create(db, 2024, "something-else")
    assert again["accounts_created"] == 0 and again["already_had_account"] == 2
    assert {a.email: a.password_hash for a in db.scalars(select(UserAccount))} == before


def test_a_student_whose_email_is_already_a_login_is_skipped(db):
    add_students(db, 1)
    db.add(UserAccount(email="person1@example.invalid", password_hash="x", role="DEAN", account_status="ACTIVE"))
    db.flush()
    counts = demo_accounts.create(db, 2024, PW)
    assert (counts["accounts_created"], counts["skipped_email_in_use"]) == (0, 1)


def test_an_inactive_demo_student_signs_in_but_cannot_submit_requests(client, db):
    add_students(db, 1, status="INACTIVE")
    demo_accounts.create(db, 2024, PW)
    r = login(client, "1RV24XQ001")
    assert r.status_code == 200                                              # login depends on account_status only
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    event = db.scalar(select(Event.event_id).where(Event.event_name == "RoboWars 2026"))
    submit = client.post("/requests", headers=h, json={"event_id": event, "request_type": "NEW_ACTIVITY",
                                                       "claimed_points": 5, "reason": "I took part in this event."})
    assert submit.status_code == 403
    assert client.get("/students/1RV24XQ001", headers=h).status_code == 200  # own record stays readable


def test_the_import_itself_creates_no_accounts_so_usn_sign_in_needs_the_demo_step(client, db):
    add_students(db, 1)
    assert login(client, "1RV24XQ001").status_code == 401
