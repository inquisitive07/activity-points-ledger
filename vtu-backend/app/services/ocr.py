"""OCR batches and the Dean's review of OCR records (CLAUDE.md 4.1, 4.6, 9, 18.5).

Functions flush but never commit: routers wrap them in db.write_transaction, so each change and its audit entry are
committed together. Processing itself runs in the background (app/ocr/pipeline.py).

Batch states:   QUEUED -> PROCESSING -> REVIEW | FAILED;  REVIEW -> COMMITTED (commit_batch, below).
  * Recovery: a QUEUED or PROCESSING batch with no result after settings.ocr_stale_minutes (its background run
    was lost, e.g. the API restarted) can be marked FAILED by the Dean (mark_failed), and then retried. Such a
    batch has no records (records are written in the same transaction that sets REVIEW), and a run that finishes
    late is discarded by the pipeline, so recovery can neither duplicate records nor create awards.
  * A document can be processed again: every run is a new batch, earlier batches are never overwritten.
  * While a batch of the document is QUEUED or PROCESSING, no new batch is started for it.
  * Retry: a FAILED batch stays as it is (with its error message); retrying creates a new batch for the same
    document. Only the document's latest batch can be retried, so a failed batch is retried at most once.

Record states (review only while the batch is in REVIEW):
  VALID | EXCEPTION  -- correct -->  re-validated: VALID | EXCEPTION
  VALID | EXCEPTION  -- confirm -->  CONFIRMED      (the only records the CP5 commit may award)
  VALID | EXCEPTION  -- dismiss -->  DISMISSED
  CONFIRMED | DISMISSED -- reopen --> re-validated: VALID | EXCEPTION
After every action the batch's open records are re-validated, because one record's change can settle or create a
duplicate on another. Status changes caused that way are listed in the action's audit entry.

Bulk confirmation (bulk_preview, bulk_confirm) is the per-record confirm applied to a Dean-chosen set at once: the
preview only reads; the confirm accepts exactly the previewed records, only if every one of them is still VALID after
re-validation under the batch lock (otherwise nothing is confirmed), and audits every record. EXCEPTION records are
never bulk-confirmed: each needs its own decision.

Event/club association (_association): the Dean's choice at batch creation, stored in
extracted_metadata["association"]. The awarded event is always DOCUMENT.event_id; a manually entered event name is
a reference only, and such a list can never be confirmed or committed (it has no event tag).

Only commit_batch writes to point_ledger and point_request, and only from CONFIRMED records of a fully reviewed
batch. Extraction and review never award points.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException, Request
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.audit import audit, snapshot
from app.config import settings
from app.models import (AuditLog, Club, Document, DocumentStatus, DocumentType, Event, EventStatus, LedgerSourceType,
                        LedgerStatus, OcrBatch, OcrBatchStatus, OcrRecord, PointLedger, PointLedgerDocument,
                        PointRequest, RequestType, Role, Student, UserAccount, ValidationStatus)
from app.ocr.pipeline import BATCH_FIELDS
from app.ocr.validation import (IDENTITY_ISSUES, MAX_POINTS, OPEN, batch_warnings, confirm_mode, issue_codes, issue_details,
                                override_reason_problem, reason_groups, reason_problem,
                                unacknowledged_warnings, validate_records)
from app.permissions import not_found
from app.services import documents as docs
from app.services import request_workflow as wf
from app.services.request_workflow import active_award
from app.student_ids import find_student, normalize_id

V = ValidationStatus
IN_FLIGHT = (OcrBatchStatus.QUEUED, OcrBatchStatus.PROCESSING)
RECORD_FIELDS = ("matched_student_usn", "extracted_name", "extracted_points", "validation_status",
                 "validation_message")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _require_dean(user: UserAccount):
    if user.role != Role.DEAN:
        raise HTTPException(403, "Only the Dean can run and review OCR")


# --- batches ----------------------------------------------------------------------------------------------------

def _association(db: Session, user: UserAccount, doc: Document, requested: dict | None,
                 inherited: dict | None) -> dict | None:
    """The event/club association to store on a new batch. A batch without a requested association keeps the one of
    the document's previous batch (a re-run or retry is the same signed list). Never creates an EVENT or CLUB."""
    if requested is None:
        return inherited
    event = db.get(Event, doc.event_id) if doc.event_id is not None else None
    if requested["event_mode"] == "EXISTING" and event is None:
        raise HTTPException(422, "This signed list is not tagged to an event. Upload it for an existing event, or "
                                 "enter the event name manually")
    if requested["event_mode"] == "MANUAL" and event is not None:
        raise HTTPException(422, f"This signed list is tagged to the event '{event.event_name}'; a manual event name "
                                 f"can be given only for a list uploaded without an event")
    club = None
    if requested["club_mode"] == "EXISTING":
        club = db.get(Club, requested["club_id"])
        if club is None:
            raise not_found("Club")
    if event is not None and event.club_id is not None and (
            requested["club_mode"] == "MANUAL" or (club is not None and club.club_id != event.club_id)):
        owner = db.get(Club, event.club_id).club_name
        raise HTTPException(422, f"'{event.event_name}' is a {owner} event: its club comes from the event record and "
                                 f"cannot be changed here")
    return {"event_mode": requested["event_mode"],
            "manual_event_name": requested.get("manual_event_name") if requested["event_mode"] == "MANUAL" else None,
            "club_mode": requested["club_mode"], "club_id": club.club_id if club else None,
            "club_name": club.club_name if club else None,
            "manual_club_name": requested.get("manual_club_name") if requested["club_mode"] == "MANUAL" else None,
            "set_by": user.email, "set_at": _now().isoformat()}


