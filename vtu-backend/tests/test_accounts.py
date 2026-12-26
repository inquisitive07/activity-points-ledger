"""Login accounts managed by the Dean, first passwords and password changes. All data is synthetic."""
import logging

import pytest
from sqlalchemy import func, select, text

from app.models import AuditLog, Club, Department, Student, UserAccount
from app.security import password_problem, temporary_password, verify_password
from test_auth import DEAN, HOD_CS, PW, ROBOTICS, STUDENT, bearer, headers, login

OWN = "my own long phrase 7"
YEAR = 2031


@pytest.fixture
def dean(client):
    return headers(client, DEAN)


@pytest.fixture
def club(db):
    c = Club(club_name="Synthetic Club")
    db.add(c)
    db.flush()
    return c.club_id


@pytest.fixture
def batch(db):
    """Four students of one year: two need logins, one is inactive, one's email is already someone's login."""
    for i, (status, email) in enumerate([("ACTIVE", None), ("ACTIVE", None), ("INACTIVE", None), ("ACTIVE", HOD_CS)]):
        db.add(Student(usn=f"1RV31CS90{i}", admission_number=f"RVCE31BCS90{i}", name=f"Synthetic {i}",
                       email=email or f"Synthetic{i}@example.invalid", department_code="CS", entry_type="REGULAR",
                       admission_year=YEAR, student_status=status))
    db.flush()


def make(client, dean, **body):
    return client.post("/accounts", headers=dean, json=body)


def lead(client, dean, club, email="lead@example.invalid"):
    r = make(client, dean, role="CLUB_LEAD", email=email, club_id=club)
    assert r.status_code == 201, r.text
    return r.json()


def change(client, token, old, new):
    return client.post("/auth/change-password", headers=bearer(token), json={"current_password": old, "new_password": new})


# --- who may use it ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("email", [STUDENT, ROBOTICS, HOD_CS])
def test_only_the_dean_manages_accounts(client, db, email):
    h, before = headers(client, email), db.scalar(select(func.count()).select_from(UserAccount))
    calls = [client.get("/accounts", headers=h), client.get("/accounts/summary", headers=h),
             make(client, h, role="HOD", email="x@example.invalid", department_code="CS"),
             client.post("/accounts/students/preview", headers=h, json={"admission_year": YEAR}),
             client.post("/accounts/students", headers=h, json={"admission_year": YEAR}),
             client.post(f"/accounts/{DEAN}/reset-password", headers=h),
             client.post(f"/accounts/{DEAN}/status", headers=h, json={"account_status": "DISABLED", "reason": "test"})]
    assert [c.status_code for c in calls] == [403] * 7
    assert client.get("/accounts").status_code == 401
    assert db.scalar(select(func.count()).select_from(UserAccount)) == before


# --- creating ---------------------------------------------------------------------------------------------------------

def test_create_a_club_lead_who_must_choose_a_password_first(client, db, dean, club):
    new = lead(client, dean, club, " Lead@Example.invalid ")
    assert new["email"] == "lead@example.invalid"
    assert verify_password(new["password"], db.get(UserAccount, new["email"]).password_hash)
    r = login(client, new["email"], new["password"]).json()
    assert r["user"]["must_change_password"] is True and r["user"]["club_name"] == "Synthetic Club"
    first = r["access_token"]
    for path in ("/events", "/documents", "/requests", "/students"):
        assert client.get(path, headers=bearer(first)).status_code == 403, path
    assert client.get("/auth/me", headers=bearer(first)).json()["must_change_password"] is True

    done = change(client, first, new["password"], OWN)
    assert done.status_code == 200 and done.json()["user"]["must_change_password"] is False
    assert client.get("/events", headers=bearer(done.json()["access_token"])).status_code == 200
    assert client.get("/auth/me", headers=bearer(first)).status_code == 401          # the first session has ended
    assert login(client, new["email"], new["password"]).status_code == 401
    again = login(client, new["email"], OWN)
    assert again.status_code == 200 and again.json()["user"]["must_change_password"] is False


