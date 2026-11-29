"""PROGRAM ID -> department mapping for the student import: proposals in a reviewed file, approvals by the Dean.

PROPOSALS  app/data/program_departments.json (or STUDENT_IMPORT_MAPPING_PATH), tracked in Git and reviewed like code.
           Each entry proposes one department for one PROGRAM ID. A proposal never approves anything by itself.
APPROVALS  The Dean approves a proposal in the application. Each approval or revocation is an append-only AUDIT_LOG
           entry (entity_type "program_mapping", action PROGRAM_MAPPING_VERIFIED / PROGRAM_MAPPING_REVOKED), so it
           records who and when, commits atomically, and cannot be edited afterwards (audit_log is append-only).
           An approval is tied to the exact proposal through its digest: if the proposal is changed later, the
           approval no longer applies and the mapping is unverified again.

Why approvals live in AUDIT_LOG: the finalized 14-table model (CLAUDE.md 5, 17.3) has no mapping table, and adding one
is a schema change that needs the project owner's approval. This keeps the decision in PostgreSQL without one.

Rules
  - Distinct PROGRAM IDs are never merged: entries match after collapsing whitespace and ignoring case, nothing more.
  - A proposal without a department_code ("ME- Mechanical Engineering" until clarified) cannot be approved.
  - A conflicting proposal cannot be approved (see _conflicts).
  - A new department is never created at approval time. The import creates it, in its own transaction, only for an
    approved proposal that needs it.
  - Revoking affects future imports only; students already imported keep their department.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException, Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.audit import audit
from app.config import settings
from app.models import AuditLog, Department, Role, Student, UserAccount

DEFAULT_PROPOSALS = Path(__file__).resolve().parent.parent / "data" / "program_departments.json"
ENTITY = "program_mapping"
VERIFIED_ACTION, REVOKED_ACTION = "PROGRAM_MAPPING_VERIFIED", "PROGRAM_MAPPING_REVOKED"
# Serialises mapping approvals with student imports, so an import never reads a half-changed mapping.
LOCK = text("SELECT pg_advisory_xact_lock(724001)")

VERIFIED, UNVERIFIED, NO_DEPARTMENT, CONFLICT = "VERIFIED", "UNVERIFIED", "NO_DEPARTMENT", "CONFLICT"
_CODE = re.compile(r"[A-Z0-9]{1,10}")


class MappingFileError(Exception):
    """The proposals file cannot be used (unreadable, malformed, or a PROGRAM ID listed twice)."""


def clean(value) -> str:
    return " ".join(unicodedata.normalize("NFC", str(value or "").replace(" ", " ")).split())


def program_key(program_id: str | None) -> str:
    """Whitespace and case only. 'ME- Mechanical Engineering' and 'B.E IN MECHANICAL ENGINEERING' stay different."""
    return clean(program_id).casefold()


@dataclass(frozen=True)
class Proposal:
    program_id: str
    department_code: str | None
    department_name: str | None
    new_department: bool
    note: str | None = None

    @property
    def key(self) -> str:
        return program_key(self.program_id)

    @property
    def digest(self) -> str:
        """What an approval is tied to: the PROGRAM ID and the proposed department, not the note."""
        body = json.dumps([self.key, self.department_code, self.department_name, self.new_department])
        return hashlib.sha256(body.encode()).hexdigest()


def proposals_path() -> Path:
    return Path(settings.student_import_mapping_path or DEFAULT_PROPOSALS)


def load_proposals(path: str | Path | None = None) -> list[Proposal]:
    path = Path(path) if path else proposals_path()
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["programs"]
        if not isinstance(entries, list):
            raise TypeError
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise MappingFileError("The PROGRAM ID mapping file cannot be read or is not in the expected format.") from exc
    out, seen = [], set()
    for i, e in enumerate(entries, start=1):
        if not isinstance(e, dict):
            raise MappingFileError(f"Mapping entry {i} is not an object.")
        program = clean(e.get("program_id"))
        code = e.get("department_code")
        name = clean(e.get("department_name")) or None
        if not program:
            raise MappingFileError(f"Mapping entry {i} has no program_id.")
        if program_key(program) in seen:
            raise MappingFileError(f"Mapping entry {i} repeats a PROGRAM ID; each PROGRAM ID may be listed once.")
        if code is not None and not (isinstance(code, str) and _CODE.fullmatch(code)):
            raise MappingFileError(f"Mapping entry {i} has an invalid department_code (1-10 capital letters/digits).")
        if e.get("new_department") and (code is None or not name or len(name) > 100):
            raise MappingFileError(f"Mapping entry {i} proposes a new department without a code and a name "
                                   "(at most 100 characters).")
        if "verified" in e:
            raise MappingFileError(f"Mapping entry {i} has a 'verified' field. Verification is not set in this file: "
                                   "the Dean approves each mapping in the application.")
        seen.add(program_key(program))
        out.append(Proposal(program, code, name, bool(e.get("new_department")), e.get("note")))
    return out


# --- review --------------------------------------------------------------------------------------------------------

@dataclass
class MappingView:
    program_id: str
    department_code: str | None
    department_name: str | None            # the existing department's name, or the proposed new name
    new_department: bool                   # the proposal asks for a new department
    department_exists: bool
    creates_department: bool               # approved, an import would create the department
    status: str                            # VERIFIED, UNVERIFIED, NO_DEPARTMENT, CONFLICT
    problems: list[str]
    proposal_digest: str
    note: str | None
    verified_by: str | None = None
    verified_at: datetime | None = None
    approval_outdated: bool = False        # approved once, but the proposal has changed since
    last_change: dict | None = field(default=None, repr=False)

    @property
    def key(self) -> str:
        return program_key(self.program_id)


def approvals(db: Session) -> dict[str, AuditLog]:
    """The latest approval or revocation per PROGRAM ID (key), from the append-only audit log."""
    latest: dict[str, AuditLog] = {}
    for entry in db.scalars(select(AuditLog).where(AuditLog.entity_type == ENTITY,
                                                   AuditLog.action.in_((VERIFIED_ACTION, REVOKED_ACTION)))
                            .order_by(AuditLog.audit_id)):
        values = entry.new_values if entry.action == VERIFIED_ACTION else entry.old_values
        key = program_key((values or {}).get("program_id"))
        if key:
            latest[key] = entry
    return latest


def _conflicts(p: Proposal, all_: list[Proposal], departments: dict[str, str]) -> list[str]:
    problems = []
    if p.department_code is None:
        return problems
    if not p.new_department:
        if p.department_code not in departments:
            problems.append(f"Department {p.department_code} does not exist, and the proposal does not create it")
        return problems
    existing = departments.get(p.department_code)
    if existing is not None and existing != p.department_name:
        problems.append(f"Department code {p.department_code} already exists as '{existing}'")
    if existing is None and p.department_name in departments.values():
        other = next(c for c, n in departments.items() if n == p.department_name)
        problems.append(f"The name '{p.department_name}' already belongs to department {other}")
    for o in all_:
        if o is p or not o.new_department:
            continue
        if o.department_code == p.department_code and o.department_name != p.department_name:
            problems.append(f"'{o.program_id}' proposes department {p.department_code} with a different name")
        if o.department_name == p.department_name and o.department_code != p.department_code:
            problems.append(f"'{o.program_id}' proposes the same department name with code {o.department_code}")
    return problems


def review(db: Session, path: str | Path | None = None) -> list[MappingView]:
    proposals = load_proposals(path)
    departments = {d.department_code: d.department_name for d in db.scalars(select(Department))}
    latest = approvals(db)
    out = []
    for p in proposals:
        problems = _conflicts(p, proposals, departments)
        exists = p.department_code in departments
        if p.department_code is None:
            status = NO_DEPARTMENT
        elif problems:
            status = CONFLICT
        else:
            status = UNVERIFIED
        entry = latest.get(p.key)
        view = MappingView(p.program_id, p.department_code,
                           departments.get(p.department_code) or p.department_name, p.new_department, exists,
                           False, status, problems, p.digest, p.note)
        if entry is not None:
            view.last_change = {"action": entry.action, "by": entry.user_email, "at": entry.created_at}
        if entry is not None and entry.action == VERIFIED_ACTION:
            if entry.new_values.get("proposal_digest") == p.digest and status == UNVERIFIED:
                view.status, view.verified_by, view.verified_at = VERIFIED, entry.user_email, entry.created_at
            else:
                view.approval_outdated = True
        view.creates_department = view.status == VERIFIED and p.new_department and not exists
        out.append(view)
    return out


def by_key(views: list[MappingView]) -> dict[str, MappingView]:
    return {v.key: v for v in views}


def student_counts(db: Session) -> dict[str, int]:
    """Registered students per department, counted from the student table."""
    return dict(db.execute(select(Student.department_code, func.count()).group_by(Student.department_code)).all())


def snapshot(view: MappingView) -> dict:
    return {"program_id": view.program_id, "department_code": view.department_code,
            "department_name": view.department_name, "new_department": view.new_department,
            "proposal_digest": view.proposal_digest}


# --- approval ------------------------------------------------------------------------------------------------------

def _dean(user: UserAccount) -> None:
    if user.role != Role.DEAN:
        raise HTTPException(403, "Only the Dean can approve PROGRAM ID mappings")


def _find(db: Session, program_id: str) -> MappingView:
    view = by_key(review(db)).get(program_key(program_id))
    if view is None:
        raise HTTPException(404, "This PROGRAM ID is not in the mapping file")
    return view


def approve(db: Session, user: UserAccount, program_id: str, proposal_digest: str,
            request: Request | None = None) -> MappingView:
    """Approve one proposal exactly as reviewed. The caller wraps this in write_transaction."""
    _dean(user)
    db.execute(LOCK)
    view = _find(db, program_id)
    if view.status == NO_DEPARTMENT:
        raise HTTPException(409, "This PROGRAM ID has no proposed department and cannot be approved. Clarify it and "
                                 "update the mapping file first.")
    if view.status == CONFLICT:
        raise HTTPException(409, "This proposal conflicts with existing departments or other proposals: "
                                 + "; ".join(view.problems))
    if (proposal_digest or "").strip().lower() != view.proposal_digest:
        raise HTTPException(409, "The proposal has changed since you reviewed it. Reload the mappings.")
    if view.status == VERIFIED:
        raise HTTPException(409, "This mapping is already approved")
    entry = audit(db, user.email, VERIFIED_ACTION, ENTITY, None,
                  new_values={**snapshot(view), "department_exists": view.department_exists}, request=request)
    db.flush()
    view.status, view.verified_by, view.verified_at = VERIFIED, user.email, entry.created_at
    view.approval_outdated = False
    view.creates_department = view.new_department and not view.department_exists
    return view


def revoke(db: Session, user: UserAccount, program_id: str, reason: str, request: Request | None = None) -> MappingView:
    _dean(user)
    reason = clean(reason)
    if not reason:
        raise HTTPException(422, "A reason is required to revoke an approval")
    db.execute(LOCK)
    view = _find(db, program_id)
    if view.status != VERIFIED:
        raise HTTPException(409, "This mapping is not approved")
    audit(db, user.email, REVOKED_ACTION, ENTITY, None, old_values=snapshot(view),
          new_values={"reason": reason}, request=request)
    db.flush()
    view.status, view.verified_by, view.verified_at, view.creates_department = UNVERIFIED, None, None, False
    return view


def as_dict(view: MappingView) -> dict:
    d = asdict(view)
    d.pop("last_change", None)
    return d
