"""Matching and validation of OCR records (CLAUDE.md 9.3, 9.4).

OCR proposes, the database validates and suggests, the Dean confirms. Nothing here corrects what OCR read: USNs are
only trimmed and upper-cased (never "O" -> "0" or similar), a student is matched only on an exact, confident USN, and
event/club names found in the document are reported as suggestions. Every problem becomes a sentence in the record's
validation_message; a record with no problems is VALID, otherwise EXCEPTION.

PROPOSED IMPLEMENTATION DECISIONS (not source requirements; awaiting project-owner approval):
  USN syntax      the approved formats in app/ocr/usn_policy.py (VTU USN such as 1RV22CS001, admission number such as
                  RVCE25BCS067; approved 2026-12-26). That module is the only place the formats are defined.
  Two IDs         a row may carry a USN, an admission number or both; whichever is registered identifies the student
                  (app/student_ids.py). Two IDs of two different students are a conflict for the Dean, never a choice.
  LOW_CONFIDENCE  0.90: a row read with lower confidence is an exception and its USN is never matched automatically.
  Name match      case, accents, punctuation and word order are ignored; any other difference is a mismatch.
"""
import re
import unicodedata
from collections import defaultdict
from decimal import ROUND_DOWN, Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (Club, Event, LedgerStatus, OcrRecord, PointLedger, Student, StudentStatus, ValidationStatus)
from app.ocr.association import appears_in, compare, extract_candidates, name_key, strong_club
from app.student_ids import find_students, normalize_id
from app.ocr.usn_policy import OFFICIAL_1RV, examples, usn_format_ok  # noqa: F401  (usn_format_ok re-exported)

USN_PATTERN = OFFICIAL_1RV.pattern          # kept for existing imports; the policy lives in app/ocr/usn_policy.py
LOW_CONFIDENCE = Decimal("0.90")
MAX_POINTS = Decimal("9999.99")                     # NUMERIC(6,2)
_POINTS = re.compile(r"\d+(\.\d+)?")
OPEN = (ValidationStatus.VALID, ValidationStatus.EXCEPTION)

# Issue codes for the frontend's exception counters. Every problem sentence written below starts with one of these
# prefixes, and validation_message joins the sentences with "; ", so the codes are derived from the stored message
# (no extra column). A fragment that starts with no known prefix continues the previous sentence; a message whose
# first sentence matches nothing (for example older seeded text) is OTHER.
ISSUE_PREFIXES = (
    ("Unexpected row structure", "UNEXPECTED_STRUCTURE"),
    ("Selected student", "SELECTED_STUDENT_DIFFERS"),
    ("Conflicting IDs", "CONFLICTING_IDS"),
    ("Missing USN", "MISSING_USN"),
    ("Invalid USN format", "INVALID_USN"),
    ("USN ", "UNMATCHED_LOW_CONFIDENCE"),
    ("Not matched yet", "NOT_MATCHED_YET"),
    ("Unknown USN", "UNKNOWN_USN"),
    ("Missing name", "MISSING_NAME"),
    ("Name mismatch", "NAME_MISMATCH"),
    ("Student status", "STUDENT_NOT_ACTIVE"),
    ("Missing points", "MISSING_POINTS"),
    ("Invalid points", "INVALID_POINTS"),
    ("Low OCR confidence", "LOW_CONFIDENCE"),
    ("Duplicate row", "DUPLICATE_ROW"),
    ("Possible duplicate award", "POSSIBLE_DUPLICATE_AWARD"),
    ("Unmatched event", "UNMATCHED_EVENT"),
    ("Event mismatch", "EVENT_MISMATCH"),
    ("Event partially matched", "PARTIAL_EVENT_MATCH"),
    ("Club mismatch", "CLUB_MISMATCH"),
)


