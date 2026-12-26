#!/usr/bin/env python3
"""Build a student roster CSV for one admission year from the RVCE course workbooks, and optionally an import CSV.

    uv run --with openpyxl python build_roster.py --year 2024 --workbook "Ability ....xlsx" --workbook "Basket ....xlsx" \\
        --output student_roster_2024.csv
    uv run --with openpyxl python build_roster.py --year 2025 --workbook "Basket ....xlsx" \\
        --output student_roster_2025.csv --import-csv student_import_2025.csv --entry-type LATERAL

Reads every worksheet with a student ID column (STUDENT ID / USN and/or SIN), a name and a PROGRAM ID. A student has a
VTU USN (1RVyy...), a college admission number (RVCEyy...) or both; a row belongs to the year either ID names. Until a
USN exists, the usn column holds the admission number (as STUDENT.usn does, CLAUDE.md 18.5).

Rows of one student are merged. A student whose rows disagree on name, program or ID is left out and listed in
<output>_conflicts.csv: nothing is chosen silently. Email addresses and phone numbers are never read. The import CSV
uses the placeholder address <id>@students.invalid, which can never receive mail.

The output is real student data: keep it out of Git (.gitignore covers /*.csv).
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ALIASES = {
    "usn": {"STUDENT ID", "STUDENTID", "USN"},
    "admission_number": {"SIN", "ADMISSION NO", "ADMISSION NUMBER"},
    "name": {"STUDENT NAME", "STUDENTNAME", "NAME"},
    "program_id": {"PROGRAM ID", "PROGRAMID", "PROGRAM"},
}
USN = re.compile(r"1RV(\d{2})[A-Z]{2}\d{3}")
ADMISSION = re.compile(r"RVCE(\d{2})[A-Z]{3}\d{3}")
ROSTER_FIELDS = ["usn", "name", "program_id", "admission_year", "admission_number"]
IMPORT_FIELDS = ["usn", "admission_number", "name", "program_id", "admission_year", "email", "entry_type",
                 "student_status", "current_semester"]


def clean(value) -> str:
    return re.sub(r"\s+", " ", str(value if value is not None else "").replace("\u00a0", " ")).strip()


def columns_of(row) -> dict[str, int] | None:
    headers = [re.sub(r"[^A-Z ]", "", clean(v).upper()).strip() for v in row]
    found = {field: next((i for i, h in enumerate(headers) if h in names), None) for field, names in ALIASES.items()}
    has_id = found["usn"] is not None or found["admission_number"] is not None
    return found if has_id and found["name"] is not None and found["program_id"] is not None else None


def read_workbook(path: Path, year: int) -> list[dict]:
    from openpyxl import load_workbook
    yy, out = f"{year % 100:02d}", []
    book = load_workbook(path, read_only=True, data_only=True)
    print(f"Reading: {path.name}")
    try:
        for sheet in book.worksheets:
            columns, kept, skipped = None, 0, Counter()
            for row in sheet.iter_rows(values_only=True):
                if columns is None:
                    columns = columns_of(row)
                    continue
                value = {f: clean(row[i]) if i is not None and i < len(row) else "" for f, i in columns.items()}
                usn = value["usn"].replace(" ", "").upper()
                number = value["admission_number"].replace(" ", "").upper()
                if not ADMISSION.fullmatch(number):
                    number = usn if ADMISSION.fullmatch(usn) else ""
                # Only the year is checked here: an odd USN of the year is kept, and the import reports its format.
                in_year = usn.startswith(f"1RV{yy}") or (not USN.fullmatch(usn) and number.startswith(f"RVCE{yy}"))
                if not in_year:
                    continue
                if not value["name"] or not value["program_id"]:
                    skipped["no name" if not value["name"] else "no PROGRAM ID"] += 1
                    continue
                out.append({"usn": usn if usn.startswith("1RV") else number, "admission_number": number,
                            "name": value["name"], "program_id": value["program_id"], "admission_year": str(year)})
                kept += 1
            print(f"  - {sheet.title}: " + (f"{kept} rows" if columns else "no student table")
                  + "".join(f"; {n} skipped ({why})" for why, n in skipped.items()))
    finally:
        book.close()
    return out


def merge(records: list[dict]) -> tuple[list[dict], list[tuple[str, str]]]:
    """(students, conflicts). A blank admission number never conflicts with a filled one."""
    by_usn: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_usn[r["usn"]].append(r)
    owners: dict[str, set] = defaultdict(set)
    for r in records:
        if r["admission_number"]:
            owners[r["admission_number"]].add(r["usn"])
    students, conflicts = [], []
    for usn, rows in sorted(by_usn.items()):
        numbers = {r["admission_number"] for r in rows if r["admission_number"]}
        problems = [what for what, values in (("name", {r["name"].casefold() for r in rows}),
                                              ("PROGRAM ID", {r["program_id"].casefold() for r in rows}),
                                              ("admission number", numbers)) if len(values) > 1]
        if any(len(owners[n]) > 1 for n in numbers):
            problems.append("admission number shared with another student")
        if problems:
            conflicts.append((usn, "; ".join(problems)))
        else:
            students.append({**rows[0], "admission_number": next(iter(numbers), "")})
    return students, conflicts


def write(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    path.chmod(0o600)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--workbook", type=Path, action="append", required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--import-csv", type=Path, help="also write a CSV for the Dean's student import")
    ap.add_argument("--entry-type", choices=["REGULAR", "LATERAL"], help="entry type of every row of --import-csv")
    a = ap.parse_args()
    if a.import_csv and not a.entry_type:
        ap.error("--import-csv needs --entry-type: the workbooks do not say it, so you must")
    try:
        records = [r for path in a.workbook for r in read_workbook(path.expanduser(), a.year)]
    except (OSError, ImportError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    students, conflicts = merge(records)
    write(a.output, ROSTER_FIELDS, students)
    if conflicts:
        path = a.output.with_name(a.output.stem + "_conflicts.csv")
        write(path, ["usn", "problem"], [dict(usn=u, problem=p) for u, p in conflicts])
        print(f"Conflicts to resolve: {path}")
    if a.import_csv:
        write(a.import_csv, IMPORT_FIELDS, [
            {**s, "email": f"{s['usn'].lower()}@students.invalid", "entry_type": a.entry_type,
             "student_status": "ACTIVE", "current_semester": ""} for s in students])
    print(f"\n{a.year}: {len(records)} rows, {len(students)} students written, {len(conflicts)} conflicting left out; "
          f"{sum(bool(s['admission_number']) for s in students)} with an admission number, "
          f"{sum(s['usn'].startswith('1RV') for s in students)} with a USN")
    for program, n in sorted(Counter(s["program_id"] for s in students).items()):
        print(f"  {n:5}  {program}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
