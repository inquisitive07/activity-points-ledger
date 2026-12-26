"""Dean-only bulk student import and the PROGRAM ID -> department mapping it depends on.

  GET  /students/import/mappings           every proposal, its approval state and student counts
  POST /students/import/mappings/approve   approve one proposal exactly as reviewed (its proposal_digest)
  POST /students/import/mappings/revoke    withdraw an approval (future imports only), with a reason
  POST /students/import/preview            classify every row of a CSV; writes nothing
  POST /students/import/commit             import the previewed file (file_sha256 + preview_digest)

Rules live in app/services/student_import.py and app/services/program_mapping.py. No login accounts are created.
"""
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db, write_transaction
from app.models import Role, UserAccount
from app.ocr import roster as rosters
from app.permissions import require_roles
from app.schemas import (ImportRowOut, ProgramMappingApproveIn, ProgramMappingListOut, ProgramMappingOut,
                         ProgramMappingRevokeIn, StudentImportPreviewOut, StudentImportResultOut)
from app.services import program_mapping as mapping
from app.services import student_import as svc

router = APIRouter(prefix="/students/import", tags=["students"])
dean = require_roles(Role.DEAN)
log = logging.getLogger(__name__)


def _mapping_error(exc: mapping.MappingFileError) -> HTTPException:
    return HTTPException(503, f"The PROGRAM ID mapping file cannot be used: {exc}")


def _read(file: UploadFile) -> bytes:
    data = file.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, f"The file is larger than {settings.max_upload_bytes // (1024 * 1024)} MB")
    if not data:
        raise HTTPException(422, "The file is empty.")
    return data


def _roster_counts() -> dict[str, int] | None:
    """Students per PROGRAM ID in the configured reference roster (counts only), or None."""
    try:
        roster = rosters.configured_roster()
    except rosters.RosterError:
        log.warning("reference roster configured but unreadable")
        return None
    if roster is None:
        return None
    return {mapping.program_key(p): n for p, n in roster.departments().items()}


def _mappings_out(db: Session, views: list[mapping.MappingView]) -> ProgramMappingListOut:
    registered = mapping.student_counts(db)
    roster = _roster_counts()
    return ProgramMappingListOut(
        source=mapping.proposals_path().name, roster_configured=roster is not None,
        programs=[ProgramMappingOut(**mapping.as_dict(v), registered_students=registered.get(v.department_code, 0),
                                    roster_students=None if roster is None else roster.get(v.key, 0))
                  for v in views])


@router.get("/mappings", response_model=ProgramMappingListOut)
def list_mappings(user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    try:
        return _mappings_out(db, mapping.review(db))
    except mapping.MappingFileError as exc:
        raise _mapping_error(exc) from exc


@router.post("/mappings/approve", response_model=ProgramMappingListOut)
def approve_mapping(body: ProgramMappingApproveIn, request: Request, user: UserAccount = Depends(dean),
                    db: Session = Depends(get_db)):
    try:
        with write_transaction(db):
            mapping.approve(db, user, body.program_id, body.proposal_digest, request)
        return _mappings_out(db, mapping.review(db))
    except mapping.MappingFileError as exc:
        raise _mapping_error(exc) from exc


@router.post("/mappings/revoke", response_model=ProgramMappingListOut)
def revoke_mapping(body: ProgramMappingRevokeIn, request: Request, user: UserAccount = Depends(dean),
                   db: Session = Depends(get_db)):
    try:
        with write_transaction(db):
            mapping.revoke(db, user, body.program_id, body.reason, request)
        return _mappings_out(db, mapping.review(db))
    except mapping.MappingFileError as exc:
        raise _mapping_error(exc) from exc


def _row_out(r: svc.Row) -> ImportRowOut:
    return ImportRowOut(line=r.line, usn=r.usn, name=r.name, email=r.email, program_id=r.program_id,
                        admission_year=r.admission_year, entry_type=r.entry_type, student_status=r.student_status,
                        current_semester=r.current_semester, department_code=r.department_code,
                        department_name=r.department_name, action=r.action, problems=r.problems,
                        warnings=r.warnings, differences=r.differences,
                        admission_number=r.admission_number)


@router.post("/preview", response_model=StudentImportPreviewOut)
def preview(file: UploadFile = File(...), user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    data = _read(file)
    try:                                                 # preview only reads: it adds nothing to the session
        p = svc.preview(db, data)
    except svc.ImportFileError as exc:
        raise HTTPException(422, str(exc)) from exc
    except mapping.MappingFileError as exc:
        raise _mapping_error(exc) from exc
    return StudentImportPreviewOut(file_sha256=p.file_sha256, preview_digest=p.preview_digest, counts=p.counts,
                                   programs=p.programs, departments_to_create=p.departments_to_create,
                                   rows=[_row_out(r) for r in p.rows])


@router.post("/commit", response_model=StudentImportResultOut)
def commit(request: Request, file: UploadFile = File(...), file_sha256: str = Form(..., max_length=64),
           preview_digest: str = Form(..., max_length=64), acknowledge_excluded: bool = Form(False),
           user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    data = _read(file)
    try:
        with write_transaction(db):
            return svc.commit(db, user, data, file_sha256, preview_digest, acknowledge_excluded, request)
    except svc.ImportFileError as exc:
        raise HTTPException(422, str(exc)) from exc
    except mapping.MappingFileError as exc:
        raise _mapping_error(exc) from exc