def _new_batch(db: Session, user: UserAccount, document_id: int, metadata: dict | None,
               association: dict | None = None) -> OcrBatch:
    # FOR UPDATE on the document serialises batch creation for one document (and waits for a concurrent delete).
    doc = docs.get_visible(db, user, document_id, lock="update")
    if doc.document_type != DocumentType.SIGNED_POINT_LIST:
        raise HTTPException(422, f"OCR runs on signed point lists only; this document is a {doc.document_type}")
    if doc.document_status != DocumentStatus.ACTIVE:
        raise HTTPException(409, f"Only ACTIVE documents can be processed; this one is {doc.document_status}")
    running = db.scalar(select(OcrBatch.ocr_batch_id).where(OcrBatch.document_id == doc.document_id,
                                                            OcrBatch.status.in_(IN_FLIGHT)))
    if running is not None:
        raise HTTPException(409, f"OCR batch {running} for this document is still running; wait for it to finish")
    previous = db.scalar(select(OcrBatch.extracted_metadata).where(OcrBatch.document_id == doc.document_id)
                         .order_by(OcrBatch.ocr_batch_id.desc()).limit(1))
    assoc = _association(db, user, doc, association, (previous or {}).get("association"))
    meta = {**(metadata or {}), **({"association": assoc} if assoc else {})}
    batch = OcrBatch(document_id=doc.document_id, started_by=user.email, status=OcrBatchStatus.QUEUED,
                     started_at=_now(), extracted_metadata=meta or None)
    db.add(batch)
    db.flush()
    return batch


def create_batch(db: Session, user: UserAccount, document_id: int, request: Request | None = None,
                 association: dict | None = None) -> OcrBatch:
    _require_dean(user)
    batch = _new_batch(db, user, document_id, None, association)
    audit(db, user.email, "OCR_BATCH_CREATED", "ocr_batch", batch.ocr_batch_id,
          new_values={**snapshot(batch, *BATCH_FIELDS),
                      "association": (batch.extracted_metadata or {}).get("association")}, request=request)
    return batch


def retry_batch(db: Session, user: UserAccount, batch_id: int, request: Request | None = None) -> OcrBatch:
    _require_dean(user)
    failed = db.get(OcrBatch, batch_id)
    if failed is None:
        raise not_found("OCR batch")
    docs.get_visible(db, user, failed.document_id, lock="update")      # serialises concurrent retries
    db.refresh(failed)
    if failed.status != OcrBatchStatus.FAILED:
        raise HTTPException(409, f"Only FAILED batches can be retried; this one is {failed.status}")
    latest = db.scalar(select(func.max(OcrBatch.ocr_batch_id)).where(OcrBatch.document_id == failed.document_id))
    if latest != failed.ocr_batch_id:
        raise HTTPException(409, f"This document has already been processed again (batch {latest}); "
                                 f"only its latest batch can be retried")
    batch = _new_batch(db, user, failed.document_id, {"retry_of_batch_id": failed.ocr_batch_id})
    audit(db, user.email, "OCR_BATCH_RETRIED", "ocr_batch", batch.ocr_batch_id,
          new_values={**snapshot(batch, *BATCH_FIELDS), "retry_of_batch_id": failed.ocr_batch_id,
                      "failed_error_message": failed.error_message,
                      "association": (batch.extracted_metadata or {}).get("association")}, request=request)
    return batch


def _page_progress_at(batch: OcrBatch) -> datetime | None:
    stamp = ((batch.extracted_metadata or {}).get("progress") or {}).get("updated_at")
    try:
        return datetime.fromisoformat(stamp) if stamp else None
    except (TypeError, ValueError):
        return None


STALLED_MESSAGE = ("Processing did not finish (the background run was lost, for example because the API was "
                   "restarted). No records were created; the batch can be retried.")


def mark_failed(db: Session, user: UserAccount, batch_id: int, request: Request | None = None) -> OcrBatch:
    """Recovery for a batch whose background run was lost: QUEUED | PROCESSING -> FAILED, only after
    settings.ocr_stale_minutes without progress. It never reprocesses anything; the Dean retries the FAILED batch
    afterwards (retry_batch). The pipeline discards a run that completes after this, so nothing is duplicated."""
    _require_dean(user)
    batch = db.scalar(select(OcrBatch).where(OcrBatch.ocr_batch_id == batch_id).with_for_update())
    if batch is None:
        raise not_found("OCR batch")
    if batch.status not in IN_FLIGHT:
        raise HTTPException(409, f"Batch {batch_id} is {batch.status}; only a QUEUED or PROCESSING batch can be "
                                 f"marked failed")
    # Progress = the last page the run finished (pipeline._progress_writer), else when processing started (its audit
    # entry), else when the batch was queued. A long document that is still reading pages is never "stale".
    processing_since = db.scalar(select(func.max(AuditLog.created_at)).where(
        AuditLog.entity_type == "ocr_batch", AuditLog.entity_id == batch_id,
        AuditLog.action == "OCR_BATCH_PROCESSING"))
    last_progress = max(filter(None, (batch.started_at, processing_since, _page_progress_at(batch))))
    stale_after = timedelta(minutes=settings.ocr_stale_minutes)
    if _now() - last_progress < stale_after:
        raise HTTPException(409, f"Batch {batch_id} is {batch.status} and may still be running; it can be marked "
                                 f"failed {settings.ocr_stale_minutes} minutes after its last progress")
    if db.scalar(select(exists().where(OcrRecord.ocr_batch_id == batch_id))):     # cannot happen; never guess
        raise HTTPException(409, f"Batch {batch_id} already has records; it cannot be marked failed")
    old = snapshot(batch, "status", "error_message", "completed_at")
    batch.status = OcrBatchStatus.FAILED
    batch.error_message = STALLED_MESSAGE
    batch.completed_at = _now()
    db.flush()
    audit(db, user.email, "OCR_BATCH_MARKED_FAILED", "ocr_batch", batch_id, old_values=old,
          new_values={**snapshot(batch, "status", "error_message", "completed_at"),
                      "stale_minutes": settings.ocr_stale_minutes}, request=request)
    return batch


