"""OCR batches, the Dean's review of OCR records, and the ledger commit. Dean-only. Rules live in
app/services/ocr.py, processing in app/ocr/pipeline.py. Only POST /ocr/batches/{id}/commit writes to point_ledger
and point_request, and only from the CONFIRMED records of a fully reviewed batch.
"""
import logging
from dataclasses import asdict

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db, write_transaction
from app.models import Department, Document, Event, OcrBatch, OcrBatchStatus, OcrRecord, Role, Student, UserAccount, \
    ValidationStatus
from app.ocr import Extractor, get_extractor, get_ocr_session_factory
from app.ocr import evidence, preprocess
from app.ocr import roster as rosters
from app.ocr.pipeline import process_batch
from app.ocr.suggest import suggestions
from app.ocr.validation import (REASON_GROUPS, batch_warnings, issue_codes, issue_details, reason_groups,
                                unacknowledged_warnings)
from app.permissions import not_found, require_roles
from app.ocr.validation import LOW_CONFIDENCE, REPORT_VERSION, check_event, confirm_mode
from app.schemas import (OcrAcceptIn, OcrAcknowledgeIn, OcrAddRecordIn, OcrAttachEventIn, OcrBatchIn, OcrBatchOut,
                         OcrBulkChangeOut, OcrBulkConfirmOut, OcrBulkDismissIn, OcrBulkIn, OcrBulkPreviewOut,
                         OcrBulkReopenIn, OcrCommitIn, OcrCommitOut, OcrConfirmValidOut, OcrDismissIn, OcrLateAwardIn,
                         OcrLateAwardOut, OcrLateRowOut, OcrPointsValueOut, OcrRecheckOut, OcrRecordOut, OcrRecordPatch,
                         OcrReviewIn, ReasonIn, RosterMatchOut, RosterOut)
from app.services import ocr as svc
from app.services import ocr_review as review
from app.storage import Storage, get_storage

log = logging.getLogger("app.ocr")
dean = require_roles(Role.DEAN)
router = APIRouter(prefix="/ocr", tags=["ocr"], dependencies=[Depends(dean)])


def _batch_rows():
    return (select(OcrBatch, Document.file_name, Document.event_id, Event.event_name)
            .join(Document, Document.document_id == OcrBatch.document_id)
            .outerjoin(Event, Event.event_id == Document.event_id))


def _live_check(db: Session, batch: OcrBatch, event_id: int | None) -> dict | None:
    """For a batch processed before the v2 event/club report: the report recomputed from its stored OCR text. Display
    only: the stored report, the batch warnings and their acknowledgment stay exactly as they are."""
    meta = batch.extracted_metadata or {}
    if batch.status not in (OcrBatchStatus.REVIEW, OcrBatchStatus.COMMITTED) or "event_check" not in meta \
            or (meta.get("event_check") or {}).get("version", 1) >= REPORT_VERSION:
        return None
    event = db.get(Event, event_id) if event_id is not None else None
    report, _ = check_event(db, event, meta.get("title_text") or "", meta.get("title_lines"), meta.get("association"))
    return report


def _same_file_batches(db: Session, batch: OcrBatch) -> list[dict]:
    """Other OCR batches of a signed list with the same SHA-256 (the same file uploaded again). Display only: a
    repeated signed list cannot create a second award (the ACTIVE-award rule), but the Dean should know."""
    doc = db.get(Document, batch.document_id)
    if doc is None:
        return []
    rows = db.execute(select(OcrBatch.ocr_batch_id, OcrBatch.status, Document.document_id, Document.uploaded_at)
                      .join(Document, Document.document_id == OcrBatch.document_id)
                      .where(Document.file_hash == doc.file_hash, Document.document_id != doc.document_id,
                             Document.document_type == doc.document_type)
                      .order_by(OcrBatch.ocr_batch_id)).all()
    return [{"ocr_batch_id": b, "status": st.value if hasattr(st, "value") else st, "document_id": d,
             "uploaded_at": at.isoformat() if at else None} for b, st, d, at in rows]