# Which issues the Dean may confirm over (an explicit, reasoned, audited override) and which must be resolved first,
# because confirming over them could create an invalid or wrong official award. Every code is classified here; a code
# missing from both sets is treated as blocking (services/ocr.confirm), so a new issue is never silently overridable.
#   NOT_MATCHED_YET            the ID is registered now: re-check the list, or select the student
#   MISSING_USN, INVALID_USN, UNKNOWN_USN, UNMATCHED_LOW_CONFIDENCE  no student is matched: select the student (Edit)
#   CONFLICTING_IDS            the USN and the admission number belong to two different students: select the right one
#   MISSING_POINTS, INVALID_POINTS                                    no valid points value: correct it (Edit)
#   DUPLICATE_ROW              the same student appears again in this batch: dismiss or correct the other row
#   POSSIBLE_DUPLICATE_AWARD   the student already has an ACTIVE award for the event: a correction, not a bulk award
#   OTHER                      a message the validator did not write: re-validation replaces it; never overridden
OVERRIDABLE_ISSUES = frozenset({
    "NAME_MISMATCH", "MISSING_NAME", "LOW_CONFIDENCE", "SELECTED_STUDENT_DIFFERS", "STUDENT_NOT_ACTIVE",
    "UNEXPECTED_STRUCTURE",
    # legacy per-row event text (batches processed before batch-level warnings); gated by the event acknowledgment
    "UNMATCHED_EVENT", "EVENT_MISMATCH", "CLUB_MISMATCH", "PARTIAL_EVENT_MATCH",
})
BLOCKING_ISSUES = frozenset({
    "CONFLICTING_IDS", "MISSING_USN", "INVALID_USN", "UNKNOWN_USN", "UNMATCHED_LOW_CONFIDENCE", "NOT_MATCHED_YET",
    "MISSING_POINTS", "INVALID_POINTS",
    "DUPLICATE_ROW", "POSSIBLE_DUPLICATE_AWARD", "OTHER",
})
# The blocking issues split by what the Dean has to do: identify the student (Edit -> select the student, or dismiss)
# or correct the record's data (points, duplicates, existing awards). Used to group records in the bulk preview.
IDENTITY_ISSUES = frozenset({"CONFLICTING_IDS", "MISSING_USN", "INVALID_USN", "UNKNOWN_USN", "UNMATCHED_LOW_CONFIDENCE",
                             "NOT_MATCHED_YET"})
MIN_OVERRIDE_CHARS, MIN_OVERRIDE_WORDS = 10, 3


def confirm_mode(status: str, codes: list[str]) -> tuple[str, list[str]]:
    """("NORMAL" | "OVERRIDE" | "BLOCKED" | "DECIDED", blocking codes) for one record."""
    if status not in OPEN:
        return "DECIDED", []
    blocking = [c for c in codes if c not in OVERRIDABLE_ISSUES]
    if blocking:
        return "BLOCKED", blocking
    return ("OVERRIDE" if codes else "NORMAL"), []


def override_reason_problem(reason: str | None) -> str | None:
    text = " ".join((reason or "").split())
    if len(text) < MIN_OVERRIDE_CHARS or len(set(_words(text))) < MIN_OVERRIDE_WORDS:
        return (f"Give a reason for the override of at least {MIN_OVERRIDE_CHARS} characters and "
                f"{MIN_OVERRIDE_WORDS} different words, saying why the record is correct despite its warnings")
    return None


# Reasons a record needs attention, as the Dean's review groups them. Every issue code belongs to exactly one group;
# codes not listed are OTHER. A record counts once per group however many of the group's codes it has.
REASON_GROUPS = (
    ("NOT_REGISTERED", ("UNKNOWN_USN",)),
    ("NOT_MATCHED_YET", ("NOT_MATCHED_YET",)),
    ("INVALID_USN", ("INVALID_USN",)),
    ("MISSING_USN", ("MISSING_USN",)),
    ("LOW_CONFIDENCE", ("LOW_CONFIDENCE", "UNMATCHED_LOW_CONFIDENCE")),
    ("NAME_MISMATCH", ("NAME_MISMATCH",)),
    ("INVALID_POINTS", ("INVALID_POINTS",)),
    ("MISSING_POINTS", ("MISSING_POINTS",)),
    ("DUPLICATE", ("DUPLICATE_ROW",)),
    ("OTHER", ()),
)
_GROUP_OF = {code: group for group, codes in REASON_GROUPS for code in codes}