# --- batch-level event warnings ---------------------------------------------------------------------------------

EVENT_ACK_ACTION = "OCR_EVENT_MISMATCH_ACKNOWLEDGED"


def _doc_event_id(db: Session, batch: OcrBatch) -> int | None:
    return db.scalar(select(Document.event_id).where(Document.document_id == batch.document_id))


def require_event_acknowledged(db: Session, batch: OcrBatch) -> None:
    """The gate in front of every step that moves a batch toward an award (confirm, confirm-valid, commit): the
    Dean must have acknowledged the batch's event/club warning, with a reason. It adds a requirement and removes
    none: the per-record and commit checks run exactly as before."""
    pending = unacknowledged_warnings(batch.extracted_metadata, _doc_event_id(db, batch))
    if pending:
        raise HTTPException(409, "This signed list has an event warning that you have not acknowledged: "
                                 + "; ".join(w["message"] for w in pending)
                                 + ". Acknowledge it (with a reason) before confirming records or committing the batch")


def acknowledge_event_warning(db: Session, user: UserAccount, batch_id: int, reason: str,
                              request: Request | None = None) -> OcrBatch:
    """Record the Dean's acknowledgment of the batch-level event/club warning. It is stored in
    extracted_metadata["event_acknowledgment"] (kept across refreshes, reviews and the commit) and audited in the same
    transaction. It does not change any record: records are re-validated, which only drops event text that older
    batches had copied onto every row, and every record keeps its own problems."""
    _require_dean(user)
    batch = db.scalar(select(OcrBatch).where(OcrBatch.ocr_batch_id == batch_id).with_for_update())
    if batch is None:
        raise not_found("OCR batch")
    if batch.status != OcrBatchStatus.REVIEW:
        raise HTTPException(409, f"Batch {batch_id} is {batch.status}; an event warning can be acknowledged only "
                                 f"while the batch is in REVIEW")
    meta = batch.extracted_metadata or {}
    warnings = batch_warnings(meta)
    event_id = _doc_event_id(db, batch)
    if any(not w.get("acknowledgeable") for w in warnings):
        raise HTTPException(409, "The signed list is not tagged to an event. That cannot be acknowledged: no record of "
                                 "it can be confirmed or awarded")
    if not warnings:
        raise HTTPException(409, "This batch has no event warning to acknowledge")
    if not unacknowledged_warnings(meta, event_id):
        raise HTTPException(409, "The event warning of this batch has already been acknowledged")
    problem = reason_problem(reason)
    if problem:
        raise HTTPException(422, problem)

    ack = {"acknowledged_by": user.email, "acknowledged_at": _now().isoformat(), "reason": " ".join(reason.split()),
           "event_id": event_id, "warning_codes": sorted({w["code"] for w in warnings}),
           "warnings": [w["message"] for w in warnings]}
    batch.extracted_metadata = {**meta, "event_acknowledgment": ack}        # a new dict: JSONB changes are not tracked
    db.flush()
    others = _revalidate(db, batch, exclude=0)
    audit(db, user.email, EVENT_ACK_ACTION, "ocr_batch", batch_id, old_values={"event_acknowledgment": None},
          new_values={"event_acknowledgment": ack, "revalidated_records": others}, request=request)
    return batch


# --- record review ----------------------------------------------------------------------------------------------

def _reviewable(db: Session, record_id: int) -> tuple[OcrRecord, OcrBatch]:
    """The record and its batch, with the batch locked so one batch's reviews (and the later CP5 commit) are
    serialised. Records can change only while their batch is in REVIEW."""
    batch_id = db.scalar(select(OcrRecord.ocr_batch_id).where(OcrRecord.ocr_record_id == record_id))
    if batch_id is None:
        raise not_found("OCR record")
    batch = db.scalar(select(OcrBatch).where(OcrBatch.ocr_batch_id == batch_id).with_for_update())
    record = db.get(OcrRecord, record_id)
    db.refresh(record)
    if batch.status != OcrBatchStatus.REVIEW:
        raise HTTPException(409, f"Batch {batch_id} is {batch.status}; records can be reviewed only while it is "
                                 f"in REVIEW")
    return record, batch


def _event_of(db: Session, batch: OcrBatch) -> Event | None:
    event_id = db.scalar(select(Document.event_id).where(Document.document_id == batch.document_id))
    return db.get(Event, event_id) if event_id is not None else None


def _revalidate(db: Session, batch: OcrBatch, exclude: int) -> list[dict]:
    records = list(db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == batch.ocr_batch_id)
                              .order_by(OcrRecord.ocr_record_id)))
    changes = validate_records(db, records, _event_of(db, batch))
    db.flush()
    return [c for c in changes if c["ocr_record_id"] != exclude]


def _require_open(record: OcrRecord, action: str):
    if record.validation_status not in OPEN:
        raise HTTPException(409, f"Record is {record.validation_status}; reopen it before you {action} it")


def _audit_review(db, user, action, record, old, others, request, **extra):
    new = snapshot(record, *RECORD_FIELDS)
    if others:
        new["revalidated_records"] = others
    audit(db, user.email, action, "ocr_record", record.ocr_record_id, old_values=old, new_values={**new, **extra},
          request=request)


def correct(db: Session, user: UserAccount, record_id: int, changes: dict,
            request: Request | None = None) -> OcrRecord:
    """Apply Dean corrections to matched_student_usn / extracted_name / extracted_points, then re-validate."""
    _require_dean(user)
    record, batch = _reviewable(db, record_id)
    _require_open(record, "correct")
    if "matched_student_usn" in changes and changes["matched_student_usn"] is not None:
        student = find_student(db, changes["matched_student_usn"])           # a USN or an admission number
        if student is None:
            raise HTTPException(422, f"No student has the USN {normalize_id(changes['matched_student_usn'])}")
        changes["matched_student_usn"] = student.usn
    if changes.get("extracted_points") is not None:
        changes["extracted_points"] = changes["extracted_points"].quantize(Decimal("0.01"))
    diff = {k: v for k, v in changes.items() if getattr(record, k) != v}
    if not diff:
        raise HTTPException(422, "Nothing to change: the record already has these values")
    old = snapshot(record, *RECORD_FIELDS)
    for field, value in diff.items():
        setattr(record, field, value)
    db.flush()
    others = _revalidate(db, batch, record.ocr_record_id)
    _audit_review(db, user, "OCR_RECORD_CORRECTED", record, old, others, request, corrected_fields=sorted(diff))
    return record