def _batch_out(db: Session, row, live: bool = False) -> OcrBatchOut:
    batch, file_name, event_id, event_name = row
    counts = dict(db.execute(select(OcrRecord.validation_status, func.count())
                             .where(OcrRecord.ocr_batch_id == batch.ocr_batch_id)
                             .group_by(OcrRecord.validation_status)).all())
    issues: dict[str, int] = {}
    reasons = {g: 0 for g, _ in REASON_GROUPS}
    for message in db.scalars(select(OcrRecord.validation_message)
                              .where(OcrRecord.ocr_batch_id == batch.ocr_batch_id,
                                     OcrRecord.validation_status == ValidationStatus.EXCEPTION)):
        codes = issue_codes(message)
        for code in codes:
            issues[code] = issues.get(code, 0) + 1
        for group in reason_groups(codes):
            reasons[group] += 1
    derived = ("file_name", "event_id", "event_name", "record_counts", "issue_counts", "reason_counts",
               "batch_warnings", "event_acknowledgment", "event_acknowledgment_required", "association",
               "event_check_live", "same_file_batches", "rematch_count")
    fields = {f: getattr(batch, f) for f in OcrBatchOut.model_fields if f not in derived}
    meta = batch.extracted_metadata
    return OcrBatchOut(**fields, file_name=file_name, event_id=event_id, event_name=event_name,
                       record_counts={s.value: counts.get(s.value, 0) for s in ValidationStatus},
                       issue_counts=dict(sorted(issues.items())), reason_counts=reasons,
                       batch_warnings=batch_warnings(meta),
                       event_acknowledgment=(meta or {}).get("event_acknowledgment"),
                       event_acknowledgment_required=batch.status == OcrBatchStatus.REVIEW
                       and bool(unacknowledged_warnings(meta, event_id)),
                       association=(meta or {}).get("association"),
                       event_check_live=_live_check(db, batch, event_id) if live else None,
                       same_file_batches=_same_file_batches(db, batch) if live else None,
                       rematch_count=len(review.rematches(db, batch))
                       if live and batch.status == OcrBatchStatus.REVIEW else 0)


def _load_batch(db: Session, batch_id: int, live: bool = False) -> OcrBatchOut:
    row = db.execute(_batch_rows().where(OcrBatch.ocr_batch_id == batch_id)).first()
    if row is None:
        raise not_found("OCR batch")
    return _batch_out(db, row, live)


def _record_rows():
    return (select(OcrRecord, Student.name, Student.department_code, Department.department_name)
            .outerjoin(Student, Student.usn == OcrRecord.matched_student_usn)
            .outerjoin(Department, Department.department_code == Student.department_code))


DERIVED_RECORD_FIELDS = ("matched_student_name", "matched_student_department", "matched_student_department_name",
                         "issues", "issue_details", "confirm_mode", "blocking_issues", "suggested_students", "has_evidence",
                         "decision", "award")


def _record_out(row, suggestions: dict | None = None, decided: dict | None = None,
                awards: dict | None = None) -> OcrRecordOut:
    record, student_name, department_code, department_name = row
    fields = {f: getattr(record, f) for f in OcrRecordOut.model_fields if f not in DERIVED_RECORD_FIELDS}
    message = record.validation_message
    mode, blocking = confirm_mode(record.validation_status, issue_codes(message) if message else [])
    return OcrRecordOut(**fields, has_evidence=bool(evidence.row_cells(record.raw_extraction)),
                        award=(awards or {}).get(record.ocr_record_id),
                        decision=(decided or {}).get(record.ocr_record_id),
                        suggested_students=(suggestions or {}).get(record.ocr_record_id, []),
                        confirm_mode=mode, blocking_issues=blocking, matched_student_name=student_name, matched_student_department=department_code,
                        matched_student_department_name=department_name,
                        issues=issue_codes(message) if message else [],
                        issue_details=issue_details(message) if message else [])


