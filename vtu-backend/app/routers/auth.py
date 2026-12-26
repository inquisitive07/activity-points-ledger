from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ratelimit
from app.audit import audit
from app.db import get_db
from app.deps import LOGOUT, Auth, get_auth
from app.models import AccountStatus, Club, Department, Role, Student, UserAccount
from app.schemas import ChangePasswordIn, LoginIn, TokenOut, UserOut
from app.services import accounts
from app.student_ids import find_student
from app.security import create_token, hash_password, password_problem, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

# Checked when the email is unknown, so both cases take the same bcrypt time (no account enumeration by timing).
_DUMMY_HASH = hash_password("timing-equaliser")


def to_out(user: UserAccount, db: Session, must_change: bool = False) -> UserOut:
    out = UserOut(email=user.email, role=user.role, display_name=user.role.title(), student_usn=user.student_usn,
                  department_code=user.department_code, club_id=user.club_id, last_login_at=user.last_login_at,
                  must_change_password=must_change)
    if user.role == Role.STUDENT:
        student = db.get(Student, user.student_usn)
        out.display_name, out.department_code = student.name, student.department_code
    elif user.role == Role.HOD:
        out.display_name = f"HOD, {db.get(Department, user.department_code).department_name}"
    elif user.role == Role.CLUB_LEAD:
        out.club_name = db.scalar(select(Club.club_name).where(Club.club_id == user.club_id))
        out.display_name = f"{out.club_name} lead"
    return out


def find_account(db: Session, identifier: str) -> UserAccount | None:
    """The account a login identifier names: a college email (any role), or a USN or admission number (student accounts only).

    Either ID is resolved to its student (app/student_ids.py) and only when exactly one STUDENT account has it; anything
    else (no such student, no account, several accounts) is treated as an unknown account. The identity
    in the token is still the account's email."""
    if "@" in identifier:
        return db.get(UserAccount, identifier.lower())
    student = find_student(db, identifier)
    if student is None:
        return None
    accounts = db.scalars(select(UserAccount).where(UserAccount.student_usn == student.usn,
                                                    UserAccount.role == Role.STUDENT).limit(2)).all()
    return accounts[0] if len(accounts) == 1 else None


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    identifier = body.email.strip()
    key = f"{identifier.lower()}|{request.client.host if request.client else '-'}"
    ratelimit.check(key)
    user = find_account(db, identifier)
    password_ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if not user or not password_ok:
        ratelimit.record_failure(key)
        # The typed email or USN is recorded only when it names a real account (user_email): an unknown identifier
        # may be a password typed into the wrong field, and must not end up in the audit log.
        audit(db, user.email if user else None, "LOGIN_FAILED", "user_account",
              new_values={"reason": "wrong_password" if user else "unknown_account"}, request=request)
        db.commit()
        raise HTTPException(401, "Invalid email/USN or password")
    if user.account_status != AccountStatus.ACTIVE:
        audit(db, user.email, "LOGIN_REJECTED", "user_account",
              new_values={"reason": "account_disabled"}, request=request)
        db.commit()
        raise HTTPException(403, "This account is disabled. Contact the Dean's office.")
    ratelimit.reset(key)
    old_login = user.last_login_at
    user.last_login_at = datetime.now(timezone.utc)
    must_change = accounts.has_first_password(db, user.email)
    token, lifetime = create_token(user.email, user.role, user.password_hash, must_change=must_change)
    audit(db, user.email, "LOGIN", "user_account",
          old_values={"last_login_at": old_login.isoformat() if old_login else None},
          new_values={"last_login_at": user.last_login_at.isoformat()}, request=request)
    db.commit()
    return TokenOut(access_token=token, expires_in=lifetime, user=to_out(user, db, must_change))


@router.post("/change-password", response_model=TokenOut)
def change_password(body: ChangePasswordIn, request: Request, response: Response, auth: Auth = Depends(get_auth),
                    db: Session = Depends(get_db)):
    """Choose a new password. Every other session of this account ends; this one continues with the returned token."""
    user = db.scalar(select(UserAccount).where(UserAccount.email == auth.user.email).with_for_update())
    key = f"change|{user.email}|{request.client.host if request.client else '-'}"
    ratelimit.check(key)
    if not verify_password(body.current_password, user.password_hash):
        ratelimit.record_failure(key)
        raise HTTPException(422, "The current password is not correct")
    student = db.get(Student, user.student_usn) if user.student_usn else None
    problem = password_problem(body.new_password, user.email.split("@")[0], user.student_usn,
                               student and student.admission_number)
    if not problem and verify_password(body.new_password, user.password_hash):
        problem = "Choose a password different from the current one"
    if problem:
        raise HTTPException(422, problem)
    ratelimit.reset(key)
    user.password_hash = hash_password(body.new_password)
    audit(db, user.email, accounts.PASSWORD_CHANGED, "user_account", new_values={"email": user.email}, request=request)
    token, lifetime = create_token(user.email, user.role, user.password_hash)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return TokenOut(access_token=token, expires_in=lifetime, user=to_out(user, db))


@router.get("/me", response_model=UserOut)
def me(auth: Auth = Depends(get_auth), db: Session = Depends(get_db)):
    return to_out(auth.user, db, bool(auth.claims.get("must_change")))


@router.post("/logout", status_code=204)
def logout(request: Request, auth: Auth = Depends(get_auth), db: Session = Depends(get_db)):
    """Revoke the presented token. The LOGOUT audit row (with the token's jti) is what get_auth checks."""
    audit(db, auth.user.email, LOGOUT, "user_account", new_values={"jti": auth.claims["jti"]}, request=request)
    db.commit()
    return Response(status_code=204)
