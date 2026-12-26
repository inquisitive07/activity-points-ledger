"""The Dean's further review actions on an OCR batch (owner-approved 2026-12-26, CLAUDE.md 18.5). The rules every
confirmation follows stay in services/ocr.py and are reused here; nothing here relaxes them.

  accept          select the suggested student and confirm in one step, "checked against the scanned row"
  dismiss, reopen many records at once, all or nothing
  recheck         match again after students were added (exact IDs only, as at extraction)
  add_record      a participant OCR missed
  attach_event    tag a list that was uploaded without an event
  points_check    how often each points value occurs, and which values look unusual
  discard         close a batch that will never be awarded
  late_*          award rows of a committed list whose students were not registered at the time

Only award_late writes to point_ledger, through the same function as the commit (services/ocr.write_awards).
"""
import re
from collections import Counter, defaultdict
from decimal import Decimal
from types import SimpleNamespace

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import audit, snapshot
from app.models import (AuditLog, Document, DocumentStatus, Event, LedgerSourceType, LedgerStatus, OcrBatch, OcrBatchStatus, OcrRecord,
                        PointLedger, UserAccount)
from app.ocr.evidence import row_cells
from app.ocr.suggest import supports
from app.ocr.usn_policy import usn_format_ok
from app.ocr.validation import (OPEN, check_event, confident, confirm_mode, issue_codes, issue_details,
                                override_reason_problem, parse_points, record_problems, row_ids)
from app.permissions import event_scope, not_found
from app.services import ocr as svc
from app.services.ocr import RECORD_FIELDS, V
from app.student_ids import find_student, find_students, normalize_id

SCAN_REASON = "Checked against the scanned list"
SCAN_CHECKABLE = frozenset({"LOW_CONFIDENCE", "SELECTED_STUDENT_DIFFERS"})     # what looking at the scan can settle
DISMISS_REASONS = ("NOT_A_PARTICIPANT", "NOT_REGISTERED", "DUPLICATE", "NOT_ELIGIBLE", "WRONG_DETAILS", "OTHER")
DECISIONS = ("OCR_RECORD_CONFIRMED", "OCR_RECORD_DISMISSED")
CORRECTED = "OCR_RECORD_CORRECTED"


def _batch(db: Session, batch_id: int, status: OcrBatchStatus, action: str) -> OcrBatch:
    """The batch, locked, in the one status the action is allowed in."""
    batch = db.scalar(select(OcrBatch).where(OcrBatch.ocr_batch_id == batch_id).with_for_update())
    if batch is None:
        raise not_found("OCR batch")
    if batch.status != status:
        raise HTTPException(409, f"Batch {batch_id} is {batch.status}; {action} only while it is {status}")
    return batch


def _records(db: Session, batch_id: int, *where, lock: bool = False) -> list[OcrRecord]:
    stmt = select(OcrRecord).where(OcrRecord.ocr_batch_id == batch_id, *where).order_by(
        OcrRecord.page_number, OcrRecord.row_number, OcrRecord.ocr_record_id)
    return list(db.scalars(stmt.with_for_update() if lock else stmt))


def _reason(text: str | None, what: str) -> str:
    if override_reason_problem(text):
        raise HTTPException(422, f"Give a reason for {what}: at least 10 characters and 3 different words")
    return " ".join(text.split())


# --- one-step acceptance ----------------------------------------------------------------------------------------

