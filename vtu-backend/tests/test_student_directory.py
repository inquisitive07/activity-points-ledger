"""Student directory: current_semester in the responses, the semester filter, and sorting (GET /students).

Runs against the seeded vtu_ledger_test database inside the `db` fixture's rolled-back transaction. The seed gives
every student semester 7 except one graduated student with none, so each test first adds a few extra students with
known semesters. Nothing here changes the schema or persists.
"""
import pytest

from app.models import Student
from test_auth import DEAN, HOD_CS, HOD_EC, ROBOTICS, STUDENT, headers

# usn, name, department, semester. CS has 1RV22CS001 (semester 7) from the seed; 1RV19AI050 (AI) has no semester.
EXTRA = [("1RV24CS101", "Zara Khan", "CS", 3), ("1RV24CS102", "Aditi Rao", "CS", 3), ("1RV23CS103", "Mohan Das", "CS", 5),
         ("1RV25CS104", "Bela Iyer", "CS", 1), ("1RV20CS105", "Old Timer", "CS", None),
         ("1RV24EC201", "Zoya Ali", "EC", 3), ("1RV25EC202", "Omar Sheikh", "EC", 8)]


@pytest.fixture
def directory(db):
    for usn, name, dept, sem in EXTRA:
        db.add(Student(usn=usn, name=name, email=f"{usn.lower()}@test.invalid", department_code=dept,
                       entry_type="REGULAR", admission_year=2024, current_semester=sem, student_status="ACTIVE"))
    db.flush()


def usns(client, who, query="", **params):
    r = client.get("/students" + query, headers=headers(client, who), params=params)
    assert r.status_code == 200, r.text
    return [s["usn"] for s in r.json()]


# --- the field itself --------------------------------------------------------------------------------------------------

def test_list_and_detail_expose_current_semester(client, directory):
    rows = {s["usn"]: s for s in client.get("/students", headers=headers(client, DEAN)).json()}
    assert rows["1RV24CS101"]["current_semester"] == 3
    assert rows["1RV22CS001"]["current_semester"] == 7                     # from the seed
    assert rows["1RV19AI050"]["current_semester"] is None                  # unknown stays null, never 0
    detail = client.get("/students/1RV24CS101", headers=headers(client, DEAN)).json()
    assert detail["current_semester"] == 3
    assert client.get("/students/1RV19AI050", headers=headers(client, DEAN)).json()["current_semester"] is None


def test_a_student_sees_their_own_semester(client):
    assert client.get("/students/1RV22CS001", headers=headers(client, STUDENT)).json()["current_semester"] == 7


# --- filtering -------------------------------------------------------------------------------------------------------------

def test_semester_filter_returns_only_that_semester(client, directory):
    assert usns(client, DEAN, semester=3) == ["1RV24CS101", "1RV24CS102", "1RV24EC201"]      # USN order by default
    assert sorted(usns(client, DEAN, semester=8)) == ["1RV25EC202"]
    assert usns(client, DEAN, semester=2) == []                           # a valid semester nobody is in: empty, not an error


def test_semester_unknown_returns_only_students_without_one(client, directory):
    assert sorted(usns(client, DEAN, semester_unknown="true")) == ["1RV19AI050", "1RV20CS105"]


def test_semester_and_semester_unknown_together_are_refused(client, directory):
    r = client.get("/students", headers=headers(client, DEAN), params={"semester": 3, "semester_unknown": "true"})
    assert r.status_code == 422


def test_search_and_semester_filters_combine(client, directory):
    assert usns(client, DEAN, q="zara", semester=3) == ["1RV24CS101"]
    assert usns(client, DEAN, q="zara", semester=5) == []                 # matches the name but not the semester
    assert usns(client, DEAN, q="1RV24", semester=3) == ["1RV24CS101", "1RV24CS102", "1RV24EC201"]


# --- sorting -------------------------------------------------------------------------------------------------------------------

def test_default_order_is_still_usn_ascending(client, directory):
    got = usns(client, DEAN)
    assert got == sorted(got) and len(got) == 7 + len(EXTRA)


def test_semester_ascending_is_numeric_with_usn_as_tiebreak_and_unknown_last(client, directory):
    rows = client.get("/students", headers=headers(client, DEAN), params={"sort": "semester", "order": "asc"}).json()
    keys = [(r["current_semester"], r["usn"]) for r in rows]
    known = [k for k in keys if k[0] is not None]
    assert [k[0] for k in known] == sorted(k[0] for k in known)           # 1, 3, 3, 3, 5, 7, ... numerically, not "10" < "2"
    assert known == sorted(known)                                          # equal semesters ordered by USN ascending
    assert known[0] == (1, "1RV25CS104") and known[-1][0] == 8
    assert keys[-2:] == [(None, "1RV19AI050"), (None, "1RV20CS105")]