RESOLVE_HINT = {c: "Select the matched student (Edit) if you can identify them"
                for c in ("MISSING_USN", "INVALID_USN", "UNKNOWN_USN", "UNMATCHED_LOW_CONFIDENCE", "NOT_MATCHED_YET")}
RESOLVE_HINT.update({"MISSING_POINTS": "Enter the points (Edit)", "INVALID_POINTS": "Enter the points (Edit)",
                     "DUPLICATE_ROW": "Dismiss or correct the other row of this student first",
                     "POSSIBLE_DUPLICATE_AWARD": "Dismiss this record or handle it as a correction request"})


def confirm(db: Session, user: UserAccount, record_id: int, comment: str | None, request: Request | None = None,
            override: bool = False, acknowledged_warnings: list[str] | None = None) -> OcrRecord:
    """Accept the record as a candidate award for the CP5 commit. Not an award.

    The record is re-validated first (under the batch lock), so the decision rests on its current problems:
      * no problem (VALID)                      -> confirmed normally; override must not be requested.
      * only overridable warnings               -> confirmed only as an explicit Dean override: override=True, the
        (validation.OVERRIDABLE_ISSUES)            acknowledged warnings equal to the record's current warnings, and a
                                                   meaningful reason (comment). The override is audited.
      * any blocking issue (BLOCKING_ISSUES)    -> refused: resolve it first (select the student, correct the points,
                                                   dismiss the duplicate). No override can bypass it.
    A batch-level event/club warning must have been acknowledged first (require_event_acknowledged)."""
    _require_dean(user)
    record, batch = _reviewable(db, record_id)
    _require_open(record, "confirm")
    event = _event_of(db, batch)
    if event is None:
        raise HTTPException(422, "The signed list is not tagged to an event, so no record of it can be confirmed")
    require_event_acknowledged(db, batch)
    revalidated = _revalidate(db, batch, exclude=record.ocr_record_id)
    extra = _confirm_decision(db, user, record, batch, event, override, acknowledged_warnings, comment)
    old = snapshot(record, *RECORD_FIELDS)
    record.validation_status = V.CONFIRMED
    db.flush()
    others = revalidated + _revalidate(db, batch, record.ocr_record_id)
    _audit_review(db, user, "OCR_RECORD_CONFIRMED", record, old, others, request, comment=comment, **extra)
    return record


def _confirm_decision(db: Session, user: UserAccount, record: OcrRecord, batch: OcrBatch, event: Event,
                      override: bool, acknowledged_warnings: list[str] | None, reason: str | None,
                      how: str = "override") -> dict:
    """Every check that decides whether one (re-validated, locked) record may be confirmed now, shared by the single
    and the bulk confirmation. Raises the HTTP error of the first failed check; otherwise returns the extra audit
    fields ({} for a normal confirmation, the override details for an override)."""
    if record.validation_status not in OPEN:
        raise HTTPException(409, f"Record is {record.validation_status}; reopen it before you confirm it")
    codes = issue_codes(record.validation_message)
    mode, blocking = confirm_mode(record.validation_status, codes)
    if record.matched_student_usn is not None and active_award(db, record.matched_student_usn, event.event_id):
        raise HTTPException(409, f"{record.matched_student_usn} already has an ACTIVE award for "
                                 f"'{event.event_name}'; a bulk commit never replaces it. Dismiss this record or "
                                 f"handle it as a correction request")
    if mode == "BLOCKED":
        detail = "; ".join(d["message"] for d in issue_details(record.validation_message) if d["code"] in blocking)
        todo = list(dict.fromkeys(RESOLVE_HINT.get(c, "Edit the record or dismiss it") for c in blocking))
        raise HTTPException(422, f"This record cannot be confirmed until it is resolved ({', '.join(blocking)}): "
                                 f"{detail}. {'. '.join(todo)}. These issues cannot be overridden")
    if record.matched_student_usn is None:          # implied by the checks above; never rest on it
        raise HTTPException(422, "Select the matched student before confirming this record")
    if record.extracted_points is None:
        raise HTTPException(422, "Enter the points before confirming this record")
    if db.scalar(select(exists().where(OcrRecord.ocr_batch_id == batch.ocr_batch_id,
                                       OcrRecord.ocr_record_id != record.ocr_record_id,
                                       OcrRecord.matched_student_usn == record.matched_student_usn,
                                       OcrRecord.validation_status == V.CONFIRMED))):
        raise HTTPException(409, f"Another record of this batch is already confirmed for "
                                 f"{record.matched_student_usn}")
    if mode == "NORMAL":
        if override:
            raise HTTPException(422, "This record has no warnings; confirm it normally, without an override")
        return {}
    if not override:
        raise HTTPException(422, f"This record has warnings ({', '.join(codes)}). Review them and confirm with "
                                 f"an override, giving a reason")
    if sorted(set(acknowledged_warnings or [])) != sorted(codes):
        raise HTTPException(409, f"The record's warnings are now {', '.join(codes)}, which is not what was "
                                 f"acknowledged; review the record again")
    problem = override_reason_problem(reason)
    if problem:
        raise HTTPException(422, problem)
    # Codes and the reason only: the warning sentences (which quote names) stay on the record itself.
    return {"confirmed_with": how,
            "override": {"warnings_overridden": codes, "reason": " ".join(reason.split()),
                         "acknowledged_by": user.email}}