def _load_record(db: Session, record_id: int) -> OcrRecordOut:
    row = db.execute(_record_rows().where(OcrRecord.ocr_record_id == record_id)).one()
    return _record_out(row, suggestions(db, [row[0]]), review.decisions(db, [row[0]]))


def _schedule(background: BackgroundTasks, batch: OcrBatch, sessions, extractor: Extractor, storage: Storage):
    # Runs after the response, i.e. after the batch row has been committed.
    background.add_task(process_batch, batch.ocr_batch_id, sessions, extractor, storage)


@router.post("/batches", response_model=OcrBatchOut, status_code=202)
def create_batch(body: OcrBatchIn, request: Request, background: BackgroundTasks,
                 user: UserAccount = Depends(dean), db: Session = Depends(get_db),
                 storage: Storage = Depends(get_storage), extractor: Extractor = Depends(get_extractor),
                 sessions=Depends(get_ocr_session_factory)):
    """Queue OCR for an ACTIVE signed point list. 202: the batch is QUEUED; poll GET /ocr/batches/{id}."""
    with write_transaction(db):
        batch = svc.create_batch(db, user, body.document_id, request,
                                 body.association.model_dump() if body.association else None)
    _schedule(background, batch, sessions, extractor, storage)
    return _load_batch(db, batch.ocr_batch_id)


@router.get("/batches", response_model=list[OcrBatchOut])
def list_batches(status: OcrBatchStatus | None = None, document_id: int | None = None,
                 db: Session = Depends(get_db)):
    stmt = _batch_rows()
    if status:
        stmt = stmt.where(OcrBatch.status == status)
    if document_id is not None:
        stmt = stmt.where(OcrBatch.document_id == document_id)
    return [_batch_out(db, row) for row in db.execute(stmt.order_by(OcrBatch.ocr_batch_id.desc()))]


@router.get("/batches/{batch_id}", response_model=OcrBatchOut)
def get_batch(batch_id: int, db: Session = Depends(get_db)):
    return _load_batch(db, batch_id, live=True)


@router.get("/batches/{batch_id}/records", response_model=list[OcrRecordOut])
def list_records(batch_id: int, validation_status: ValidationStatus | None = None, db: Session = Depends(get_db)):
    if db.get(OcrBatch, batch_id) is None:
        raise not_found("OCR batch")
    stmt = _record_rows().where(OcrRecord.ocr_batch_id == batch_id)
    if validation_status:
        stmt = stmt.where(OcrRecord.validation_status == validation_status)
    rows = db.execute(stmt.order_by(OcrRecord.page_number, OcrRecord.row_number, OcrRecord.ocr_record_id)).all()
    found = [row[0] for row in rows]
    suggested, decided = suggestions(db, found), review.decisions(db, found)
    awards = review.awards(db, batch_id, found)
    return [_record_out(row, suggested, decided, awards) for row in rows]


# --- reference-roster evaluation (read-only; never touches records, students or the ledger) ---------------------------

def _roster() -> rosters.Roster | None:
    try:
        return rosters.configured_roster()
    except rosters.RosterError as exc:
        raise HTTPException(409, f"The reference roster is unavailable: {exc}") from exc


@router.get("/roster", response_model=RosterOut)
def roster_summary():
    """Whether a reference roster is configured, and its departments (PROGRAM IDs) with student counts."""
    roster = _roster()
    if roster is None:
        return RosterOut(configured=False)
    return RosterOut(configured=True, admission_year=roster.admission_year, total_students=len(roster.students),
                     departments=[{"program_id": p, "students": n} for p, n in roster.departments().items()],
                     stats=roster.stats)


