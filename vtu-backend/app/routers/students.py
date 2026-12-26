"""Student directory and point summary. Scope is enforced in the query (app/permissions.py), not in the frontend."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import get_db, write_transaction
from app.models import Event, PointLedger, Role, Student, UserAccount, student_point_summary as sps
from app.permissions import not_found, require_roles, student_scope
from app.schemas import AssignUsnIn, LedgerRowOut, StudentDetailOut, StudentStatusIn, StudentSummaryOut
from app.services import students as svc
from app.student_ids import normalize_id

router = APIRouter(prefix="/students", tags=["students"])
readers = require_roles(Role.DEAN, Role.HOD, Role.STUDENT)


def summaries(user: UserAccount):
    """Visible students joined with STUDENT_POINT_SUMMARY (the view supplies required/earned/remaining)."""
    return (select(Student, sps.c.required_points, sps.c.earned_points, sps.c.remaining_points, sps.c.target_reached)
            .join(sps, sps.c.usn == Student.usn).where(student_scope(user)))


def summary_out(row) -> StudentSummaryOut:
    s = row.Student
    return StudentSummaryOut(usn=s.usn, admission_number=s.admission_number, name=s.name, department_code=s.department_code, entry_type=s.entry_type,
                             student_status=s.student_status, admission_year=s.admission_year,
                             current_semester=s.current_semester,
                             required_points=row.required_points,
                             earned_points=row.earned_points, remaining_points=row.remaining_points,
                             target_reached=row.target_reached)


@router.get("", response_model=list[StudentSummaryOut])
def list_students(q: str = "",
                  semester: int | None = Query(None, ge=1, le=8, description="Only students in this semester (1-8)"),
                  semester_unknown: bool = Query(False, description="Only students whose semester is not recorded"),
                  department: str | None = Query(None, max_length=10,
                                                 description="Only this department (within the caller's scope)"),
                  admission_year: int | None = Query(None, ge=1900, le=2100, description="Only this admission year"),
                  sort: Literal["usn", "semester"] = "usn", order: Literal["asc", "desc"] = "asc",
                  user: UserAccount = Depends(readers), db: Session = Depends(get_db)):
    """The caller's visible students (scope first: a HOD still sees only their own department), then the filters.
    `sort` is an allowlist (anything else is a 422), `order` applies to it. Students without a recorded semester
    always sort last, in either direction, and USN ascending is the tie-break, so the order is the same on every call."""
    if semester is not None and semester_unknown:
        raise HTTPException(422, "Use either semester or semester_unknown, not both")
    stmt = summaries(user)
    if q.strip():
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(Student.name).like(like), func.lower(Student.usn).like(like),
                             func.lower(Student.admission_number).like(like)))
    if department and department.strip():
        stmt = stmt.where(Student.department_code == department.strip().upper())
    if admission_year is not None:
        stmt = stmt.where(Student.admission_year == admission_year)
    if semester is not None:
        stmt = stmt.where(Student.current_semester == semester)
    if semester_unknown:
        stmt = stmt.where(Student.current_semester.is_(None))
    if sort == "semester":
        by_semester = Student.current_semester.desc() if order == "desc" else Student.current_semester.asc()
        ordering = (by_semester.nulls_last(), Student.usn.asc())
    else:
        ordering = (Student.usn.desc() if order == "desc" else Student.usn.asc(),)
    return [summary_out(row) for row in db.execute(stmt.order_by(*ordering))]


@router.get("/{usn}", response_model=StudentDetailOut)
def student_detail(usn: str, user: UserAccount = Depends(readers), db: Session = Depends(get_db)):
    wanted = normalize_id(usn)                           # a USN or an admission number
    row = db.execute(summaries(user).where(or_(Student.usn == wanted, Student.admission_number == wanted))
                     .order_by(Student.usn != wanted)).first()
    if row is None:             # out of scope and non-existent look the same on purpose
        raise not_found("Student")
    ledger = db.execute(select(PointLedger, Event.event_name).join(Event, Event.event_id == PointLedger.event_id)
                        .where(PointLedger.usn == row.Student.usn).order_by(PointLedger.ledger_id)).all()
    return StudentDetailOut(
        **summary_out(row).model_dump(),
        ledger=[LedgerRowOut(ledger_id=l.ledger_id, event_id=l.event_id, event_name=name,
                             points_awarded=l.points_awarded, award_date=l.award_date, source_type=l.source_type,
                             status=l.status, supersedes_ledger_id=l.supersedes_ledger_id) for l, name in ledger])


@router.post("/{usn}/status", response_model=StudentSummaryOut)
def change_status(usn: str, body: StudentStatusIn, request: Request,
                  user: UserAccount = Depends(require_roles(Role.DEAN)), db: Session = Depends(get_db)):
    """Dean only: set ACTIVE, GRADUATED, INACTIVE or ARCHIVED. Only ACTIVE students may submit new requests; every
    status keeps login, read access, open requests and awards. Nothing is deleted."""
    with write_transaction(db):
        student = svc.change_status(db, user, usn, body.student_status, body.reason, request)
    return summary_out(db.execute(summaries(user).where(Student.usn == student.usn)).one())


@router.post("/{usn}/assign-usn", response_model=StudentSummaryOut)
def assign_usn(usn: str, body: AssignUsnIn, request: Request,
               user: UserAccount = Depends(require_roles(Role.DEAN)), db: Session = Depends(get_db)):
    """Dean only: give a student who is registered under an admission number the official VTU USN. Their account,
    requests, awards and OCR records follow, and the admission number keeps identifying them."""
    with write_transaction(db):
        student = svc.assign_usn(db, user, usn, body.new_usn, request)
    return summary_out(db.execute(summaries(user).where(Student.usn == student.usn)).one())
