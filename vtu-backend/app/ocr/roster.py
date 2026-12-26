"""Reference-roster evaluation: how well OCR rows identify the students of one admission year.

An EVALUATION aid, kept apart from official data on purpose:
  * The roster is a CSV file (usn, name, program_id, admission_year) read into memory. It is never written to the
    database: not to `student` (whose department codes are not PROGRAM IDs, and which needs email, entry type and
    status that the roster does not have), not to OCR records, not to the ledger.
  * Matching only reports. It never changes what OCR read, never selects a student on an OCR record, never confirms,
    dismisses or commits anything. The official review (app/ocr/validation.py, app/services/ocr.py) is unchanged.
  * PROGRAM ID is the department, exactly as the roster gives it. It is never derived from the USN, and the list of
    departments is whatever the roster contains.

Nothing here logs student data. Problems found in the roster are reported by line number and kind, without names.

PROPOSED EVALUATION RULES (implementation decisions for this evaluation, not source requirements; they do not change
the official USN validation in app/ocr/validation.py):
  Safe USN normalisation   on top of the official trim + upper-case: drop quotes and punctuation around the USN and
                           the separators '-', '_' and '.' inside it. Each rule used is reported per row.
  OCR confusions           a USN not in the roster that becomes a roster USN by swapping up to two characters OCR
                           commonly confuses (letter <-> digit only: O/D/Q/U-0, I/L/T/J/|-1, Z-2, A-4, S-5, G-6,
                           T-7, B-8). Every such roster USN is a candidate; none is ever chosen automatically.
  Name check               case, accents, punctuation and word order are ignored (as in the official check), and a
                           name that differs only in its spaces ("KUMAR A N" / "KUMARAN") is reported as a spacing
                           difference, not a mismatch. Name similarity ranks candidates for the reviewer; it never
                           establishes identity.
  Student ID formats       the official USN format (1RV + yy + 2 letters + 3 digits, app/ocr/validation.py) and the
                           newer RVCE ID format seen on real lists (RVCE + yy + 3 letters + 3 digits, e.g. given to the
                           2025 intake). Both carry the admission year yy, and either identifies a roster student when the
                           roster has the optional admission_number column. An ID of another year is OTHER_COHORT, an
                           unlisted one of the roster year UNKNOWN_USN.
  Usable USN               after safe normalisation, the text is a student ID in one of those two formats.
  Name check (partial)     when all the words of one name appear in the other (a surname or a middle name missing, or
                           an extra one) the result is PARTIAL: still a NAME_MISMATCH to review, but told apart from a
                           name that has nothing in common.
  Roster match rate        exact + normalised matches / rows whose usable USN has the selected year (rows that could
                           be checked against this roster). Other cohorts, missing and invalid USNs are excluded.
"""
from __future__ import annotations

import csv
import difflib
import io
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from app.ocr.usn_policy import RVCE_ID, known_format, usn_format_ok
from app.ocr.validation import normalize_usn

REQUIRED_COLUMNS = ("usn", "name", "program_id", "admission_year")

# Primary categories (one per row)
EXACT, NORMALIZED, POSSIBLE_OCR_ERROR = "EXACT", "NORMALIZED", "POSSIBLE_OCR_ERROR"
UNKNOWN_USN, MISSING_USN, INVALID_USN, OTHER_COHORT = "UNKNOWN_USN", "MISSING_USN", "INVALID_USN", "OTHER_COHORT"
CATEGORIES = (EXACT, NORMALIZED, POSSIBLE_OCR_ERROR, UNKNOWN_USN, MISSING_USN, INVALID_USN, OTHER_COHORT)
MATCHED = (EXACT, NORMALIZED)
# Flags (any number per row)
DUPLICATE, NAME_MISMATCH, NAME_MISSING, DEPARTMENT_MISMATCH = ("DUPLICATE", "NAME_MISMATCH", "NAME_MISSING",
                                                               "DEPARTMENT_MISMATCH")
FLAGS = (DUPLICATE, NAME_MISMATCH, NAME_MISSING, DEPARTMENT_MISMATCH)
REVIEW_CATEGORIES = (POSSIBLE_OCR_ERROR, UNKNOWN_USN, MISSING_USN, INVALID_USN)