def accept(db: Session, user: UserAccount, record_id: int, student_id: str | None, comment: str | None,
           request: Request | None = None) -> OcrRecord:
    """Select `student_id` (if given) and confirm, in one transaction.

    Low confidence and a misread ID are what looking at the scanned row settles, so they need no typed reason, provided
    the row's place on the page is stored and the ID that was read supports the student (ocr/suggest.supports). Every
    other warning, or a student chosen by hand, still needs a typed reason (`comment`), and blocking problems still
    block: the decision itself is services/ocr._confirm_decision, as for every confirmation."""
    svc._require_dean(user)
    record, batch = svc._reviewable(db, record_id)
    svc._require_open(record, "confirm")
    event = svc._event_of(db, batch)
    if event is None:
        raise HTTPException(422, "The signed list is not tagged to an event, so no record of it can be confirmed")
    svc.require_event_acknowledged(db, batch)
    old = snapshot(record, *RECORD_FIELDS)
    if student_id is not None:
        student = find_student(db, student_id)
        if student is None:
            raise HTTPException(422, f"No student has the USN {normalize_id(student_id)}")
        record.matched_student_usn = student.usn
        db.flush()
    revalidated = svc._revalidate(db, batch, exclude=record.ocr_record_id)

    codes = issue_codes(record.validation_message)
    mode, _ = confirm_mode(record.validation_status, codes)
    by_scan = False
    if mode == "OVERRIDE" and not comment:
        typed = [c for c in codes if c not in SCAN_CHECKABLE]
        if typed:
            raise HTTPException(422, f"This record has warnings that need a typed reason ({', '.join(typed)})")
        if not row_cells(record.raw_extraction):
            raise HTTPException(422, "The place of this row on the page was not stored, so it cannot be checked "
                                     "against the scan; type a reason instead")
        if "SELECTED_STUDENT_DIFFERS" in codes and not supports(db, record, record.matched_student_usn):
            raise HTTPException(422, "The ID on the list is not close to this student's ID; type a reason for "
                                     "selecting this student")
        by_scan = True
    extra = svc._confirm_decision(db, user, record, batch, event, mode == "OVERRIDE", codes,
                                  SCAN_REASON if by_scan else comment, how="scan-check" if by_scan else "override")
    record.validation_status = V.CONFIRMED
    db.flush()
    others = revalidated + svc._revalidate(db, batch, record.ocr_record_id)
    svc._audit_review(db, user, "OCR_RECORD_CONFIRMED", record, old, others, request, comment=comment,
                      ocr_read=record.extracted_usn, **extra)
    return record


# --- many records at once ---------------------------------------------------------------------------------------

def _selected(db: Session, batch: OcrBatch, ids: list[int], allowed, why) -> list[OcrRecord]:
    records = _records(db, batch.ocr_batch_id, OcrRecord.ocr_record_id.in_(ids), lock=True)
    missing = sorted(set(ids) - {r.ocr_record_id for r in records})
    if missing:
        raise HTTPException(422, f"Record(s) {', '.join(f'#{m}' for m in missing[:10])} are not in batch "
                                 f"{batch.ocr_batch_id}; nothing was changed")
    wrong = [r for r in records if r.validation_status not in allowed]
    if wrong:
        raise HTTPException(409, f"{len(wrong)} selected record(s) {why} "
                                 f"({', '.join(f'#{r.ocr_record_id}' for r in wrong[:10])}); nothing was changed. "
                                 f"Reload the batch and select again")
    return records


def dismissal(reason: str, comment: str | None) -> dict:
    if reason not in DISMISS_REASONS:
        raise HTTPException(422, f"reason must be one of {', '.join(DISMISS_REASONS)}")
    if reason == "OTHER" and not comment:
        raise HTTPException(422, "Say why the record is rejected")
    return {"reason": reason, "comment": comment}


def bulk_dismiss(db: Session, user: UserAccount, batch_id: int, ids: list[int], reason: str, comment: str | None,
                 request: Request | None = None) -> list[OcrRecord]:
    svc._require_dean(user)
    why = dismissal(reason, comment)
    batch = _batch(db, batch_id, OcrBatchStatus.REVIEW, "records can be rejected")
    return _decide_many(db, user, batch, _selected(db, batch, ids, (*OPEN, V.CONFIRMED), "are already rejected"),
                        V.DISMISSED, "OCR_RECORD_DISMISSED", "OCR_BATCH_BULK_DISMISSED", why, request)


def bulk_reopen(db: Session, user: UserAccount, batch_id: int, ids: list[int], comment: str | None,
                request: Request | None = None) -> list[OcrRecord]:
    svc._require_dean(user)
    batch = _batch(db, batch_id, OcrBatchStatus.REVIEW, "records can be reopened")
    return _decide_many(db, user, batch, _selected(db, batch, ids, (V.CONFIRMED, V.DISMISSED), "are already open"),
                        V.EXCEPTION, "OCR_RECORD_REOPENED", "OCR_BATCH_BULK_REOPENED", {"comment": comment}, request)


def _decide_many(db, user, batch, records, status, action, batch_action, why, request) -> list[OcrRecord]:
    before = {r.ocr_record_id: snapshot(r, *RECORD_FIELDS) for r in records}
    for r in records:
        r.validation_status = status
    db.flush()
    others = [c for c in svc._revalidate(db, batch, exclude=0) if c["ocr_record_id"] not in before]
    for r in records:
        svc._audit_review(db, user, action, r, before[r.ocr_record_id], None, request, bulk=True, **why)
    audit(db, user.email, batch_action, "ocr_batch", batch.ocr_batch_id,
          new_values={"record_ids": list(before), "revalidated_records": others, **why}, request=request)
    return records


