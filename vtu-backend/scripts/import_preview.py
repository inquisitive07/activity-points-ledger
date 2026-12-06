"""Read-only, counts-only preview of a student import CSV against a named database (the same rules as the Dean's
preview in the application: app/services/student_import.py).

    python scripts/import_preview.py --database vtu_ledger_frontend --csv /path/students.csv [--simulate-approvals]

Read-only twice over: the connection starts with default_transaction_read_only=on and the transaction is declared
READ ONLY, so any write is refused by PostgreSQL itself. Nothing is recorded, ever.
--simulate-approvals treats every mapping proposal that the Dean COULD approve (status UNVERIFIED) as approved, in
memory only, to show what the preview will be once the Dean has approved them in the application. Proposals with a
conflict or without a department stay unusable. No approval is recorded.

Output: counts, PROGRAM IDs and departments only. No USNs, names or emails are printed.
"""
import argparse
import os
import sys
from collections import Counter
from pathlib import Path

os.environ["PGOPTIONS"] = (os.environ.get("PGOPTIONS", "") + " -c default_transaction_read_only=on").strip()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.services import program_mapping as mapping  # noqa: E402
from app.services import student_import as svc  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--database", required=True, help="the database DATABASE_URL must point at")
    ap.add_argument("--csv", required=True, type=Path)
    ap.add_argument("--simulate-approvals", action="store_true")
    a = ap.parse_args()
    data = a.csv.read_bytes()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        connected = db.execute(text("SELECT current_database()")).scalar()
        if connected != a.database:
            print(f"Refusing: connected to {connected!r}, not {a.database!r}.", file=sys.stderr)
            return 2
        assert db.execute(text("SHOW transaction_read_only")).scalar() == "on"
        views = mapping.review(db)
        recorded = Counter(v.status for v in views)
        if a.simulate_approvals:
            for v in views:
                if v.status == mapping.UNVERIFIED:
                    v.status = mapping.VERIFIED
                    v.creates_department = v.new_department and not v.department_exists
        try:
            p = svc.preview(db, data, mapping.by_key(views))
        except svc.ImportFileError as exc:
            print(f"File refused: {exc}", file=sys.stderr)
            return 1
        students_now = db.execute(text("SELECT count(*) FROM student")).scalar()
        db.rollback()

    c = p.counts
    print(f"database {connected} (read-only); registered students now: {students_now}")
    print(f"mapping approvals recorded in this database: {dict(recorded)}"
          + ("  [SIMULATION: approvable proposals treated as approved, nothing recorded]" if a.simulate_approvals else ""))
    print(f"file SHA-256 {p.file_sha256}")
    print(f"rows {c['total_rows']}  ready to import {c['ready']}  rejected {c['rejected']}  "
          f"needs acknowledgment {c['needs_acknowledgment']}  ready rows with warnings {c['rows_with_warnings']}")
    print("outcomes  " + "  ".join(f"{k} {c[k]}" for k in svc.ACTIONS))
    reasons = Counter(x["code"] for r in p.rows for x in r.problems)
    print(f"rejection reasons (row count per reason): {dict(reasons) or 'none'}")
    warnings = Counter(x["code"] for r in p.rows for x in r.warnings)
    print(f"warnings: {dict(warnings) or 'none'}")
    ready = [r for r in p.rows if r.action == svc.NEW]
    print(f"ready rows by entry type {dict(Counter(r.entry_type for r in ready))}  "
          f"by status {dict(Counter(r.student_status for r in ready))}  "
          f"with a semester {sum(r.current_semester is not None for r in ready)}")
    print("PROGRAM ID -> department (rows, mapping status):")
    for pr in p.programs:
        dept = f"{pr['department_code']} · {pr['department_name']}" if pr["department_code"] else "none"
        print(f"  {pr['rows']:4d}  {pr['program_id']:<56} {dept:<52} {pr['status']}"
              + ("  (department created by the import)" if pr["creates_department"] else ""))
    print(f"departments the import would create: "
          f"{', '.join(d['department_code'] for d in p.departments_to_create) or 'none'}")
    print(f"ready rows by department: {dict(sorted(Counter(r.department_code for r in ready).items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