def reason_groups(codes: list[str]) -> list[str]:
    found = {_GROUP_OF.get(c, "OTHER") for c in codes}
    return [g for g, _ in REASON_GROUPS if g in found]


def issue_details(message: str | None) -> list[dict]:
    """Each problem of a record with its own sentence: [{"code", "message"}], in the order found. A fragment that starts
    with no known prefix continues the previous sentence (it is joined back on); a first fragment that matches nothing
    is OTHER."""
    out: list[dict] = []
    for i, fragment in enumerate((message or "").split("; ")):
        code = next((c for prefix, c in ISSUE_PREFIXES if fragment.startswith(prefix)), None)
        if code is None:
            if out:
                out[-1]["message"] += "; " + fragment
                continue
            if i == 0 and fragment:
                code = "OTHER"
        if code:
            out.append({"code": code, "message": fragment})
    return out


def issue_codes(message: str | None) -> list[str]:
    codes = []
    for d in issue_details(message):
        if d["code"] not in codes:
            codes.append(d["code"])
    return codes


# --- values -----------------------------------------------------------------------------------------------------

def normalize_usn(raw: str | None) -> str | None:
    """Trim and upper-case only. Characters OCR may have misread are left exactly as read."""
    return normalize_id(raw)


def _words(text: str | None) -> list[str]:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().casefold()
    return re.sub(r"[^a-z0-9]+", " ", plain).split()


def names_match(read: str | None, actual: str) -> bool:
    return bool(read) and sorted(_words(read)) == sorted(_words(actual))


def parse_points(raw: str | None) -> tuple[Decimal | None, str | None]:
    """(points, problem). Points must be a plain non-negative number with at most 2 decimals that fits NUMERIC(6,2)."""
    text = (raw or "").strip()
    if not text:
        return None, "Missing points"
    if text.startswith("-"):
        return None, f"Invalid points: OCR read '{text}'; points cannot be negative"
    if not _POINTS.fullmatch(text):
        return None, f"Invalid points: OCR read '{text}', which is not a number"
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None, f"Invalid points: OCR read '{text}', which is not a number"
    if value != value.quantize(Decimal("0.01")) or value > MAX_POINTS:
        return None, f"Invalid points: OCR read '{text}' (at most 9999.99, with up to 2 decimals)"
    return value.quantize(Decimal("0.01")), None


def confident(confidence) -> bool:
    return confidence is not None and Decimal(str(confidence)) >= LOW_CONFIDENCE


def auto_match(db: Session, raw_usn: str | None, confidence, alt_id: str | None = None) -> str | None:
    """The student a freshly extracted row belongs to, or None. Only an exact, well-formed, confidently read ID of a
    registered student is matched, by USN or admission number. With two IDs on the row, one registered ID is enough;
    if they belong to two different students, nothing is matched and the Dean decides."""
    if not confident(confidence):
        return None
    ids = [i for i in map(normalize_id, (raw_usn, alt_id)) if usn_format_ok(i)]
    students = {s.usn for s in find_students(db, ids).values()}
    return students.pop() if len(students) == 1 else None


def row_ids(r: OcrRecord) -> list[str]:
    """The IDs OCR read on the row, normalised: the USN column first, then a second ID if there was one."""
    ids = map(normalize_id, (r.extracted_usn, (r.raw_extraction or {}).get("alt_id")))
    return list(dict.fromkeys(i for i in ids if i))


