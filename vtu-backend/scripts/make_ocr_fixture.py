"""Build tests/fixtures/rvce_signed_list_lines.json: the text lines a real RVCE signed list produced in PaddleOCR,
anonymised, for the parser regression test (tests/test_ocr_table.py::test_real_layout_fixture).

    python scripts/make_ocr_fixture.py DUMP.json tests/fixtures/rvce_signed_list_lines.json [--pages 1,2,3,4,7,14,15]

DUMP.json is {"pages": N, "lines": [{"page", "text", "conf", "box"}]}: the engine's raw lines, which are written by
running the extractor's recognition step on the stored file (see OCR_PARSER_FIX_REPORT.md). The script touches no
database and no network.

What is anonymised (using the column roles the parser itself assigns, so only personal values change):
  * student names  -> deterministic fake words (same number of words, initials stay initials, same casing);
  * USN cells      -> every digit after the 3-character prefix is replaced; letters, case, quotes and other quirks
                      stay, so a misread USN stays misread in the same way and an official-format USN stays official;
  * a digits-only value in a USN cell (a phone number) -> random digits of the same length;
  * signatory names on the letterhead ("Dr. ...") -> a fixed placeholder;
  * the first selected page is the club's request letter: only its title/letterhead lines (see KEEP_LETTER_LINES) are
    kept, the body (names, phone numbers, handwriting) is dropped;
  * any other run of 8+ digits (a phone number) -> random digits.
Everything else (boxes, confidences, serial numbers, points, dates, headings, signature scribbles) is the engine's
own output, unchanged.
"""
import argparse
import hashlib
import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ocr.table import TextLine, _usn_plausible, rows_from_lines            # noqa: E402
from app.ocr.validation import usn_format_ok                                    # noqa: E402

SYLLABLES = ["ka", "ri", "sha", "na", "mo", "vi", "ta", "lu", "de", "pa", "su", "ra", "ni", "ha", "jo", "mi", "ve",
             "go", "ba", "ze"]


def _digest(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest(), 16)


def fake_word(token: str) -> str:
    """A fictional word for one name token. Short or all-capital tokens are initials and stay initials."""
    letters = [c for c in token if c.isalpha()]
    seed = _digest(token)
    if len(letters) <= 3 and (token.isupper() or len(letters) == 1):
        out = "".join(chr(ord("A") + (seed >> (5 * i)) % 26) for i in range(len(letters)))
        return out if token.isupper() else out[0] + ("." if token.endswith(".") else "")
    count = max(2, len(letters) // 3)
    word = "".join(SYLLABLES[(seed >> (7 * i)) % len(SYLLABLES)] for i in range(count))
    return word.upper() if token.isupper() else word.capitalize()


def fake_name(name: str) -> str:
    return " ".join(fake_word(t) for t in name.split())


def fake_usn(text: str) -> str:
    rng = random.Random(_digest(text))
    prefix_len = 3 if re.match(r"(?i)^['\"`]?[1i]rv", text) else 0
    start = text.lower().find("rv") - 1 if prefix_len else 0
    out = []
    for i, ch in enumerate(text):
        keep = prefix_len and 0 <= start <= i < start + 3
        out.append(rng.choice("0123456789") if ch.isdigit() and not keep else ch)
    return "".join(out)


def fake_digits(text: str) -> str:
    rng = random.Random(_digest(text))
    return "".join(rng.choice("0123456789") if ch.isdigit() else ch for ch in text)


# Lines of the request letter that the parser sees as title/letterhead and that carry no personal data.
KEEP_LETTER_LINES = re.compile(r"Subject|Event$|Dean Student Affairs|College of Engineering|Bengaluru|Kannada Sangha|"
                               r"Date:|TRUST|^R\.?\s?V$|List of Students|Sl No|^Name$|^USN$|^Points$|^$|Placeholder",
                               re.I)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dump")
    ap.add_argument("out")
    ap.add_argument("--pages", default="1,2,3,4,7,14,15")
    args = ap.parse_args()
    dump = json.loads(Path(args.dump).read_text())
    lines = [TextLine(l["page"], l["text"], l["conf"], tuple(l["box"])) for l in dump["lines"]]

    # Roles of every cell of every accepted row, from the parser itself.
    ex = rows_from_lines(lines, dump["pages"])
    roles = {}
    for row in ex.rows:
        for c in row.raw["cells"]:
            roles[(row.page_number, tuple(c["box"]))] = c.get("role")

    keep_pages = [int(p) for p in args.pages.split(",")]
    renumber = {old: new for new, old in enumerate(keep_pages, 1)}
    out = []
    for l in dump["lines"]:
        if l["page"] not in renumber:
            continue
        text = l["text"]
        if l["page"] == keep_pages[0] and not KEEP_LETTER_LINES.search(text):
            continue                                            # letter body: dropped
        role = roles.get((l["page"], tuple(round(v, 1) for v in l["box"])))
        if role == "name":
            text = fake_name(text)
        elif role == "usn":
            if text.strip().isdigit():
                text = fake_digits(text)
            elif _usn_plausible(text):
                text = fake_usn(text)
            else:
                text = fake_name(text)                      # a name the engine placed in the USN column
        elif re.search(r"\bDr\b\.?", text):
            text = "Dr. A. B. Placeholder"
        text = re.sub(r"\d{8,}", lambda m: fake_digits(m.group()), text)
        out.append({"page": renumber[l["page"]], "text": text, "conf": round(l["conf"], 4),
                    "box": [round(v, 1) for v in l["box"]]})

    fixture = {"source": "a real RVCE signed activity-point list read by PaddleOCR 3.7 (PP-OCRv5 mobile); "
                         "names and USN digits anonymised by scripts/make_ocr_fixture.py",
               "pages": len(keep_pages), "real_pages": keep_pages, "lines": out}
    check = rows_from_lines([TextLine(l["page"], l["text"], l["conf"], tuple(l["box"])) for l in out], len(keep_pages))
    rows = check.rows
    fixture["expected"] = {
        "rows": len(rows),
        "rows_with_usn": sum(1 for r in rows if r.usn),
        "rows_official_usn": sum(1 for r in rows if usn_format_ok("".join((r.usn or "").upper().split()))),
        "rows_with_points": sum(1 for r in rows if r.points),
        "rows_with_name": sum(1 for r in rows if r.name),
        "rejected_lines": len(check.metadata["unparsed_lines"]),
        "rejected_examples": ["Bengaluru - 560 059", "2a.34", "27/10/25"],
        "kept_as_read": sorted({r.usn for r in rows if r.usn and not usn_format_ok(r.usn.upper())})[:12],
        "page2_rows": sum(1 for r in rows if r.page_number == 2),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(fixture, ensure_ascii=False, indent=None, separators=(",", ":")))
    print(json.dumps(fixture["expected"], indent=1))
    print(f"{len(out)} lines, {Path(args.out).stat().st_size} bytes")


if __name__ == "__main__":
    main()
