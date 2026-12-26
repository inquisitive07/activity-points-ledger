"""Fill blank STUDENT.current_semester values with an assumption: the semester a student admitted in a given year is in.

    python scripts/fill_semesters.py --database vtu_ledger_frontend --academic-year 2026 --term odd [--apply]

--academic-year is the year the academic year starts in (2026 for 2026-27). semester = 2 x (academic year - admission
year) + 1 in the odd term, + 2 in the even term, for regular and lateral students alike (owner's decision, CLAUDE.md
18.5). Dry run unless --apply. A recorded semester is never changed, so this cannot move students to the next semester.
Graduated and archived students, results outside 1-8, and students whose admission year disagrees with the year in their
ID are left blank and counted. One transaction, one audit entry with the rule and the counts. Output is counts only.
"""
import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select, text  # noqa: E402

from app.audit import audit  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Student  # noqa: E402
from app.ocr.usn_policy import approved_format  # noqa: E402


def id_years(s: Student) -> set[int]:
    return {f.admission_year(i) for i in (s.usn, s.admission_number) if (f := approved_format(i))}


def fill(db, academic_year: int, term: str) -> dict:
    """Apply to the session and return counts; the caller commits or rolls back."""
    counts, filled = Counter(), Counter()
    for s in db.scalars(select(Student).order_by(Student.usn).with_for_update()):
        semester = 2 * (academic_year - s.admission_year) + (1 if term == "odd" else 2)
        if s.current_semester is not None:
            counts["already recorded, kept"] += 1
        elif s.student_status in ("GRADUATED", "ARCHIVED"):
            counts["graduated or archived, left blank"] += 1
        elif id_years(s) != {s.admission_year}:
            counts["admission year differs from the ID, left blank"] += 1
        elif not 1 <= semester <= 8:
            counts["outside semesters 1-8, left blank"] += 1
        else:
            s.current_semester = semester
            filled[f"admitted {s.admission_year} -> semester {semester}"] += 1
    db.flush()
    if filled:
        audit(db, None, "STUDENT_SEMESTERS_ASSUMED", "student", None, new_values={
            "rule": "2 x (academic year - admission year) + " + ("1" if term == "odd" else "2"),
            "academic_year": academic_year, "term": term, "filled": dict(filled), "not_filled": dict(counts)})
    return {"filled": dict(filled), "not_filled": dict(counts)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--database", required=True, help="the database DATABASE_URL must point at")
    ap.add_argument("--academic-year", required=True, type=int, help="starting year, e.g. 2026 for 2026-27")
    ap.add_argument("--term", required=True, choices=("odd", "even"))
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    a = ap.parse_args()
    with SessionLocal() as db:
        connected = db.execute(text("SELECT current_database()")).scalar()
        if connected != a.database:
            print(f"Refusing: connected to {connected!r}, not {a.database!r}.", file=sys.stderr)
            return 2
        out = fill(db, a.academic_year, a.term)
        for name, n in [*sorted(out["filled"].items()), *sorted(out["not_filled"].items())]:
            print(f"{n:6}  {name}")
        if a.apply:
            db.commit()
            print("Applied." if out["filled"] else "Nothing to fill.")
        else:
            db.rollback()
            print("Dry run: nothing written. Add --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
