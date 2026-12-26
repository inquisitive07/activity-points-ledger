import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=150)      # a college email, or a USN for a student account
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    """The signed-in account. Never includes password_hash."""
    email: str
    role: str
    display_name: str
    student_usn: str | None = None
    department_code: str | None = None
    club_id: int | None = None
    club_name: str | None = None
    last_login_at: datetime | None = None
    must_change_password: bool = False        # signed in with a first password from the Dean


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class AccountOut(BaseModel):
    """A login account as the Dean sees it. Never includes password_hash."""
    email: str
    role: str
    account_status: str
    name: str | None = None                   # the student's name
    student_usn: str | None = None
    admission_number: str | None = None
    department_code: str | None = None
    club_id: int | None = None
    club_name: str | None = None
    created_at: datetime
    last_login_at: datetime | None = None


class AccountPageOut(BaseModel):
    items: list[AccountOut]
    total: int
    limit: int
    offset: int


class AccountSummaryOut(BaseModel):
    """Who still cannot sign in."""
    students: int
    students_with_login: int
    departments_without_hod: list[str]
    clubs_without_lead: list[int]


class AccountIn(BaseModel):
    """One new login. HOD: department_code; CLUB_LEAD: club_id; STUDENT: student_usn (email optional: the student's own)."""
    role: Literal["HOD", "CLUB_LEAD", "STUDENT"]
    email: str | None = Field(default=None, max_length=150)
    department_code: str | None = Field(default=None, max_length=10)
    club_id: int | None = None
    student_usn: str | None = Field(default=None, max_length=20)

    @field_validator("email")
    @classmethod
    def valid_email(cls, v):
        v = (v or "").strip().lower()
        if v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Enter a valid email address")
        return v or None

    @model_validator(mode="after")
    def matches_role(self):
        needed = {"HOD": "department_code", "CLUB_LEAD": "club_id", "STUDENT": "student_usn"}
        for role, field in needed.items():
            if (role == self.role) != (getattr(self, field) is not None):
                raise ValueError(f"{field} is required for {role} accounts and not allowed for others")
        if self.role != "STUDENT" and not self.email:
            raise ValueError("email is required")
        return self


class StudentAccountsIn(BaseModel):
    """Logins for every ACTIVE student of one admission year (and department) who has none."""
    admission_year: int = Field(ge=1900, le=2100)
    department_code: str | None = Field(default=None, max_length=10)


class StudentAccountsPlanOut(BaseModel):
    selected: int
    already_have_login: int
    email_in_use: int
    to_create: int


class NewLoginOut(BaseModel):
    """A first password, shown once: it is stored only as a hash."""
    email: str
    password: str
    name: str | None = None
    student_usn: str | None = None
    admission_number: str | None = None


class StudentAccountsOut(StudentAccountsPlanOut):
    logins: list[NewLoginOut]


class AccountStatusIn(BaseModel):
    account_status: Literal["ACTIVE", "DISABLED"]
    reason: str = Field(min_length=3, max_length=500)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class StudentSummaryOut(BaseModel):
    usn: str                                  # the official USN, or the admission number until VTU issues one
    admission_number: str | None = None
    admission_year: int | None = None
    name: str
    department_code: str
    entry_type: str
    student_status: str
    current_semester: int | None = None       # 1-8, or None when it is not recorded (for example graduated students)
    required_points: Decimal
    earned_points: Decimal
    remaining_points: Decimal
    target_reached: bool


class LedgerRowOut(BaseModel):
    ledger_id: int
    event_id: int
    event_name: str
    points_awarded: Decimal
    award_date: date
    source_type: str
    status: str
    supersedes_ledger_id: int | None = None


class StudentDetailOut(StudentSummaryOut):
    ledger: list[LedgerRowOut]


class AssignUsnIn(BaseModel):
    """The official VTU USN of a student registered under an admission number."""
    model_config = ConfigDict(extra="forbid")
    new_usn: str = Field(min_length=1, max_length=20)


class StudentStatusIn(BaseModel):
    """Dean-only lifecycle change. The student record and its history are never deleted."""
    model_config = ConfigDict(extra="forbid")
    student_status: Literal["ACTIVE", "GRADUATED", "INACTIVE", "ARCHIVED"]
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("reason", mode="before")
    @classmethod
    def strip(cls, v):
        return (v.strip() or None) if isinstance(v, str) else v