def dismiss(db: Session, user: UserAccount, record_id: int, reason: str, comment: str | None,
            request: Request | None = None) -> OcrRecord:
    """Reject a record, with a reason. A CONFIRMED record can be rejected directly: nothing is awarded yet."""
    from app.services.ocr_review import dismissal
    _require_dean(user)
    why = dismissal(reason, comment)
    record, batch = _reviewable(db, record_id)
    if record.validation_status == V.DISMISSED:
        raise HTTPException(409, "Record is already DISMISSED")
    old = snapshot(record, *RECORD_FIELDS)
    record.validation_status = V.DISMISSED
    db.flush()
    others = _revalidate(db, batch, record.ocr_record_id)
    _audit_review(db, user, "OCR_RECORD_DISMISSED", record, old, others, request, **why)
    return record


def reopen(db: Session, user: UserAccount, record_id: int, comment: str | None,
           request: Request | None = None) -> OcrRecord:
    """Undo a confirm or dismiss: the record is validated again and becomes VALID or EXCEPTION."""
    _require_dean(user)
    record, batch = _reviewable(db, record_id)
    if record.validation_status in OPEN:
        raise HTTPException(409, f"Record is {record.validation_status}; only CONFIRMED or DISMISSED records can be "
                                 f"reopened")
    old = snapshot(record, *RECORD_FIELDS)
    record.validation_status = V.EXCEPTION          # re-validation below decides VALID or EXCEPTION
    db.flush()
    others = _revalidate(db, batch, record.ocr_record_id)
    _audit_review(db, user, "OCR_RECORD_REOPENED", record, old, others, request, comment=comment)
    return record


def _open_for_confirmation(db: Session, batch_id: int) -> tuple[OcrBatch, Event]:
    """The batch, locked, after the checks every multi-record confirmation shares."""
    batch = db.scalar(select(OcrBatch).where(OcrBatch.ocr_batch_id == batch_id).with_for_update())
    if batch is None:
        raise not_found("OCR batch")
    if batch.status != OcrBatchStatus.REVIEW:
        raise HTTPException(409, f"Batch {batch_id} is {batch.status}; records can be reviewed only while it is "
                                 f"in REVIEW")
    event = _event_of(db, batch)
    if event is None:
        raise HTTPException(422, "The signed list is not tagged to an event, so no record of it can be confirmed")
    require_event_acknowledged(db, batch)
    return batch, event


def _confirm_records(db: Session, user: UserAccount, batch: OcrBatch, records: list[OcrRecord], comment: str | None,
                     how: str, request: Request | None) -> None:
    """Confirm VALID records one by one, each with its own audit entry, then make sure nothing else changed."""
    for record in records:
        # VALID already implies all of this; checked again because confirmation must never rest on stale state.
        if record.validation_status != V.VALID or record.matched_student_usn is None \
                or record.extracted_points is None:
            raise HTTPException(409, f"Record {record.ocr_record_id} cannot be confirmed; nothing was confirmed")
        old = snapshot(record, *RECORD_FIELDS)
        record.validation_status = V.CONFIRMED
        db.flush()
        _audit_review(db, user, "OCR_RECORD_CONFIRMED", record, old, None, request, comment=comment,
                      confirmed_with=how)
    if _revalidate(db, batch, exclude=0):   # confirming VALID rows cannot change other rows; refuse rather than hide it
        raise HTTPException(409, "Confirming these records changed other records; nothing was confirmed. "
                                 "Reload the batch and review it again")


def confirm_valid(db: Session, user: UserAccount, batch_id: int, comment: str | None,
                  request: Request | None = None) -> list[OcrRecord]:
    """Confirm every record that is VALID now, in one transaction (the Dean's "accept all clean rows"). The batch's
    open records are re-validated first, under the batch lock, so a record that stopped being valid in the meantime
    (for example an individual approval has just awarded that student) stays open. EXCEPTION records are never
    confirmed here: each one needs its own decision. Each confirmation gets its own audit entry. Not an award."""
    _require_dean(user)
    batch, _ = _open_for_confirmation(db, batch_id)
    revalidated = _revalidate(db, batch, exclude=0)
    valid = list(db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == batch_id,
                                                    OcrRecord.validation_status == V.VALID)
                            .order_by(OcrRecord.page_number, OcrRecord.row_number, OcrRecord.ocr_record_id)
                            .with_for_update()))
    _confirm_records(db, user, batch, valid, comment, "confirm-valid", request)
    audit(db, user.email, "OCR_BATCH_VALID_CONFIRMED", "ocr_batch", batch_id,
          new_values={"confirmed_record_ids": [r.ocr_record_id for r in valid], "comment": comment,
                      "revalidated_records": revalidated}, request=request)
    return valid


# --- bulk review of selected records ----------------------------------------------------------------------------

def _not_eligible(record: OcrRecord) -> dict:
    """Why a selected record cannot be bulk-confirmed: {groups, reasons: [{code, message}]}."""
    if record.validation_status == V.CONFIRMED:
        return {"groups": ["ALREADY_CONFIRMED"], "reasons": [{"code": "ALREADY_CONFIRMED",
                                                              "message": "Already confirmed"}]}
    if record.validation_status == V.DISMISSED:
        return {"groups": ["DISMISSED"], "reasons": [{"code": "DISMISSED",
                                                      "message": "Dismissed; reopen it to review it again"}]}
    details = issue_details(record.validation_message) or [{"code": "OTHER", "message": "Needs individual review"}]
    return {"groups": reason_groups(issue_codes(record.validation_message)) or ["OTHER"], "reasons": details}


def _record_summary(r: OcrRecord) -> dict:
    return {"ocr_record_id": r.ocr_record_id, "page_number": r.page_number, "row_number": r.row_number,
            "extracted_usn": r.extracted_usn, "matched_student_usn": r.matched_student_usn,
            "extracted_name": r.extracted_name, "extracted_points": r.extracted_points,
            "validation_status": r.validation_status}


