"""Rebuild participant rows from positioned text lines (the output of a text-recognition engine).

Expected layout of a signed point list: optional title lines (event, club), a header row naming the USN, NAME and
POINTS columns (and optionally a serial-number column such as "Sl No"), then one row per participant. Later pages
may repeat the header or continue without it.

The header gives the COLUMN ORDER, which differs between lists, for example
    USN | NAME | POINTS          (first layout the project handled)
    Sl No | Name | USN | Points  (the real RVCE signed lists)
so no column position is hard-coded. Every visual row (the lines that share one y-position) is then read in one of
two ways:

  geometry  The engine usually returns one text line per table cell. The x-positions of the columns are learned from
            the page's own clean rows (rows with exactly one cell per header column), so page-to-page drift of a scan
            does not matter, and each cell of any row is given to the nearest column. This keeps a USN cell that is
            not USN-shaped (a phone number, a name the engine put in the wrong cell) in the USN column instead of
            mixing it into the name, and tolerates a missing cell.
  tokens    When the row is one merged line, or the page has no clean rows to learn from, the row is split into
            tokens and each token's role is decided from its content and the header order: a USN-shaped token is the
            USN, the token at the points end that contains a digit is the points, a leading integer is the serial
            number, whatever is left is the name.

A visual row becomes a participant record only if it carries enough evidence (see `_is_participant`): a USN-like
value together with a name or points, or a serial number together with a name and numeric points. Everything else
(dates, signature numbers, letterhead, address lines, page numbers, fragments) is kept in `unparsed_lines` with the
reason, never turned into a record and never silently dropped.

Two student IDs. A list may identify students by VTU USN, by college admission number (a "SIN" or "Admission No"
column), or by both. With one ID column, whatever it is called, that column is the USN column. With two, or with two
IDs in one cell, the first is the row's `usn` and the other its `alt_id`; an empty or unusable USN cell leaves the
admission number as the row's `usn`. Which student they mean is decided by validation, never here.

Other columns. A list may have columns this project does not use (category, role, department, signature). A header that
names one gives it a place of its own in the order, so its text never ends up in the name; it may be empty on any row.
Where the header does not name it, only a role word ("Participant", "Volunteer") standing in its own cell to the right of
the points is left out. Anything else stays in the name for the Dean to see: a real surname is never cut.

Nothing here corrects anything the engine read. A USN is passed on exactly as read, so a misread USN is caught by
validation (app/ocr/validation.py) and settled by the Dean.
"""
import math
import re
from dataclasses import dataclass
from itertools import combinations
from statistics import median

from app.ocr.base import ExtractedRow, Extraction, ExtractionError
from app.ocr.usn_policy import usn_format_ok

ROLE_SERIAL, ROLE_NAME, ROLE_USN, ROLE_POINTS = "serial", "name", "usn", "points"
ROLE_ADMISSION = "admission"                                 # a second ID column; see "Two student IDs" above
ROLE_OTHER = "other"                                         # columns not used here: "other", "other_2", ...
DEFAULT_ORDER = (ROLE_USN, ROLE_NAME, ROLE_POINTS)          # used when the order is unknown

_SERIAL = re.compile(r"\d{1,4}\.?")
_POINTS_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_QUOTES = "'\"`‘’“” "
MIN_CLEAN_ROWS = 3                                           # rows needed to learn a page's column positions

# Header keywords. Matched against the upper-cased text of each header line, so a header that the engine returned as
# one merged line ("USN NAME POINTS") still yields the order.
_HEADER_ROLES = (
    (ROLE_SERIAL, re.compile(r"\bSL\b|\bS\.?\s?NO\b|\bSR\b|\bSERIAL\b")),
    (ROLE_NAME, re.compile(r"NAME")),
    (ROLE_USN, re.compile(r"USN")),
    (ROLE_ADMISSION, re.compile(r"\bSIN\b|\bADMISSION\b|\bADMN?\b")),
    (ROLE_POINTS, re.compile(r"POINT")),
)
_OTHER_HEADER = re.compile(r"\b(?:CATEGORY|ROLE|DESIGNATION|POSITION|DEPT|DEPARTMENT|BRANCH|SECTION|SEM|SEMESTER|SIGN|SIGNATURE|"
                           r"REMARKS?|E-?MAIL|PHONE|MOBILE|CONTACT)\b")
