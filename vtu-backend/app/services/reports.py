"""Report exports as CSV or Excel (CLAUDE.md 13). Every query starts from the caller's scope, so a HOD's file holds
their own department only. Values are the ones the screens show: totals come from STUDENT_POINT_SUMMARY and club issue
counts from request statuses; nothing is calculated here.
"""
import csv
import io
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.models import Club, Event, PointRequest, Student, UserAccount
from app.permissions import request_scope

CSV, XLSX = "csv", "xlsx"
MEDIA = {CSV: "text/csv; charset=utf-8",
         XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

STUDENT_COLUMNS = ["USN", "Admission number", "Name", "Department", "Admission year", "Entry type", "Status", "Semester",
                   "Required points", "Earned points", "Remaining points", "Target reached"]
REQUEST_COLUMNS = ["Request ID", "USN", "Name", "Department", "Type", "Status", "Event", "Club", "Claimed points",
                   "Submitted", "Club reviewed", "Dean decided"]
CLUB_COLUMNS = ["Club", "Open club issues", "Pending Dean issues", "Resolved issues"]


def safe(value):
    """One cell. Text that a spreadsheet would run as a formula gets a leading apostrophe: names, event titles and the
    like are typed by users."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def render(columns: list[str], rows: list[list], fmt: str, sheet: str) -> bytes:
    rows = [[safe(v) for v in r] for r in rows]
    if fmt == CSV:
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(columns)
        writer.writerows(rows)
        return out.getvalue().encode("utf-8-sig")               # the BOM makes Excel read names as UTF-8
    from openpyxl import Workbook
    from openpyxl.styles import Font
    book = Workbook()
    page = book.active
    page.title = sheet
    page.append(columns)
    for r in rows:
        page.append([float(v) if isinstance(v, Decimal) else v for v in r])
    for cell in page[1]:
        cell.font = Font(bold=True)
    for i, column in enumerate(page.columns):
        widest = max(len(str(c.value if c.value is not None else "")) for c in column)
        page.column_dimensions[column[0].column_letter].width = min(max(widest + 2, 10), 48)
    page.freeze_panes = "A2"
    page.auto_filter.ref = page.dimensions
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def student_rows(result) -> list[list]:
    """From routers/students.summaries()."""
    return [[r.Student.usn, r.Student.admission_number, r.Student.name, r.Student.department_code,
             r.Student.admission_year, r.Student.entry_type, r.Student.student_status, r.Student.current_semester,
             r.required_points, r.earned_points, r.remaining_points, r.target_reached] for r in result]


def request_rows(db: Session, user: UserAccount, department: str | None, status: str | None) -> list[list]:
    s = aliased(Student)
    stmt = (select(PointRequest, s.name, s.department_code, Event.event_name, Club.club_name)
            .join(s, s.usn == PointRequest.usn).outerjoin(Event, Event.event_id == PointRequest.event_id)
            .outerjoin(Club, Club.club_id == Event.club_id)
            .where(request_scope(user)).order_by(PointRequest.request_id))
    if department:
        stmt = stmt.where(s.department_code == department)
    if status:
        stmt = stmt.where(PointRequest.status == status)
    return [[p.request_id, p.usn, name, dept, p.request_type, p.status, event or p.claimed_event_name, club,
             p.claimed_points, p.created_at, p.club_reviewed_at, p.dean_decided_at]
            for p, name, dept, event, club in db.execute(stmt)]


def file_name(report: str, fmt: str) -> str:
    return f"{report}-{date.today().isoformat()}.{fmt}"
