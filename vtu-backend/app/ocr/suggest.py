"""Which registered student a doubtful row may be about: suggestions for the Dean, who decides. Nothing is ever matched
from these; app/ocr/validation.auto_match (exact IDs only) stays the only automatic match.

An ID is compared after characters OCR often confuses are made equal (O/0, I/1, S/5 ...), so what remains are missing,
extra or wrong characters:
  0 or 1 left   suggested; with 1 left, only if the name does not clearly disagree
  2 left        suggested only if the name agrees (several departments share a roll number)
  otherwise     only a student with exactly the same name, if there is exactly one

one_click says whether the ID itself supports the suggestion (up to 2 characters differ), so that the Dean's "Yes,
correct" beside the scanned row is enough. A suggestion that rests on the name alone needs a typed reason
(services/ocr_review.accept).
"""
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OcrRecord, Student, ValidationStatus
from app.ocr.roster import _SKELETON, name_similarity
from app.ocr.usn_policy import usn_format_ok
from app.ocr.validation import OPEN, _words, row_ids

MAX_SHOWN, MAX_EDITS = 3, 2
SAME_NAME, NAME_DISAGREES = 0.8, 0.6
MIN_ID_LENGTH = 6                       # a shorter fragment is near too many IDs to mean anything


class Registry:
    """Every registered ID, prepared for lookups by near ID and by exact name."""

    def __init__(self, students: list[tuple]):
        self.by_id, self.by_name, self.trie = {}, defaultdict(list), {}
        for usn, number, name in students:
            student = {"usn": usn, "admission_number": number, "name": name}
            self.by_name[tuple(sorted(_words(name)))].append(student)
            for value in {usn, number} - {None}:
                self.by_id[value] = student
                node = self.trie
                for ch in value.translate(_SKELETON):
                    node = node.setdefault(ch, {})
                node.setdefault("", []).append(value)       # "" cannot be a character of an ID

    @classmethod
    def load(cls, db: Session) -> "Registry":
        return cls(db.execute(select(Student.usn, Student.admission_number, Student.name)).tuples().all())

    def near(self, read: str) -> list[tuple[str, int]]:
        """(registered ID, characters missing, extra or wrong) up to MAX_EDITS. IDs share long prefixes, so walking
        them as a tree computes each prefix once and drops a whole cohort as soon as it is too far."""
        word, out = read.translate(_SKELETON), []

        def walk(node, above):
            for value in node.get("", ()):
                if above[-1] <= MAX_EDITS:
                    out.append((value, above[-1]))
            for ch, child in node.items():
                if ch == "":
                    continue
                line = [above[0] + 1]
                for i, c in enumerate(word, 1):
                    line.append(min(line[i - 1] + 1, above[i] + 1, above[i - 1] + (c != ch)))
                if min(line) <= MAX_EDITS:
                    walk(child, line)

        walk(self.trie, list(range(len(word) + 1)))
        return out


def _difference(read: str, known: str) -> str:
    """'IS' missing, '1' read as 'I' ... in words, or '' if the texts are equal."""
    from difflib import SequenceMatcher
    parts = []
    for op, a0, a1, b0, b1 in SequenceMatcher(None, read, known, autojunk=False).get_opcodes():
        if op == "insert":
            parts.append(f"'{known[b0:b1]}' missing")
        elif op == "delete":
            parts.append(f"extra '{read[a0:a1]}'")
        elif op == "replace":
            parts.append(f"'{known[b0:b1]}' read as '{read[a0:a1]}'")
    return ", ".join(parts)


def _candidates(record: OcrRecord, reg: Registry) -> list[dict]:
    name, found = record.extracted_name, {}

    def add(student, read, matches, edits, why, one_click):
        similarity = name_similarity(name, student["name"])
        old = found.get(student["usn"])
        if old is None or edits < old["edits"]:
            found[student["usn"]] = {**student, "read": read, "matches": matches, "name_similarity": similarity,
                                     "edits": edits, "why": why, "one_click": one_click}

    for read in row_ids(record):
        if read in reg.by_id and usn_format_ok(read):
            add(reg.by_id[read], read, read, 0, "this ID is registered", True)
        elif len(read) >= MIN_ID_LENGTH:
            for value, edits in reg.near(read):
                student = reg.by_id[value]
                similarity = name_similarity(name, student["name"]) if name else None
                if edits == 1 and similarity is not None and similarity < NAME_DISAGREES:
                    continue
                # A well-formed ID may simply belong to someone who is not registered: its neighbours are other people.
                if (edits == 2 or usn_format_ok(read)) and (similarity is None or similarity < SAME_NAME):
                    continue
                add(student, read, value, edits, _difference(read, value), True)
    same = reg.by_name.get(tuple(sorted(_words(name)))) if name else None
    if same and len(same) == 1 and same[0]["usn"] not in found:
        read = (row_ids(record) or [None])[0]
        add(same[0], read, same[0]["usn"], MAX_EDITS + 1,
            "same name, but the ID on the list is different" if read else "same name; no ID was read", False)
    out = sorted(found.values(), key=lambda s: (-(s["name_similarity"] >= SAME_NAME), s["edits"], -s["name_similarity"], s["usn"]))
    for s in out:
        if s["edits"] <= MAX_EDITS and name:
            s["why"] += "; the name matches" if s["name_similarity"] >= SAME_NAME else "; the name differs"
    return out[:MAX_SHOWN]


def suggestions(db: Session, records: list[OcrRecord]) -> dict[int, list[dict]]:
    """{record id: up to three candidates, best first} for the open records without a matched student."""
    records = [r for r in records if r.matched_student_usn is None and r.validation_status in OPEN]
    if not records:
        return {}
    reg = Registry.load(db)
    return {r.ocr_record_id: found for r in records if (found := _candidates(r, reg))}


def supports(db: Session, record: OcrRecord, usn: str) -> bool:
    """Whether what OCR read supports this student (one_click), whatever is selected on the record now."""
    return any(s["usn"] == usn and s["one_click"] for s in _candidates(record, Registry.load(db)))