# --- event and club (batch level) -------------------------------------------------------------------------------
#
# The event a signed list belongs to is DOCUMENT.event_id, chosen by the Dean at upload; it is the only event a batch
# can ever award. The Dean may instead give only a manually entered event name (association "MANUAL"), and may
# associate a club (an existing club, a manually entered name, or none). The association is stored in
# ocr_batch.extracted_metadata["association"] (no schema change) and is a reference for review: it never creates an
# EVENT or CLUB, and a list with no event tag can still never be confirmed or committed.
#
# Statuses (report["event"]["match"] / report["club"]["match"]):
#   MATCHED       the associated name appears in the document text
#   PARTIAL       a related name appears (edition/year differs, abbreviation, part of the name ...): Dean review
#   MISMATCH      the document names a different event/club (registered or not)
#   NOT_DETECTED  the associated name is not in the text and the text names nothing else
#   UNRESOLVED    (club) nothing was associated, but the document names possible clubs: Dean review
# event_status / club_status keep their earlier meaning for the existing review gates; event_status is NO_EVENT_TAG
# whenever the document has no event tag, whatever the manual name matched.

REPORT_VERSION = 2


def _annotate(candidates: list[dict], records: list, ident, label) -> None:
    """Add the registered records each candidate resembles: registered_matches (best first) and ambiguous (more than
    one record at the best level). A suggestion only: nothing is selected."""
    for c in candidates:
        matches = []
        for record in records:
            cmp = compare(c["text"], label(record))
            if cmp:
                matches.append({**ident(record), "level": cmp[0], "reason": cmp[1]})
        matches.sort(key=lambda m: m["level"] != "EXACT")
        c["registered_matches"] = matches[:5]
        c["ambiguous"] = len([m for m in matches if m["level"] == (matches[0]["level"] if matches else None)]) > 1


