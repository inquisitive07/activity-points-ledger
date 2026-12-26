"""Revoking an official award (owner-approved 2026-12-26, CLAUDE.md 18.5)."""
from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import audit, snapshot
from app.models import LedgerStatus, PointLedger, PointRequest, Role, Student, UserAccount
from app.ocr.validation import override_reason_problem
from app.permissions import not_found
from app.services import request_workflow as wf


def revoke(db: Session, user: UserAccount, ledger_id: int, reason: str, request: Request | None = None) -> PointLedger:
    """ACTIVE -> REVOKED, with a reason. The row and all its links stay as history; totals follow by themselves, since
    only ACTIVE rows count. Nothing is awarded in its place, and an award it once replaced stays SUPERSEDED.
    Refused while a correction request for this award is open: that request is decided first."""
    if user.role != Role.DEAN:
        raise HTTPException(403, "Only the Dean can revoke an award")
    problem = override_reason_problem(reason)
    if problem:
        raise HTTPException(422, "Give a reason for revoking the award: at least 10 characters and 3 different words")
    usn = db.scalar(select(PointLedger.usn).where(PointLedger.ledger_id == ledger_id))
    if usn is None:
        raise not_found("Award")
    # The student row first, as request submission does: no correction can be submitted for this award meanwhile.
    db.scalar(select(Student).where(Student.usn == usn).with_for_update())
    award = db.scalar(select(PointLedger).where(PointLedger.ledger_id == ledger_id).with_for_update()
                      .execution_options(populate_existing=True))
    if award.status != LedgerStatus.ACTIVE:
        raise HTTPException(409, f"Award #{ledger_id} is {award.status}; only an ACTIVE award can be revoked")
    open_request = db.scalar(select(PointRequest.request_id).where(PointRequest.correction_of_ledger_id == ledger_id,
                                                                  PointRequest.status.in_(wf.OPEN)))
    if open_request is not None:
        raise HTTPException(409, f"Correction request #{open_request} for this award is still open; decide it first")
    old = snapshot(award, *wf.LEDGER_FIELDS)
    award.status = LedgerStatus.REVOKED
    db.flush()
    audit(db, user.email, "LEDGER_AWARD_REVOKED", "point_ledger", ledger_id, old_values=old,
          new_values={**snapshot(award, *wf.LEDGER_FIELDS), "reason": " ".join(reason.split())}, request=request)
    return award
