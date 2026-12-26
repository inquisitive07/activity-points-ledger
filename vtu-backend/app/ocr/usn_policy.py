"""USN syntax policy: the one place that decides which text is a well-formed USN.

USN syntax is only one question among several, and this module answers only that one:
  OCR text extraction       what the engine read (app/ocr/paddle.py, app/ocr/table.py; the parser's USN test is
                            deliberately wider than this policy and decides only what is a candidate)
  USN syntax                is the text a USN in an APPROVED format?            <- this module
  Registry matching         is there a `student` row with that USN?             (validation.auto_match)
  Student eligibility       is the student ACTIVE, does the name agree, ...?   (validation.record_problems)
  Award eligibility         did the Dean confirm the record and commit?         (services/ocr.py)

APPROVED formats are used by every validation path (auto_match, validate_records, record_problems), login and import.
PROPOSED formats (none today) would be ones seen on real signed lists but NOT approved: validation never accepts them;
only reports (the reference-roster evaluation) recognise them, to tell another cohort's ID from garbage. Approving one later means moving it from
PROPOSED to APPROVED here, after the project owner's decision; no other OCR code needs to change.

Approval state (implementation decisions, not source requirements):
  OFFICIAL_1RV  1RV + 2-digit admission year + 2-letter department + 3-digit serial (e.g. 1RV22CS001).
                The official VTU number. Used since the first OCR implementation.
  RVCE_ID       RVCE + 2-digit admission year + 3-letter programme + 3-digit serial (e.g. RVCE25BCS067).
                The college admission number, valid on its own until VTU issues the USN and alongside it
                afterwards (STUDENT.admission_number). Approved by the project owner 2026-12-26.
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class UsnFormat:
    name: str
    pattern: re.Pattern                      # full match on the trimmed, upper-cased text; group "yy" = admission year
    example: str

    def admission_year(self, usn: str) -> int | None:
        m = self.pattern.fullmatch(usn)
        return 2000 + int(m.group("yy")) if m else None


OFFICIAL_1RV = UsnFormat("OFFICIAL_1RV", re.compile(r"1RV(?P<yy>\d{2})[A-Z]{2}\d{3}"), "1RV22CS001")
RVCE_ID = UsnFormat("RVCE_ID", re.compile(r"RVCE(?P<yy>\d{2})[A-Z]{3}\d{3}"), "RVCE25BCS067")

APPROVED_FORMATS: tuple[UsnFormat, ...] = (OFFICIAL_1RV, RVCE_ID)
PROPOSED_FORMATS: tuple[UsnFormat, ...] = ()


def approved_format(usn: str | None) -> UsnFormat | None:
    """The approved format `usn` (already trimmed and upper-cased) is in, or None."""
    return next((f for f in APPROVED_FORMATS if usn and f.pattern.fullmatch(usn)), None)


def known_format(usn: str | None) -> UsnFormat | None:
    """Approved or proposed. For reports only: never use this to accept a USN."""
    return approved_format(usn) or next((f for f in PROPOSED_FORMATS if usn and f.pattern.fullmatch(usn)), None)


def usn_format_ok(usn: str | None) -> bool:
    return approved_format(usn) is not None


def examples() -> str:
    """For messages: 'a USN like 1RV22CS001' (all approved formats)."""
    return " or ".join(f.example for f in APPROVED_FORMATS)