def _quoted(names: list[str]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _best(name: str, candidates: list[dict]) -> tuple[str, str] | None:
    hits = [cmp for c in candidates if (cmp := compare(name, c["text"]))]
    return min(hits, key=lambda h: h[0] != "EXACT") if hits else None


def _event_ident(e: Event) -> dict:
    return {"event_id": e.event_id, "event_name": e.event_name, "academic_year": e.academic_year}


def _club_ident(c: Club) -> dict:
    return {"club_id": c.club_id, "club_name": c.club_name}


def check_event(db: Session, event: Event | None, title_text: str, title_lines: list[str] | None = None,
                association: dict | None = None) -> tuple[dict, list[dict]]:
    """Compare the event/club associated with a signed list with what its text names. Returns (report for
    extracted_metadata["event_check"], batch-level warnings). The warnings describe the DOCUMENT, not any one
    participant, so they are never copied onto OCR records (see batch_warnings). Never creates or selects anything."""
    lines = list(title_lines) if title_lines else ([title_text] if title_text else [])
    text_key = name_key(" ".join(lines))
    found = extract_candidates(lines)
    all_events = list(db.scalars(select(Event).order_by(Event.event_id)))
    all_clubs = list(db.scalars(select(Club).order_by(Club.club_id)))
    _annotate(found["events"], all_events, _event_ident, lambda e: e.event_name)
    _annotate(found["clubs"], all_clubs, _club_ident, lambda c: c.club_name)
    named_events = [{**_event_ident(e), "level": h[0], "reason": h[1], "mentions": h[2]}
                    for e in all_events if (h := appears_in(text_key, e.event_name))]
    named_clubs = [{**_club_ident(c), "level": h[0], "reason": h[1], "mentions": h[2]}
                   for c in all_clubs if (h := appears_in(text_key, c.club_name))]
    exact_events = [e for e in named_events if e["level"] == "EXACT"]
    exact_clubs = [c for c in named_clubs if c["level"] == "EXACT"]
    assoc = association or {}
    warnings: list[dict] = []
    report = {"version": REPORT_VERSION, "detected_text": title_text,
              "document_event_id": event.event_id if event else None,
              "suggested_events": [{k: e[k] for k in ("event_id", "event_name", "academic_year")} for e in exact_events],
              "suggested_clubs": [{k: c[k] for k in ("club_id", "club_name")} for c in exact_clubs]}

    # --- event ---
    if event is not None:
        mode, name = "EXISTING", event.event_name
    elif assoc.get("event_mode") == "MANUAL" and assoc.get("manual_event_name"):
        mode, name = "MANUAL", assoc["manual_event_name"]
    else:
        mode, name = "NONE", None
    cands = found["events"]
    other_names = [e for e in exact_events if not event or e["event_id"] != event.event_id]
    unregistered = [c["text"] for c in cands if not c["registered_matches"]]

    if name is None:
        match, why = "NOT_APPLICABLE", "No event was associated with this signed list."
    elif (hit := appears_in(text_key, name)) and hit[0] == "EXACT":
        match, why = "MATCHED", hit[1]
    elif other_names:
        match = "MISMATCH"
        why = f"'{name}' was not found; the document names the registered event(s) " + \
              ", ".join(f"'{e['event_name']}' ({e['academic_year']}, id {e['event_id']})" for e in other_names)
    elif hit or (best := _best(name, cands)):
        match, why = "PARTIAL", (hit[1] if hit else f"the document names a similar event: {best[1]}")
    elif cands:
        match = "MISMATCH"
        why = f"'{name}' was not found; the document appears to name {_quoted([c['text'] for c in cands[:3]])}" + \
              (" (not a registered event)" if unregistered and len(cands) == 1 else "")
    else:
        match, why = "NOT_DETECTED", f"'{name}' was not found in the document text, and no other event name was detected"

    similar = []
    if mode == "MANUAL":
        similar = [{**_event_ident(e), "level": cmp[0], "reason": cmp[1]}
                   for e in all_events if (cmp := compare(name, e.event_name))]
    report["event"] = {"mode": mode, "name": name, "event_id": event.event_id if event else None, "match": match,
                       "explanation": why, "requires_review": match != "MATCHED", "candidates": cands,
                       "registered_named": named_events, "similar_registered": similar}

    if event is None:
        report["event_status"] = "NO_EVENT_TAG"
        # Not acknowledgeable: nothing can be confirmed or committed for an untagged list, whatever the Dean says.
        if mode == "MANUAL":
            msg = (f"Unmatched event: the signed list is not tagged to an event record (only the manually entered "
                   f"name '{name}' was given), so its rows cannot be confirmed or awarded")
            if similar:
                msg += "; similar registered event(s): " + _quoted([e["event_name"] for e in similar[:3]])
        else:
            names = ", ".join(f"'{e['event_name']}' ({e['academic_year']}, id {e['event_id']})" for e in exact_events)
            msg = "Unmatched event: the signed list is not tagged to an event, so its rows cannot be awarded" + \
                  (f"; the document text names {names}" if exact_events
                   else "; no known event name was found in the document text")
        warnings.append(_warning("UNMATCHED_EVENT", msg, acknowledgeable=False))
    else:
        report["event_status"] = match
        if match == "MISMATCH" and other_names:
            warnings.append(_warning("EVENT_MISMATCH", f"Event mismatch: the document is tagged to '{name}', but its "
                                     "text names " + ", ".join(f"'{e['event_name']}' ({e['academic_year']}, id "
                                                               f"{e['event_id']})" for e in other_names)))
        elif match == "MISMATCH":
            warnings.append(_warning("EVENT_MISMATCH", f"Event mismatch: the document is tagged to '{name}', but its "
                                     f"text appears to name {_quoted([c['text'] for c in cands[:3]])}"
                                     + (" (not a registered event)" if len(unregistered) == len(cands[:3]) else "")))
        elif match == "PARTIAL":
            warnings.append(_warning("PARTIAL_EVENT_MATCH", f"Event partially matched: {why}; confirm the list "
                                     f"belongs to '{name}'"))
        elif match == "NOT_DETECTED":
            warnings.append(_warning("UNMATCHED_EVENT", f"Unmatched event: '{name}' was not found in the document "
                                     f"text; confirm the list belongs to this event"))

    # --- club ---
    club_record = None
    if event is not None and event.club_id is not None:
        club_mode, club_record = "EVENT", db.get(Club, event.club_id)
    elif assoc.get("club_mode") == "EXISTING" and assoc.get("club_id") is not None:
        club_mode, club_record = "EXISTING", db.get(Club, assoc["club_id"])
    elif assoc.get("club_mode") == "MANUAL" and assoc.get("manual_club_name"):
        club_mode = "MANUAL"
    elif event is not None:
        club_mode = "NON_CLUB_EVENT"
    else:
        club_mode = "UNSPECIFIED"
    club_name = club_record.club_name if club_record else (assoc.get("manual_club_name") if club_mode == "MANUAL"
                                                            else None)
    ccands = found["clubs"]
    strong = [c for c in ccands if strong_club(c)]
    other_clubs = [c for c in exact_clubs if not club_record or c["club_id"] != club_record.club_id]
    if club_name:
        other_clubs = [c for c in other_clubs if compare(club_name, c["club_name"]) is None]
    against = [c["club_name"] for c in other_clubs] or [c["text"] for c in strong if not c["registered_matches"]]

    if club_name:
        if (hit := appears_in(text_key, club_name)) and hit[0] == "EXACT":
            cmatch, cwhy = "MATCHED", hit[1]
        elif other_clubs:
            cmatch, cwhy = "MISMATCH", f"'{club_name}' was not found; the document names {_quoted(against)}"
        elif hit or (best := _best(club_name, ccands)):
            cmatch, cwhy = "PARTIAL", (hit[1] if hit else f"the document names a similar club: {best[1]}")
        elif strong:
            cmatch, cwhy = "MISMATCH", (f"'{club_name}' was not found; the document appears to be from "
                                        f"{_quoted([c['text'] for c in strong[:2]])}")
        else:
            cmatch, cwhy = "NOT_DETECTED", f"'{club_name}' was not found in the document text"
    elif club_mode == "NON_CLUB_EVENT" and (other_clubs or strong):
        cmatch = "MISMATCH"
        cwhy = f"'{name}' is a non-club event, but the document names {_quoted(against or [c['text'] for c in strong])}"
    elif other_clubs or ccands:
        cmatch = "UNRESOLVED" if club_mode == "UNSPECIFIED" else "NOT_DETECTED"
        cwhy = ("No club was associated; the document names possible clubs listed below. They are suggestions only."
                if cmatch == "UNRESOLVED" else "This is a non-club event; no club is clearly named as the organiser.")
    else:
        cmatch, cwhy = "NOT_DETECTED", "No club name was detected in the document text."
    report["club"] = {"mode": club_mode, "name": club_name, "club_id": club_record.club_id if club_record else None,
                      "match": cmatch, "explanation": cwhy, "requires_review": cmatch not in ("MATCHED",),
                      "candidates": ccands, "registered_named": named_clubs, "excluded": found["excluded"]}
    report["club_status"] = cmatch
    if event is not None and cmatch == "MISMATCH":
        detail = _quoted(against) + ("" if other_clubs else " (not a registered club)")
        if club_mode == "EVENT":
            msg = f"Club mismatch: '{event.event_name}' is a {club_name} event, but the document names {detail}"
        elif club_mode == "NON_CLUB_EVENT":
            msg = f"Club mismatch: '{event.event_name}' is a non-club event, but the document names {detail}"
        else:
            msg = f"Club mismatch: you associated '{club_name}' with this list, but the document names {detail}"
        warnings.append(_warning("CLUB_MISMATCH", msg))
    return report, warnings


def _warning(code: str, message: str, acknowledgeable: bool = True) -> dict:
    return {"code": code, "message": message, "acknowledgeable": acknowledgeable}


# --- batch-level warnings and their acknowledgment --------------------------------------------------------------
#
# A problem with the DOCUMENT (its title does not name the tagged event, or names another club) is one fact about
# the batch, so it is stored once, in ocr_batch.extracted_metadata["batch_warnings"], and shown once. It is never
# written into the validation_message of the participant rows: a row is VALID or EXCEPTION only for its own problems.
# The Dean must acknowledge such a warning, with a reason, before any record is confirmed or the batch is committed;
# the acknowledgment is stored in extracted_metadata["event_acknowledgment"] (and audited). It is a gate on moving
# forward, never a validation result: it changes no record's status and bypasses no per-record check.

MIN_REASON_CHARS, MIN_REASON_WORDS = 15, 3


def reason_problem(reason: str | None) -> str | None:
    """Why an acknowledgment reason is not meaningful, or None. A sentence of at least 3 different words."""
    text = " ".join((reason or "").split())
    words = {w for w in _words(text)}
    if len(text) < MIN_REASON_CHARS or len(words) < MIN_REASON_WORDS:
        return (f"Give a reason of at least {MIN_REASON_CHARS} characters and {MIN_REASON_WORDS} different words, "
                f"saying why this signed list belongs to the tagged event")
    return None


def batch_warnings(meta: dict | None) -> list[dict]:
    """The batch-level warnings: [{code, message, acknowledgeable}]. Batches processed before warnings were stored
    separately only have the old list of sentences (metadata.batch_problems); those are converted here."""
    meta = meta or {}
    if "batch_warnings" in meta:
        return list(meta["batch_warnings"])
    untagged = (meta.get("event_check") or {}).get("event_status") == "NO_EVENT_TAG"
    out = []
    for problem in meta.get("batch_problems", []):
        code = (issue_codes(problem) or ["OTHER"])[0]
        out.append(_warning(code, problem, acknowledgeable=not (untagged and code == "UNMATCHED_EVENT")))
    return out


def unacknowledged_warnings(meta: dict | None, event_id: int | None) -> list[dict]:
    """The acknowledgeable warnings that the Dean has not (validly) acknowledged yet. An acknowledgment counts only
    for the event it was given for, and only for the warning kinds it named."""
    needed = [w for w in batch_warnings(meta) if w.get("acknowledgeable")]
    ack = (meta or {}).get("event_acknowledgment")
    if needed and ack and ack.get("event_id") == event_id \
            and {w["code"] for w in needed} <= set(ack.get("warning_codes", [])):
        return []
    return needed


# --- records ----------------------------------------------------------------------------------------------------

def _label(r: OcrRecord) -> str:
    return f"page {r.page_number} row {r.row_number}" if r.row_number is not None else f"page {r.page_number}"


def validate_records(db: Session, records: list[OcrRecord], event: Event | None) -> list[dict]:
    """Recompute validation_status/validation_message of every VALID/EXCEPTION record of one batch, using the
    values as they are now (including Dean corrections). CONFIRMED and DISMISSED records are left alone, but
    CONFIRMED ones still count for duplicate detection. Returns the records whose status changed. Only a record's
    own problems count: batch-level warnings (batch_warnings) never make a record an exception."""
    live = [r for r in records if r.validation_status != ValidationStatus.DISMISSED]

    # Every ID of the batch -> its student, by USN or admission number.
    students = find_students(db, [i for r in live for i in (r.matched_student_usn, *filter(usn_format_ok, row_ids(r)))])

    def key(r: OcrRecord) -> str | None:
        """Who the row is about: the same person listed once by USN and once by admission number is one key."""
        if r.matched_student_usn:
            return r.matched_student_usn
        ids = row_ids(r)
        known = {students[i].usn for i in ids if i in students}
        return known.pop() if len(known) == 1 else (ids[0] if ids and not known else None)

    groups = defaultdict(list)
    for r in live:
        if key(r):
            groups[key(r)].append(r)

    lookup = {s.usn for s in students.values()}
    awarded = set()
    if event is not None and lookup:
        awarded = set(db.scalars(select(PointLedger.usn).where(PointLedger.event_id == event.event_id,
                                                               PointLedger.status == LedgerStatus.ACTIVE,
                                                               PointLedger.usn.in_(lookup))))
    changes = []
    for r in records:
        if r.validation_status not in OPEN:
            continue
        problems = record_problems(r, students, awarded, event, groups.get(key(r), []))
        old = r.validation_status
        r.validation_status = ValidationStatus.EXCEPTION if problems else ValidationStatus.VALID
        r.validation_message = "; ".join(problems) or None
        if old != r.validation_status:
            changes.append({"ocr_record_id": r.ocr_record_id, "old": old, "new": r.validation_status})
    return changes


def record_problems(r: OcrRecord, students: dict, awarded: set, event: Event | None,
                    same_key: list[OcrRecord]) -> list[str]:
    raw = r.raw_extraction or {}
    problems = []
    if raw.get("structure_issue"):
        problems.append(f"Unexpected row structure: {raw['structure_issue']}")

    ids, matched, added = row_ids(r), r.matched_student_usn, bool(raw.get("added_by"))
    usn = ids[0] if ids else None
    known = {i: students[i] for i in ids if usn_format_ok(i) and i in students}
    if added:                       # the Dean typed this row in: there is no ID or name that OCR read
        pass
    elif matched is not None:
        others = [i for i, s in known.items() if s.usn != matched]
        if not any(s.usn == matched for s in known.values()):
            # the Dean picked someone other than what OCR read: keep that visible
            problems.append(f"Selected student {matched} differs from the USN OCR read ('{r.extracted_usn or ''}')")
        elif others:
            problems.append(f"Selected student {matched} matches one ID on the row, but {others[0]} belongs to "
                            f"another student")
    elif len({s.usn for s in known.values()}) > 1:
        problems.append(f"Conflicting IDs: {' and '.join(known)} belong to two different students; select the right one")
    elif usn is None:
        problems.append("Missing USN; select the student if you can identify them")
    elif known:
        read = next(iter(known))
        if confident(r.confidence_score):
            problems.append(f"Not matched yet: {read} belongs to a registered student, but no student is selected; "
                            f"re-check the list or select the student")
        else:
            problems.append(f"USN {read} belongs to a registered student but was not matched automatically because "
                            f"the OCR confidence is low; select the student to confirm")
    elif not any(map(usn_format_ok, ids)):
        problems.append(f"Invalid USN format: OCR read '{r.extracted_usn}' (expected a USN like {examples()}); "
                        f"select the student if you can identify them")
    else:
        unknown = " and ".join(i for i in ids if usn_format_ok(i))
        problems.append(f"Unknown USN: {unknown} is not a registered student")

    student = students.get(matched) if matched else None
    if added:
        pass
    elif not (r.extracted_name or "").strip():
        problems.append("Missing name")
    elif student is not None and not names_match(r.extracted_name, student.name):
        problems.append(f"Name mismatch: the list says '{r.extracted_name}', the student record says "
                        f"'{student.name}'")
    # A warning, not a block: awards follow the same eligibility as an individual Dean approval, which does not
    # depend on student_status (only submitting a new request does). The Dean must confirm such a row explicitly.
    if student is not None and student.student_status != StudentStatus.ACTIVE:
        problems.append(f"Student status: {matched} is {student.student_status}, not ACTIVE; confirm only if the "
                        f"signed list really awards this student")

    if r.extracted_points is None:
        raw_points = (raw.get("points") or "").strip()
        problems.append(parse_points(raw_points)[1] if raw_points else "Missing points")

    if r.confidence_score is not None and not confident(r.confidence_score):
        # rounded down: 0.8954 must not be shown as "0.90, below 0.90"
        shown = Decimal(str(r.confidence_score)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        problems.append(f"Low OCR confidence ({shown:.2f}, below {LOW_CONFIDENCE:.2f})")

    if len(same_key) > 1:
        others = ", ".join(_label(o) for o in same_key if o is not r)
        problems.append(f"Duplicate row: {matched or usn} also appears at {others} in this batch")

    if matched is not None and matched in awarded:
        problems.append(f"Possible duplicate award: {matched} already has an ACTIVE award for "
                        f"'{event.event_name}'; a bulk commit never replaces an existing award")
    return problems