_OTHER_NAME = re.compile(r"\b(?:TEAM|EVENT|CLUB|COLLEGE|DEPT|DEPARTMENT|BRANCH)\.?\s*NAME\b")     # not the student's name
_ROLE_WORD = re.compile(r"(?:STUDENT\s+)?(?:PARTICIPANT|VOLUNTEER|ORGANI[SZ]ER|CO-?ORDINATOR|WINNER|RUNNER[\s-]?UP)S?", re.I)


@dataclass
class TextLine:
    page_number: int
    text: str
    confidence: float
    box: tuple[float, float, float, float]          # x0, y0, x1, y1 in page pixels
    reads: list | None = None                       # both readings when the text was read twice (app/ocr/paddle.py)

    @property
    def y_center(self) -> float:
        return (self.box[1] + self.box[3]) / 2

    @property
    def height(self) -> float:
        return max(self.box[3] - self.box[1], 1.0)


@dataclass
class ParsedRow:
    usn: str | None
    name: str | None
    points: str | None
    serial: str | None
    issue: str | None
    method: str                                     # "geometry" | "tokens"
    columns: dict                                   # role -> text, as assigned (kept in raw_extraction)
    alt_id: str | None = None                       # a second student ID on the row
    cell_roles: list | None = None                  # per cell, the column it was given to ("stray" if unused)


FRAGMENT_HEIGHT = 0.5           # a line less than half the usual line height is a fragment (a speck, a dot, a stroke)


def _group(lines: list[TextLine], key, tolerance: float) -> list[list[TextLine]]:
    """Rows of lines whose keys are within `tolerance` of the row's median. Rows are built from lines of ordinary
    height; a fragment (a speck the engine read as '3' between two rows) never anchors a row that real cells then
    join. It is added to a row only if it lies within half the tolerance of it, otherwise it stays on its own and is
    rejected later as not a participant row (with the reason kept)."""
    height = median(l.height for l in lines)
    normal = [l for l in lines if l.height >= FRAGMENT_HEIGHT * height]
    fragments = [l for l in lines if l.height < FRAGMENT_HEIGHT * height]
    if not normal:
        normal, fragments = lines, []
    rows: list[list[TextLine]] = []
    for line in sorted(normal, key=key):
        if rows and abs(key(line) - median(key(l) for l in rows[-1])) <= tolerance:
            rows[-1].append(line)
        else:
            rows.append([line])
    centres = [median(key(l) for l in row) for row in rows]
    for line in fragments:
        nearest = min(range(len(rows)), key=lambda i: abs(centres[i] - key(line)), default=None)
        if nearest is not None and abs(centres[nearest] - key(line)) <= tolerance / 2:
            rows[nearest].append(line)
        else:
            rows.append([line])
            centres.append(key(line))
    order = sorted(range(len(rows)), key=lambda i: centres[i])
    return [sorted(rows[i], key=lambda l: l.box[0]) for i in order]


def _x_center(line: TextLine) -> float:
    return (line.box[0] + line.box[2]) / 2


# Row tilt. A photographed list is rarely level, and is often tilted more at one end of the page than at the other
# (keystone). On a real RVCE photo the right end of a row sat 11-18 px higher than its left end at the top of a page
# (about 1.2 degrees), which is more than half a line height: grouping by plain y then put the serial number of row n
# with the USN of row n+1. Preprocessing leaves such a page alone (its whole-page skew is below Config.min_skew, and
# resampling small text loses characters), so the parser follows the tilt instead: it measures how much rows rise or
# fall per pixel to the right, as a straight-line function of y, and groups lines along that slope. Pixels and text are
# not changed; only which lines are treated as one row.
MIN_SLOPE_SAMPLES = 5           # rows needed to measure the tilt of a page
MIN_SLOPE = 0.002               # about 0.1 degree over the page: below this, grouping by plain y is the same
MAX_SLOPE = 0.06                # about 3.4 degrees: preprocessing straightens more than this; a larger fit is not trusted
SLOPE_OUTLIER = 0.004           # residual (about 0.23 degree) below which a row's slope always counts as consistent


