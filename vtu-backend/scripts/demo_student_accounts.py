"""LOCAL DEVELOPMENT / DEMO ONLY: give the registered students of one admission year a STUDENT login account with the
shared demo password, so they can sign in with their USN. See app/services/demo_accounts.py for the rules.

    python scripts/demo_student_accounts.py --database vtu_ledger_frontend --admission-year 2024            # dry run
    python scripts/demo_student_accounts.py --database vtu_ledger_frontend --admission-year 2024 --apply    # writes

--database must name the database DATABASE_URL actually points at, or nothing happens. Without --apply only counts are
printed. Everything is one transaction. Never run this against a shared or production database.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.services import demo_accounts  # noqa: E402
from seed import PASSWORD  # noqa: E402  (the documented development-only demo password)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--database", required=True, help="the database DATABASE_URL must point at")
    ap.add_argument("--admission-year", type=int, required=True)
    ap.add_argument("--apply", action="store_true", help="create the accounts (default: dry run)")
    a = ap.parse_args()
    with SessionLocal() as db:
        connected = db.execute(text("SELECT current_database()")).scalar()
        if connected != a.database:
            print(f"Refusing: connected to {connected!r}, not {a.database!r}.", file=sys.stderr)
            return 2
        p = demo_accounts.plan(db, a.admission_year)
        print(f"{connected}: {p.students_selected} students admitted {a.admission_year}; "
              f"{p.already_have_account} already have an account; {p.email_in_use} skipped (email already a login); "
              f"{len(p.to_create)} account(s) to create")
        if not a.apply:
            print("Dry run: nothing written. Add --apply to create them.")
            return 0
        try:
            counts = demo_accounts.create(db, a.admission_year, PASSWORD)
            db.commit()
        except BaseException:
            db.rollback()
            raise
        print(f"Created {counts['accounts_created']} demo STUDENT account(s). Students sign in with their USN.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
