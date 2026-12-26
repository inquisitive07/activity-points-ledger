"""Student lifecycle (CLAUDE.md 4.10, 18.5). Only the Dean changes student_status; records are never deleted.

Any of the four statuses can be set from any other: the source defines the values but no transition order, and the
approved rules need GRADUATED/INACTIVE -> ACTIVE ("to claim for past activity, the Dean first sets the student back
to ACTIVE"). What a status changes is decided elsewhere and only for *new* requests (request_workflow.MAY_SUBMIT):
login, read access, open requests and awards are unaffected.
"""
from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import audit
from app.models import Role, Student, UserAccount
from app.ocr.usn_policy import OFFICIAL_1RV
from app.permissions import not_found
from app.student_ids import find_student, find_students, normalize_id


def change_status(db: Session, user: UserAccount, usn: str, status: str, reason: str | None,
                  request: Request | None = None) -> Student:
    if user.role != Role.DEAN:
        raise HTTPException(403, "Only the Dean can change a student's status")
    student = db.scalar(select(Student).where(Student.usn == usn.strip().upper()).with_for_update())
    if student is None:
        raise not_found("Student")
    if student.student_status == status:
        raise HTTPException(409, f"The student is already {status}")
    old = student.student_status
    student.student_status = status
    db.flush()
    audit(db, user.email, "STUDENT_STATUS_CHANGED", "student", None,
          old_values={"usn": student.usn, "student_status": old},
          new_values={"usn": student.usn, "student_status": status, "reason": reason}, request=request)
    return student


def assign_usn(db: Session, user: UserAccount, current_id: str, new_usn: str, request: Request | None = None) -> Student:
    """Replace the admission number held in STUDENT.usn by the official VTU USN. The foreign keys are ON UPDATE CASCADE,
    so nothing the student has is lost. A student who already has an official USN is never renumbered here."""
    if user.role != Role.DEAN:
        raise HTTPException(403, "Only the Dean can assign a USN")
    found = find_student(db, current_id)
    if found is None:
        raise not_found("Student")
    student = db.scalar(select(Student).where(Student.usn == found.usn).with_for_update()
                        .execution_options(populate_existing=True))
    new = normalize_id(new_usn)
    if not OFFICIAL_1RV.pattern.fullmatch(new or ""):
        raise HTTPException(422, f"{new_usn!r} is not an official USN (like {OFFICIAL_1RV.example})")
    if student is None or OFFICIAL_1RV.pattern.fullmatch(student.usn):
        raise HTTPException(409, "The student already has an official USN")
    if find_students(db, [new]) or db.get(Student, new) is not None:
        raise HTTPException(409, f"{new} already belongs to another student")
    old = {"usn": student.usn, "admission_number": student.admission_number}
    student.admission_number = student.admission_number or student.usn
    student.usn = new
    db.flush()
    db.expire_all()                       # the database changed the referencing rows itself
    audit(db, user.email, "STUDENT_USN_ASSIGNED", "student", None, old_values=old,
          new_values={"usn": student.usn, "admission_number": student.admission_number}, request=request)
    return student