def _fit_slope(rows: list[list[TextLine]], height: float):
    """slope(y) = a + b*y fitted to rows whose lines spread across the page, or None when the page is level or the fit
    is not trustworthy. Rows grouped wrongly (a serial number of one row with the USN of the next) have a slope far
    from the others and are dropped as outliers before the final fit."""
    samples = []
    for row in rows:
        if len(row) < 2:
            continue
        left, right = row[0], row[-1]
        dx = _x_center(right) - _x_center(left)
        if dx >= 8 * height:
            samples.append(((left.y_center + right.y_center) / 2, (right.y_center - left.y_center) / dx))
    for _ in range(4):
        if len(samples) < MIN_SLOPE_SAMPLES:
            return None
        n = len(samples)
        my, ms = sum(y for y, _ in samples) / n, sum(s for _, s in samples) / n
        var = sum((y - my) ** 2 for y, _ in samples)
        b = sum((y - my) * (s - ms) for y, s in samples) / var if var else 0.0
        a = ms - b * my
        residuals = [abs(s - (a + b * y)) for y, s in samples]
        limit = max(4 * 1.4826 * median(residuals), SLOPE_OUTLIER)
        kept = [smp for smp, r in zip(samples, residuals) if r <= limit]
        if len(kept) == n:
            break
        samples = kept
    else:
        return None
    lo, hi = min(y for y, _ in samples), max(y for y, _ in samples)
    ends = (a + b * lo, a + b * hi)
    if max(abs(s) for s in ends) < MIN_SLOPE or max(abs(s) for s in ends) > MAX_SLOPE:
        return None
    return lambda y: a + b * min(max(y, lo), hi)          # held constant beyond the measured rows


SLOPE_STEP = 0.001              # about 0.06 degree: under 1 px over a table 800 px wide


def _projection_slope(lines: list[TextLine], height: float) -> float:
    """The one slope along which the most text boxes line up: for each candidate slope, count the pairs of boxes whose
    centres, projected along it, lie within a quarter line height. At the true tilt the cells of each row coincide.
    This needs no row grouping, so it also works when plain-y grouping is wrong for every row (a tilt of about a row
    pitch across the table), and it only seeds the grouping that _fit_slope then measures and checks."""
    window = height / 4
    centres = [(_x_center(l), l.y_center) for l in lines]

    def aligned_pairs(slope: float) -> int:
        ys = sorted(y - slope * x for x, y in centres)
        pairs = start = 0
        for i, y in enumerate(ys):
            while y - ys[start] > window:
                start += 1
            pairs += i - start
        return pairs

    best, best_pairs = 0.0, aligned_pairs(0.0)
    steps = round(MAX_SLOPE / SLOPE_STEP)
    for k in sorted(range(-steps, steps + 1), key=abs):     # on a tie the smaller tilt wins
        pairs = aligned_pairs(k * SLOPE_STEP)
        if pairs > best_pairs:
            best, best_pairs = k * SLOPE_STEP, pairs
    return best


def _visual_rows(lines: list[TextLine], info: dict | None = None) -> list[list[TextLine]]:
    """Group one page's lines into rows: lines whose vertical centres, measured along the page's row tilt, are within
    half a line height. A level page, a page with too few rows to measure, or a tilt that cannot be trusted is grouped
    by plain y, exactly as before. When `info` is given, the tilt that was followed is recorded in it (degrees at the
    top and bottom of the page)."""
    if not lines:
        return []
    height = median(line.height for line in lines)
    tolerance = height / 2
    seed = _projection_slope(lines, height)
    rows = _group(lines, lambda l: l.y_center - seed * _x_center(l), tolerance)
    slope = None
    for _ in range(2):                  # measured from the seeded rows, then once more from the regrouped rows
        fitted = _fit_slope(rows, height)
        if fitted is None:
            break
        slope = fitted
        rows = _group(lines, lambda l, s=slope: l.y_center - s(l.y_center) * _x_center(l), tolerance)
    if slope is None:
        return _group(lines, lambda l: l.y_center, tolerance)
    if info is not None:
        ys = [l.y_center for l in lines]
        info["row_tilt_degrees"] = [round(math.degrees(math.atan(slope(min(ys)))), 2),
                                    round(math.degrees(math.atan(slope(max(ys)))), 2)]
    return rows


# --- header -----------------------------------------------------------------------------------------------------

def _is_other(role: str) -> bool:
    return role.startswith(ROLE_OTHER)


def _is_header(text: str) -> bool:
    words = text.upper()
    has_id = "USN" in words or bool(dict(_HEADER_ROLES)[ROLE_ADMISSION].search(words))
    return has_id and "NAME" in words and "POINT" in words


