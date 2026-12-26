"""Login accounts (Dean only). Rules: app/services/accounts.py. Answers that contain a password are never cached."""
from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import get_db, write_transaction
from app.models import AccountStatus, Club, Department, Role, Student, UserAccount
from app.permissions import require_roles
from app.schemas import (AccountIn, AccountOut, AccountPageOut, AccountStatusIn, AccountSummaryOut, NewLoginOut,
                         StudentAccountsIn, StudentAccountsOut, StudentAccountsPlanOut)
from app.services import accounts as svc

router = APIRouter(prefix="/accounts", tags=["accounts"])
dean_only = require_roles(Role.DEAN)


def _select():
    return (select(UserAccount, Student.name, Student.admission_number, Student.department_code.label("student_department"),
                   Club.club_name)
            .outerjoin(Student, Student.usn == UserAccount.student_usn).outerjoin(Club, Club.club_id == UserAccount.club_id))


def _out(row) -> AccountOut:
    a = row.UserAccount
    return AccountOut(email=a.email, role=a.role, account_status=a.account_status, name=row.name, student_usn=a.student_usn,
                      admission_number=row.admission_number, department_code=a.department_code or row.student_department,
                      club_id=a.club_id, club_name=row.club_name, created_at=a.created_at, last_login_at=a.last_login_at)


def _one(db: Session, email: str) -> AccountOut:
    return _out(db.execute(_select().where(UserAccount.email == email.strip().lower())).one())


@router.get("", response_model=AccountPageOut)
def list_accounts(role: Role | None = None, account_status: AccountStatus | None = None, q: str = Query("", max_length=100),
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                  _: UserAccount = Depends(dean_only), db: Session = Depends(get_db)):
    stmt = _select()
    if role:
        stmt = stmt.where(UserAccount.role == role)
    if account_status:
        stmt = stmt.where(UserAccount.account_status == account_status)
    if q.strip():
        term = q.strip().lower()
        stmt = stmt.where(or_(*(func.lower(c).contains(term, autoescape=True) for c in (
            UserAccount.email, Student.name, Student.usn, Student.admission_number, Club.club_name,
            UserAccount.department_code))))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.execute(stmt.order_by(UserAccount.role, UserAccount.email).limit(limit).offset(offset))
    return AccountPageOut(items=[_out(r) for r in rows], total=total, limit=limit, offset=offset)


@router.get("/summary", response_model=AccountSummaryOut)
def summary(_: UserAccount = Depends(dean_only), db: Session = Depends(get_db)):
    active = select(UserAccount).where(UserAccount.account_status == AccountStatus.ACTIVE)
    hod = active.where(UserAccount.department_code == Department.department_code).exists()
    lead = active.where(UserAccount.club_id == Club.club_id).exists()
    return AccountSummaryOut(
        students=db.scalar(select(func.count()).select_from(Student)),
        students_with_login=db.scalar(select(func.count()).select_from(UserAccount).where(UserAccount.role == Role.STUDENT)),
        departments_without_hod=list(db.scalars(select(Department.department_code).where(~hod)
                                                .order_by(Department.department_code))),
        clubs_without_lead=list(db.scalars(select(Club.club_id).where(~lead).order_by(Club.club_name))))


@router.post("", response_model=NewLoginOut, status_code=201)
def create_account(body: AccountIn, request: Request, response: Response, dean: UserAccount = Depends(dean_only),
                   db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    with write_transaction(db):
        return svc.create(db, dean, body, request)


@router.post("/students/preview", response_model=StudentAccountsPlanOut)
def preview_student_accounts(body: StudentAccountsIn, _: UserAccount = Depends(dean_only), db: Session = Depends(get_db)):
    return svc.students_without_login(db, body.admission_year, body.department_code).counts()


@router.post("/students", response_model=StudentAccountsOut, status_code=201)
def create_student_accounts(body: StudentAccountsIn, request: Request, response: Response,
                            dean: UserAccount = Depends(dean_only), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    with write_transaction(db):
        chosen, logins = svc.create_for_students(db, dean, body.admission_year, body.department_code, request)
    return StudentAccountsOut(**chosen.counts(), logins=logins)


@router.post("/{email}/reset-password", response_model=NewLoginOut)
def reset_password(email: str, request: Request, response: Response, dean: UserAccount = Depends(dean_only),
                   db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    with write_transaction(db):
        return svc.reset_password(db, dean, email, request)


@router.post("/{email}/status", response_model=AccountOut)
def set_status(email: str, body: AccountStatusIn, request: Request, dean: UserAccount = Depends(dean_only),
               db: Session = Depends(get_db)):
    with write_transaction(db):
        svc.set_status(db, dean, email, body.account_status, body.reason, request)
    return _one(db, email)
