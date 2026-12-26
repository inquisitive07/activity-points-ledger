"""Create the Dean's login, or choose a new password for an existing one (nobody can reset it from the website).

    docker compose -f docker-compose.yml -f docker-compose.frontend.yml exec api-frontend python scripts/create_dean.py

Asks for the email and the password in the terminal. The password is not shown, not saved anywhere but as a hash, and not
accepted as an argument (arguments end up in the shell history). start.sh runs this when there is no Dean yet.
"""
import re
import sys
from getpass import getpass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.audit import audit  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import AccountStatus, Role, UserAccount  # noqa: E402
from app.security import hash_password, password_problem  # noqa: E402
from app.services.accounts import PASSWORD_CHANGED  # noqa: E402


def save(db: Session, email: str, password: str) -> str:
    """Create or update the account; the caller commits. The Dean chose this password, so no change is asked later."""
    account = db.scalar(select(UserAccount).where(UserAccount.email == email).with_for_update())
    if account is not None and account.role != Role.DEAN:
        raise ValueError(f"{email} is already the login of a {account.role} account. Use another email.")
    created = account is None
    if created:
        account = UserAccount(email=email, role=Role.DEAN)
        db.add(account)
    account.password_hash, account.account_status = hash_password(password), AccountStatus.ACTIVE
    audit(db, None, "DEAN_ACCOUNT_CREATED" if created else PASSWORD_CHANGED, "user_account",
          new_values={"email": email, "by": "scripts/create_dean.py"})
    db.flush()
    return "created" if created else "has a new password"


def main() -> int:
    if not sys.stdin.isatty():
        print("Run this in a terminal: it asks for the password.", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        print(f"Database: {db.execute(text('SELECT current_database()')).scalar()}")
        while True:
            email = input("Dean's email: ").strip().lower()
            if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) and len(email) <= 150:
                break
            print("Enter a valid email address.")
        while True:
            password = getpass("Password (not shown while you type, at least 10 characters): ")
            problem = password_problem(password, email.split("@")[0])
            if not problem and getpass("The same password again: ") != password:
                problem = "The two passwords are not the same"
            if not problem:
                break
            print(f"{problem}.")
        try:
            done = save(db, email, password)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        db.commit()
    print(f"{email} {done}.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, EOFError):
        print("\nNothing was changed.")
        raise SystemExit(1)