# --- events ---------------------------------------------------------------------------------------------------------
# Points columns are NUMERIC(6,2): at most 9999.99, never negative (CLAUDE.md 5; no other range is imposed).
Points = Annotated[Decimal, Field(ge=0, max_digits=6, decimal_places=2)]
ACADEMIC_YEAR = re.compile(r"(\d{4})-(\d{2})")


def _clean(v):
    """Strip text; blank becomes None (so required text fields reject whitespace-only values)."""
    return (v.strip() or None) if isinstance(v, str) else v


class EventFields(BaseModel):
    """Editable event fields. created_by and event_status are never taken from the client."""
    model_config = ConfigDict(extra="forbid")
    event_name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    event_date: date
    start_time: time | None = None
    end_time: time | None = None
    venue: str | None = Field(default=None, max_length=200)
    registration_url: str | None = Field(default=None, max_length=2000)
    standard_points: Points | None = None
    academic_year: str = Field(max_length=20)

    @field_validator("event_name", "description", "venue", "registration_url", "academic_year", mode="before")
    @classmethod
    def strip(cls, v):
        return _clean(v)

    @field_validator("registration_url")
    @classmethod
    def http_url(cls, v):
        if v is not None and not v.lower().startswith(("https://", "http://")):
            raise ValueError("registration_url must start with http:// or https://")
        return v

    @field_validator("academic_year")
    @classmethod
    def academic_year_format(cls, v):
        m = ACADEMIC_YEAR.fullmatch(v or "")
        if not m or (int(m[1]) + 1) % 100 != int(m[2]):
            raise ValueError("academic_year must look like 2025-26")
        return v


def check_times(start: time | None, end: time | None):
    if start and end and end <= start:
        raise ValueError("end_time must be after start_time")


class EventIn(EventFields):
    club_id: int | None = None                # Dean only: the organising club (None = non-club event); fixed once created

    @model_validator(mode="after")
    def times(self):
        check_times(self.start_time, self.end_time)
        return self


class EventPatch(EventFields):
    """Partial update: only the fields sent are changed (the merged result is validated again in the service)."""
    event_name: str | None = Field(default=None, min_length=2, max_length=200)
    event_date: date | None = None
    academic_year: str | None = Field(default=None, max_length=20)

    @field_validator("event_name", "event_date", "academic_year", mode="after")
    @classmethod
    def not_null(cls, v):
        if v is None:
            raise ValueError("cannot be cleared")
        return v


class EventStatusIn(BaseModel):
    event_status: Literal["DRAFT", "PUBLISHED", "COMPLETED", "CLOSED"]


class EventOut(BaseModel):
    event_id: int
    event_name: str
    club_id: int | None
    club_name: str | None
    description: str | None
    event_date: date
    start_time: time | None
    end_time: time | None
    venue: str | None
    registration_url: str | None
    standard_points: Decimal | None
    academic_year: str
    event_status: str
    created_by: str


class ClubOut(BaseModel):
    club_id: int
    club_name: str
    club_email: str | None


class ClubAccountabilityOut(BaseModel):
    club_id: int
    club_name: str
    open_club_issues: int
    pending_dean_issues: int
    resolved_issues: int


# --- point requests ---------------------------------------------------------------------------------------------

class RequestIn(BaseModel):
    """usn and submitted_by come from the signed-in student's account, never from the body.

    The event is either a registered one (event_id) or, for a NEW_ACTIVITY claim only, a name typed by the student
    (claimed_event_name) for an activity that is not registered. Exactly one of the two. A typed name never creates
    an EVENT and is never matched to one automatically."""
    model_config = ConfigDict(extra="forbid")
    event_id: int | None = None
    claimed_event_name: str | None = Field(default=None, max_length=200)
    request_type: Literal["NEW_ACTIVITY", "MISSING_FROM_LIST", "CORRECTION"]
    claimed_points: Points
    reason: str = Field(max_length=2000)
    correction_of_ledger_id: int | None = None

    @field_validator("reason")
    @classmethod
    def reason_present(cls, v):
        v = v.strip()
        if len(v) < 3:
            raise ValueError("reason must be at least 3 characters")
        return v

    @field_validator("claimed_event_name", mode="before")
    @classmethod
    def event_name_clean(cls, v):
        if v is None:
            return None
        v = " ".join(str(v).split())
        if len(v) < 3:
            raise ValueError("enter the event name (at least 3 characters)")
        return v

    @model_validator(mode="after")
    def correction_link(self):
        if (self.request_type == "CORRECTION") != (self.correction_of_ledger_id is not None):
            raise ValueError("correction_of_ledger_id is required for CORRECTION and only for CORRECTION")
        if (self.event_id is None) == (self.claimed_event_name is None):
            raise ValueError("choose a registered event (event_id) or enter the event name (claimed_event_name), "
                             "not both")
        if self.claimed_event_name is not None and self.request_type != "NEW_ACTIVITY":
            raise ValueError("an event name can be entered only for a new activity claim; missing-from-list and "
                             "correction requests concern a registered event")
        return self