def decisions(db: Session, records: list[OcrRecord]) -> dict[int, dict]:
    """Who decided each CONFIRMED or DISMISSED record, when and why: its latest decision in the audit log."""
    ids = [r.ocr_record_id for r in records if r.validation_status not in OPEN]
    if not ids:
        return {}
    out = {}
    for a in db.scalars(select(AuditLog).where(AuditLog.entity_type == "ocr_record", AuditLog.entity_id.in_(ids),
                                               AuditLog.action.in_(DECISIONS)).order_by(AuditLog.audit_id)):
        v = a.new_values or {}
        out[a.entity_id] = {"by": a.user_email, "at": a.created_at, "how": v.get("confirmed_with"),
                            "reason": v.get("reason") or (v.get("override") or {}).get("reason"),
                            "comment": v.get("comment")}
    return out


def awards(db: Session, batch_id: int, records: list[OcrRecord]) -> dict[int, dict]:
    """{record id: the award it became}, for a committed batch."""
    rows = db.scalars(select(PointLedger).where(PointLedger.source_ocr_batch_id == batch_id,
                                                PointLedger.source_type == LedgerSourceType.BULK_APPROVAL)
                      .order_by(PointLedger.ledger_id))
    by_usn = {a.usn: {"ledger_id": a.ledger_id, "status": a.status, "points_awarded": a.points_awarded} for a in rows}
    return {r.ocr_record_id: by_usn[r.matched_student_usn] for r in records
            if r.validation_status == V.CONFIRMED and r.matched_student_usn in by_usn}


# --- completing a list ------------------------------------------------------------------------------------------

def rematches(db: Session, batch: OcrBatch) -> dict[int, str]:
    """{record id: usn} of open, unmatched records that extraction would match today: the same rule (a well-formed,
    confidently read, registered ID; two IDs must agree). A record whose student the Dean cleared stays cleared."""
    records = [r for r in _records(db, batch.ocr_batch_id, OcrRecord.matched_student_usn.is_(None),
                                   OcrRecord.validation_status.in_(OPEN)) if confident(r.confidence_score)]
    ids = {r.ocr_record_id: [i for i in row_ids(r) if usn_format_ok(i)] for r in records}
    students = find_students(db, [i for v in ids.values() for i in v])
    out = {}
    for rid, read in ids.items():
        found = {students[i].usn for i in read if i in students}
        if len(found) == 1:
            out[rid] = found.pop()
    if out:
        for a in db.scalars(select(AuditLog).where(AuditLog.entity_type == "ocr_record", AuditLog.action == CORRECTED,
                                                   AuditLog.entity_id.in_(out))):
            if "matched_student_usn" in (a.new_values or {}).get("corrected_fields", []):
                out.pop(a.entity_id, None)
    return out


def recheck(db: Session, user: UserAccount, batch_id: int, request: Request | None = None) -> dict:
    svc._require_dean(user)
    batch = _batch(db, batch_id, OcrBatchStatus.REVIEW, "a list can be re-checked")
    matched = rematches(db, batch)
    for r in _records(db, batch_id, OcrRecord.ocr_record_id.in_(matched), lock=True) if matched else []:
        r.matched_student_usn = matched[r.ocr_record_id]
    db.flush()
    changes = svc._revalidate(db, batch, exclude=0)
    ready = sum(c["new"] == V.VALID for c in changes)
    audit(db, user.email, "OCR_BATCH_RECHECKED", "ocr_batch", batch_id,
          new_values={"matched": {str(k): v for k, v in matched.items()}, "revalidated_records": changes}, request=request)
    return {"records_matched": len(matched), "records_now_ready": ready}


