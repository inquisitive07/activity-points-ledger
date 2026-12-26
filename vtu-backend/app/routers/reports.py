"""Report downloads: Dean institution-wide, HOD own department (app/services/reports.py). Each one is audited with
counts and filters only."""
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.audit import audit
from app.db import get_db, write_transaction
from app.models import RequestStatus, Role, Student, UserAccount, student_point_summary as sps
from app.permissions import require_roles
from app.routers.events import accountability
from app.routers.students import summaries
from app.services import reports as svc

router = APIRouter(prefix="/reports", tags=["reports"])
readers = require_roles(Role.DEAN, Role.HOD)
Format = Literal["csv", "xlsx"]


def _download(db: Session, user: UserAccount, request: Request, report: str, columns, rows, fmt: str, filters: dict):
    body = svc.render(columns, rows, fmt, report.capitalize())
    with write_transaction(db):
        audit(db, user.email, "REPORT_EXPORTED", "report", None, request=request,
              new_values={"report": report, "format": fmt, "rows": len(rows),
                          "filters": {k: v for k, v in filters.items() if v is not None}})
    return Response(body, media_type=svc.MEDIA[fmt], headers={
        "Content-Disposition": f'attachment; filename="{svc.file_name(report, fmt)}"', "Cache-Control": "no-store"})


def _code(department: str | None) -> str | None:
    return (department or "").strip().upper() or None


@router.get("/students")
def students(request: Request, format: Format = "csv", department: str | None = Query(None, max_length=10),
             admission_year: int | None = Query(None, ge=1900, le=2100), target_reached: bool | None = None,
             user: UserAccount = Depends(readers), db: Session = Depends(get_db)):
    stmt, department = summaries(user), _code(department)
    if department:
        stmt = stmt.where(Student.department_code == department)
    if admission_year is not None:
        stmt = stmt.where(Student.admission_year == admission_year)
    if target_reached is not None:
        stmt = stmt.where(sps.c.target_reached.is_(target_reached))
    rows = svc.student_rows(db.execute(stmt.order_by(Student.department_code, Student.usn)))
    return _download(db, user, request, "students", svc.STUDENT_COLUMNS, rows, format,
                     {"department": department, "admission_year": admission_year, "target_reached": target_reached})


@router.get("/requests")
def requests(request: Request, format: Format = "csv", department: str | None = Query(None, max_length=10),
             status: RequestStatus | None = None, user: UserAccount = Depends(readers), db: Session = Depends(get_db)):
    department = _code(department)
    rows = svc.request_rows(db, user, department, status)
    return _download(db, user, request, "requests", svc.REQUEST_COLUMNS, rows, format,
                     {"department": department, "status": status.value if status else None})


@router.get("/clubs")
def clubs(request: Request, format: Format = "csv", user: UserAccount = Depends(require_roles(Role.DEAN)),
          db: Session = Depends(get_db)):
    rows = [[c.club_name, c.open_club_issues, c.pending_dean_issues, c.resolved_issues] for c in accountability(user, db)]
    return _download(db, user, request, "clubs", svc.CLUB_COLUMNS, rows, format, {})
