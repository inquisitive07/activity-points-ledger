"""One lookup for the two IDs a student can have (owner-approved 2026-12-26, CLAUDE.md 18.5).

  USN               the official VTU number, e.g. 1RV24CS001; arrives some time after admission
  admission number  the college's own number, e.g. RVCE24BCS001; given at admission and never withdrawn

Either one identifies the student. STUDENT.usn stays the primary key: until VTU issues a USN it holds the admission
number, and services/students.assign_usn replaces it later. Neither ID can be computed from the other, so an ID is
only ever matched exactly against what is stored; nothing here corrects or guesses.
"""
import re
from collections.abc import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Student


def normalize_id(raw: str | None) -> str | None:
    """Trim, drop inner spaces and upper-case. Characters OCR may have misread are left exactly as read."""
    return re.sub(r"\s+", "", raw or "").upper() or None


def find_students(db: Session, ids: Iterable[str | None]) -> dict[str, Student]:
    """{normalised ID: student} for every ID that is some student's USN or admission number. An ID that would name
    two different students is left out: the caller sees it as unknown instead of getting an arbitrary one."""
    wanted = {i for i in map(normalize_id, ids) if i}
    if not wanted:
        return {}
    found: dict[str, Student] = {}
    ambiguous = set()
    for s in db.scalars(select(Student).where(or_(Student.usn.in_(wanted), Student.admission_number.in_(wanted)))):
        for value in {s.usn, s.admission_number} & wanted:
            if value in found and found[value].usn != s.usn:
                ambiguous.add(value)
            found[value] = s
    return {k: s for k, s in found.items() if k not in ambiguous}


def find_student(db: Session, value: str | None) -> Student | None:
    return find_students(db, [value]).get(normalize_id(value))