def add_record(db: Session, user: UserAccount, batch_id: int, *, student_id: str, points: Decimal, page_number: int,
               reason: str, line_index: int | None = None, request: Request | None = None) -> OcrRecord:
    """A participant who is on the paper but was not read. OCR's own fields stay empty and raw_extraction says who added
    the row and why; it is validated (duplicate, existing award, status) and confirmed like every other record."""
    svc._require_dean(user)
    batch = _batch(db, batch_id, OcrBatchStatus.REVIEW, "a row can be added")
    reason = _reason(reason, "adding the row")
    if not 1 <= page_number <= (batch.pages_processed or 1):
        raise HTTPException(422, f"The list has pages 1 to {batch.pages_processed or 1}")
    student = find_student(db, student_id)
    if student is None:
        raise HTTPException(422, f"No student has the USN {normalize_id(student_id)}")
    meta, line = dict(batch.extracted_metadata or {}), None
    lines = list(meta.get("unparsed_lines") or [])
    if line_index is not None:
        if not 0 <= line_index < len(lines):
            raise HTTPException(422, "That line is not in the list of lines OCR skipped")
        line = lines[line_index]
        if line.get("added_record_id"):
            raise HTTPException(409, f"That line was already added as record #{line['added_record_id']}")
        page_number = line["page_number"]
    record = OcrRecord(ocr_batch_id=batch_id, page_number=page_number, row_number=None, extracted_usn=None,
                       matched_student_usn=student.usn, extracted_name=None, extracted_points=points.quantize(Decimal("0.01")),
                       confidence_score=None, validation_status=V.EXCEPTION,
                       raw_extraction={"added_by": user.email, "reason": reason, **({"text": line["text"]} if line else {})})
    db.add(record)
    db.flush()
    if line is not None:
        lines[line_index] = {**line, "added_record_id": record.ocr_record_id}
        batch.extracted_metadata = {**meta, "unparsed_lines": lines}
    others = svc._revalidate(db, batch, record.ocr_record_id)
    svc._audit_review(db, user, "OCR_RECORD_ADDED", record, None, others, request, reason=reason,
                      page_number=page_number, source_line=line["text"] if line else None)
    return record


def attach_event(db: Session, user: UserAccount, batch_id: int, event_id: int, request: Request | None = None) -> OcrBatch:
    """Tag a list uploaded without an event. Every batch of the document is checked against the event again, so its
    warnings and the need to acknowledge them are those the list would have had from the start."""
    svc._require_dean(user)
    batch = _batch(db, batch_id, OcrBatchStatus.REVIEW, "an event can be attached")
    siblings = list(db.scalars(select(OcrBatch).where(OcrBatch.document_id == batch.document_id)
                               .order_by(OcrBatch.ocr_batch_id).with_for_update()))
    doc = db.scalar(select(Document).where(Document.document_id == batch.document_id).with_for_update()
                    .execution_options(populate_existing=True))
    if doc.event_id is not None:
        raise HTTPException(409, "This signed list already has an event. If it is the wrong one, discard this batch and "
                                 "upload the list again for the right event")
    if doc.document_status != DocumentStatus.ACTIVE:
        raise HTTPException(409, f"The signed list is {doc.document_status}")
    if any(b.status in svc.IN_FLIGHT for b in siblings):
        raise HTTPException(409, "OCR is still reading this list in another batch; wait for it to finish")
    event = db.scalar(select(Event).where(Event.event_id == event_id, event_scope(user)))
    if event is None:
        raise not_found("Event")
    doc.event_id = event.event_id
    db.flush()
    for b in siblings:
        if b.status != OcrBatchStatus.REVIEW:
            continue
        meta = dict(b.extracted_metadata or {})
        before = meta.get("association") or {}
        assoc = {**before, "event_mode": "EXISTING", "manual_event_name": None, "set_by": user.email,
                 "set_at": svc._now().isoformat()}
        if event.club_id is not None:           # a club event's club comes from the event record
            assoc.update(club_mode="UNSPECIFIED", club_id=None, club_name=None, manual_club_name=None)
        assoc.setdefault("club_mode", "UNSPECIFIED")
        report, warnings = check_event(db, event, meta.get("title_text") or "", meta.get("title_lines"), assoc)
        meta.pop("event_acknowledgment", None)
        b.extracted_metadata = {**meta, "association": assoc, "event_check": report, "batch_warnings": warnings}
        db.flush()
        changes = svc._revalidate(db, b, exclude=0)
        audit(db, user.email, "OCR_EVENT_ATTACHED", "ocr_batch", b.ocr_batch_id,
              old_values={"event_id": None, "association": before or None},
              new_values={"event_id": event.event_id, "document_id": doc.document_id, "association": assoc,
                          "batch_warning_codes": [w["code"] for w in warnings], "revalidated_records": changes},
              request=request)
    return batch