def _batch_blocker(db: Session, batch: OcrBatch) -> str | None:
    if batch.status != OcrBatchStatus.REVIEW:
        return f"Batch {batch.ocr_batch_id} is {batch.status}; records can be confirmed only while it is in REVIEW"
    if _event_of(db, batch) is None:
        return "The signed list is not tagged to an event record, so no record of it can be confirmed"
    if unacknowledged_warnings(batch.extracted_metadata, _doc_event_id(db, batch)):
        return "Acknowledge the batch event warning (with a reason) before confirming records"
    return None


def bulk_preview(db: Session, user: UserAccount, batch_id: int, record_ids: list[int]) -> dict:
    """Classify the selected records for bulk confirmation. Read-only: writes nothing and audits nothing.

    Each selected record lands in exactly one category (the same rule as the single confirmation, confirm_mode):
      eligible            NORMAL: no problem; confirmed normally.
      override_required   OVERRIDE: only reviewable warnings; confirmed only if the Dean overrides them with a reason.
      IDENTITY            BLOCKED by a missing/invalid/unknown/unconfident USN: select the student (Edit) or dismiss.
      INTEGRITY           BLOCKED by points, a duplicate row, an existing award or an unknown problem: correct it.
      UNAVAILABLE         already confirmed or dismissed, or not in this batch.
      PAUSED              the batch cannot be confirmed yet (event warning not acknowledged, or no event record).
    The last four are listed in `excluded` with their category and reasons; nothing is silently dropped."""
    _require_dean(user)
    batch = db.get(OcrBatch, batch_id)
    if batch is None:
        raise not_found("OCR batch")
    records = list(db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == batch_id,
                                                      OcrRecord.ocr_record_id.in_(record_ids))
                              .order_by(OcrRecord.page_number, OcrRecord.row_number, OcrRecord.ocr_record_id)))
    blocker = _batch_blocker(db, batch)
    eligible, override_required, excluded = [], [], []
    summary = {"eligible": 0, "override_required": 0, "IDENTITY": 0, "INTEGRITY": 0, "UNAVAILABLE": 0, "PAUSED": 0}

    def exclude(entry: dict, category: str, why: dict):
        excluded.append({**entry, "category": category, **why})
        summary[category] += 1
        for g in why["groups"]:
            summary[g] = summary.get(g, 0) + 1

    for r in records:
        codes = issue_codes(r.validation_message)
        mode, blocking = confirm_mode(r.validation_status, codes)
        entry = {**_record_summary(r), "confirm_mode": mode}
        if mode == "DECIDED":
            exclude(entry, "UNAVAILABLE", _not_eligible(r))
        elif blocker:
            exclude(entry, "PAUSED", {"groups": ["BATCH_BLOCKED"],
                                      "reasons": [{"code": "BATCH_BLOCKED", "message": blocker}]})
        elif mode == "BLOCKED":
            category = "IDENTITY" if any(c in IDENTITY_ISSUES for c in blocking) else "INTEGRITY"
            reasons = [d for d in issue_details(r.validation_message) if d["code"] in blocking]
            exclude(entry, category, {"groups": reason_groups(blocking) or ["OTHER"],
                                      "reasons": reasons or [{"code": "OTHER", "message": "Needs individual review"}]})
        elif mode == "OVERRIDE":
            override_required.append({**entry, "warnings": issue_details(r.validation_message), "issues": codes})
            summary["override_required"] += 1
        else:
            eligible.append(entry)
            summary["eligible"] += 1
    found = {r.ocr_record_id for r in records}
    for rid in record_ids:
        if rid not in found:
            exclude({"ocr_record_id": rid}, "UNAVAILABLE",
                    {"groups": ["NOT_IN_BATCH"],
                     "reasons": [{"code": "NOT_IN_BATCH", "message": f"Record {rid} is not in this batch"}]})
    return {"ocr_batch_id": batch_id, "total_selected": len(record_ids), "batch_blocker": blocker,
            "eligible": eligible, "override_required": override_required, "excluded": excluded, "summary": summary}


