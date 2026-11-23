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

Nothing here corrects anything the engine read. A USN is passed on exactly as read, so a misread USN is caught by
validation (app/ocr/validation.py) and settled by the Dean.
"""
import re
from dataclasses import dataclass
from statistics import median

from app.ocr.base import ExtractedRow, Extraction, ExtractionError

ROLE_SERIAL, ROLE_NAME, ROLE_USN, ROLE_POINTS = "serial", "name", "usn", "points"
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
    (ROLE_POINTS, re.compile(r"POINT")),
)


@dataclass
class TextLine:
    page_number: int
    text: str
    confidence: float
    box: tuple[float, float, float, float]          # x0, y0, x1, y1 in page pixels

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
    cell_roles: list | None = None                  # per cell, the column it was given to ("stray" if unused)


def _visual_rows(lines: list[TextLine]) -> list[list[TextLine]]:
    """Group one page's lines into rows: lines whose vertical centres are within half a line height."""
    if not lines:
        return []
    tolerance = median(line.height for line in lines) / 2
    rows: list[list[TextLine]] = []
    for line in sorted(lines, key=lambda l: l.y_center):
        if rows and abs(line.y_center - median(l.y_center for l in rows[-1])) <= tolerance:
            rows[-1].append(line)
        else:
            rows.append([line])
    return [sorted(row, key=lambda l: l.box[0]) for row in rows]


# --- header -----------------------------------------------------------------------------------------------------

def _is_header(text: str) -> bool:
    words = text.upper()
    return "USN" in words and "NAME" in words and "POINT" in words


def header_order(visual: list[TextLine]) -> tuple[str, ...]:
    """The column roles of a header row, left to right. A line naming several columns contributes them in the order
    they are written; a role named twice counts once."""
    found = []
    for line in visual:
        text = line.text.upper()
        for role, pattern in _HEADER_ROLES:
            match = pattern.search(text)
            if match:
                found.append((line.box[0], match.start(), role))
    order: list[str] = []
    for _, _, role in sorted(found):
        if role not in order:
            order.append(role)
    return tuple(order)


# --- value shapes -----------------------------------------------------------------------------------------------

def _core(text: str) -> str:
    return text.strip(_QUOTES)


def _usn_shaped(text: str | None) -> bool:
    """A token that looks like a USN: 6-16 letters/digits with at least one letter and three digits (for example
    1RV23EC081, RVCE25BBT401). Deliberately wider than the official pattern, which validation applies later; this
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


# --- reading one row --------------------------------------------------------------------------------------------

def _issue(usn, name, points) -> str | None:
    present = sum(v is not None for v in (usn, name, points))
    if present < 3:
        return f"Row has {present} value(s); expected USN, NAME and POINTS"
    return None


def _parse_tokens(tokens: list[str], order: tuple[str, ...]) -> ParsedRow:
    tokens = list(tokens)
    serial = None
    if tokens and _is_serial(tokens[0]) and ((ROLE_SERIAL in order and len(tokens) >= 2) or len(tokens) > 3):
        serial, tokens = tokens[0], tokens[1:]                  # leading serial-number column

    usn_index = next((i for i, t in enumerate(tokens) if _usn_shaped(t)), None)
    if usn_index is None and tokens and order and order[0] == ROLE_USN and _usn_plausible(tokens[0]):
        usn_index = 0                                           # USN-first lists: the first token is the USN
    usn = tokens[usn_index] if usn_index is not None else None

    candidates = [i for i, t in enumerate(tokens) if i != usn_index and _points_text(t)]
    points_first = ROLE_POINTS in order and ROLE_NAME in order and order.index(ROLE_POINTS) < order.index(ROLE_NAME)
    points_index = (candidates[0] if points_first else candidates[-1]) if candidates else None
    # Points sit at an end of the row (or next to the USN); a digit-bearing token inside the name is not points.
    if points_index is not None and 0 < points_index < len(tokens) - 1 and not (
            usn_index is not None and abs(points_index - usn_index) == 1):
        points_index = None
    points = tokens[points_index] if points_index is not None else None

    name = " ".join(t for i, t in enumerate(tokens) if i not in (usn_index, points_index)) or None
    issue = None
    if len(tokens) < 3:                 # as before: judged by how many values the row has, not by which are found
        issue = f"Row has {len(tokens)} value(s); expected USN, NAME and POINTS"
    return ParsedRow(usn=usn, name=name, points=points, serial=serial, issue=issue, method="tokens", columns={})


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
    usn, name, points = columns.get(ROLE_USN), columns.get(ROLE_NAME), _points_text(columns.get(ROLE_POINTS))
    return ParsedRow(usn=usn, name=name, points=points, serial=columns.get(ROLE_SERIAL),
                     issue=_issue(usn, name, points), method="geometry", columns=columns,
                     cell_roles=[role_of[id(c)] for c in cells])


def _fitting_cells(role: str, group: list[TextLine]) -> list[TextLine]:
    """When several cells fall into one column (a signature scribble read as text next to a real cell), keep the
    ones that fit the column. Nothing is thrown away: the others are reported as stray and stay in the raw cells."""
    if len(group) < 2:
        return group
    texts = [c.text.strip() for c in group]
    if role == ROLE_USN:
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
    clean = [r for r in rows if _clean_row(r, order)]
    if len(clean) < MIN_CLEAN_ROWS:
        return None
    return {role: median(r[i].box[0] for r in clean) for i, role in enumerate(order)}


# --- document ---------------------------------------------------------------------------------------------------

def rows_from_lines(lines: list[TextLine], pages: int) -> Extraction:
    """Turn every page's text lines into an Extraction. Raises ExtractionError if no header row is found at all."""
    header_seen, title, header_text, unparsed = False, [], None, []
    first_order: tuple[str, ...] | None = None
    order: tuple[str, ...] = DEFAULT_ORDER
    rows: list[ExtractedRow] = []
    methods = {"geometry": 0, "tokens": 0}
    for page in range(1, pages + 1):
        page_rows = _visual_rows([l for l in lines if l.page_number == page])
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
                parsed = _parse_tokens(text.split(), row_order)
            if not _is_participant(parsed):
                unparsed.append({"page_number": page, "text": text, "reason": _rejection_reason(parsed)})
                continue
            row_number += 1
            methods[parsed.method] += 1
            rows.append(ExtractedRow(
                page_number=page, row_number=row_number, usn=parsed.usn, name=parsed.name, points=parsed.points,
                confidence=round(min(l.confidence for l in cells), 4), structure_issue=parsed.issue,
                raw={"text": text, "method": parsed.method, "serial": parsed.serial,
                     "columns": parsed.columns or None,
                     "cells": [{"text": l.text, "confidence": round(l.confidence, 4),
                                "box": [round(v, 1) for v in l.box],
                                **({"role": parsed.cell_roles[i]} if parsed.cell_roles else {})}
                               for i, l in enumerate(cells)]}))
    if not header_seen:
        raise ExtractionError("No participant table was found: expected a header row naming the USN, NAME and "
                              "POINTS columns. Check that this is a signed point list.")
    if not rows:
        raise ExtractionError("The participant table has a header row but no participant rows could be read.")
    return Extraction(pages_processed=pages, rows=rows, title_text=" ".join(title),
                      metadata={"title_lines": title, "header": header_text, "column_order": list(first_order or ()),
                                "row_methods": methods, "unparsed_lines": unparsed})