def test_semester_descending_keeps_unknown_last_and_usn_ascending(client, directory):
    rows = client.get("/students", headers=headers(client, DEAN), params={"sort": "semester", "order": "desc"}).json()
    keys = [(r["current_semester"], r["usn"]) for r in rows]
    known = [k for k in keys if k[0] is not None]
    assert [k[0] for k in known] == sorted((k[0] for k in known), reverse=True)
    assert known[0][0] == 8 and known[-1] == (1, "1RV25CS104")
    threes = [u for s, u in known if s == 3]
    assert threes == sorted(threes)                                        # the tie-break does not flip with the direction
    assert keys[-2:] == [(None, "1RV19AI050"), (None, "1RV20CS105")]


def test_sorting_is_repeatable(client, directory):
    first = usns(client, DEAN, sort="semester", order="desc")
    assert all(usns(client, DEAN, sort="semester", order="desc") == first for _ in range(3))


def test_usn_descending(client, directory):
    got = usns(client, DEAN, sort="usn", order="desc")
    assert got == sorted(got, reverse=True)


def test_sort_works_together_with_search_and_filter(client, directory):
    assert usns(client, DEAN, q="1RV24", sort="semester", order="desc") == ["1RV24CS101", "1RV24CS102", "1RV24EC201"]
    assert usns(client, DEAN, q="CS", semester=3, sort="usn", order="desc") == ["1RV24CS102", "1RV24CS101"]


# --- invalid parameters --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("params", [{"semester": 0}, {"semester": 9}, {"semester": -1}, {"semester": "abc"},
                                    {"semester": "3.5"}, {"sort": "name"}, {"sort": "earned_points"},
                                    {"sort": "usn; DROP TABLE student"}, {"sort": "SEMESTER"}, {"order": "sideways"},
                                    {"semester_unknown": "maybe"}])
def test_invalid_parameters_are_rejected(client, directory, params):
    assert client.get("/students", headers=headers(client, DEAN), params=params).status_code == 422


# --- scoping is unchanged -----------------------------------------------------------------------------------------------------

def test_hod_filters_and_sorts_only_within_their_department(client, directory):
    assert usns(client, HOD_CS, sort="semester", order="asc") == \
        ["1RV25CS104", "1RV24CS101", "1RV24CS102", "1RV23CS103", "1RV22CS001", "1RV20CS105"]
    assert usns(client, HOD_CS, semester=3, sort="semester") == ["1RV24CS101", "1RV24CS102"]   # the EC student in 3 is not shown
    assert usns(client, HOD_CS, semester=8) == []                          # an EC-only semester
    assert usns(client, HOD_CS, semester_unknown="true") == ["1RV20CS105"]
    assert usns(client, HOD_EC, semester=3) == ["1RV24EC201"]
    assert usns(client, HOD_CS, q="zoya", semester=3) == []                # a search cannot reach another department either


def test_hod_cannot_reach_other_departments_through_any_parameter(client, directory):
    h = headers(client, HOD_CS)
    for params in ({}, {"semester": 3}, {"q": "EC"}, {"sort": "semester", "order": "desc"}, {"semester_unknown": "true"}):
        rows = client.get("/students", headers=h, params=params).json()
        assert {r["department_code"] for r in rows} <= {"CS"}, params
    assert client.get("/students/1RV24EC201", headers=h).status_code == 404


def test_a_student_still_sees_only_themself_whatever_the_filters(client, directory):
    h = headers(client, STUDENT)
    assert [s["usn"] for s in client.get("/students", headers=h, params={"semester": 7}).json()] == ["1RV22CS001"]
    assert client.get("/students", headers=h, params={"semester": 3}).json() == []
    assert [s["usn"] for s in client.get("/students", headers=h, params={"sort": "semester"}).json()] == ["1RV22CS001"]


def test_club_leads_and_anonymous_callers_are_still_refused(client, directory):
    assert client.get("/students", headers=headers(client, ROBOTICS), params={"semester": 3}).status_code == 403
    assert client.get("/students", headers=headers(client, ROBOTICS), params={"sort": "semester"}).status_code == 403
    assert client.get("/students", params={"semester": 3}).status_code == 401
    assert client.get("/students").status_code == 401