@router.get("/batches/{batch_id}/roster-match", response_model=RosterMatchOut)
def roster_match(batch_id: int, program_id: str | None = None, db: Session = Depends(get_db)):
    """Check every OCR record of a batch against the reference roster. Reports only: what OCR read, the matched
    student, the selection, the review status and the ledger stay exactly as they are."""
    if db.get(OcrBatch, batch_id) is None:
        raise not_found("OCR batch")
    roster = _roster()
    if roster is None:
        raise HTTPException(409, "No reference roster is configured (ROSTER_CSV_PATH).")
    if program_id is not None and program_id not in roster.departments():
        raise HTTPException(422, "Unknown PROGRAM ID for the reference roster.")
    records = db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == batch_id)
                         .order_by(OcrRecord.page_number, OcrRecord.row_number, OcrRecord.ocr_record_id)).all()
    status = {r.ocr_record_id: r.validation_status for r in records}
    matches = rosters.match_rows([rosters.OcrRow(r.ocr_record_id, r.page_number, r.row_number, r.extracted_usn,
                                                 r.extracted_name) for r in records], roster, program_id)
    return RosterMatchOut(ocr_batch_id=batch_id, admission_year=roster.admission_year, program_id=program_id,
                          summary=rosters.summarize(matches, roster, program_id),
                          rows=[{**{k: v for k, v in asdict(m).items() if k != "ref"}, "ocr_record_id": m.ref,
                                 "validation_status": status[m.ref]} for m in matches])


@router.post("/batches/{batch_id}/retry", response_model=OcrBatchOut, status_code=202)
def retry_batch(batch_id: int, request: Request, background: BackgroundTasks,
                user: UserAccount = Depends(dean), db: Session = Depends(get_db),
                storage: Storage = Depends(get_storage), extractor: Extractor = Depends(get_extractor),
                sessions=Depends(get_ocr_session_factory)):
    """Retry a FAILED batch: the failed batch is kept and a new batch for the same document is queued."""
    with write_transaction(db):
        batch = svc.retry_batch(db, user, batch_id, request)
    _schedule(background, batch, sessions, extractor, storage)
    return _load_batch(db, batch.ocr_batch_id)