_ONE_ID_COLUMN = re.compile(r"(?:USN|SIN|ADMISSION(?:\s*(?:NO|NUMBER))?\.?)\s*(?:/|\bOR\b)\s*"
                            r"(?:USN|SIN|ADMISSION(?:\s*(?:NO|NUMBER))?\.?)")


def header_order(visual: list[TextLine]) -> tuple[str, ...]:
    """The column roles of a header row, left to right. A line naming several columns contributes them in the order
    they are written; a role named twice counts once. Columns that are not used here are "other", "other_2", ..."""
    texts = [_ONE_ID_COLUMN.sub("USN", line.text.upper()) for line in visual]   # "USN / Admission No" is one column
    student_name = any("NAME" in _OTHER_NAME.sub("", text) for text in texts)
    found = []
    for line, text in zip(visual, texts):
        roles = [(match.start(), role) for role, pattern in _HEADER_ROLES if (match := pattern.search(text))]
        if student_name and [role for _, role in roles] == [ROLE_NAME] and _OTHER_NAME.search(text):
            roles = [(0, ROLE_OTHER)]                               # "Team Name" beside "Student Name"
        else:                                                       # in its own cell, or in a merged header line
            others = [(match.start(), ROLE_OTHER) for match in _OTHER_HEADER.finditer(text)]
            if not roles:
                roles = others[:1]
            elif len(roles) > 1:
                roles += others
            elif roles[0][1] == ROLE_POINTS:                        # "Activity Points Category" is two columns
                roles += [other for other in others if other > roles[0]]
        found += [(line.box[0], start, role) for start, role in roles]
    order: list[str] = []
    for _, _, role in sorted(found):
        if role == ROLE_OTHER:
            others = sum(map(_is_other, order))
            order.append(f"{ROLE_OTHER}_{others + 1}" if others else ROLE_OTHER)
        elif role not in order:
            order.append(role)
    if ROLE_USN not in order:                                       # only an admission-number column: it is the ID column
        order = [ROLE_USN if role == ROLE_ADMISSION else role for role in order]
    return tuple(order)


# --- value shapes -----------------------------------------------------------------------------------------------

def _core(text: str) -> str:
    return text.strip(_QUOTES)


def _usn_shaped(text: str | None) -> bool:
    """A token that looks like a USN: 6-16 letters/digits with at least one letter and three digits (for example
    1RV23EC981, RVCE25BBT401). Deliberately wider than the official pattern, which validation applies later; this
    only decides what is a candidate, never what is accepted as a student."""
    core = _core(text or "")
    return (6 <= len(core) <= 16 and core.isalnum() and core.isascii() and any(c.isalpha() for c in core)
            and sum(c.isdigit() for c in core) >= 3)


def _usn_plausible(text: str | None) -> bool:
    """Looser: a single letters+digits token of at least 4 characters. Dates, decimals, serial numbers, phone numbers
    (no letters) and multi-word text are not plausible USNs."""
    core = _core(text or "")
    return (len(core) >= 4 and core.isalnum() and core.isascii() and any(c.isalpha() for c in core)
            and any(c.isdigit() for c in core))


def _points_text(text: str | None) -> str | None:
    """The slot's text if it can be a points value (contains a digit, is not a date), else None. Malformed values such
    as '1O' are kept: validation reports them as invalid points."""
    value = (text or "").strip()
    return value if value and any(c.isdigit() for c in value) and "/" not in value else None


def _is_serial(text: str | None) -> bool:
    return bool(text) and bool(_SERIAL.fullmatch(text.strip()))


def _two_ids(token: str) -> list[str] | None:
    parts = token.split("/")
    return parts if len(parts) == 2 and all(map(_usn_shaped, parts)) else None


def _split_ids(usn: str | None, other: str | None = None) -> tuple[str | None, str | None]:
    """(usn, alt_id) from the text of the ID column(s). One ID stays exactly as read. Two IDs in one cell
    ("1RV24CS001 / RVCE24BCS001") are separated. Unusable text ("-", "NA") gives way to a usable ID."""
    ids = [t for t in re.split(r"[\s/,;()|]+", usn or "") if _usn_shaped(t)]
    if len(ids) >= 2:
        return ids[0], ids[1]
    if other and _usn_plausible(other):
        return (usn, other) if usn and _usn_plausible(usn) else (other, None)
    return usn, None


# --- reading one row --------------------------------------------------------------------------------------------

