#!/usr/bin/env python3
"""Build a minimal 2024 student roster from the supplied RVCE Excel workbooks.

Reads every worksheet containing STUDENT ID, STUDENT NAME and PROGRAM ID columns,
keeps only USNs beginning with 1RV24, deduplicates by USN, and writes a CSV with
only the fields needed for roster matching. Email addresses and phone numbers are
never read or exported.

Usage:
  python build_2024_roster.py \
    --ability "Ability Enhancement courses updated as on 24-09-2025.xlsx" \
    --basket "Basket course updated as on 24-09-2025.xlsx" \
    --output "student_roster_2024.csv"

Dependency:
  python -m pip install openpyxl
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

PREFIX = "1RV24"
REQUIRED_HEADERS = {
    "student_id": {"STUDENT ID", "STUDENTID", "USN"},
    "student_name": {"STUDENT NAME", "STUDENTNAME", "NAME"},
    "program_id": {"PROGRAM ID", "PROGRAMID", "PROGRAM"},
}
OUTPUT_FIELDS = ["usn", "name", "program_id", "admission_year"]


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    # Excel may store values as numbers; USNs should remain text.
    text = str(value).replace("\u00a0", " ").strip()
    text = re.sub(r"\s+", " ", text)
    return text


def normalize_header(value: Any) -> str:
    return re.sub(r"[^A-Z ]", "", clean_text(value).upper()).strip()


def find_header(ws):
    """Find the first row containing all three required student columns."""
    for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        normalized = [normalize_header(value) for value in row]
        positions = {}
        for field, aliases in REQUIRED_HEADERS.items():
            for col_idx, header in enumerate(normalized):
                if header in aliases:
                    positions[field] = col_idx
                    break
        if len(positions) == len(REQUIRED_HEADERS):
            return row_idx, positions
    return None, None


def extract_from_workbook(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"Workbook not found: {path}")

    workbook = load_workbook(path, read_only=True, data_only=True)
    extracted: list[dict[str, str]] = []
    print(f"\nReading: {path.name}")

    try:
        for ws in workbook.worksheets:
            header_row, columns = find_header(ws)
            if not columns:
                print(f"  - {ws.title}: skipped (no student roster header)")
                continue

            sheet_count = 0
            skipped: dict[str, list[int]] = defaultdict(list)     # reason -> worksheet row numbers (no identities)
            for row_number, row in enumerate(ws.iter_rows(min_row=header_row + 1, values_only=True),
                                             start=header_row + 1):
                # Only access the three required columns. Contact details are ignored.
                usn = clean_text(row[columns["student_id"]] if columns["student_id"] < len(row) else "").upper()
                name = clean_text(row[columns["student_name"]] if columns["student_name"] < len(row) else "")
                program = clean_text(row[columns["program_id"]] if columns["program_id"] < len(row) else "")

                if not usn.startswith(PREFIX):
                    continue
                if not name or not program:
                    skipped["missing name" if not name else "missing PROGRAM ID"].append(row_number)
                    continue

                extracted.append({
                    "usn": usn,
                    "name": name,
                    "program_id": program,
                    "admission_year": "2024",
                    "source_workbook": path.name,
                    "source_sheet": ws.title,
                })
                sheet_count += 1

            print(f"  - {ws.title}: {sheet_count} matching 2024 rows")
            for reason, numbers in sorted(skipped.items()):
                shown = ", ".join(map(str, numbers[:20])) + (" ..." if len(numbers) > 20 else "")
                print(f"    ! skipped {len(numbers)} row(s), {reason}: worksheet rows {shown}")
    finally:
        workbook.close()

    return extracted


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a deduplicated 1RV24 student roster CSV.")
    parser.add_argument("--ability", required=True, help="Ability Enhancement workbook path")
    parser.add_argument("--basket", required=True, help="Basket course workbook path")
    parser.add_argument("--output", default="student_roster_2024.csv", help="Output CSV path")
    args = parser.parse_args()

    ability_path = Path(args.ability).expanduser().resolve()
    basket_path = Path(args.basket).expanduser().resolve()
    output_path = Path(args.output).expanduser().resolve()

    try:
        records = extract_from_workbook(ability_path) + extract_from_workbook(basket_path)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    by_usn: dict[str, list[dict[str, str]]] = defaultdict(list)
    for record in records:
        by_usn[record["usn"]].append(record)

    final_rows: list[dict[str, str]] = []
    conflicts: list[tuple[str, str, str]] = []

    for usn in sorted(by_usn):
        entries = by_usn[usn]
        names = {re.sub(r"\s+", " ", item["name"]).strip().casefold() for item in entries}
        programs = {re.sub(r"\s+", " ", item["program_id"]).strip().casefold() for item in entries}

        if len(names) > 1 or len(programs) > 1:
            details = " | ".join(
                f"{item['name']} [{item['program_id']}] from {item['source_workbook']} / {item['source_sheet']}"
                for item in entries
            )
            conflicts.append((usn, "; ".join(sorted(names)), details))
            # Do not silently choose between conflicting identity/department values.
            continue

        # Preserve the first observed display spelling; duplicates collapse to one student.
        chosen = entries[0]
        final_rows.append({
            "usn": usn,
            "name": chosen["name"],
            "program_id": chosen["program_id"],
            "admission_year": "2024",
        })

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(final_rows)

    conflict_path = output_path.with_name(output_path.stem + "_conflicts.csv")
    if conflicts:
        with conflict_path.open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(["usn", "normalized_names", "source_details"])
            writer.writerows(conflicts)

    departments = defaultdict(int)
    for row in final_rows:
        departments[row["program_id"]] += 1

    print("\n========== ROSTER SUMMARY ==========")
    print(f"Extracted 1RV24 rows: {len(records)}")
    print(f"Unique USNs written: {len(final_rows)}")
    print(f"Duplicate rows collapsed: {len(records) - len(by_usn)}")
    print(f"Conflicting USNs excluded: {len(conflicts)}")
    print(f"Departments (PROGRAM ID values): {len(departments)}")
    print(f"Output: {output_path}")
    if conflicts:
        print(f"Conflict report: {conflict_path}")
        print("IMPORTANT: Resolve the conflict report before using the roster for matching.")
    print("Only USN, student name, PROGRAM ID and admission year were exported.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
