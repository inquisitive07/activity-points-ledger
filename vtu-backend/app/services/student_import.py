"""Dean-only bulk student import from a CSV: preview first, then an explicit confirmation of exactly that preview.

Nothing is invented. Every value of a `student` row comes from the file or from a Dean-approved mapping:
  CSV columns   usn, name, program_id, admission_year, email, entry_type, student_status   (required)
                current_semester                                                            (optional, 1-8)
                admission_number    the college admission number (optional). `usn` may be empty when this is given:
                                    the student is then registered under it until VTU issues the USN
  department    PROGRAM ID -> department through app/services/program_mapping.py: only proposals the Dean approved.
                An approved proposal may name a new department, which the import creates in the same transaction.

Row outcomes (each row gets exactly one):
  NEW                 imported on confirmation
  EXISTING_SAME       already registered with the same details: nothing to do
  EXISTING_DIFFERENT  already registered with different details: reported, never overwritten
  DUPLICATE           an identical repeat of an earlier row: skipped
  CONFLICT            several rows for one USN with different details: none of them is imported
  INVALID             a required value is missing or invalid
  UNVERIFIED          the PROGRAM ID's mapping exists but the Dean has not approved it
  UNMAPPED            the PROGRAM ID has no usable mapping (not listed, no department, or a conflicting proposal)
  EMAIL_IN_USE        the email belongs to another student, or to several USNs in the file

Never: overwriting an existing student, creating a duplicate, creating a login account, merging two PROGRAM IDs,
choosing between conflicting rows, or putting student identities in the audit log (it gets aggregate counts only).

Confirmation: the Dean sends the same file again with the preview's file_sha256 and preview_digest. The import
recomputes the preview under a lock inside one transaction; if the file or ANY row outcome differs from what the
Dean saw (another import, a mapping approval, an edited record), it is refused and must be previewed again. Rows that
will not be imported must be acknowledged explicitly. Then all NEW rows, any new departments and one audit entry
commit together or not at all.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import audit
from app.models import Department, EntryType, Student, StudentStatus, UserAccount
from app.ocr.usn_policy import RVCE_ID, approved_format, examples, usn_format_ok
from app.services import program_mapping as mapping
from app.services.program_mapping import MappingView, clean, program_key
from app.student_ids import find_students

REQUIRED = ("usn", "name", "program_id", "admission_year", "email", "entry_type", "student_status")
OPTIONAL = ("current_semester", "admission_number")
_EMAIL = re.compile(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+")

NEW, EXISTING_SAME, EXISTING_DIFFERENT, DUPLICATE = "NEW", "EXISTING_SAME", "EXISTING_DIFFERENT", "DUPLICATE"
CONFLICT, INVALID, UNVERIFIED, UNMAPPED, EMAIL_IN_USE = "CONFLICT", "INVALID", "UNVERIFIED", "UNMAPPED", "EMAIL_IN_USE"
ACTIONS = (NEW, EXISTING_SAME, EXISTING_DIFFERENT, DUPLICATE, CONFLICT, INVALID, UNVERIFIED, UNMAPPED, EMAIL_IN_USE)
REJECTED = (CONFLICT, INVALID, UNVERIFIED, UNMAPPED, EMAIL_IN_USE)        # a problem with the row: not imported
NEEDS_ACKNOWLEDGMENT = (*REJECTED, EXISTING_DIFFERENT)                      # not imported and worth a decision

PROGRAM_NOT_IN_MAPPING = "NOT_IN_MAPPING"
_PROGRAM_PROBLEM = {
    PROGRAM_NOT_IN_MAPPING: (UNMAPPED, "This PROGRAM ID is not in the mapping file"),
    mapping.NO_DEPARTMENT: (UNMAPPED, "This PROGRAM ID has no department (excluded until it is clarified)"),
    mapping.CONFLICT: (UNMAPPED, "The proposed department for this PROGRAM ID conflicts with existing data"),
    mapping.UNVERIFIED: (UNVERIFIED, "The department mapping for this PROGRAM ID has not been approved by the Dean"),
}


class ImportFileError(Exception):
    """The file cannot be used at all (not UTF-8 CSV, columns missing, no rows)."""


# --- reading and checking the file -------------------------------------------------------------------------------------

@dataclass
class Row:
    line: int
    original: dict[str, str]
    usn: str = ""
    name: str = ""
    email: str = ""
    program_id: str = ""
    admission_year: int | None = None
    entry_type: str = ""
    student_status: str = ""
    current_semester: int | None = None
    admission_number: str | None = None
    department_code: str | None = None
    department_name: str | None = None
    action: str = NEW
    problems: list[dict] = field(default_factory=list)       # [{code, message}]: why the row is not imported
    warnings: list[dict] = field(default_factory=list)       # [{code, message}]: shown, not blocking
    differences: list[str] = field(default_factory=list)     # fields that differ from the existing student

    def problem(self, code: str, message: str) -> None:
        self.problems.append({"code": code, "message": message})

    def identity(self) -> tuple:
        return (self.name.casefold(), self.email, program_key(self.program_id), self.admission_year, self.entry_type,
                self.student_status, self.current_semester, self.admission_number)


def read_rows(data: bytes) -> list[Row]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportFileError("The file is not a UTF-8 CSV.") from exc
    if "\x00" in text:
        raise ImportFileError("The file is not a text CSV.")
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        header = [clean(h).lstrip("﻿").lower() for h in (reader.fieldnames or [])]
        missing = [c for c in REQUIRED if c not in header]
        if missing:
            raise ImportFileError(f"Required column(s) missing: {', '.join(missing)}.")
        if len(set(header)) != len(header):
            raise ImportFileError("A column name appears more than once.")
        reader.fieldnames = header
        rows = []
        for raw in reader:
            line = reader.line_num
            if None in raw:
                raise ImportFileError(f"Line {line} has more values than there are columns.")
            if not any((v or "").strip() for v in raw.values()):
                continue                                                       # blank line
            rows.append(_check(Row(line, {c: raw.get(c) or "" for c in (*REQUIRED, *OPTIONAL)})))
    except csv.Error as exc:
        raise ImportFileError(f"The file is not a valid CSV ({exc}).") from exc
    if not rows:
        raise ImportFileError("The file has no student rows.")
    return rows


def _check(r: Row) -> Row:
    o = r.original
    r.usn = clean(o["usn"]).replace(" ", "").upper()
    r.name, r.program_id = clean(o["name"]), clean(o["program_id"])
    r.email = clean(o["email"]).lower()
    r.entry_type, r.student_status = clean(o["entry_type"]).upper(), clean(o["student_status"]).upper()
    number = clean(o.get("admission_number")).replace(" ", "").upper() or None
    if number and not RVCE_ID.pattern.fullmatch(number):
        r.problem("INVALID_ADMISSION_NUMBER", f"Admission number is not in the approved format (like {RVCE_ID.example})")
    r.usn = r.usn or number or ""                                  # no USN yet: registered under the admission number
    r.admission_number = number or (r.usn if RVCE_ID.pattern.fullmatch(r.usn) else None)
    if RVCE_ID.pattern.fullmatch(r.usn) and r.admission_number != r.usn:
        r.problem("ADMISSION_NUMBERS_DIFFER", "The USN column holds an admission number other than admission_number")
    if not r.usn:
        r.problem("MISSING_USN", "USN and admission number are both empty; one of them is required")
    elif len(r.usn) > 20 or not usn_format_ok(r.usn):
        r.problem("INVALID_USN", f"USN is not in an approved format (like {examples()})")
    if not r.name:
        r.problem("MISSING_NAME", "Name is empty")
    elif len(r.name) > 150:
        r.problem("INVALID_NAME", "Name is longer than 150 characters")
    if not r.email:
        r.problem("MISSING_EMAIL", "Email is empty; an authorized college email is required")
    elif len(r.email) > 150 or not _EMAIL.fullmatch(r.email):
        r.problem("INVALID_EMAIL", "Email is not a valid address")
    if not r.program_id:
        r.problem("MISSING_PROGRAM_ID", "PROGRAM ID is empty")
    year = clean(o["admission_year"])
    this_year = date.today().year
    if not year:
        r.problem("MISSING_ADMISSION_YEAR", "Admission year is empty")
    elif not re.fullmatch(r"\d{4}", year) or not 1900 <= int(year) <= this_year:
        r.problem("INVALID_ADMISSION_YEAR", f"Admission year must be a four-digit year, not later than {this_year}")
    else:
        r.admission_year = int(year)
        fmt = approved_format(r.usn)
        if fmt and (usn_year := fmt.admission_year(r.usn)) != int(year):
            r.warnings.append({"code": "USN_YEAR_DIFFERS",
                               "message": f"The USN's year ({usn_year % 100:02d}) differs from the admission year ({year})"})
    if not r.entry_type:
        r.problem("MISSING_ENTRY_TYPE", "Entry type is empty")
    elif r.entry_type not in {e.value for e in EntryType}:
        r.problem("INVALID_ENTRY_TYPE", "Entry type must be REGULAR or LATERAL")
    if not r.student_status:
        r.problem("MISSING_STUDENT_STATUS", "Student status is empty")
    elif r.student_status not in {s.value for s in StudentStatus}:
        r.problem("INVALID_STUDENT_STATUS", "Student status must be one of " + ", ".join(s.value for s in StudentStatus))
    semester = clean(o.get("current_semester"))
    if semester:
        if not re.fullmatch(r"[1-8]", semester):
            r.problem("INVALID_SEMESTER", "Current semester must be 1-8, or empty when not known")
        else:
            r.current_semester = int(semester)
    if r.problems:
        r.action = INVALID
    return r


# --- preview ------------------------------------------------------------------------------------------------------------

@dataclass
class Preview:
    file_sha256: str
    preview_digest: str
    rows: list[Row]
    programs: list[dict]
    departments_to_create: list[dict]
    counts: dict


def preview(db: Session, data: bytes, views: dict[str, MappingView] | None = None) -> Preview:
    """Classify every row. Reads only; adds nothing to the session."""
    views = mapping.by_key(mapping.review(db)) if views is None else views
    rows = read_rows(data)

    # 1. departments, from approved mappings only
    program_rows: dict[str, list[Row]] = {}
    for r in rows:
        if r.program_id:
            program_rows.setdefault(program_key(r.program_id), []).append(r)
    programs, to_create = [], {}
    for key, same in program_rows.items():
        v = views.get(key)
        status = v.status if v else PROGRAM_NOT_IN_MAPPING
        programs.append({"program_id": same[0].program_id, "rows": len(same),
                         "department_code": v.department_code if v else None,
                         "department_name": v.department_name if v else None,
                         "department_exists": bool(v and v.department_exists),
                         "creates_department": bool(v and v.creates_department), "status": status,
                         "note": v.note if v else None})
        if status == mapping.VERIFIED:
            if v.creates_department:
                to_create[v.department_code] = v.department_name
            for r in same:
                r.department_code, r.department_name = v.department_code, v.department_name
            continue
        action, message = _PROGRAM_PROBLEM[status]
        for r in same:
            if r.action == NEW:
                r.action = action
            r.problem("UNVERIFIED_MAPPING" if action == UNVERIFIED else "UNMAPPED_PROGRAM_ID", message)

    # 2. one USN, several rows: identical ones collapse, different ones are a conflict (all of them)
    by_usn: dict[str, list[Row]] = {}
    for r in rows:
        if r.usn and r.action != INVALID:
            by_usn.setdefault(r.usn, []).append(r)
    for same in by_usn.values():
        if len(same) < 2:
            continue
        if len({r.identity() for r in same}) > 1:
            for r in same:
                r.action = CONFLICT
                r.problem("CONFLICTING_ROWS", "Other rows of the file have this USN with different details (line "
                          + ", ".join(str(o.line) for o in same if o is not r) + ")")
        else:
            for r in same[1:]:
                r.action = DUPLICATE
                r.warnings.append({"code": "DUPLICATE_ROW", "message": f"Repeats line {same[0].line}; skipped"})

    by_number: dict[str, list[Row]] = {}
    for r in rows:
        if r.admission_number and r.action not in (INVALID, DUPLICATE, CONFLICT):
            by_number.setdefault(r.admission_number, []).append(r)
    for same in by_number.values():
        if len({r.usn for r in same}) > 1:
            for r in same:
                r.action = CONFLICT
                r.problem("CONFLICTING_ROWS", "Other rows of the file give this admission number to another USN (line "
                          + ", ".join(str(o.line) for o in same if o is not r) + ")")

    # 3. existing students: compared, never overwritten
    candidates = [r for r in rows if r.action in (NEW, UNVERIFIED, UNMAPPED)]
    existing = find_students(db, [i for r in candidates for i in (r.usn, r.admission_number)])
    for r in candidates:
        s = existing.get(r.usn) or existing.get(r.admission_number)
        if s is None:
            continue
        r.differences = [f for f, same in (
            ("USN", r.usn in (s.usn, s.admission_number)),
            ("admission number", r.admission_number is None or s.admission_number == r.admission_number),
            ("name", s.name.casefold() == r.name.casefold()), ("email", s.email.lower() == r.email),
            ("department", r.department_code is None or s.department_code == r.department_code),
            ("admission_year", s.admission_year == r.admission_year), ("entry_type", s.entry_type == r.entry_type),
            ("student_status", s.student_status == r.student_status),
            ("current_semester", r.current_semester is None or s.current_semester == r.current_semester)) if not same]
        r.problems = [p for p in r.problems if p["code"] not in ("UNMAPPED_PROGRAM_ID", "UNVERIFIED_MAPPING")]
        r.action = EXISTING_DIFFERENT if r.differences else EXISTING_SAME
        if r.differences:
            r.problem("DIFFERS_FROM_REGISTERED", "Already registered with a different " + ", ".join(r.differences)
                      + "; the registered record is not changed")

    # 4. emails: unique among students (compared case-insensitively)
    new = [r for r in rows if r.action == NEW]
    taken = set(db.scalars(select(func.lower(Student.email)).where(func.lower(Student.email).in_({r.email for r in new})))) \
        if new else set()
    in_file = Counter(r.email for r in new)
    for r in new:
        if r.email in taken or in_file[r.email] > 1:
            r.action = EMAIL_IN_USE
            r.problem("EMAIL_IN_USE", "This email already belongs to another registered student" if r.email in taken
                      else "This email is given for more than one USN in the file")

    needed = {r.department_code for r in rows if r.action == NEW}
    create = [{"department_code": c, "department_name": n} for c, n in sorted(to_create.items()) if c in needed]
    counts = {a: sum(r.action == a for r in rows) for a in ACTIONS}
    counts.update(total_rows=len(rows), ready=counts[NEW], rejected=sum(counts[a] for a in REJECTED),
                  needs_acknowledgment=sum(counts[a] for a in NEEDS_ACKNOWLEDGMENT),
                  rows_with_warnings=sum(bool(r.warnings) for r in rows if r.action == NEW),
                  programs=len(programs), unverified_programs=sum(p["status"] == mapping.UNVERIFIED for p in programs),
                  unmapped_programs=sum(p["status"] not in (mapping.VERIFIED, mapping.UNVERIFIED) for p in programs),
                  departments_to_create=len(create))
    file_sha = hashlib.sha256(data).hexdigest()
    outcome = json.dumps({"file": file_sha, "rows": [[r.line, r.action, r.department_code] for r in rows],
                          "create": create}, separators=(",", ":"))
    return Preview(file_sha, hashlib.sha256(outcome.encode()).hexdigest(), rows,
                   sorted(programs, key=lambda p: p["program_id"]), create, counts)


# --- commit -------------------------------------------------------------------------------------------------------------

def commit(db: Session, user: UserAccount, data: bytes, file_sha256: str, preview_digest: str,
           acknowledge_excluded: bool, request: Request | None = None) -> dict:
    """Import the NEW rows of exactly the previewed outcome. The caller wraps this in write_transaction."""
    db.execute(mapping.LOCK)                  # no approval or other import changes the outcome while we work
    if hashlib.sha256(data).hexdigest() != (file_sha256 or "").strip().lower():
        raise HTTPException(409, "This file is not the one that was previewed. Preview it again before importing.")
    p = preview(db, data)
    if p.preview_digest != (preview_digest or "").strip().lower():
        raise HTTPException(409, "The preview is out of date: student records or mapping approvals changed after it "
                                 "was made. Preview the file again.")
    if not p.counts[NEW]:
        raise HTTPException(409, "Nothing to import: no row of this file is a new student ready for import.")
    if p.counts["needs_acknowledgment"] and not acknowledge_excluded:
        raise HTTPException(409, f"{p.counts['needs_acknowledgment']} row(s) will not be imported. Review them and "
                                 "acknowledge that they are left out, or fix the file and preview it again.")
    for d in p.departments_to_create:
        db.add(Department(department_code=d["department_code"], department_name=d["department_name"]))
    new = [r for r in p.rows if r.action == NEW]
    for r in new:
        db.add(Student(usn=r.usn, name=r.name, email=r.email, department_code=r.department_code,
                       entry_type=r.entry_type, admission_year=r.admission_year, current_semester=r.current_semester,
                       student_status=r.student_status, admission_number=r.admission_number))
    db.flush()
    by_department = dict(sorted(Counter(r.department_code for r in new).items()))
    entry = audit(db, user.email, "STUDENTS_IMPORTED", "student", None, new_values={
        "file_sha256": p.file_sha256, "preview_digest": p.preview_digest, "counts": p.counts,
        "excluded_rows_acknowledged": bool(p.counts["needs_acknowledgment"]),
        "departments_created": p.departments_to_create, "students_created_by_department": by_department,
        "programs": [{k: pr[k] for k in ("program_id", "rows", "status", "department_code")} for pr in p.programs],
    }, request=request)
    db.flush()
    c = p.counts
    return {"import_id": entry.audit_id, "audit_action": "STUDENTS_IMPORTED", "file_sha256": p.file_sha256,
            "students_created": len(new), "existing_skipped": c[EXISTING_SAME] + c[EXISTING_DIFFERENT],
            "duplicates_skipped": c[DUPLICATE], "rows_rejected": c["rejected"],
            "departments_created": [d["department_code"] for d in p.departments_to_create],
            "students_created_by_department": by_department, "counts": c, "programs": p.programs}