def bulk_confirm(db: Session, user: UserAccount, batch_id: int, record_ids: list[int], comment: str | None,
                 request: Request | None = None, override_record_ids: list[int] | None = None,
                 acknowledged_warnings: dict[int, list[str]] | None = None,
                 override_reason: str | None = None) -> list[OcrRecord]:
    """Confirm exactly the records the Dean accepted in the bulk preview, all or nothing.

    record_ids           every record to confirm (normal ones and overridden ones).
    override_record_ids  the subset the Dean explicitly overrides; each needs its acknowledged warning codes (equal to
                         its current warnings) in acknowledged_warnings, and one shared override_reason covers them.
    The batch is re-validated under its lock, then every record goes through the same checks as a single confirmation
    (_confirm_decision). If any record fails, nothing is confirmed and every failure is listed (409/422): an
    unexpected subset is never confirmed. Each record gets its own OCR_RECORD_CONFIRMED audit entry
    (confirmed_with "bulk-confirm" or "bulk-override" with the override details), and the batch one entry listing
    both. Not an award: only the commit writes the ledger."""
    _require_dean(user)
    overrides = list(dict.fromkeys(override_record_ids or []))
    stray = [rid for rid in overrides if rid not in set(record_ids)]
    if stray:
        raise HTTPException(422, f"Record(s) {', '.join(f'#{m}' for m in stray)} are marked for override but not "
                                 f"selected; nothing was confirmed")
    if overrides:
        problem = override_reason_problem(override_reason)
        if problem:
            raise HTTPException(422, problem)
    batch, event = _open_for_confirmation(db, batch_id)
    revalidated = _revalidate(db, batch, exclude=0)
    records = list(db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == batch_id,
                                                      OcrRecord.ocr_record_id.in_(record_ids))
                              .order_by(OcrRecord.page_number, OcrRecord.row_number, OcrRecord.ocr_record_id)
                              .with_for_update()))
    missing = sorted(set(record_ids) - {r.ocr_record_id for r in records})
    if missing:
        raise HTTPException(422, f"Record(s) {', '.join(f'#{m}' for m in missing)} are not in batch {batch_id}; "
                                 f"nothing was confirmed")

    # Decide every record before writing any of them.
    acknowledged = acknowledged_warnings or {}
    decisions, failures, students = [], [], {}
    for r in records:
        is_override = r.ocr_record_id in overrides
        try:
            extra = _confirm_decision(db, user, r, batch, event, is_override, acknowledged.get(r.ocr_record_id),
                                      override_reason if is_override else None, how="bulk-override")
        except HTTPException as e:
            failures.append((e.status_code, f"#{r.ocr_record_id}: {e.detail}"))
            continue
        usn = r.matched_student_usn
        if usn in students:          # two selected rows of one student: validation flags this; never rest on it
            failures.append((409, f"#{r.ocr_record_id}: {usn} is also selected in record #{students[usn]}"))
            continue
        students[usn] = r.ocr_record_id
        decisions.append((r, extra or {"confirmed_with": "bulk-confirm"}))
    if failures:                    # the selection no longer matches the records: a conflict, whatever the reason
        listed = "; ".join(m for _, m in failures[:5]) + (" ..." if len(failures) > 5 else "")
        raise HTTPException(409, f"{len(failures)} of the selected records are no longer eligible for this "
                                 f"confirmation ({listed}); nothing was confirmed. Preview the selection again")

    for r, extra in decisions:
        old = snapshot(r, *RECORD_FIELDS)
        r.validation_status = V.CONFIRMED
        db.flush()
        _audit_review(db, user, "OCR_RECORD_CONFIRMED", r, old, None, request, comment=comment, **extra)
    if _revalidate(db, batch, exclude=0):   # confirming checked rows cannot change other rows; refuse rather than hide
        raise HTTPException(409, "Confirming these records changed other records; nothing was confirmed. "
                                 "Reload the batch and review it again")
    overridden = [r.ocr_record_id for r, extra in decisions if extra.get("confirmed_with") == "bulk-override"]
    audit(db, user.email, "OCR_BATCH_BULK_CONFIRMED", "ocr_batch", batch_id,
          new_values={"confirmed_record_ids": [r.ocr_record_id for r, _ in decisions],
                      "overridden_record_ids": overridden,
                      "override_reason": " ".join(override_reason.split()) if overridden else None,
                      "comment": comment, "revalidated_records": revalidated}, request=request)
    return records


# --- ledger commit (CP5) ----------------------------------------------------------------------------------------

def awardable(db: Session, user: UserAccount, batch: OcrBatch) -> tuple[Document, Event]:
    """The signed list and its event, locked, if awards may be written from them now."""
    doc = docs.get_visible(db, user, batch.document_id, lock="share")
    if doc.document_type != DocumentType.SIGNED_POINT_LIST:
        raise HTTPException(422, f"Only signed point lists can be committed; this document is a {doc.document_type}")
    if doc.document_status != DocumentStatus.ACTIVE:
        raise HTTPException(409, f"The signed list is {doc.document_status}; only an ACTIVE document can be committed")
    if doc.event_id is None:
        raise HTTPException(422, "The signed list is not tagged to an event, so its records cannot be awarded")
    event = db.scalar(select(Event).where(Event.event_id == doc.event_id).with_for_update(read=True))
    if event.event_status == EventStatus.DRAFT:
        raise HTTPException(409, f"'{event.event_name}' is still a DRAFT event; publish it before awarding points")
    require_event_acknowledged(db, batch)
    return doc, event


def commit_batch(db: Session, user: UserAccount, batch_id: int, request: Request | None = None,
                 acknowledged_points: list[Decimal] | None = None) -> dict:
    """Turn a fully reviewed batch's CONFIRMED records into official BULK_APPROVAL awards (CLAUDE.md 4.1, 4.6, 12).

    Runs inside the caller's write_transaction: the awards, their signed-list links, the MISSING_FROM_LIST
    resolutions, the batch's COMMITTED status and every audit entry are committed together or not at all. Nothing
    decided at extraction or confirmation time is trusted; every condition is checked again here, under locks.

    Lock order (the same prefix as the review actions, so they serialise instead of deadlocking):
      batch FOR UPDATE -> document FOR SHARE -> event FOR SHARE -> records FOR UPDATE -> students FOR SHARE
      -> matching open MISSING_FROM_LIST requests FOR UPDATE (before any award is inserted, because a Dean review
      locks a request before it writes an award) -> award inserts, which the one-ACTIVE-award index guards.
    """
    _require_dean(user)
    batch = db.scalar(select(OcrBatch).where(OcrBatch.ocr_batch_id == batch_id).with_for_update())
    if batch is None:
        raise not_found("OCR batch")
    if batch.status != OcrBatchStatus.REVIEW:
        raise HTTPException(409, f"Batch {batch_id} is {batch.status}; only a batch in REVIEW can be committed")

    doc, event = awardable(db, user, batch)
    earlier = db.scalar(select(OcrBatch.ocr_batch_id).where(OcrBatch.document_id == doc.document_id,
                                                            OcrBatch.status == OcrBatchStatus.COMMITTED))
    if earlier is not None:
        raise HTTPException(409, f"This signed list was already committed through batch {earlier}")

    records = list(db.scalars(select(OcrRecord).where(OcrRecord.ocr_batch_id == batch_id)
                              .order_by(OcrRecord.page_number, OcrRecord.row_number, OcrRecord.ocr_record_id)
                              .with_for_update()))
    unreviewed = [r for r in records if r.validation_status in OPEN]
    if unreviewed:
        listed = ", ".join(str(r.ocr_record_id) for r in unreviewed[:10]) + (" ..." if len(unreviewed) > 10 else "")
        raise HTTPException(409, f"{len(unreviewed)} record(s) have not been reviewed (still VALID or EXCEPTION: "
                                 f"{listed}); confirm or dismiss every record before committing")
    confirmed = [r for r in records if r.validation_status == V.CONFIRMED]
    if not confirmed:
        raise HTTPException(422, "No record is CONFIRMED; there is nothing to award")

    from app.services.ocr_review import require_points_acknowledged
    unusual: list[str] = []
    result = {**write_awards(db, user, batch, doc, event, confirmed, request, before_writing=lambda: unusual.extend(
                  require_points_acknowledged(confirmed, event, acknowledged_points))),
              "records_confirmed": len(confirmed),
              "records_dismissed": sum(r.validation_status == V.DISMISSED for r in records)}
    batch.status = OcrBatchStatus.COMMITTED         # records and extracted_metadata are kept as they are
    db.flush()
    audit(db, user.email, "OCR_BATCH_COMMITTED", "ocr_batch", batch_id,
          old_values={"status": OcrBatchStatus.REVIEW},
          new_values={"status": OcrBatchStatus.COMMITTED, "document_id": doc.document_id,
                      "event_id": event.event_id, "acknowledged_points": unusual, **result}, request=request)
    return result