def discard(db: Session, user: UserAccount, batch_id: int, reason: str, request: Request | None = None) -> OcrBatch:
    svc._require_dean(user)
    batch = _batch(db, batch_id, OcrBatchStatus.REVIEW, "a batch can be discarded")
    reason = _reason(reason, "discarding the batch")
    batch.status = OcrBatchStatus.DISCARDED
    batch.extracted_metadata = {**(batch.extracted_metadata or {}), "discarded": {
        "by": user.email, "at": svc._now().isoformat(), "reason": reason}}
    db.flush()
    audit(db, user.email, "OCR_BATCH_DISCARDED", "ocr_batch", batch_id, old_values={"status": OcrBatchStatus.REVIEW},
          new_values={"status": OcrBatchStatus.DISCARDED, "reason": reason}, request=request)
    return batch


# --- points -----------------------------------------------------------------------------------------------------

_PLAIN = re.compile(r"(0|[1-9]\d*)(\.\d+)?")
RARE_FROM, RARE_SHARE, RARE_MIN = 20, 0.05, 2


def odd_reading(r: OcrRecord) -> bool:
    """The points still are what OCR read, and the text is a number nobody would write that way, such as '059'."""
    text = str((r.raw_extraction or {}).get("points") or "").strip()
    return bool(text) and not _PLAIN.fullmatch(text) and parse_points(text)[0] == r.extracted_points


def points_check(records: list[OcrRecord], event: Event | None) -> list[dict]:
    """How often each value occurs among the records not rejected, most frequent first, with why it looks unusual:
      ODD_READING     read as e.g. '059'
      RARE            on a list of 20 rows or more, at most 5% of the rows (or 2 rows) have it
      ABOVE_STANDARD  more than the event's advertised points
    A hint about the whole list, never a problem of a row: some lists really have many values."""
    groups = defaultdict(list)
    for r in records:
        if r.validation_status != V.DISMISSED and r.extracted_points is not None:
            groups[r.extracted_points].append(r)
    total = sum(map(len, groups.values()))
    out = []
    for value, rows in groups.items():
        flags = []
        if any(map(odd_reading, rows)):
            flags.append("ODD_READING")
        if total >= RARE_FROM and len(rows) <= max(RARE_MIN, total * RARE_SHARE):
            flags.append("RARE")
        if event is not None and event.standard_points is not None and value > event.standard_points:
            flags.append("ABOVE_STANDARD")
        out.append({"points": value, "count": len(rows), "flags": flags, "record_ids": [r.ocr_record_id for r in rows],
                    "read_as": sorted({str(r.raw_extraction["points"]).strip() for r in rows if odd_reading(r)})})
    return sorted(out, key=lambda g: (-g["count"], g["points"]))


def require_points_acknowledged(records: list[OcrRecord], event: Event, acknowledged: list[Decimal] | None) -> list[str]:
    """The commit's gate: the Dean must have acknowledged exactly the unusual values that are about to be awarded."""
    unusual = sorted(g["points"] for g in points_check(records, event) if g["flags"])
    if sorted(set(acknowledged or [])) != unusual:
        raise HTTPException(409, "Check these unusual points values before committing: "
                                 + ", ".join(f"{p.normalize():f}" for p in unusual) if unusual else
                            "The unusual points values have changed since you checked them; check the points again")
    return [f"{p:.2f}" for p in unusual]


# --- students registered after the commit -----------------------------------------------------------------------