def test_create_hod_and_student_logins(client, db, dean, batch):
    assert make(client, dean, role="HOD", email="hod2@example.invalid", department_code="cs").status_code == 201
    assert db.get(UserAccount, "hod2@example.invalid").department_code == "CS"
    r = make(client, dean, role="STUDENT", student_usn="rvce31bcs900")               # by admission number
    assert r.status_code == 201 and r.json()["student_usn"] == "1RV31CS900"
    assert r.json()["email"] == "synthetic0@example.invalid"
    assert login(client, "1RV31CS900", r.json()["password"]).status_code == 200
    assert make(client, dean, role="STUDENT", student_usn="1RV31CS900").status_code == 409


@pytest.mark.parametrize("body,status", [
    (dict(role="DEAN", email="d@example.invalid"), 422),                              # never through the API
    (dict(role="HOD", email="d@example.invalid"), 422),
    (dict(role="HOD", department_code="CS"), 422),
    (dict(role="HOD", email="d@example.invalid", department_code="CS", club_id=1), 422),
    (dict(role="HOD", email="not an email", department_code="CS"), 422),
    (dict(role="HOD", email="d@example.invalid", department_code="ZZ"), 404),
    (dict(role="CLUB_LEAD", email="d@example.invalid", club_id=999999), 404),
    (dict(role="STUDENT", student_usn="1RV99XX999"), 404),
    (dict(role="HOD", email=DEAN.upper(), department_code="CS"), 409)])
def test_wrong_accounts_are_refused(client, dean, body, status):
    assert make(client, dean, **body).status_code == status


def test_a_whole_year(client, db, dean, batch):
    want = {"selected": 3, "already_have_login": 0, "email_in_use": 1, "to_create": 2}
    assert client.post("/accounts/students/preview", headers=dean, json={"admission_year": YEAR}).json() == want
    r = client.post("/accounts/students", headers=dean, json={"admission_year": YEAR})
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    logins = r.json()["logins"]
    assert [x["student_usn"] for x in logins] == ["1RV31CS900", "1RV31CS901"]
    assert len({x["password"] for x in logins}) == 2
    assert login(client, "RVCE31BCS901", logins[1]["password"]).json()["user"]["must_change_password"] is True
    again = client.post("/accounts/students", headers=dean, json={"admission_year": YEAR}).json()
    assert again["to_create"] == 0 and again["already_have_login"] == 2 and again["logins"] == []
    none = client.post("/accounts/students/preview", headers=dean, json={"admission_year": YEAR, "department_code": "EC"})
    assert none.json()["selected"] == 0


# --- reset, disable, change -------------------------------------------------------------------------------------------

def test_reset_ends_sessions_and_forces_a_change(client, dean):
    old = headers(client, ROBOTICS)
    r = client.post(f"/accounts/{ROBOTICS}/reset-password", headers=dean)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert client.get("/auth/me", headers=old).status_code == 401
    assert login(client, ROBOTICS).status_code == 401
    assert login(client, ROBOTICS, r.json()["password"]).json()["user"]["must_change_password"] is True


def test_disable_and_enable(client, db, dean):
    old = headers(client, HOD_CS)
    url = f"/accounts/{HOD_CS}/status"
    assert client.post(url, headers=dean, json={"account_status": "DISABLED"}).status_code == 422      # needs a reason
    off = client.post(url, headers=dean, json={"account_status": "DISABLED", "reason": "left the college"})
    assert off.status_code == 200 and off.json()["account_status"] == "DISABLED"
    assert client.get("/auth/me", headers=old).status_code == 401 and login(client, HOD_CS).status_code != 200
    assert client.post(url, headers=dean, json={"account_status": "DISABLED", "reason": "again"}).status_code == 409
    assert client.post(url, headers=dean, json={"account_status": "ACTIVE", "reason": "came back"}).status_code == 200
    assert login(client, HOD_CS).status_code == 200
    entry = db.scalars(select(AuditLog).where(AuditLog.action == "ACCOUNT_STATUS_CHANGED")
                       .order_by(AuditLog.audit_id.desc())).first()
    assert entry.user_email == DEAN and entry.new_values["reason"] == "came back"