def write_awards(db: Session, user: UserAccount, batch: OcrBatch, doc: Document, event: Event,
                 confirmed: list[OcrRecord], request: Request | None, before_writing=None) -> dict:
    """One BULK_APPROVAL award per CONFIRMED record, its link to the signed list, the MISSING_FROM_LIST resolutions and
    the audit entries. Every condition is checked again here, under locks; any problem raises and nothing is written.
    before_writing: a last check of the caller's, run once nothing else stands in the way.
    Used by the commit and by the late awards of a committed list (services/ocr_review.award_late)."""
    batch_id = batch.ocr_batch_id
    usns = sorted({r.matched_student_usn for r in confirmed if r.matched_student_usn})
    students = {s.usn: s for s in db.scalars(select(Student).where(Student.usn.in_(usns)).order_by(Student.usn)
                                             .with_for_update(read=True))}
    # Locked now, before any award exists (see the lock order above). The student locks also keep new requests
    # from being submitted for these students until the commit ends (submission locks the student row).
    db.scalars(select(PointRequest).where(
        PointRequest.event_id == event.event_id, PointRequest.usn.in_(usns),
        PointRequest.request_type == RequestType.MISSING_FROM_LIST, PointRequest.status.in_(wf.OPEN))
        .order_by(PointRequest.request_id).with_for_update()).all()
    awarded = set(db.scalars(select(PointLedger.usn).where(PointLedger.event_id == event.event_id,
                                                           PointLedger.status == LedgerStatus.ACTIVE,
                                                           PointLedger.usn.in_(usns))))
    problems = _commit_problems(confirmed, students, awarded, event)
    if problems:
        raise HTTPException(409, "The batch cannot be committed; nothing was awarded: " + "; ".join(problems))
    if before_writing:
        before_writing()

    now, today = _now(), date.today()
    ledger_ids, resolved = [], []
    for r in confirmed:
        award = PointLedger(usn=r.matched_student_usn, event_id=event.event_id, points_awarded=r.extracted_points,
                            award_date=today, source_type=LedgerSourceType.BULK_APPROVAL, source_request_id=None,
                            source_ocr_batch_id=batch_id, approved_by=user.email, approved_at=now,
                            status=LedgerStatus.ACTIVE, supersedes_ledger_id=None)
        db.add(award)
        db.flush()                                  # a concurrent ACTIVE award fails here on the unique index
        db.add(PointLedgerDocument(ledger_id=award.ledger_id, document_id=doc.document_id, linked_at=now,
                                   linked_by=user.email))
        db.flush()
        audit(db, user.email, "LEDGER_AWARD_CREATED", "point_ledger", award.ledger_id,
              new_values={**snapshot(award, *wf.LEDGER_FIELDS), "ocr_record_id": r.ocr_record_id,
                          "document_ids": [doc.document_id]}, request=request)
        ledger_ids.append(award.ledger_id)
        resolved += wf.resolve_missing_from_list(db, user, award.usn, event.event_id, ledger_id=award.ledger_id,
                                                 ocr_batch_id=batch_id, request=request)
    return {"awards_created": len(ledger_ids), "ledger_ids": ledger_ids,
            "requests_resolved": len(resolved), "resolved_request_ids": [q.request_id for q in resolved]}


def _commit_problems(confirmed: list[OcrRecord], students: dict, awarded: set, event: Event) -> list[str]:
    """Every reason a confirmed record cannot become an award now. Any problem aborts the whole commit."""
    problems, seen = [], {}
    for r in confirmed:
        label, usn = f"record {r.ocr_record_id}", r.matched_student_usn
        if usn is None:
            problems.append(f"{label} has no matched student")
        elif usn not in students:
            problems.append(f"{label}: student {usn} does not exist")
        # No student_status check: a bulk award follows the same eligibility as an individual Dean approval, which
        # is not limited by student_status (only submitting a new request is; request_workflow.MAY_SUBMIT). A
        # non-ACTIVE student's row is an EXCEPTION during review, so the Dean has confirmed it explicitly.
        points = r.extracted_points
        if points is None:
            problems.append(f"{label} has no points")
        elif points < 0 or points > MAX_POINTS:
            problems.append(f"{label}: {points} is not a valid points value")
        if usn is not None:
            if usn in seen:
                problems.append(f"{label}: {usn} is also confirmed in record {seen[usn]}")
            seen.setdefault(usn, r.ocr_record_id)
            if usn in awarded:
                problems.append(f"{label}: {usn} already has an ACTIVE award for '{event.event_name}'")
    return problems