@router.post("/batches/{batch_id}/mark-failed", response_model=OcrBatchOut)
def mark_failed(batch_id: int, request: Request, user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    """Recovery for a batch stuck in QUEUED or PROCESSING (its background run was lost, e.g. the API restarted).
    Allowed only after OCR_STALE_MINUTES without progress; 409 before that. The batch becomes FAILED with no records
    and can then be retried (POST /ocr/batches/{id}/retry). Nothing is reprocessed automatically."""
    with write_transaction(db):
        svc.mark_failed(db, user, batch_id, request)
    return _load_batch(db, batch_id)


@router.post("/batches/{batch_id}/acknowledge-event-mismatch", response_model=OcrBatchOut)
def acknowledge_event_mismatch(batch_id: int, body: OcrAcknowledgeIn, request: Request,
                               user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    """Acknowledge the batch-level event/club warning, with a reason (stored on the batch and audited). Required
    before any record is confirmed or the batch is committed. It validates nothing: every record keeps its own
    problems, and the confirm and commit checks are unchanged. 409 if there is nothing to acknowledge, it was
    already acknowledged, or the list is not tagged to an event (which can never be acknowledged)."""
    with write_transaction(db):
        svc.acknowledge_event_warning(db, user, batch_id, body.reason, request)
    return _load_batch(db, batch_id)


@router.post("/batches/{batch_id}/confirm-valid", response_model=OcrConfirmValidOut)
def confirm_valid(batch_id: int, request: Request, body: OcrReviewIn | None = None,
                  user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    """Confirm every record that is VALID (after re-validation) in one step. EXCEPTION records are left for
    individual review. Confirmation is not an award: only POST /ocr/batches/{id}/commit writes the ledger."""
    with write_transaction(db):
        confirmed = svc.confirm_valid(db, user, batch_id, body.comment if body else None, request)
    ids = [r.ocr_record_id for r in confirmed]
    return OcrConfirmValidOut(batch=_load_batch(db, batch_id), records_confirmed=len(ids), confirmed_record_ids=ids)


@router.post("/batches/{batch_id}/bulk-confirm/preview", response_model=OcrBulkPreviewOut)
def bulk_confirm_preview(batch_id: int, body: OcrBulkIn, user: UserAccount = Depends(dean),
                         db: Session = Depends(get_db)):
    """Classify the selected records for bulk confirmation. Read-only: nothing is written or audited (cancelling the
    preview therefore sends no write request)."""
    try:
        return OcrBulkPreviewOut(**svc.bulk_preview(db, user, batch_id, body.record_ids))
    finally:
        db.rollback()                       # a read: never leave anything pending on the session


@router.post("/batches/{batch_id}/bulk-confirm", response_model=OcrBulkConfirmOut)
def bulk_confirm(batch_id: int, body: OcrBulkIn, request: Request, user: UserAccount = Depends(dean),
                 db: Session = Depends(get_db)):
    """Confirm exactly the records accepted in the preview, all or nothing. Records with reviewable warnings are
    confirmed only when listed in override_record_ids with their acknowledged warnings and a shared override_reason;
    any record that fails the single-confirmation checks makes the whole request fail (409/422, nothing confirmed).
    Confirmation is not an award: only POST /ocr/batches/{id}/commit writes the ledger."""
    with write_transaction(db):
        confirmed = svc.bulk_confirm(db, user, batch_id, body.record_ids, body.comment, request,
                                     override_record_ids=body.override_record_ids,
                                     acknowledged_warnings=body.acknowledged_warnings,
                                     override_reason=body.override_reason)
    ids = [r.ocr_record_id for r in confirmed]
    return OcrBulkConfirmOut(batch=_load_batch(db, batch_id), records_confirmed=len(ids), confirmed_record_ids=ids)


@router.post("/batches/{batch_id}/commit", response_model=OcrCommitOut)
def commit_batch(batch_id: int, request: Request, body: OcrCommitIn | None = None, user: UserAccount = Depends(dean),
                 db: Session = Depends(get_db)):
    """Award every CONFIRMED record of a fully reviewed batch (all or nothing), resolve the matching open
    MISSING_FROM_LIST requests, and mark the batch COMMITTED. A repeated or concurrent commit gets 409, and so does one
    whose acknowledged_points are not exactly the unusual values GET .../points-check reports now."""
    with write_transaction(db):
        result = svc.commit_batch(db, user, batch_id, request, body.acknowledged_points if body else None)
    return OcrCommitOut(batch=_load_batch(db, batch_id), **result)


@router.patch("/records/{record_id}", response_model=OcrRecordOut)
def correct_record(record_id: int, body: OcrRecordPatch, request: Request, user: UserAccount = Depends(dean),
                   db: Session = Depends(get_db)):
    """Correct matched_student_usn, extracted_name and/or extracted_points (only the fields sent)."""
    with write_transaction(db):
        svc.correct(db, user, record_id, body.model_dump(include=body.model_fields_set), request)
    return _load_record(db, record_id)


@router.post("/records/{record_id}/confirm", response_model=OcrRecordOut)
def confirm_record(record_id: int, request: Request, body: OcrReviewIn | None = None,
                   user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    with write_transaction(db):
        svc.confirm(db, user, record_id, body.comment if body else None, request,
                    override=bool(body and body.override), acknowledged_warnings=body.acknowledged_warnings if body else None)
    return _load_record(db, record_id)


@router.post("/records/{record_id}/dismiss", response_model=OcrRecordOut)
def dismiss_record(record_id: int, body: OcrDismissIn, request: Request, user: UserAccount = Depends(dean),
                   db: Session = Depends(get_db)):
    """Reject a record, open or already confirmed, with a reason. Nothing is awarded for it."""
    with write_transaction(db):
        svc.dismiss(db, user, record_id, body.reason, body.comment, request)
    return _load_record(db, record_id)


@router.post("/records/{record_id}/reopen", response_model=OcrRecordOut)
def reopen_record(record_id: int, request: Request, body: OcrReviewIn | None = None,
                  user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    with write_transaction(db):
        svc.reopen(db, user, record_id, body.comment if body else None, request)
    return _load_record(db, record_id)


# --- further review actions (services/ocr_review.py) ------------------------------------------------------------------

@router.get("/records/{record_id}/image")
def record_image(record_id: int, view: Literal["row", "page"] = "row", db: Session = Depends(get_db),
                 storage: Storage = Depends(get_storage)):
    """The part of the signed list the record was read from, as a JPEG. The X-Evidence header says what it shows: "row"
    (doubtful cells outlined), "marked-page", or "page" when the row's place on the page is not known for certain."""
    record = db.get(OcrRecord, record_id)
    if record is None:
        raise not_found("OCR record")
    if not preprocess.AVAILABLE:
        raise HTTPException(503, "Page images are not available on this server (the OCR packages are not installed)")
    batch = db.get(OcrBatch, record.ocr_batch_id)
    doc = db.get(Document, batch.document_id)
    pages = ((batch.extracted_metadata or {}).get("preprocessing") or {}).get("pages") or []
    report = next((p for p in pages if p.get("page") == record.page_number), None)

    def read() -> bytes:
        with storage.open(doc.storage_key) as f:
            return f.read()

    def boxes() -> list:
        raws = db.scalars(select(OcrRecord.raw_extraction).where(OcrRecord.ocr_batch_id == batch.ocr_batch_id,
                                                                 OcrRecord.page_number == record.page_number))
        return [c["box"] for raw in raws for c in evidence.row_cells(raw)]

    try:
        page, trusted = evidence.page((batch.ocr_batch_id, record.page_number), read, doc.mime_type, record.page_number,
                                      report, boxes)
        image, shows = evidence.picture(page, trusted, record.raw_extraction, view, float(LOW_CONFIDENCE))
    except Exception as exc:
        log.exception("Could not draw the source of OCR record %s", record_id)
        raise HTTPException(409, "The page of this record could not be drawn from the stored file") from exc
    return Response(image, media_type="image/jpeg", headers={"X-Evidence": shows, "Cache-Control": "private, no-store",
                                                             "X-Content-Type-Options": "nosniff"})


@router.post("/records/{record_id}/accept", response_model=OcrRecordOut)
def accept_record(record_id: int, body: OcrAcceptIn, request: Request, user: UserAccount = Depends(dean),
                  db: Session = Depends(get_db)):
    """Select the student and confirm in one step. Low confidence and a misread ID need no typed reason: "checked
    against the scanned list" is recorded. Other warnings need `comment`; blocking problems still block (422)."""
    with write_transaction(db):
        review.accept(db, user, record_id, body.matched_student_usn, body.comment, request)
    return _load_record(db, record_id)


@router.post("/batches/{batch_id}/bulk-dismiss", response_model=OcrBulkChangeOut)
def bulk_dismiss(batch_id: int, body: OcrBulkDismissIn, request: Request, user: UserAccount = Depends(dean),
                 db: Session = Depends(get_db)):
    """Reject the listed records with one reason, all or nothing."""
    with write_transaction(db):
        changed = review.bulk_dismiss(db, user, batch_id, body.record_ids, body.reason, body.comment, request)
    return OcrBulkChangeOut(batch=_load_batch(db, batch_id), records_changed=len(changed))


@router.post("/batches/{batch_id}/bulk-reopen", response_model=OcrBulkChangeOut)
def bulk_reopen(batch_id: int, body: OcrBulkReopenIn, request: Request, user: UserAccount = Depends(dean),
                db: Session = Depends(get_db)):
    """Undo the decision on the listed records, all or nothing; each is validated again."""
    with write_transaction(db):
        changed = review.bulk_reopen(db, user, batch_id, body.record_ids, body.comment, request)
    return OcrBulkChangeOut(batch=_load_batch(db, batch_id), records_changed=len(changed))


@router.post("/batches/{batch_id}/recheck", response_model=OcrRecheckOut)
def recheck(batch_id: int, request: Request, user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    """Match the unmatched rows again (exact IDs only), for students added since the list was read. Confirms nothing."""
    with write_transaction(db):
        result = review.recheck(db, user, batch_id, request)
    return OcrRecheckOut(batch=_load_batch(db, batch_id, live=True), **result)


@router.post("/batches/{batch_id}/records", response_model=OcrRecordOut, status_code=201)
def add_record(batch_id: int, body: OcrAddRecordIn, request: Request, user: UserAccount = Depends(dean),
               db: Session = Depends(get_db)):
    """Add a participant OCR missed. The row still has to be confirmed."""
    with write_transaction(db):
        record = review.add_record(db, user, batch_id, student_id=body.matched_student_usn, points=body.extracted_points,
                                   page_number=body.page_number, reason=body.reason, line_index=body.line_index,
                                   request=request)
    return _load_record(db, record.ocr_record_id)


@router.post("/batches/{batch_id}/attach-event", response_model=OcrBatchOut)
def attach_event(batch_id: int, body: OcrAttachEventIn, request: Request, user: UserAccount = Depends(dean),
                 db: Session = Depends(get_db)):
    """Tag a signed list uploaded without an event. 409 if it has one."""
    with write_transaction(db):
        review.attach_event(db, user, batch_id, body.event_id, request)
    return _load_batch(db, batch_id, live=True)


@router.post("/batches/{batch_id}/discard", response_model=OcrBatchOut)
def discard(batch_id: int, body: ReasonIn, request: Request, user: UserAccount = Depends(dean),
            db: Session = Depends(get_db)):
    """Close a batch in REVIEW without awarding anything. Its records and the file are kept."""
    with write_transaction(db):
        review.discard(db, user, batch_id, body.reason, request)
    return _load_batch(db, batch_id)


@router.get("/batches/{batch_id}/points-check", response_model=list[OcrPointsValueOut])
def points_check(batch_id: int, db: Session = Depends(get_db)):
    """How many of the batch's records (rejected ones left out) have each points value, with the unusual ones flagged."""
    batch = db.get(OcrBatch, batch_id)
    if batch is None:
        raise not_found("OCR batch")
    return review.points_check(review._records(db, batch_id), svc._event_of(db, batch))


@router.get("/batches/{batch_id}/late-rows", response_model=list[OcrLateRowOut])
def late_rows(batch_id: int, user: UserAccount = Depends(dean), db: Session = Depends(get_db)):
    """Rows of a committed list, rejected as not registered, whose student is registered now."""
    return [OcrLateRowOut(**{f: getattr(x["record"], f) for f in ("ocr_record_id", "page_number", "row_number", "extracted_usn",
                                                                  "extracted_name", "extracted_points")},
                          student_usn=x["student"].usn, student_name=x["student"].name, issues=x["issues"],
                          issue_details=x["issue_details"], confirm_mode=x["confirm_mode"],
                          has_evidence=bool(evidence.row_cells(x["record"].raw_extraction)))
            for x in review.late_rows(db, user, batch_id)]


@router.post("/batches/{batch_id}/late-awards", response_model=OcrLateAwardOut)
def late_awards(batch_id: int, body: OcrLateAwardIn, request: Request, user: UserAccount = Depends(dean),
                db: Session = Depends(get_db)):
    """Award the chosen late rows, all or nothing. Rows with a warning need a reason."""
    with write_transaction(db):
        return OcrLateAwardOut(**review.award_late(db, user, batch_id, body.record_ids, body.reason, request))