MAX_CONFUSIONS = 2
_CONFUSABLE = {"0": "ODQU", "1": "ILTJ|", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
CONFUSABLE_PAIRS = frozenset({(d, c) for d, cs in _CONFUSABLE.items() for c in cs}
                             | {(c, d) for d, cs in _CONFUSABLE.items() for c in cs})
_EDGE_PUNCTUATION = "'\"`‘’“”.,;:-_|()[]{}<>*"
_INNER_SEPARATORS = re.compile(r"[-_.]")


def id_year(usn: str | None) -> tuple[str | None, int | None]:
    """(format, admission year) of a student ID in an approved or proposed format (app/ocr/usn_policy.py):
    ("OFFICIAL" | "RVCE", 2000 + yy), or (None, None)."""
    fmt = known_format(usn)
    if fmt is None:
        return None, None
    return ("RVCE" if fmt is RVCE_ID else "OFFICIAL"), fmt.admission_year(usn)


class RosterError(Exception):
    """The roster file cannot be used at all (unreadable, or required columns missing)."""


# --- loading --------------------------------------------------------------------------------------------------------

@dataclass
class RosterEntry:
    usn: str
    name: str
    program_id: str
    admission_year: int
    source_lines: list[int]                  # CSV line numbers (header = line 1) this student was read from
    original: dict[str, str]                 # the first source row's values exactly as written
    admission_number: str | None = None      # from the optional admission_number column


@dataclass
class RosterProblem:
    line: int                                # CSV line number; no names or USNs are kept here
    code: str                                # MISSING_USN, INVALID_USN_PREFIX, MISSING_NAME, ... CONFLICTING_DUPLICATE
    column: str | None = None


@dataclass
class Roster:
    admission_year: int
    students: dict[str, RosterEntry]
    problems: list[RosterProblem]
    stats: dict
    by_admission_number: dict[str, str] = field(default_factory=dict)     # admission number -> key in `students`

    def find(self, student_id: str) -> RosterEntry | None:
        """The student with this USN or admission number."""
        return self.students.get(student_id) or self.students.get(self.by_admission_number.get(student_id, ""))

    def departments(self) -> dict[str, int]:
        return dict(sorted(Counter(s.program_id for s in self.students.values()).items()))


def clean(value: str | None) -> str:
    """Whitespace normalisation: non-breaking and other Unicode spaces become spaces, runs collapse, ends trimmed."""
    text = unicodedata.normalize("NFC", value or "")
    return " ".join(text.replace(" ", " ").split())


def load_roster(source: str | Path | io.TextIOBase, admission_year: int = 2024) -> Roster:
    """Read and validate a roster CSV. USN is the identity key. Rows that repeat a student with the same name and
    PROGRAM ID are consolidated (all their line numbers kept); a USN whose rows disagree on name or PROGRAM ID is a
    conflict, and that student is left out entirely rather than picking one of the rows."""
    if isinstance(source, (str, Path)):
        try:
            with open(source, newline="", encoding="utf-8-sig") as f:
                return _load(f, admission_year)
        except OSError as exc:
            raise RosterError(f"The roster file cannot be read ({type(exc).__name__}).") from exc
    return _load(source, admission_year)


def _load(f, admission_year: int) -> Roster:
    reader = csv.DictReader(f)
    header = [clean(h).lstrip("\ufeff").lower() for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise RosterError(f"The roster is missing required column(s): {', '.join(missing)}.")
    reader.fieldnames = header
    problems: list[RosterProblem] = []
    rows_by_usn: dict[str, list[tuple[int, dict, dict]]] = defaultdict(list)
    total = 0
    for line, raw in enumerate(reader, start=2):
        total += 1
        original = {c: raw.get(c) or "" for c in REQUIRED_COLUMNS}
        usn = clean(original["usn"]).replace(" ", "").upper()
        values = {"usn": usn, "name": clean(original["name"]), "program_id": clean(original["program_id"]),
                  "admission_year": clean(original["admission_year"]),
                  "admission_number": clean(raw.get("admission_number")).replace(" ", "").upper()}
        bad = []
        if not usn:
            bad.append(RosterProblem(line, "MISSING_USN", "usn"))
        elif id_year(usn)[1] != admission_year and not usn.startswith(f"1RV{admission_year % 100:02d}"):
            bad.append(RosterProblem(line, "INVALID_USN_PREFIX", "usn"))
        if not values["name"]:
            bad.append(RosterProblem(line, "MISSING_NAME", "name"))
        if not values["program_id"]:
            bad.append(RosterProblem(line, "MISSING_PROGRAM_ID", "program_id"))
        if values["admission_year"] != str(admission_year):
            bad.append(RosterProblem(line, "WRONG_ADMISSION_YEAR", "admission_year"))
        if bad:
            problems += bad
            continue
        rows_by_usn[usn].append((line, values, original))

    students: dict[str, RosterEntry] = {}
    duplicate_rows = conflicting = 0
    for usn, rows in rows_by_usn.items():
        identities = {(_name_key(v["name"]), v["program_id"].casefold()) for _, v, _ in rows}
        if len(identities) > 1:
            conflicting += 1
            problems += [RosterProblem(line, "CONFLICTING_DUPLICATE", None) for line, _, _ in rows]
            continue
        duplicate_rows += len(rows) - 1
        line, values, original = rows[0]
        students[usn] = RosterEntry(usn, values["name"], values["program_id"], admission_year,
                                    [ln for ln, _, _ in rows], original, values["admission_number"] or None)
    valid_rows = sum(len(r) for r in rows_by_usn.values())
    stats = {"total_rows": total, "valid_rows": valid_rows, "invalid_rows": total - valid_rows,
             "unique_usns": len(students), "duplicate_rows": duplicate_rows, "conflicting_usns": conflicting,
             "nonstandard_usn_format": sum(not usn_format_ok(u) for u in students),
             "departments": len({s.program_id for s in students.values()}),
             "problems_by_kind": dict(sorted(Counter(p.code for p in problems).items()))}
    problems.sort(key=lambda p: p.line)
    numbers = Counter(s.admission_number for s in students.values() if s.admission_number)
    return Roster(admission_year, students, problems, stats,
                  {s.admission_number: s.usn for s in students.values() if numbers.get(s.admission_number) == 1})


# --- names ------------------------------------------------------------------------------------------------------------

def _words(text: str | None) -> list[str]:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().casefold()
    return re.sub(r"[^a-z0-9]+", " ", plain).split()


def _name_key(text: str | None) -> str:
    return " ".join(_words(text))


def name_similarity(a: str | None, b: str | None) -> float:
    """0..1, on the names without case, punctuation or spaces. Informational only."""
    x, y = "".join(_words(a)), "".join(_words(b))
    return round(difflib.SequenceMatcher(None, x, y).ratio(), 3) if x and y else 0.0


def compare_names(read: str | None, roster: str) -> str:
    """MATCH, SPACING_ONLY (same letters, different spaces, e.g. initials run together), PARTIAL (the words of one
    name all appear in the other), MISMATCH or MISSING."""
    if not _words(read):
        return "MISSING"
    if sorted(_words(read)) == sorted(_words(roster)):
        return "MATCH"
    if _same_letters_in_some_word_order(read, roster):
        return "SPACING_ONLY"
    a, b = set(_words(read)), set(_words(roster))
    if a < b or b < a:
        return "PARTIAL"
    return "MISMATCH"


def _same_letters_in_some_word_order(read: str | None, roster: str) -> bool:
    """'A N DILIP KUMAR' vs 'DILIP KUMARAN': the read words, joined in roster word order after dropping spaces, give
    the roster letters. Checked by removing each read word from the spaceless roster name."""
    rest = "".join(_words(roster))
    for word in sorted(_words(read), key=len, reverse=True):
        if word not in rest:
            return False
        rest = rest.replace(word, "", 1)
    return rest == ""


# --- USNs -------------------------------------------------------------------------------------------------------------

def safe_normalize(raw: str | None) -> tuple[str | None, list[str]]:
    """(USN, rules applied). The official trim + upper-case first, then only the harmless rules listed in the module
    docstring. No character is ever replaced by another."""
    usn = normalize_usn(raw)
    if usn is None:
        return None, []
    rules = []
    stripped = usn.strip(_EDGE_PUNCTUATION)
    if stripped != usn:
        rules.append("SURROUNDING_PUNCTUATION")
    joined = _INNER_SEPARATORS.sub("", stripped)
    if joined != stripped:
        rules.append("INNER_SEPARATOR")
    return joined or None, rules


def confusion_candidates(usn: str, students: dict[str, RosterEntry]) -> list[tuple[str, list[dict]]]:
    """Roster USNs that differ from `usn` only in up to MAX_CONFUSIONS positions, each a known OCR confusion."""
    out = []
    for candidate in students:
        if len(candidate) != len(usn):
            continue
        diffs = [(i, a, b) for i, (a, b) in enumerate(zip(usn, candidate)) if a != b]
        if 0 < len(diffs) <= MAX_CONFUSIONS and all((a, b) in CONFUSABLE_PAIRS for _, a, b in diffs):
            out.append((candidate, [{"position": i + 1, "read": a, "roster": b} for i, a, b in diffs]))
    return out


_SKELETON = str.maketrans({"O": "0", "D": "0", "Q": "0", "U": "0", "I": "1", "L": "1", "T": "1", "J": "1", "|": "1", "7": "1",
                           "Z": "2", "A": "4", "S": "5", "G": "6", "B": "8"})


def suggest_students(ids: list[str], registered: dict[str, str]) -> dict[str, list[str]]:
    """{ID read: registered IDs it may be a misreading of}, for the Dean's review. `registered` holds every known ID.
    The same rule as confusion_candidates; grouping by "what confusable characters collapse to" keeps it fast."""
    index: dict[str, dict] = defaultdict(dict)
    for known in registered:
        index[known.translate(_SKELETON)][known] = None
    return {i: [c for c, _ in confusion_candidates(i, index.get(i.translate(_SKELETON), {}))] for i in ids}


# --- matching ---------------------------------------------------------------------------------------------------------

@dataclass
class OcrRow:
    """One participant row as OCR read it (from an OCR record or straight from the extractor)."""
    ref: int | str                           # ocr_record_id, or any id the caller uses
    page_number: int
    row_number: int | None
    extracted_usn: str | None
    extracted_name: str | None
    confidence: float | None = None


@dataclass
class RowMatch:
    ref: int | str
    page_number: int
    row_number: int | None
    extracted_usn: str | None                # exactly as read
    extracted_name: str | None               # exactly as read
    normalized_usn: str | None
    normalization: list[str]
    category: str
    flags: list[str] = field(default_factory=list)
    roster_usn: str | None = None
    roster_name: str | None = None
    roster_program_id: str | None = None
    name_check: str | None = None
    name_similarity: float | None = None
    candidates: list[dict] = field(default_factory=list)
    duplicate_of: list[int | str] = field(default_factory=list)
    admission_year_read: int | None = None
    id_format: str | None = None             # OFFICIAL or RVCE, when the text is a student ID
    needs_review: bool = False


def match_rows(rows: list[OcrRow], roster: Roster, program_id: str | None = None) -> list[RowMatch]:
    """Classify every row against the roster. `program_id`, when given, is the department the reviewer expects; a
    matched student of another PROGRAM ID is flagged DEPARTMENT_MISMATCH (events are not assumed to be single-
    department, so this is only checked when asked)."""
    out = []
    for r in rows:
        usn, rules = safe_normalize(r.extracted_usn)
        m = RowMatch(r.ref, r.page_number, r.row_number, r.extracted_usn, r.extracted_name, usn, rules, MISSING_USN)
        m.id_format, m.admission_year_read = id_year(usn)
        if usn is None or not re.search(r"[A-Z0-9]", usn):
            m.category, m.normalized_usn = MISSING_USN, None
        elif student := roster.find(usn):
            m.category = NORMALIZED if rules else EXACT
            _attach(m, student, program_id)
        elif candidates := confusion_candidates(usn, roster.students):
            m.category = POSSIBLE_OCR_ERROR
            m.candidates = sorted(({"usn": c, "name": roster.students[c].name,
                                    "program_id": roster.students[c].program_id, "differences": d,
                                    "name_similarity": name_similarity(r.extracted_name, roster.students[c].name)}
                                   for c, d in candidates), key=lambda c: (-c["name_similarity"], c["usn"]))
        elif m.id_format:
            m.category = UNKNOWN_USN if m.admission_year_read == roster.admission_year else OTHER_COHORT
        else:
            m.category = INVALID_USN
        out.append(m)

    groups: dict[str, list[RowMatch]] = defaultdict(list)
    for m in out:
        key = m.roster_usn or m.normalized_usn
        if key:
            groups[key].append(m)
    for same in groups.values():
        if len(same) > 1:
            for m in same:
                m.flags.append(DUPLICATE)
                m.duplicate_of = [o.ref for o in same if o is not m]
    for m in out:
        m.needs_review = m.category in REVIEW_CATEGORIES or any(f in m.flags for f in FLAGS)
    return out


def _attach(m: RowMatch, student: RosterEntry, program_id: str | None) -> None:
    m.roster_usn, m.roster_name, m.roster_program_id = student.usn, student.name, student.program_id
    m.name_check = compare_names(m.extracted_name, student.name)
    m.name_similarity = name_similarity(m.extracted_name, student.name)
    if m.name_check in ("MISMATCH", "PARTIAL"):
        m.flags.append(NAME_MISMATCH)
    elif m.name_check == "MISSING":
        m.flags.append(NAME_MISSING)
    if program_id is not None and student.program_id != program_id:
        m.flags.append(DEPARTMENT_MISMATCH)


def summarize(matches: list[RowMatch], roster: Roster, program_id: str | None = None) -> dict:
    """Counts only (no names or USNs): what the evaluation reports for one document."""
    cat = Counter(m.category for m in matches)
    flags = Counter(f for m in matches for f in m.flags)
    usable = [m for m in matches if m.id_format]
    eligible = [m for m in usable if m.admission_year_read == roster.admission_year]
    matched = [m for m in matches if m.category in MATCHED]
    depts_rows = Counter(m.roster_program_id for m in matched)
    depts_students = Counter(roster.students[u].program_id for u in {m.roster_usn for m in matched})
    pct = lambda a, b: round(100 * a / b, 1) if b else None
    return {
        "rows": len(matches),
        "rows_with_usable_usn": len(usable),
        "ocr_usn_extraction_coverage_pct": pct(len(usable), len(matches)),
        "categories": {c: cat.get(c, 0) for c in CATEGORIES},
        "flags": {f: flags.get(f, 0) for f in FLAGS},
        "name_spacing_only": sum(m.name_check == "SPACING_ONLY" for m in matches),
        "name_checks": dict(sorted(Counter(m.name_check for m in matches if m.name_check).items())),
        "id_formats": dict(sorted(Counter(m.id_format for m in usable).items())),
        "eligible_rows": len(eligible),
        "matched_rows": len(matched),
        "matched_students": len({m.roster_usn for m in matched}),
        "roster_match_rate_pct": pct(sum(m.category in MATCHED for m in eligible), len(eligible)),
        "needs_review": sum(m.needs_review for m in matches),
        "other_cohort_years": dict(sorted(Counter(m.admission_year_read for m in matches
                                                  if m.category == OTHER_COHORT).items())),
        "normalization_rules": dict(sorted(Counter(rule for m in matches if m.category in MATCHED
                                                   for rule in m.normalization).items())),
        "departments": [{"program_id": p, "rows": depts_rows[p], "students": depts_students[p],
                         "roster_students": n} for p, n in roster.departments().items() if depts_rows[p]],
        "program_id": program_id,
        "roster_students": roster.departments().get(program_id, 0) if program_id else len(roster.students),
    }


# --- the configured roster (Dean interface) ---------------------------------------------------------------------------

_cache: dict[tuple, Roster] = {}


def configured_roster() -> Roster | None:
    """The roster named by ROSTER_CSV_PATH (re-read when the file changes), or None when none is configured."""
    from app.config import settings
    if not settings.roster_csv_path:
        return None
    path = Path(settings.roster_csv_path)
    try:
        st = path.stat()
    except OSError as exc:
        raise RosterError("The configured roster file cannot be read.") from exc
    key = (str(path), st.st_mtime_ns, st.st_size, settings.roster_admission_year)
    if key not in _cache:
        _cache.clear()
        _cache[key] = load_roster(path, settings.roster_admission_year)
    return _cache[key]
