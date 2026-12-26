"""LOCAL DEVELOPMENT / DEMO ONLY: STUDENT login accounts for registered students, all with one shared demo password.

Never part of the student import (which creates no accounts) and never used by the API. It is run on purpose through
scripts/demo_student_accounts.py, against a named database, and only for one admission year.

  - One STUDENT user_account per selected student without one: email = the student's email (lower case), student_usn =
    the USN, account_status ACTIVE. Students then sign in with their USN (or that email) and the shared password.
  - Existing accounts are never changed. A student whose email is already the login email of another account is
    skipped and counted, never given an invented email.
  - Account status is independent of student_status (CLAUDE.md 18.5): an INACTIVE student can sign in and read their
    records, but cannot submit new requests.
  - The shared password is hashed once with bcrypt and the same hash is stored for every created account: the
    password is public demo data, so per-account salts would protect nothing, and hashing 1,500 times would take
    minutes. Plaintext is never stored.
  - One audit entry with counts only (no USNs, names or emails).
"""
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.audit import audit
from app.models import AccountStatus, Role, Student, UserAccount
from app.security import hash_password
from app.services.accounts import students_without_login


@dataclass
class DemoAccountPlan:
    students_selected: int
    already_have_account: int
    email_in_use: int
    to_create: list[Student]


def plan(db: Session, admission_year: int) -> DemoAccountPlan:
    p = students_without_login(db, admission_year, active_only=False)
    return DemoAccountPlan(p.selected, p.already_have_login, p.email_in_use, p.to_create)


def create(db: Session, admission_year: int, shared_password: str) -> dict:
    """Create the planned accounts. The caller commits (one transaction) or rolls back."""
    p = plan(db, admission_year)
    password_hash = hash_password(shared_password) if p.to_create else None
    for s in p.to_create:
        db.add(UserAccount(email=s.email.lower(), password_hash=password_hash, role=Role.STUDENT,
                           account_status=AccountStatus.ACTIVE, student_usn=s.usn))
    db.flush()
    counts = {"admission_year": admission_year, "students_selected": p.students_selected,
              "already_had_account": p.already_have_account, "skipped_email_in_use": p.email_in_use,
              "accounts_created": len(p.to_create)}
    if p.to_create:
        audit(db, None, "DEMO_STUDENT_ACCOUNTS_CREATED", "user_account", None, new_values=counts)
    return counts
