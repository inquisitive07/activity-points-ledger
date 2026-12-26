"""Fill STUDENT.admission_number of registered students from a roster CSV with usn and admission_number columns
(build_roster.py).

    python scripts/backfill_admission_numbers.py --database vtu_ledger_frontend --csv /path/roster.csv [--apply]

Dry run unless --apply. Only empty admission numbers are filled; a different stored number, a number given twice or one
already used by another student is counted and left alone. One transaction, one audit entry with counts and the file's
SHA-256. Output is counts only.
"""
import argparse
import csv
import hashlib
import io
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select, text  # noqa: E402

from app.audit import audit  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Student  # noqa: E402
from app.ocr.usn_policy import RVCE_ID  # noqa: E402
from app.student_ids import normalize_id  # noqa: E402


def backfill(db, data: bytes) -> dict:
    """Apply to the session and return counts; the caller commits or rolls back."""
    rows = [(normalize_id(r.get("usn")), normalize_id(r.get("admission_number")))
            for r in csv.DictReader(io.StringIO(data.decode("utf-8-sig")))]
    pairs = {(u, n) for u, n in rows if u and n and u != n}
    per_usn, per_number = Counter(u for u, _ in pairs), Counter(n for _, n in pairs)
    students = {s.usn: s for s in db.scalars(select(Student))}
    used = {s.admission_number: s.usn for s in students.values() if s.admission_number}
    c = Counter({k: 0 for k in ("filled", "already_set", "different_number_kept", "not_registered", "invalid_format",
                                "ambiguous", "number_in_use")})
    for usn, number in pairs:
        s = students.get(usn)
        if s is None:
            c["not_registered"] += 1
        elif not RVCE_ID.pattern.fullmatch(number):
            c["invalid_format"] += 1
        elif per_usn[usn] > 1 or per_number[number] > 1:
            c["ambiguous"] += 1
        elif s.admission_number:
            c["already_set" if s.admission_number == number else "different_number_kept"] += 1
        elif number in used or number in students:
            c["number_in_use"] += 1
        else:
            s.admission_number = number
            c["filled"] += 1
    db.flush()
    if c["filled"]:
        audit(db, None, "STUDENT_ADMISSION_NUMBERS_FILLED", "student", None,
              new_values={**c, "file_sha256": hashlib.sha256(data).hexdigest()})
    return dict(c)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--database", required=True, help="the database DATABASE_URL must point at")
    ap.add_argument("--csv", required=True, type=Path)
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    a = ap.parse_args()
    with SessionLocal() as db:
        connected = db.execute(text("SELECT current_database()")).scalar()
        if connected != a.database:
            print(f"Refusing: connected to {connected!r}, not {a.database!r}.", file=sys.stderr)
            return 2
        for name, n in backfill(db, a.csv.read_bytes()).items():
            print(f"{n:6}  {name.replace('_', ' ')}")
        if a.apply:
            db.commit()
            print("Applied.")
        else:
            db.rollback()
            print("Dry run: nothing written. Add --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