def _late(db: Session, batch: OcrBatch, event: Event) -> list[dict]:
    """The rejected rows of a committed list that could be awarded now. Only rows rejected because the student was not
    registered (or, before reasons were recorded, whose problem was an unknown USN), and only by an exact ID."""
    records = [r for r in _records(db, batch.ocr_batch_id, OcrRecord.validation_status == V.DISMISSED)
               if r.matched_student_usn is None]
    if not records:
        return []
    why = decisions(db, records)

    def unregistered(r):
        reason = (why.get(r.ocr_record_id) or {}).get("reason")
        return reason == "NOT_REGISTERED" or (reason is None and "UNKNOWN_USN" in issue_codes(r.validation_message))

    records = [r for r in records if unregistered(r)]
    ids = {r.ocr_record_id: [i for i in row_ids(r) if usn_format_ok(i)] for r in records}
    by_id = find_students(db, [i for v in ids.values() for i in v])
    found = {rid: {by_id[i].usn for i in v if i in by_id} for rid, v in ids.items()}
    records = [r for r in records if len(found[r.ocr_record_id]) == 1]
    usns = {next(iter(found[r.ocr_record_id])) for r in records}
    held = set(db.scalars(select(PointLedger.usn).where(PointLedger.event_id == event.event_id, PointLedger.usn.in_(usns),
                                                        PointLedger.status == LedgerStatus.ACTIVE)))
    counted = set(db.scalars(select(OcrRecord.matched_student_usn).where(
        OcrRecord.ocr_batch_id == batch.ocr_batch_id, OcrRecord.validation_status == V.CONFIRMED)))
    times = Counter(next(iter(found[r.ocr_record_id])) for r in records)
    students = {**by_id, **{s.usn: s for s in by_id.values()}}
    out = []
    for r in records:
        usn = next(iter(found[r.ocr_record_id]))
        # the record as it would be with the student selected; the stored row is not touched
        trial = SimpleNamespace(**{c: getattr(r, c) for c in OcrRecord.__table__.columns.keys()})
        trial.matched_student_usn = usn
        problems = record_problems(trial, students, held, event, [])
        if usn in counted or times[usn] > 1:
            problems.append(f"Duplicate row: {usn} appears more than once on this list")
        if odd_reading(r):
            problems.append(f"Unexpected row structure: the points were read as '{r.raw_extraction['points']}'")
        message = "; ".join(problems)
        codes = issue_codes(message)
        out.append({"record": r, "student": students[usn], "message": message or None,
                    "issues": codes, "issue_details": issue_details(message), "confirm_mode": confirm_mode(V.EXCEPTION, codes)[0]})
    return out


def late_rows(db: Session, user: UserAccount, batch_id: int) -> list[dict]:
    svc._require_dean(user)
    batch = db.get(OcrBatch, batch_id)
    if batch is None:
        raise not_found("OCR batch")
    event = svc._event_of(db, batch)
    return _late(db, batch, event) if batch.status == OcrBatchStatus.COMMITTED and event is not None else []


def award_late(db: Session, user: UserAccount, batch_id: int, ids: list[int], reason: str | None,
               request: Request | None = None) -> dict:
    """Award the chosen late rows of a committed list, all or nothing, with the commit's own checks and writes. A row
    with a warning needs a typed reason; a blocked row cannot be awarded. The batch stays COMMITTED."""
    svc._require_dean(user)
    batch = _batch(db, batch_id, OcrBatchStatus.COMMITTED, "late rows can be awarded")
    doc, event = svc.awardable(db, user, batch)
    _records(db, batch_id, OcrRecord.ocr_record_id.in_(ids), lock=True)
    late = {x["record"].ocr_record_id: x for x in _late(db, batch, event)}
    gone = [i for i in ids if i not in late]
    if gone:
        raise HTTPException(409, f"Record(s) {', '.join(f'#{i}' for i in gone[:10])} cannot be awarded late; nothing was "
                                 f"awarded. Reload the batch")
    chosen = [late[i] for i in ids]
    blocked = [x for x in chosen if x["confirm_mode"] == "BLOCKED"]
    if blocked:
        raise HTTPException(409, "Nothing was awarded: " + "; ".join(
            f"#{x['record'].ocr_record_id}: {x['message']}" for x in blocked[:5]))
    if any(x["confirm_mode"] == "OVERRIDE" for x in chosen):
        reason = _reason(reason, "awarding rows that have warnings")
    for x in chosen:
        r, old = x["record"], snapshot(x["record"], *RECORD_FIELDS)
        r.matched_student_usn, r.validation_status, r.validation_message = x["student"].usn, V.CONFIRMED, x["message"]
        db.flush()
        svc._audit_review(db, user, "OCR_RECORD_CONFIRMED", r, old, None, request, comment=reason,
                          confirmed_with="late-award",
                          **({"override": {"warnings_overridden": x["issues"], "reason": reason,
                                           "acknowledged_by": user.email}} if x["issues"] else {}))
    result = svc.write_awards(db, user, batch, doc, event, [x["record"] for x in chosen], request)
    audit(db, user.email, "OCR_BATCH_LATE_AWARDS", "ocr_batch", batch_id,
          new_values={**result, "record_ids": ids, "reason": reason}, request=request)
    return result