class _ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("comment", mode="before")
    @classmethod
    def strip(cls, v):
        return _clean(v)

    @model_validator(mode="after")
    def reject_needs_comment(self):
        if self.action == "REJECT" and not self.comment:
            raise ValueError("A comment is required when rejecting")
        return self


class ClubReviewIn(_ReviewIn):
    action: Literal["VERIFY", "REJECT"]


class DeanReviewIn(_ReviewIn):
    """There is no RESOLVED action: RESOLVED is set only by a committed signed-list (OCR) workflow.
    event_id: only when approving a claim that names an unregistered event (claimed_event_name), the registered event
    the Dean links it to; the award is written for that event."""
    action: Literal["APPROVE", "REJECT"]
    event_id: int | None = None


class RequestOut(BaseModel):
    request_id: int
    usn: str
    student_name: str
    event_id: int | None                  # None: the student named an unregistered event (claimed_event_name)
    event_name: str | None                # the registered event's name, when event_id is set
    claimed_event_name: str | None = None  # the event name the student typed (kept after the Dean links an event)
    club_id: int | None
    request_type: str
    claimed_points: Decimal | None
    reason: str
    submitted_by: str
    correction_of_ledger_id: int | None
    status: str
    club_reviewed_by: str | None
    club_reviewed_at: datetime | None
    club_review_comment: str | None
    dean_decided_by: str | None
    dean_decided_at: datetime | None
    dean_decision_comment: str | None
    created_at: datetime
    updated_at: datetime
    ledger_id: int | None = None          # the award this request produced, once APPROVED
    document_count: int = 0               # attached documents that are not soft-deleted (GET /documents?request_id=)


# --- documents ------------------------------------------------------------------------------------------------------
# storage_key is deliberately absent from every document schema: clients never see where a file is stored.

class DocumentOut(BaseModel):
    document_id: int
    event_id: int | None
    event_name: str | None
    document_type: str
    file_name: str
    mime_type: str
    file_size_bytes: int
    file_hash: str
    uploaded_by: str
    uploaded_at: datetime
    document_status: str


class DocumentDetailOut(DocumentOut):
    """Links are filtered by the caller's own request/award scope (a shared signed list shows only your awards)."""
    request_ids: list[int]
    ledger_ids: list[int]


class AttachDocumentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: int


class RequestDocumentOut(BaseModel):
    request_id: int
    document_id: int
    attached_at: datetime


class LedgerDocumentOut(BaseModel):
    ledger_id: int
    document_id: int
    linked_at: datetime
    linked_by: str


# --- OCR ------------------------------------------------------------------------------------------------------------

class OcrAssociationIn(BaseModel):
    """The event/club the Dean associates with a signed list when OCR is started. A reference for review only: it
    never creates an EVENT or CLUB, and the awarded event is always the document's own event tag.
      event_mode  EXISTING: the event the document was uploaded for.  MANUAL: an event name typed by the Dean, for a
                  list uploaded without an event (such a list can be reviewed but never confirmed or committed).
      club_mode   UNSPECIFIED | EXISTING (club_id) | MANUAL (manual_club_name). For an event that belongs to a club,
                  the club always comes from the event record."""
    model_config = ConfigDict(extra="forbid")
    event_mode: Literal["EXISTING", "MANUAL"]
    manual_event_name: str | None = Field(default=None, max_length=200)
    club_mode: Literal["UNSPECIFIED", "EXISTING", "MANUAL"] = "UNSPECIFIED"
    club_id: int | None = None
    manual_club_name: str | None = Field(default=None, max_length=150)

    @field_validator("manual_event_name", "manual_club_name", mode="before")
    @classmethod
    def strip(cls, v):
        return " ".join(v.split()) or None if isinstance(v, str) else v

    @model_validator(mode="after")
    def consistent(self):
        if (self.event_mode == "MANUAL") != (self.manual_event_name is not None):
            raise ValueError("manual_event_name is required for event_mode MANUAL and not allowed otherwise")
        if (self.club_mode == "EXISTING") != (self.club_id is not None):
            raise ValueError("club_id is required for club_mode EXISTING and not allowed otherwise")
        if (self.club_mode == "MANUAL") != (self.manual_club_name is not None):
            raise ValueError("manual_club_name is required for club_mode MANUAL and not allowed otherwise")
        return self


class OcrBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: int
    association: OcrAssociationIn | None = None     # omitted: the document's previous batch's association, if any


class OcrBatchOut(BaseModel):
    ocr_batch_id: int
    document_id: int
    file_name: str
    event_id: int | None
    event_name: str | None
    started_by: str
    status: str
    started_at: datetime
    completed_at: datetime | None
    pages_processed: int | None
    records_detected: int | None          # as extracted; record_counts below reflects the Dean's review so far
    valid_records: int | None
    exception_count: int | None
    extracted_metadata: dict | None
    error_message: str | None
    record_counts: dict[str, int]         # current number of records per validation_status
    issue_counts: dict[str, int]          # EXCEPTION records per issue code (see OcrRecordOut.issues)
    reason_counts: dict[str, int]         # EXCEPTION records per reason group (validation.REASON_GROUPS), each once
    batch_warnings: list[dict]            # document-level warnings [{code, message, acknowledgeable}], never per record
    event_acknowledgment: dict | None     # the Dean's stored acknowledgment (who, when, why), if any
    event_acknowledgment_required: bool   # True while a REVIEW batch has a warning the Dean has not acknowledged
    association: dict | None = None       # the Dean's event/club association (extracted_metadata["association"])
    event_check_live: dict | None = None  # single-batch GET of a batch processed before report v2: the event/club
                                          # report recomputed from its stored OCR text (display only; changes nothing)
    same_file_batches: list[dict] | None = None  # single-batch GET: other batches of a document with the same SHA-256
    rematch_count: int = 0                # open rows a re-check would match now (GET /ocr/batches/{id} only)


class OcrIssueOut(BaseModel):
    code: str                             # e.g. UNKNOWN_USN (app/ocr/validation.py ISSUE_PREFIXES)
    message: str                          # the exact reason, as validation wrote it


class OcrRecordOut(BaseModel):
    ocr_record_id: int
    ocr_batch_id: int
    page_number: int
    row_number: int | None
    extracted_usn: str | None
    matched_student_usn: str | None
    matched_student_name: str | None
    matched_student_department: str | None        # department_code of the matched student's `student` row
    matched_student_department_name: str | None
    extracted_name: str | None
    extracted_points: Decimal | None
    confidence_score: Decimal | None
    raw_extraction: dict | None
    validation_status: str
    validation_message: str | None
    issues: list[str]                     # issue codes derived from validation_message, e.g. UNKNOWN_USN
    issue_details: list[OcrIssueOut]      # the same issues, each with its exact reason
    confirm_mode: str = "NORMAL"          # NORMAL | OVERRIDE (warnings only) | BLOCKED (resolve first) | DECIDED
    suggested_students: list[dict] = []   # {usn, admission_number, name, read, matches}: possible misreadings, never chosen
    blocking_issues: list[str] = []       # the issues that prevent confirmation, even with an override
    has_evidence: bool = False            # the row's place on the page is stored (GET /ocr/records/{id}/image)
    award: dict | None = None             # committed batches: {ledger_id, status, points_awarded} the record became
    decision: dict | None = None          # CONFIRMED/DISMISSED: {by, at, reason, comment, how}, from the audit log


