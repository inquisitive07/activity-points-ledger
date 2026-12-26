"""Fill the empty real database (vtu_ledger_real) once: departments, point targets, clubs and the real students.

    python scripts/new_real_database.py            # dry run
    python scripts/new_real_database.py --apply    # writes, in one transaction (start.sh does this)

Students are read from the demo database, where they were imported, without its fictional ones. Events, requests, awards,
OCR lists, documents, logins and the audit log are NOT copied. Without a demo database only the departments, targets and
clubs are added; import students on the Dean's Students page. A database that already has students is left alone.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import psycopg  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import import_clubs  # noqa: E402
import seed  # noqa: E402
from app.audit import audit  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Department, PointRequirement, Student  # noqa: E402

TARGET, SOURCE = "vtu_ledger_real", "vtu_ledger_frontend"
COLUMNS = [c.name for c in Student.__table__.columns]
FICTIONAL = {usn for usn, *_ in seed.STUDENTS}


def read_source() -> tuple[list[tuple], list[tuple]]:
    """(departments, students) of the demo database, read only, or the seed's departments and no students."""
    url = make_url(settings.migration_database_url or settings.database_url).set(database=SOURCE)
    connect = dict(host=url.host, port=url.port or 5432, user=url.username, password=url.password)
    with psycopg.connect(**connect, dbname="postgres") as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (SOURCE,)).fetchone():
            return list(seed.DEPARTMENTS), []
    with psycopg.connect(**connect, dbname=SOURCE) as conn:
        conn.read_only = True
        if not conn.execute("SELECT to_regclass('public.student')").fetchone()[0]:
            return list(seed.DEPARTMENTS), []
        departments = conn.execute("SELECT department_code, department_name FROM department").fetchall()
        students = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM student ORDER BY usn").fetchall()
    return departments, [s for s in students if s[COLUMNS.index("usn")] not in FICTIONAL]


def fill(db: Session, departments: list[tuple], students: list[tuple]) -> dict:
    """Add everything to an empty database; the caller commits."""
    db.add_all(Department(department_code=code, department_name=name) for code, name in departments)
    db.add_all(PointRequirement(entry_type=entry, required_points=points) for entry, points in seed.REQUIREMENTS)
    db.flush()
    db.add_all(Student(**dict(zip(COLUMNS, s))) for s in students)
    db.flush()
    data = import_clubs.load(import_clubs.DEFAULT_FILE)
    import_clubs.sync(db, {**data, "renames": []})
    counts = {"departments": len(departments), "students": len(students), "clubs": len(data["clubs"])}
    audit(db, None, "REAL_DATABASE_CREATED", "student", new_values={**counts, "students_copied_from": SOURCE})
    db.flush()
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    a = ap.parse_args()
    with SessionLocal() as db:
        connected = db.execute(text("SELECT current_database()")).scalar()
        if connected != TARGET:
            print(f"Refusing: connected to {connected!r}, not {TARGET!r}.", file=sys.stderr)
            return 2
        if db.scalar(select(func.count()).select_from(Student)) or db.scalar(select(func.count()).select_from(Department)):
            print("The real database is already filled: nothing copied.")
            return 0
        counts = fill(db, *read_source())
        print(", ".join(f"{n} {what}" for what, n in counts.items()))
        if a.apply:
            db.commit()
            print("Saved in the real database.")
        else:
            db.rollback()
            print("Dry run: nothing written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
