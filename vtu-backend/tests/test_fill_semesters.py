"""scripts/fill_semesters.py: blank semesters assumed from the admission year (CLAUDE.md 18.5). All data is synthetic."""
import pytest
from sqlalchemy import func, select

from app.models import AuditLog, Student
from scripts.fill_semesters import fill
from test_ocr import api, as_, fake  # noqa: F401  (the seeded database)


def add(db, usn, year, entry="REGULAR", status="ACTIVE", semester=None, number=None):
    db.add(Student(usn=usn, admission_number=number, name="Synthetic", email=f"{usn.lower()}@example.invalid",
                   department_code="CS", entry_type=entry, admission_year=year, student_status=status,
                   current_semester=semester))
    db.flush()


def semester(db, usn):
    return db.scalar(select(Student.current_semester).where(Student.usn == usn))


CASES = [  # usn, year, entry, status, recorded, number, odd term, even term
    ("RVCE25BCS981", 2025, "LATERAL", "ACTIVE", None, "RVCE25BCS981", 3, 4),
    ("1RV24CS981", 2024, "REGULAR", "ACTIVE", None, "RVCE24BCS981", 5, 6),
    ("1RV24CS982", 2024, "LATERAL", "ACTIVE", None, None, 5, 6),
    ("1RV24CS983", 2024, "REGULAR", "INACTIVE", None, None, 5, 6),
    ("1RV23CS981", 2023, "LATERAL", "ACTIVE", 7, None, 7, 7),
    ("1RV24CS984", 2024, "REGULAR", "ACTIVE", 2, None, 2, 2),                    # a recorded value is never changed
    ("1RV22CS981", 2022, "REGULAR", "ACTIVE", None, None, None, None),           # would be 9 or 10
    ("1RV27CS981", 2027, "REGULAR", "ACTIVE", None, None, None, None),           # not admitted yet
    ("1RV24CS985", 2024, "REGULAR", "GRADUATED", None, None, None, None),
    ("1RV24CS986", 2024, "REGULAR", "ARCHIVED", None, None, None, None),
    ("1RV24CS987", 2025, "REGULAR", "ACTIVE", None, None, None, None),           # the ID says 2024
    ("1RV24CS988", 2024, "REGULAR", "ACTIVE", None, "RVCE25BCS988", None, None),  # the two IDs disagree
]


@pytest.mark.parametrize("term, column", [("odd", 6), ("even", 7)])
def test_blank_semesters_follow_the_admission_year(db, term, column):
    for usn, year, entry, status, recorded, number, *_ in CASES:
        add(db, usn, year, entry, status, recorded, number)
    fill(db, 2026, term)
    db.expire_all()
    assert {c[0]: semester(db, c[0]) for c in CASES} == {c[0]: c[column] for c in CASES}
    assert db.get(Student, "1RV24CS983").student_status == "INACTIVE"


def test_a_second_run_changes_nothing_and_is_not_audited_again(db):
    add(db, "RVCE25BCS981", 2025)
    logged = select(func.count()).select_from(AuditLog).where(AuditLog.action == "STUDENT_SEMESTERS_ASSUMED")
    before = db.scalar(logged)
    assert fill(db, 2026, "odd")["filled"]["admitted 2025 -> semester 3"] == 1
    entry = db.scalars(select(AuditLog).order_by(AuditLog.audit_id.desc())).first()
    assert entry.action == "STUDENT_SEMESTERS_ASSUMED" and entry.new_values["term"] == "odd"
    assert "RVCE25BCS981" not in str(entry.new_values)                                       # counts only
    assert fill(db, 2026, "even")["filled"] == {}                       # nor does the next term move anyone on
    assert semester(db, "RVCE25BCS981") == 3 and db.scalar(logged) == before + 1