class OcrRecordPatch(BaseModel):
    """Dean corrections. extracted_usn and raw_extraction keep what OCR read and cannot be changed (CLAUDE.md 18.5).
    Send only the fields to change; matched_student_usn may be null to clear the selection."""
    model_config = ConfigDict(extra="forbid")
    matched_student_usn: str | None = Field(default=None, max_length=20)
    extracted_name: str | None = Field(default=None, min_length=1, max_length=150)
    extracted_points: Points | None = None

    @field_validator("matched_student_usn", "extracted_name", mode="before")
    @classmethod
    def strip(cls, v):
        return _clean(v)

    @model_validator(mode="after")
    def something_to_change(self):
        if not self.model_fields_set:
            raise ValueError("Send at least one of matched_student_usn, extracted_name, extracted_points")
        for name in ("extracted_name", "extracted_points"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be cleared")
        return self


class OcrReviewIn(BaseModel):
    """Comment for confirm / dismiss / reopen. Confirming a record that has warnings needs override=true, the warning
    codes the Dean acknowledged (they must equal the record's current warnings) and a reason in comment."""
    model_config = ConfigDict(extra="forbid")
    comment: str | None = Field(default=None, max_length=2000)
    override: bool = False
    acknowledged_warnings: list[str] | None = Field(default=None, max_length=30)

    @field_validator("comment", mode="before")
    @classmethod
    def strip(cls, v):
        return _clean(v)


DismissReason = Literal["NOT_A_PARTICIPANT", "NOT_REGISTERED", "DUPLICATE", "NOT_ELIGIBLE", "WRONG_DETAILS", "OTHER"]


class _Commented(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("comment", "reason", mode="before", check_fields=False)
    @classmethod
    def strip(cls, v):
        return _clean(v)


class OcrDismissIn(_Commented):
    """Why a record is rejected; OTHER needs a comment."""
    reason: DismissReason

    @model_validator(mode="after")
    def explained(self):
        if self.reason == "OTHER" and not self.comment:
            raise ValueError("Say why the record is rejected (comment)")
        return self


class OcrAcceptIn(_Commented):
    """Select the student (optional if already matched) and confirm. comment: the typed reason, needed only for
    warnings that checking the scanned row cannot settle."""
    matched_student_usn: str | None = Field(default=None, max_length=20)


class _RecordIds(_Commented):
    record_ids: list[int] = Field(min_length=1, max_length=5000)

    @field_validator("record_ids")
    @classmethod
    def unique(cls, v):
        return list(dict.fromkeys(v))


class OcrBulkDismissIn(OcrDismissIn, _RecordIds):
    pass


class OcrBulkReopenIn(_RecordIds):
    pass


class OcrAddRecordIn(_Commented):
    """A participant OCR missed: typed in, or taken from skipped line `line_index` of extracted_metadata.unparsed_lines."""
    matched_student_usn: str = Field(min_length=1, max_length=20)
    extracted_points: Points
    page_number: int = Field(default=1, ge=1)
    line_index: int | None = Field(default=None, ge=0)
    reason: str = Field(min_length=1, max_length=1000)


class OcrAttachEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: int


class ReasonIn(_Commented):
    reason: str = Field(min_length=1, max_length=1000)


class OcrCommitIn(BaseModel):
    """The unusual points values the Dean has checked (GET /ocr/batches/{id}/points-check), exactly as they are now."""
    model_config = ConfigDict(extra="forbid")
    acknowledged_points: list[Decimal] = Field(default_factory=list, max_length=500)


class OcrLateAwardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_ids: list[int] = Field(min_length=1, max_length=500)
    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("record_ids")
    @classmethod
    def unique(cls, v):
        return list(dict.fromkeys(v))


class OcrAcknowledgeIn(BaseModel):
    """The Dean's acknowledgment of a batch-level event/club warning. The reason is mandatory and audited."""
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(max_length=1000)

    @field_validator("reason", mode="before")
    @classmethod
    def strip(cls, v):
        return " ".join(v.split()) if isinstance(v, str) else v

    @field_validator("reason")
    @classmethod
    def meaningful(cls, v):
        from app.ocr.validation import reason_problem
        problem = reason_problem(v)
        if problem:
            raise ValueError(problem)
        return v


class OcrConfirmValidOut(BaseModel):
    """Result of confirming every VALID record of a batch at once."""
    batch: OcrBatchOut
    records_confirmed: int
    confirmed_record_ids: list[int]


class OcrBulkIn(BaseModel):
    """Records selected for bulk confirmation (the preview takes the selection; the confirm takes the records the
    Dean accepted in the preview)."""
    model_config = ConfigDict(extra="forbid")
    record_ids: list[int] = Field(min_length=1, max_length=500)
    comment: str | None = Field(default=None, max_length=2000)
    # Bulk override (confirm only): the selected records the Dean explicitly overrides, the warning codes acknowledged
    # for each of them (they must equal each record's current warnings) and one shared reason for all of them.
    override_record_ids: list[int] = Field(default_factory=list, max_length=500)
    acknowledged_warnings: dict[int, list[str]] = Field(default_factory=dict, max_length=500)
    override_reason: str | None = Field(default=None, max_length=2000)

    @field_validator("record_ids", "override_record_ids")
    @classmethod
    def unique(cls, v):
        return list(dict.fromkeys(v))

    @field_validator("override_reason", mode="before")
    @classmethod
    def strip_reason(cls, v):
        return _clean(v)

    @field_validator("comment", mode="before")
    @classmethod
    def strip(cls, v):
        return _clean(v)


class OcrBulkPreviewOut(BaseModel):
    """Read-only classification of a selection: eligible records, and excluded ones with their reasons."""
    ocr_batch_id: int
    total_selected: int
    batch_blocker: str | None             # set when nothing of this batch can be confirmed right now
    eligible: list[dict]                  # normal confirmation (no problem)
    override_required: list[dict] = []    # reviewable warnings only; each with warnings [{code, message}] and issues
    excluded: list[dict]                  # each with category (IDENTITY | INTEGRITY | UNAVAILABLE | PAUSED), groups
                                          # (reason groups) and reasons [{code, message}]
    summary: dict[str, int]               # {"eligible", "override_required", <category>, <reason group>: n, ...}


class OcrBulkConfirmOut(BaseModel):
    batch: OcrBatchOut
    records_confirmed: int
    confirmed_record_ids: list[int]


class OcrBulkChangeOut(BaseModel):
    """Result of rejecting or reopening many records."""
    batch: OcrBatchOut
    records_changed: int


class OcrRecheckOut(BaseModel):
    batch: OcrBatchOut
    records_matched: int          # rows that now have a student
    records_now_ready: int        # of all open rows, those that became ready to confirm


class OcrPointsValueOut(BaseModel):
    points: Decimal
    count: int
    flags: list[str]              # ODD_READING | RARE | ABOVE_STANDARD
    record_ids: list[int]
    read_as: list[str]            # the odd texts, e.g. ["059"]


class OcrLateRowOut(BaseModel):
    """A rejected row of a committed list whose student is registered now."""
    ocr_record_id: int
    page_number: int
    row_number: int | None
    extracted_usn: str | None
    extracted_name: str | None
    extracted_points: Decimal | None
    student_usn: str
    student_name: str
    issues: list[str]
    issue_details: list[OcrIssueOut]
    confirm_mode: str             # NORMAL | OVERRIDE (needs a typed reason) | BLOCKED
    has_evidence: bool


class OcrLateAwardOut(BaseModel):
    awards_created: int
    ledger_ids: list[int]
    requests_resolved: int
    resolved_request_ids: list[int]


class AwardRevokedOut(BaseModel):
    ledger_id: int
    usn: str
    event_id: int
    points_awarded: Decimal
    status: str


class OcrCommitOut(BaseModel):
    """Result of committing a batch to the ledger."""
    batch: OcrBatchOut
    awards_created: int
    ledger_ids: list[int]
    requests_resolved: int
    resolved_request_ids: list[int]
    records_confirmed: int
    records_dismissed: int


# --- audit log ------------------------------------------------------------------------------------------------------

class AuditOut(BaseModel):
    audit_id: int
    user_email: str | None
    action: str
    entity_type: str
    entity_id: int
    old_values: dict | None
    new_values: dict | None
    ip_address: str | None
    created_at: datetime


class AuditPageOut(BaseModel):
    items: list[AuditOut]
    total: int                            # rows matching the filters, ignoring limit/offset
    limit: int
    offset: int


# --- reference-roster evaluation (app/ocr/roster.py; Dean-only, read-only) ---------------------------------------------

class RosterDepartmentOut(BaseModel):
    program_id: str
    students: int


class RosterOut(BaseModel):
    """What the Dean needs to choose a filter. Counts only: the roster itself is never sent."""
    configured: bool
    admission_year: int | None = None
    total_students: int = 0
    departments: list[RosterDepartmentOut] = []
    stats: dict | None = None             # loader statistics (counts only)


class RosterCandidateOut(BaseModel):
    usn: str
    name: str
    program_id: str
    differences: list[dict]               # [{position, read, roster}]
    name_similarity: float


class RosterRowOut(BaseModel):
    ocr_record_id: int
    page_number: int
    row_number: int | None
    extracted_usn: str | None             # exactly as OCR read it
    extracted_name: str | None            # exactly as OCR read it (or as the Dean corrected the name)
    validation_status: str                # the official review status, shown only; the roster check never changes it
    normalized_usn: str | None
    normalization: list[str]
    category: str
    flags: list[str]
    roster_usn: str | None
    roster_name: str | None
    roster_program_id: str | None
    name_check: str | None
    name_similarity: float | None
    candidates: list[RosterCandidateOut]
    duplicate_of: list[int]
    admission_year_read: int | None
    id_format: str | None
    needs_review: bool


class RosterMatchOut(BaseModel):
    ocr_batch_id: int
    admission_year: int
    program_id: str | None
    summary: dict
    rows: list[RosterRowOut]


# --- Dean student import (app/services/student_import.py, app/services/program_mapping.py) ------------------------------

class ImportIssueOut(BaseModel):
    code: str
    message: str


class ImportRowOut(BaseModel):
    line: int                              # line in the CSV (the header is line 1)
    usn: str
    name: str
    email: str
    program_id: str
    admission_year: int | None
    entry_type: str
    student_status: str
    current_semester: int | None
    department_code: str | None
    department_name: str | None
    action: str                            # see student_import.ACTIONS; only NEW rows are imported
    problems: list[ImportIssueOut]
    warnings: list[ImportIssueOut]
    admission_number: str | None = None
    differences: list[str]                 # fields that differ from the registered student (never overwritten)


class ImportProgramOut(BaseModel):
    program_id: str
    rows: int
    department_code: str | None
    department_name: str | None
    department_exists: bool
    creates_department: bool
    status: str                            # VERIFIED, UNVERIFIED, NO_DEPARTMENT, CONFLICT, NOT_IN_MAPPING
    note: str | None


class ImportDepartmentOut(BaseModel):
    department_code: str
    department_name: str


class StudentImportPreviewOut(BaseModel):
    file_sha256: str                       # send back to /students/import/commit with the same file
    preview_digest: str                    # ... and this: the exact row outcomes that were shown
    counts: dict[str, int]
    programs: list[ImportProgramOut]
    departments_to_create: list[ImportDepartmentOut]
    rows: list[ImportRowOut]


class StudentImportResultOut(BaseModel):
    import_id: int                         # the audit_id of the STUDENTS_IMPORTED entry
    audit_action: str
    file_sha256: str
    students_created: int
    existing_skipped: int
    duplicates_skipped: int
    rows_rejected: int
    departments_created: list[str]
    students_created_by_department: dict[str, int]
    counts: dict[str, int]
    programs: list[ImportProgramOut]


class ProgramMappingOut(BaseModel):
    program_id: str
    department_code: str | None
    department_name: str | None
    new_department: bool                   # the proposal asks for a new department
    department_exists: bool
    creates_department: bool               # approved and an import would create the department
    status: str                            # VERIFIED, UNVERIFIED, NO_DEPARTMENT, CONFLICT
    problems: list[str]
    proposal_digest: str                   # send back to approve exactly this proposal
    note: str | None
    verified_by: str | None
    verified_at: datetime | None
    approval_outdated: bool                # approved before, but the proposal has changed since
    registered_students: int               # students registered in the department now (from the student table)
    roster_students: int | None            # students of this PROGRAM ID in the reference roster, if configured


class ProgramMappingListOut(BaseModel):
    source: str                            # the proposals file's name
    roster_configured: bool
    programs: list[ProgramMappingOut]


class ProgramMappingApproveIn(BaseModel):
    program_id: str = Field(min_length=1, max_length=300)
    proposal_digest: str = Field(min_length=64, max_length=64)


class ProgramMappingRevokeIn(BaseModel):
    program_id: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=500)


class DepartmentOut(BaseModel):
    department_code: str
    department_name: str
    students: int                          # registered students, counted from the student table