def _issue(usn, name, points) -> str | None:
    present = sum(v is not None for v in (usn, name, points))
    if present < 3:
        return f"Row has {present} value(s); expected USN, NAME and POINTS"
    return None


def _without_trailing_columns(tokens: list[str], order: tuple[str, ...]) -> list[str]:
    """When the header names unused columns after the points, and the USN and name come before them, the row ends at its
    points: the first plain number after the USN (or after the name that follows it)."""
    if not (order and _is_other(order[-1]) and {ROLE_USN, ROLE_NAME, ROLE_POINTS} <= set(order)):
        return tokens
    usn, name, points = (order.index(role) for role in (ROLE_USN, ROLE_NAME, ROLE_POINTS))
    at = next((i for i, t in enumerate(tokens) if _usn_shaped(t)), None)
    if points < max(usn, name) or at is None:
        return tokens
    start = at + (2 if name > usn else 1)
    end = next((i for i in range(start, len(tokens)) if _POINTS_NUMBER.fullmatch(tokens[i])), None)
    return tokens if end is None else tokens[:end + 1]


def _without_role_word(cells: list[TextLine]) -> list[TextLine]:
    """The row's cells without a role word that stands alone at its right end, directly after a cell of points."""
    if (len(cells) >= 3 and _ROLE_WORD.fullmatch(cells[-1].text.strip())
            and _POINTS_NUMBER.fullmatch(cells[-2].text.strip()) and cells[-1].box[0] >= cells[-2].box[2]):
        return cells[:-1]
    return cells


def _parse_tokens(tokens: list[str], order: tuple[str, ...]) -> ParsedRow:
    # "RVCE24BCS101/1RV24CS001" is two IDs, not one malformed token.
    tokens = [part for t in tokens for part in (_two_ids(t) or [t])]
    tokens = _without_trailing_columns(tokens, order)
    serial = None
    if tokens and _is_serial(tokens[0]) and ((ROLE_SERIAL in order and len(tokens) >= 2) or len(tokens) > 3):
        serial, tokens = tokens[0], tokens[1:]                  # leading serial-number column

    usn_index = next((i for i, t in enumerate(tokens) if _usn_shaped(t)), None)
    if usn_index is None and tokens and order and order[0] == ROLE_USN and _usn_plausible(tokens[0]):
        usn_index = 0                                           # USN-first lists: the first token is the USN
    usn = tokens[usn_index] if usn_index is not None else None

    # A second token in a real ID format is the row's other ID. Only the strict formats count here: a loosely
    # USN-shaped token may be part of a name or a stamp.
    alt_index = next((i for i, t in enumerate(tokens) if i != usn_index and usn_format_ok(_core(t).upper())), None)
    ids = (usn_index, alt_index)

    candidates = [i for i, t in enumerate(tokens) if i not in ids and _points_text(t)]
    points_first = ROLE_POINTS in order and ROLE_NAME in order and order.index(ROLE_POINTS) < order.index(ROLE_NAME)
    points_index = (candidates[0] if points_first else candidates[-1]) if candidates else None
    # Points sit at an end of the row (or next to the USN); a digit-bearing token inside the name is not points.
    if points_index is not None and 0 < points_index < len(tokens) - 1 and not (
            any(i is not None and abs(points_index - i) == 1 for i in ids)):
        points_index = None
    points = tokens[points_index] if points_index is not None else None

    name = " ".join(t for i, t in enumerate(tokens) if i not in (*ids, points_index)) or None
    issue = None
    if len(tokens) - (alt_index is not None) < 3:   # as before: judged by how many values the row has, not by which are found
        issue = f"Row has {len(tokens)} value(s); expected USN, NAME and POINTS"
    return ParsedRow(usn=usn, name=name, points=points, serial=serial, issue=issue, method="tokens", columns={},
                     alt_id=tokens[alt_index] if alt_index is not None else None)


def parse_row(tokens: list[str], order: tuple[str, ...] = DEFAULT_ORDER) -> tuple[str | None, str | None,
                                                                                    str | None, str | None]:
    """(usn, name, points, structure_issue) from one row's tokens, using the header's column order. A value is
    reported missing rather than guessed."""
    parsed = _parse_tokens(tokens, order)
    return parsed.usn, parsed.name, parsed.points, parsed.issue