def test_the_dean_cannot_lock_themselves_out(client, dean):
    assert client.post(f"/accounts/{DEAN}/status", headers=dean,
                       json={"account_status": "DISABLED", "reason": "oops"}).status_code == 409
    assert client.post(f"/accounts/{DEAN}/reset-password", headers=dean).status_code == 409
    assert client.post("/accounts/nobody@example.invalid/reset-password", headers=dean).status_code == 404


def test_changing_your_own_password_ends_other_sessions(client):
    one, two = (login(client, STUDENT).json()["access_token"] for _ in range(2))
    assert change(client, one, "wrong", OWN).status_code == 422
    assert change(client, one, PW, "short").status_code == 422
    assert client.get("/auth/me", headers=bearer(two)).status_code == 200             # nothing changed so far
    new = change(client, one, PW, OWN)
    assert new.status_code == 200
    assert [client.get("/auth/me", headers=bearer(t)).status_code
            for t in (one, two, new.json()["access_token"])] == [401, 401, 200]
    assert change(client, new.json()["access_token"], OWN, OWN).status_code == 422    # must differ


def test_guessing_the_current_password_is_limited(client):
    token = login(client, STUDENT).json()["access_token"]
    assert [change(client, token, "wrong", OWN).status_code for _ in range(6)] == [422] * 5 + [429]


@pytest.mark.parametrize("new,ok", [("short", False), ("aaaaaaaaaaaa", False), ("x1RV31CS900y", False),
                                    ("synthetic0 pass", False), ("é" * 5 + "abcdefgh" * 9, False), (OWN, True)])
def test_password_rules(new, ok):
    assert (password_problem(new, "synthetic0", "1RV31CS900", None) == "") is ok


def test_first_passwords_are_random_and_typeable():
    made = [temporary_password()[0] for _ in range(20)]
    assert len(set(made)) == 20 and all(password_problem(p) == "" and not set(p) & set("0o1li") for p in made)


# --- lists and secrecy ------------------------------------------------------------------------------------------------

def test_list_filter_search_and_summary(client, db, dean, club, batch):
    lead(client, dean, club)
    page = client.get("/accounts", headers=dean, params={"role": "CLUB_LEAD", "q": "synthetic"}).json()
    assert page["total"] == 1 and page["items"][0]["club_name"] == "Synthetic Club"
    assert client.get("/accounts", headers=dean, params={"limit": 2}).json()["total"] > 2
    s = client.get("/accounts/summary", headers=dean).json()
    assert club not in s["clubs_without_lead"] and "CS" not in s["departments_without_hod"]
    db.add(Department(department_code="ZZ", department_name="Synthetic"))
    db.flush()
    assert "ZZ" in client.get("/accounts/summary", headers=dean).json()["departments_without_hod"]


def test_no_password_is_logged_audited_or_listed(client, db, dean, club, batch, caplog):
    caplog.set_level(logging.DEBUG)
    start = db.scalar(select(func.max(AuditLog.audit_id))) or 0
    new = lead(client, dean, club)
    reset = client.post(f"/accounts/{new['email']}/reset-password", headers=dean).json()
    token = login(client, new["email"], reset["password"]).json()["access_token"]
    assert change(client, token, reset["password"], OWN).status_code == 200
    made = client.post("/accounts/students", headers=dean, json={"admission_year": YEAR}).json()["logins"]
    listed = client.get("/accounts", headers=dean).text
    audited = str(db.execute(text("SELECT * FROM audit_log WHERE audit_id > :s"), {"s": start}).all())
    assert "PASSWORD_CHANGED" in audited and "ACCOUNT_CREATED" in audited
    hashes = list(db.scalars(select(UserAccount.password_hash)))
    for secret in [new["password"], reset["password"], OWN, *(m["password"] for m in made), *hashes, "password_hash"]:
        assert secret not in caplog.text and secret not in audited and secret not in listed
