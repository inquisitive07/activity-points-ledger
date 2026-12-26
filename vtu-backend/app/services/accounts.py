"""Login accounts, managed by the Dean: create, disable, enable and reset.

A first password is random, returned once and stored only as a hash. Whether an account still has its first password is
read from the audit log (the newest of ACCOUNT_CREATED, PASSWORD_RESET and PASSWORD_CHANGED for it), so no column is
needed; accounts without any such entry (the seeded demo ones) are left alone. Role, email and association of an existing
account never change: disable it and create another. DEAN accounts are made on the server only (scripts/create_dean.py).
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import audit
from app.models import (AccountStatus, AuditLog, Club, Department, Role, Student, StudentStatus, UserAccount)
from app.permissions import not_found
from app.schemas import AccountIn, NewLoginOut
from app.security import temporary_password
from app.student_ids import find_student

ACCOUNT_CREATED, PASSWORD_RESET, PASSWORD_CHANGED = "ACCOUNT_CREATED", "PASSWORD_RESET", "PASSWORD_CHANGED"


def has_first_password(db: Session, email: str) -> bool:
    last = db.scalar(select(AuditLog.action)
                     .where(AuditLog.entity_type == "user_account", AuditLog.entity_id == 0,
                            AuditLog.action.in_((ACCOUNT_CREATED, PASSWORD_RESET, PASSWORD_CHANGED)),
                            AuditLog.new_values["email"].astext == email)
                     .order_by(AuditLog.audit_id.desc()).limit(1))
    return last in (ACCOUNT_CREATED, PASSWORD_RESET)


# --- creating ---------------------------------------------------------------------------------------------------------

def _add(db: Session, dean: UserAccount, request: Request | None, *, email: str, role: Role, password_hash: str, **link):
    db.add(UserAccount(email=email, password_hash=password_hash, role=role, account_status=AccountStatus.ACTIVE, **link))
    audit(db, dean.email, ACCOUNT_CREATED, "user_account", new_values={"email": email, "role": role.value, **link},
          request=request)


def create(db: Session, dean: UserAccount, data: AccountIn, request: Request | None = None) -> NewLoginOut:
    role, email, student, link = Role(data.role), data.email, None, {}
    if role == Role.STUDENT:
        student = find_student(db, data.student_usn)
        if student is None:
            raise not_found("Student")
        if db.scalar(select(UserAccount.email).where(UserAccount.student_usn == student.usn)):
            raise HTTPException(409, "This student already has a login. Reset its password instead")
        email, link = email or student.email.lower(), {"student_usn": student.usn}
    elif role == Role.HOD:
        code = data.department_code.strip().upper()
        if db.get(Department, code) is None:
            raise not_found("Department")
        link = {"department_code": code}
    else:
        if db.get(Club, data.club_id) is None:
            raise not_found("Club")
        link = {"club_id": data.club_id}
    if db.scalar(select(UserAccount.email).where(func.lower(UserAccount.email) == email)):
        raise HTTPException(409, "Another account already signs in with this email")
    password, password_hash = temporary_password()
    _add(db, dean, request, email=email, role=role, password_hash=password_hash, **link)
    db.flush()
    return NewLoginOut(email=email, password=password, name=student and student.name, student_usn=student and student.usn,
                       admission_number=student and student.admission_number)


@dataclass
class Selection:
    selected: int
    already_have_login: int
    email_in_use: int
    to_create: list[Student]

    def counts(self) -> dict:
        return {"selected": self.selected, "already_have_login": self.already_have_login,
                "email_in_use": self.email_in_use, "to_create": len(self.to_create)}


def students_without_login(db: Session, admission_year: int, department: str | None = None, *,
                           active_only: bool = True) -> Selection:
    """Students of one year who need a login. One whose email is already someone's login is counted, never given another."""
    stmt = select(Student).where(Student.admission_year == admission_year)
    if active_only:
        stmt = stmt.where(Student.student_status == StudentStatus.ACTIVE)
    if department:
        stmt = stmt.where(Student.department_code == department.strip().upper())
    students = db.scalars(stmt.order_by(Student.usn)).all()
    have = set(db.scalars(select(UserAccount.student_usn).where(UserAccount.student_usn.is_not(None))))
    used = set(db.scalars(select(func.lower(UserAccount.email))))
    missing = [s for s in students if s.usn not in have]
    chosen = []
    for s in missing:
        if s.email.lower() not in used:
            used.add(s.email.lower())
            chosen.append(s)
    return Selection(len(students), len(students) - len(missing), len(missing) - len(chosen), chosen)


def create_for_students(db: Session, dean: UserAccount, admission_year: int, department: str | None,
                        request: Request | None = None) -> tuple[Selection, list[NewLoginOut]]:
    chosen = students_without_login(db, admission_year, department)
    with ThreadPoolExecutor(4) as pool:                      # bcrypt works outside Python's lock
        passwords = list(pool.map(lambda _: temporary_password(), chosen.to_create))
    logins = []
    for s, (password, password_hash) in zip(chosen.to_create, passwords):
        _add(db, dean, request, email=s.email.lower(), role=Role.STUDENT, password_hash=password_hash, student_usn=s.usn)
        logins.append(NewLoginOut(email=s.email.lower(), password=password, name=s.name, student_usn=s.usn,
                                  admission_number=s.admission_number))
    db.flush()
    return chosen, logins


# --- changing ---------------------------------------------------------------------------------------------------------

def _other(db: Session, dean: UserAccount, email: str, what: str) -> UserAccount:
    account = db.scalar(select(UserAccount).where(UserAccount.email == email.strip().lower()).with_for_update())
    if account is None:
        raise not_found("Account")
    if account.email == dean.email:
        raise HTTPException(409, what)
    return account


def reset_password(db: Session, dean: UserAccount, email: str, request: Request | None = None) -> NewLoginOut:
    account = _other(db, dean, email, "Use Change password for your own account")
    password, account.password_hash = temporary_password()
    audit(db, dean.email, PASSWORD_RESET, "user_account", new_values={"email": account.email}, request=request)
    db.flush()
    student = db.get(Student, account.student_usn) if account.student_usn else None
    return NewLoginOut(email=account.email, password=password, name=student and student.name,
                       student_usn=account.student_usn, admission_number=student and student.admission_number)


def set_status(db: Session, dean: UserAccount, email: str, status: str, reason: str, request: Request | None = None) -> None:
    account = _other(db, dean, email, "You cannot disable your own account")
    if account.account_status == status:
        raise HTTPException(409, f"This account is already {status}")
    old, account.account_status = account.account_status, status
    audit(db, dean.email, "ACCOUNT_STATUS_CHANGED", "user_account",
          old_values={"email": account.email, "account_status": old},
          new_values={"email": account.email, "account_status": status, "reason": reason.strip()}, request=request)
    db.flush()
