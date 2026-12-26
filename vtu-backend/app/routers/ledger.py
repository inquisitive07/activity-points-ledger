"""Official awards: adding evidence, and revoking an award (Dean). No route here creates an award or deletes a row."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db import get_db, write_transaction
from app.models import Role, UserAccount
from app.permissions import require_roles
from app.schemas import AttachDocumentIn, AwardRevokedOut, LedgerDocumentOut, ReasonIn
from app.services import documents as svc
from app.services import ledger

router = APIRouter(prefix="/ledger", tags=["ledger"])


@router.post("/{ledger_id}/documents", response_model=LedgerDocumentOut, status_code=201)
def attach_document(ledger_id: int, body: AttachDocumentIn, request: Request,
                    user: UserAccount = Depends(require_roles(Role.STUDENT, Role.DEAN)),
                    db: Session = Depends(get_db)):
    """Evidence-only: link a document to an existing ACTIVE award (the award's student or the Dean)."""
    with write_transaction(db):
        link = svc.attach_to_ledger(db, user, ledger_id, body.document_id, request)
    return LedgerDocumentOut(ledger_id=link.ledger_id, document_id=link.document_id, linked_at=link.linked_at,
                             linked_by=link.linked_by)


@router.post("/{ledger_id}/revoke", response_model=AwardRevokedOut)
def revoke(ledger_id: int, body: ReasonIn, request: Request, user: UserAccount = Depends(require_roles(Role.DEAN)),
           db: Session = Depends(get_db)):
    """Cancel an ACTIVE award, with a reason. The row stays as REVOKED and no longer counts."""
    with write_transaction(db):
        award = ledger.revoke(db, user, ledger_id, body.reason, request)
        return AwardRevokedOut(ledger_id=award.ledger_id, usn=award.usn, event_id=award.event_id,
                               points_awarded=award.points_awarded, status=award.status)