def _parse_by_geometry(cells: list[TextLine], anchors: dict[str, float]) -> ParsedRow | None:
    """Give each cell to the column whose left edge is nearest. None if a cell spans two columns (a merged line)."""
    for cell in cells:
        own = min(anchors, key=lambda r: abs(anchors[r] - cell.box[0]))
        # A scan is often slightly skewed, so a cell can start a little left of its column's learned edge and
        # contain that edge. Only the edge of a DIFFERENT column inside the cell means the engine merged cells.
        if any(cell.box[0] + 10 < a < cell.box[2] - 10 for role, a in anchors.items() if role != own):
            return None
    assigned: dict[str, list[TextLine]] = {role: [] for role in anchors}
    for cell in cells:
        assigned[min(anchors, key=lambda r: abs(anchors[r] - cell.box[0]))].append(cell)
    columns, stray, role_of = {}, [], {}
    for role, group in assigned.items():
        group = sorted(group, key=lambda c: c.box[0])
        keep = _fitting_cells(role, group)
        stray += [c.text.strip() for c in group if c not in keep]
        for c in group:
            role_of[id(c)] = role if c in keep else "stray"
        columns[role] = " ".join(c.text.strip() for c in keep) or None
    if stray:
        columns["stray"] = stray            # handwriting, stamps and marks the engine read between columns
    usn, alt_id = _split_ids(columns.get(ROLE_USN), columns.get(ROLE_ADMISSION))
    name, points = columns.get(ROLE_NAME), _points_text(columns.get(ROLE_POINTS))
    return ParsedRow(usn=usn, name=name, points=points, serial=columns.get(ROLE_SERIAL),
                     issue=_issue(usn, name, points), method="geometry", columns=columns,
                     alt_id=alt_id, cell_roles=[role_of[id(c)] for c in cells])


def _fitting_cells(role: str, group: list[TextLine]) -> list[TextLine]:
    """When several cells fall into one column (a signature scribble read as text next to a real cell), keep the
    ones that fit the column. Nothing is thrown away: the others are reported as stray and stay in the raw cells."""
    if len(group) < 2:
        return group
    texts = [c.text.strip() for c in group]
    if role in (ROLE_USN, ROLE_ADMISSION):
        fit = [c for c, t in zip(group, texts) if _usn_shaped(t)]
        if len(fit) == 1:
            return fit
    elif role == ROLE_POINTS:
        fit = [c for c, t in zip(group, texts) if _POINTS_NUMBER.fullmatch(t)]
        if len(fit) == 1:
            return fit
    elif role == ROLE_SERIAL:
        fit = [c for c, t in zip(group, texts) if _is_serial(t)]
        if len(fit) == 1:
            return fit
    elif role == ROLE_NAME:
        fit = [c for c, t in zip(group, texts) if any(ch.isalpha() for ch in t)]
        if fit:
            return fit
    return group


def _is_participant(row: ParsedRow) -> bool:
    """Enough evidence that this is a table row of a participant and not a date, signature number, letterhead,
    address, page number or fragment."""
    has_usn = _usn_plausible(row.usn)
    numeric_points = bool(row.points) and bool(_POINTS_NUMBER.fullmatch(row.points.strip()))
    return (has_usn and bool(row.name or row.points)) or (_is_serial(row.serial) and bool(row.name) and numeric_points)


def _rejection_reason(row: ParsedRow) -> str:
    return ("not a participant row: needs a USN with a name or points, or a serial number with a name and "
            "numeric points")


# --- columns of a page ------------------------------------------------------------------------------------------

def _clean_row(cells: list[TextLine], order: tuple[str, ...]) -> bool:
    """A row with exactly one cell per header column holding plausible values: safe to learn column positions from."""
    if len(cells) != len(order):
        return False
    by_role = {role: cell.text.strip() for role, cell in zip(order, cells)}
    if ROLE_SERIAL in by_role and not _is_serial(by_role[ROLE_SERIAL]):
        return False
    return _usn_shaped(by_role.get(ROLE_USN)) and bool(_POINTS_NUMBER.fullmatch(by_role.get(ROLE_POINTS, "")))


