"""Evaluate how well OCR identifies the students of a reference roster in scanned signed lists.

    python scripts/roster_eval.py --roster ../student_roster_2024.csv  --pdf "list A.pdf" --pdf "list B.pdf"
                                  [--program-id "B.E IN ..."] [--save-rows DIR] [--rows DIR] [--details DIR]

Uses the application's own extractor (app.ocr.paddle.PaddleExtractor: the same preprocessing, recognition and table
parsing as an OCR batch) and app/ocr/roster.py for matching. It never uses a database: DATABASE_URL is pointed at an
address where nothing listens before the application is imported, so an accidental connection fails instead of reaching
a real database. The PDFs are only read.

Output is COUNTS ONLY: no names and no USNs (unrecognised USNs are shown as masked shapes, e.g. '#RV##AA###').
--save-rows keeps the extracted rows, and --details the per-row results, as owner-only (0600) JSON files: both contain
student data, so write them to a private temporary folder, never into the repository, and delete them afterwards.
--rows re-uses saved rows instead of running OCR again (OCR takes about half a minute per page).
"""
import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path

os.environ["DATABASE_URL"] = "postgresql+psycopg://none:none@127.0.0.1:1/no_database"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ocr import roster as R  # noqa: E402


def mask(text: str | None) -> str:
    return re.sub(r"[A-Za-z]", "A", re.sub(r"\d", "#", text or "")) or "(empty)"


def private_json(path: Path, data) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, default=str)


def extract(pdf: Path) -> dict:
    from app.ocr.paddle import PaddleExtractor
    started = time.perf_counter()
    e = PaddleExtractor().extract(pdf.read_bytes(), "application/pdf",
                                  progress=lambda d, n: print(f"    page {d}/{n}", file=sys.stderr, flush=True))
    return {"pages": e.pages_processed, "seconds": round(time.perf_counter() - started, 1), "metadata": e.metadata,
            "rows": [r.__dict__ for r in e.rows]}


def report(name: str, extraction: dict, roster: R.Roster, program_id: str | None) -> list[R.RowMatch]:
    rows = extraction["rows"]
    matches = R.match_rows([R.OcrRow(i, r["page_number"], r["row_number"], r["usn"], r["name"], r["confidence"])
                            for i, r in enumerate(rows)], roster, program_id)
    s = R.summarize(matches, roster, program_id)
    meta = extraction.get("metadata") or {}
    print(f"\n=== {name} ===")
    print(f"pages {extraction['pages']}  OCR time {extraction['seconds']} s  participant rows {s['rows']}  "
          f"rejected (non-participant) lines {len(meta.get('unparsed_lines', []))}  "
          f"rows with a structure issue {sum(1 for r in rows if r.get('structure_issue'))}")
    print(f"rows with a usable USN {s['rows_with_usable_usn']} {s['id_formats']}  OCR USN extraction coverage "
          f"{s['ocr_usn_extraction_coverage_pct']}%")
    print("categories   " + "  ".join(f"{k} {v}" for k, v in s["categories"].items()))
    print("flags        " + "  ".join(f"{k} {v}" for k, v in s["flags"].items())
          + f"  (name checks of matched rows: {s['name_checks']})")
    print(f"checkable {roster.admission_year} rows {s['eligible_rows']}  roster match rate {s['roster_match_rate_pct']}%  "
          f"matched rows {s['matched_rows']} ({s['matched_students']} students)  needs review {s['needs_review']}")
    print(f"other cohorts by year {s['other_cohort_years']}  normalisation rules used {s['normalization_rules']}")
    sims = [m.name_similarity for m in matches if R.NAME_MISMATCH in m.flags]
    buckets = Counter("<0.5" if x < 0.5 else "0.5-0.8" if x < 0.8 else ">=0.8" for x in sims)
    print(f"name mismatches by similarity to the roster name {dict(sorted(buckets.items()))}")
    cands = Counter(len(m.candidates) for m in matches if m.category == R.POSSIBLE_OCR_ERROR)
    print(f"possible OCR errors by number of candidates {dict(sorted(cands.items()))}")
    for cat in (R.INVALID_USN, R.POSSIBLE_OCR_ERROR, R.UNKNOWN_USN):
        shapes = Counter(mask(m.extracted_usn) for m in matches if m.category == cat)
        if shapes:
            print(f"{cat} shapes (masked) {shapes.most_common(8)}")
    low = sum(1 for r in rows if (r.get("confidence") or 0) < 0.9)
    print(f"rows read with confidence below 0.90: {low}")
    print("matched students by PROGRAM ID (rows / students / students in roster):")
    for d in s["departments"]:
        print(f"    {d['rows']:4d} / {d['students']:4d} / {d['roster_students']:4d}  {d['program_id']}")
    return matches


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--roster", required=True, type=Path)
    ap.add_argument("--admission-year", type=int, default=2024)
    ap.add_argument("--pdf", action="append", default=[], type=Path)
    ap.add_argument("--rows", type=Path, help="folder of rows saved by an earlier --save-rows (skips OCR)")
    ap.add_argument("--save-rows", type=Path, help="private folder to keep the extracted rows in")
    ap.add_argument("--details", type=Path, help="private folder for per-row results (student data)")
    ap.add_argument("--program-id", help="expected department (PROGRAM ID): flags matched students of others")
    a = ap.parse_args()

    roster = R.load_roster(a.roster, a.admission_year)
    s = roster.stats
    print(f"roster: rows {s['total_rows']}  valid {s['valid_rows']}  invalid {s['invalid_rows']}  unique USNs "
          f"{s['unique_usns']}  duplicate rows {s['duplicate_rows']}  conflicting USNs {s['conflicting_usns']}  "
          f"departments {s['departments']}  problems {s['problems_by_kind']}")
    if a.program_id and a.program_id not in roster.departments():
        print("unknown --program-id for this roster", file=sys.stderr)
        return 2
    repository = Path(__file__).resolve().parents[2]
    for folder in (a.save_rows, a.details):
        if folder:
            if folder.resolve().is_relative_to(repository):
                print("--save-rows/--details hold student data: choose a private folder outside the repository",
                      file=sys.stderr)
                return 2
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for pdf in a.pdf:
        key = re.sub(r"[^A-Za-z0-9]+", "_", pdf.stem).strip("_").lower()
        if a.rows:
            extraction = json.loads((a.rows / f"{key}.json").read_text())
        else:
            if not pdf.is_file():
                print(f"\n=== {pdf.name} === NOT FOUND: not evaluated", file=sys.stderr)
                continue
            extraction = extract(pdf)
            if a.save_rows:
                private_json(a.save_rows / f"{key}.json", extraction)
        matches = report(pdf.name, extraction, roster, a.program_id)
        if a.details:
            private_json(a.details / f"{key}.matches.json", [asdict(m) for m in matches])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