def _learn_anchors(rows: list[list[TextLine]], order: tuple[str, ...]) -> dict[str, float] | None:
    """Left edge of each column. Unused columns are often empty (a signature nobody gave), so a row that lacks some of
    them is clean too; one that is always empty gets no edge."""
    others = [role for role in order if _is_other(role)]
    layouts = [tuple(role for role in order if role not in absent)
               for n in range(len(others) + 1) for absent in combinations(others, n)]
    lefts: dict[str, list[float]] = {role: [] for role in order}
    clean = 0
    for r in rows:
        layout = next((l for l in layouts if _clean_row(r, l)), None)
        if layout:
            clean += 1
            for role, cell in zip(layout, r):
                lefts[role].append(cell.box[0])
    if clean < MIN_CLEAN_ROWS:
        return None
    return {role: median(found) for role, found in lefts.items() if found}


# --- document ---------------------------------------------------------------------------------------------------

def rows_from_lines(lines: list[TextLine], pages: int) -> Extraction:
    """Turn every page's text lines into an Extraction. Raises ExtractionError if no header row is found at all."""
    header_seen, title, header_text, unparsed = False, [], None, []
    first_order: tuple[str, ...] | None = None
    order: tuple[str, ...] = DEFAULT_ORDER
    rows: list[ExtractedRow] = []
    methods = {"geometry": 0, "tokens": 0}
    tilt = {}
    for page in range(1, pages + 1):
        page_info: dict = {}
        page_rows = _visual_rows([l for l in lines if l.page_number == page], page_info)
        if page_info:
            tilt[str(page)] = page_info["row_tilt_degrees"]
        in_table = header_seen                          # a later page without a header continues the table
        items = []                                      # (cells, text, order in force) of table rows, in page order
        for visual in page_rows:
            text = " ".join(l.text.strip() for l in visual if l.text.strip())
            if not text:
                continue
            if _is_header(text):
                header_seen = in_table = True
                header_text = header_text or text
                order = header_order(visual) or DEFAULT_ORDER
                first_order = first_order or order
                continue
            if not in_table:
                title.append(text)
                continue
            items.append(([l for l in visual if l.text.strip()], text, order))

        anchors_for: dict[tuple[str, ...], dict[str, float] | None] = {}
        for row_order in {item[2] for item in items}:
            anchors_for[row_order] = _learn_anchors([c for c, _, o in items if o == row_order], row_order)

        row_number = 0
        for cells, text, row_order in items:
            anchors = anchors_for[row_order]
            parsed = _parse_by_geometry(cells, anchors) if anchors and len(cells) > 1 else None
            if parsed is None:
                kept = _without_role_word(cells)
                parsed = _parse_tokens(text.split() if len(kept) == len(cells) else
                                       " ".join(l.text for l in kept).split(), row_order)
            if not _is_participant(parsed):
                unparsed.append({"page_number": page, "text": text, "reason": _rejection_reason(parsed)})
                continue
            row_number += 1
            methods[parsed.method] += 1
            # The row's confidence is that of the text its USN, NAME and POINTS were read from. A serial number or a
            # stray mark (a tick, show-through from the back of the sheet) contributes no value, so its confidence
            # must not block matching of a cleanly read USN; every cell keeps its own confidence in raw["cells"].
            value_cells = [l for i, l in enumerate(cells)
                           if parsed.cell_roles and parsed.cell_roles[i] in (ROLE_USN, ROLE_ADMISSION, ROLE_NAME, ROLE_POINTS)]
            rows.append(ExtractedRow(
                page_number=page, row_number=row_number, usn=parsed.usn, name=parsed.name, points=parsed.points,
                confidence=round(min(l.confidence for l in value_cells or cells), 4), structure_issue=parsed.issue,
                alt_id=parsed.alt_id,
                raw={"text": text, "method": parsed.method, "serial": parsed.serial,
                     "columns": parsed.columns or None,
                     "cells": [{"text": l.text, "confidence": round(l.confidence, 4),
                                "box": [round(v, 1) for v in l.box],
                                **({"role": parsed.cell_roles[i]} if parsed.cell_roles else {}),
                                **({"reads": l.reads} if l.reads else {})}
                               for i, l in enumerate(cells)]}))
    if not header_seen:
        raise ExtractionError("No participant table was found: expected a header row naming the USN (or admission number), "
                              "NAME and POINTS columns. Check that this is a signed point list.")
    if not rows:
        raise ExtractionError("The participant table has a header row but no participant rows could be read.")
    return Extraction(pages_processed=pages, rows=rows, title_text=" ".join(title),
                      metadata={"title_lines": title, "header": header_text, "column_order": list(first_order or ()),
                                "row_methods": methods, "row_tilt_degrees": tilt, "unparsed_lines": unparsed})
