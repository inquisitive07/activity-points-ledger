"""Fill the empty presentation database (vtu_ledger_main) once: the real students and clubs, plus limited sample activity.

    python scripts/seed_main.py             # start.sh does this; a database that already has students is left alone
    python scripts/seed_main.py --logins    # print the sample logins as JSON (start.sh saves them, git-ignored)

The activity is not inserted by hand. It goes through the services the website uses (claims, club review, Dean decision,
list review, commit), in date order, with their clock set to a past day. So every sample award has passed the same checks
as a genuine one, has its event, document and audit entries, and there is one active award per student and event.

Telling sample from genuine (internal, never a label on a page):
  audit entries   new_values.origin = "initial_setup"
  OCR lists       extracted_metadata.origin = "initial_setup"
  files           storage_key starts with "seed/main/", and the PDF's Subject is "initial_setup"

Settings, from the git-ignored .env.main:
  SAMPLE_PASSWORD   the password of the sample logins
  RESERVED_USNS     students who get a sample login and nothing else: no points, claims or documents
Everything is one transaction. No real name or USN belongs in this file.
"""
import argparse
import hashlib
import heapq
import json
import os
import random
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from sqlalchemy import event as sa_event  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402

import new_real_database as base  # noqa: E402
from app.audit import audit, snapshot  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import (AccountStatus, AuditLog, Club, Department, Document, Event, OcrBatch, OcrBatchStatus,  # noqa: E402
                        OcrRecord, PointLedger, PointRequest, Role, Student, UserAccount, ValidationStatus,
                        student_point_summary)
from app.ocr import pipeline  # noqa: E402
from app.ocr.table import TextLine, rows_from_lines  # noqa: E402
from app.schemas import AccountIn, EventIn, RequestIn  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import accounts, documents, events, ocr, ocr_review  # noqa: E402
from app.services import request_workflow as wf  # noqa: E402
from app.storage import get_storage  # noqa: E402

TARGET, ORIGIN, PREFIX = "vtu_ledger_main", "initial_setup", "seed/main/"
DEAN = "dean@vtu.edu.in"
STUDENTS_PER_DEPARTMENT = 15
SAMPLE_DEPARTMENTS = ("CS", "IS")
PLACEHOLDER_EMAIL = "demo.student."

# Kept free for genuine signed lists: no sample event may have a name like these.
RESERVED_EVENTS = ("rush hours",)

# club: login, then its past events (name, points) oldest first, one upcoming event and one draft
CLUBS = {
    "Astra Robotics": ("astra@vtu.edu.in", [("RoboWars", 40), ("Line Follower Challenge", 20), ("Robo Soccer League", 25),
                       ("Arduino Bootcamp", 10)], ("Drone Building Workshop", 20), ("Maze Solver Trials", 15)),
    "Coding Club": ("coding@vtu.edu.in", [("24-Hour Hackathon", 40), ("Code Sprint", 20), ("Open Source Month", 25),
                    ("Git and GitHub Workshop", 10)], ("Cloud Computing Workshop", 20), ("Algorithms Marathon", 25)),
    "NSS": ("nss@vtu.edu.in", [("Village Service Camp", 40), ("Campus Plantation Day", 20), ("Rural Teaching Week", 25),
            ("Road Safety Walk", 10)], ("Lake Clean-up Drive", 20), ("Health Check-up Camp", 25)),
    "Cultural Activity Team (CAT)": ("cat@vtu.edu.in", [("Inter-College Cultural Meet", 40), ("Street Play Festival", 20),
                                     ("Folk Dance Showcase", 25), ("Poetry Evening", 10)],
                                     ("Classical Music Evening", 20), ("Theatre Workshop", 15)),
    "IEEE RVCE": ("ieee@vtu.edu.in", [("Student Technical Symposium", 40), ("Paper Presentation Contest", 20),
                  ("Embedded Systems Course", 25), ("Research Writing Talk", 10)],
                  ("Internet of Things Workshop", 20), ("Circuit Design Contest", 15)),
    "Entrepreneurship Cell": ("ecell@vtu.edu.in", [("Startup Weekend", 40), ("Business Plan Contest", 20),
                              ("Product Design Course", 25), ("Founder Talk Series", 10)],
                              ("Pitch Day", 20), ("Marketing Challenge", 15)),
}
PAST_DAYS, UPCOMING_DAY, DRAFT_DAY = (-220, -150, -95, -45), 12, 40
# One event for every other club, created by the Dean: (name, points, day). Clubs not named here get an open day.
OTHER_EVENTS = {
    "Ashwa Mobility Foundation": ("Formula Student Showcase", 20, -38), "Team Garuda": ("Efficient Vehicle Expo", 20, -30),
    "Project Jatayu": ("UAV Flight Day", 20, -26), "Team Antariksh": ("Satellite Model Exhibition", 15, 18),
    "Team Chimera": ("Electric Racing Workshop", 15, 21), "Team Helios Racing": ("All-Terrain Vehicle Meet", 15, 24),
    "Team Vyoma": ("Aero Design Workshop", 15, -52), "Team Krushi": ("Farm Technology Fair", 15, 27),
    "Team Dhruva": ("Astronomy Night", 10, -41), "Team Hydra": ("Water Rocket Contest", 10, 30),
    "Frequency Club": ("Signals and Radio Workshop", 10, -48), "RVCE Ham Club": ("Amateur Radio Day", 10, 15),
    "Solar Car Team": ("Solar Energy Seminar", 10, 33), "Anoraniya": ("Nanotechnology Seminar", 10, 20),
    "Accelerate Club": ("Motorsport Quiz", 10, -33), "Chitrak": ("Animation Workshop", 10, 23),
    "Alaap": ("Light Music Concert", 10, -36), "RAAG": ("Instrumental Evening", 10, 26),
    "Footprints": ("Western Dance Contest", 10, -58), "Evoke": ("Fashion Design Show", 10, 29),
    "CARV": ("Drama Production", 15, -62), "F/6.3 Photography": ("Campus Photo Walk", 10, 14),
    "CubeX": ("Speed Cubing Open", 10, -44), "DebSoc": ("Parliamentary Debate", 15, 17),
    "QuizCorp": ("General Quiz Open", 10, -29), "TEDxRVCE": ("Ideas Evening", 10, 35),
    "Kannada Sangha": ("Kannada Literature Day", 15, -55), "NCC": ("Cadet Training Camp", 25, 32),
    "Rotaract Club": ("Book Donation Drive", 10, -47)}
OPEN_EVENTS = [("Blood Donation Drive", 10, -65), ("Yoga Day", 5, 10)]          # non-club events, created by the Dean
REVIEW_LISTS = ("Ashwa Mobility Foundation", "Team Garuda", "Project Jatayu")      # ready / with problems / wrong title
SUPPLEMENTARY = ("Astra Robotics", "NSS", "IEEE RVCE")
VENUES = ("Main Auditorium", "Seminar Hall 1", "Seminar Hall 2", "Open Air Theatre", "Indoor Stadium", "Innovation Centre")
UNREGISTERED = ("State Level Chess Tournament", "Online Python Course", "Inter-College Football Cup", "Science Museum Volunteering")
REASONS = {"NEW_ACTIVITY": ("I took part in {e} and have attached my certificate.", "I volunteered for the whole of {e}.",
                            "I was part of the organising team of {e}."),
           "MISSING_FROM_LIST": ("I attended {e}, but my USN is not on the signed list.",
                                 "My team is on the list for {e}, but my own name was left out."),
           "CORRECTION": ("I completed every session of {e}, but received fewer points than my team.",)}


# --- time ----------------------------------------------------------------------------------------------------------------

class Timeline:
    """Runs the steps in date order, with the services' clock set to each step's time."""

    def __init__(self, today: date):
        self.today, self.now, self._steps, self._n = today, None, [], 0

    def moment(self, day: int, hour: int = 10, minute: int = 0) -> datetime:
        return datetime.combine(self.today + timedelta(days=day), time(hour, minute), timezone.utc)

    def at(self, when: datetime, step) -> None:
        self._n += 1
        heapq.heappush(self._steps, (when, self._n, step))

    def run(self) -> None:
        while self._steps:
            when, _, step = heapq.heappop(self._steps)
            self.now = max(when, self.now or when)
            step()

    @contextmanager
    def clock(self, db):
        timeline = self

        class Day(date):
            @classmethod
            def today(cls):
                return timeline.now.date()

        def stamp(session, *_):
            for row in session.new:
                if isinstance(row, AuditLog):
                    row.created_at, row.new_values = self.now, {**(row.new_values or {}), "origin": ORIGIN}
                elif isinstance(row, UserAccount):
                    row.created_at = self.now
                elif isinstance(row, PointRequest):
                    row.created_at = row.updated_at = self.now
            for row in session.dirty:
                if isinstance(row, PointRequest):
                    row.updated_at = self.now

        sa_event.listen(db, "before_flush", stamp)
        patches = [patch.object(m, "_now", lambda: self.now) for m in (wf, ocr, documents, pipeline)]
        patches += [patch.object(m, "date", Day) for m in (wf, ocr)]
        try:
            for p in patches:
                p.start()
            yield
        finally:
            for p in patches:
                p.stop()
            sa_event.remove(db, "before_flush", stamp)


# --- documents -----------------------------------------------------------------------------------------------------------

def pdf(items: list[tuple], rules: list[tuple] = ()) -> bytes:
    """A one-page A4 PDF. items: (x, y from the top, size, font, text), fonts H Helvetica, B bold, C Courier;
    rules: lines (x0, y0, x1, y1)."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = "\n".join([f"{a} {842 - b} m {c} {842 - d} l S" for a, b, c, d in rules]
                        + [f"BT /{f} {size} Tf {x:.1f} {842 - y:.1f} Td ({esc(t)}) Tj ET" for x, y, size, f, t in items])
    stream = content.encode("latin-1", "replace")
    fonts = " ".join(f"/{k} << /Type /Font /Subtype /Type1 /BaseFont /{n} >>"
                     for k, n in (("H", "Helvetica"), ("B", "Helvetica-Bold"), ("C", "Courier-Bold")))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << {fonts} >> >> >>".encode(),
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream", f"<< /Subject ({ORIGIN}) >>".encode()]
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def centred(y, size, font, words):
    return (max(40, 297 - len(words) * size * 0.27), y, size, font, words)


def certificate(name: str, usn: str, event_name: str, organiser: str, day: date) -> bytes:
    border = [(40, 60, 555, 60), (555, 60, 555, 520), (555, 520, 40, 520), (40, 520, 40, 60)]
    return pdf([centred(130, 26, "B", "Certificate of Participation"), centred(200, 13, "H", "This is to certify that"),
                centred(240, 20, "B", name), centred(266, 12, "H", usn), centred(310, 13, "H", "took part in"),
                centred(345, 18, "B", event_name), centred(380, 12, "H", f"organised by {organiser}"),
                centred(405, 12, "H", f"on {day:%d %B %Y}")], border)


COLUMNS = (("SL NO", 50), ("USN", 110), ("NAME", 235), ("POINTS", 490))
CELL, SCALE = 10, 2.0                     # Courier is 0.6 em wide, so the place of every cell is known exactly


def signed_list(title: str, club: str, day: date, rows: list[dict]) -> tuple[bytes, list[TextLine]]:
    """The PDF of a point list, and the text lines an OCR engine reads from it. A row: id, name, points as printed;
    optional read (the ID as misread) and confidence."""
    heading = [(title, 60, 15), (club, 82, 12), (f"Activity Points List  {day:%d-%m-%Y}", 102, 11)]
    items = [(50, y, size, "B", words) for words, y, size in heading]
    lines = [TextLine(1, words, 0.99, (50 * SCALE, (y - size) * SCALE, (50 + len(words) * size * 0.6) * SCALE, y * SCALE))
             for words, y, size in heading]

    def cell(x, y, words, confidence, read=None):
        items.append((x, y, CELL, "C", words))
        lines.append(TextLine(1, read or words, confidence,
                              (x * SCALE, (y - 8.5) * SCALE, (x + len(words) * 0.6 * CELL) * SCALE, (y + 1.5) * SCALE)))
    for words, x in COLUMNS:
        cell(x, 135, words, 0.99)
    for i, r in enumerate(rows):
        y, confidence = 157 + 20 * i, r.get("confidence", 0.97)
        cell(50, y, str(i + 1), 0.99)
        cell(110, y, r["id"], confidence, r.get("read"))
        cell(235, y, r["name"][:40], confidence)
        if r["points"]:
            cell(490, y, r["points"], 0.99)
    bottom = 157 + 20 * len(rows)
    return pdf(items, [(45, 120, 550, 120), (45, 142, 550, 142), (45, bottom, 550, bottom)]), lines


# --- who gets what (decided before anything is written) -------------------------------------------------------------------

@dataclass
class Award:
    usn: str
    event: tuple            # (club, index into its past events)
    points: int
    route: str = "list"     # list | claim | extra (an additional signed list)
    listed: int = 0         # points on the signed list, when a correction raised them later


@dataclass
class Plan:
    chosen: dict = field(default_factory=dict)                          # department -> USNs
    samples: list = field(default_factory=list)
    awards: list = field(default_factory=list)
    requests: list = field(default_factory=list)                        # (kind, type, usn, event or name)
    busy: set = field(default_factory=set)                              # (usn, event): has an award or a request


def make_plan(students: dict[str, dict], reserved: set[str], rng: random.Random) -> Plan:
    plan, points_of = Plan(), {(c, i): p for c, v in CLUBS.items() for i, (_, p) in enumerate(v[1])}
    load: Counter = Counter()
    by_department = defaultdict(list)
    for usn in sorted(students):
        s = students[usn]
        if s["student_status"] == "ACTIVE" and usn not in reserved:
            by_department[s["department_code"]].append(usn)

    def give(usn, *values):
        for value in values:
            taken = {a.event for a in plan.awards if a.usn == usn}
            ev = min((e for e, p in points_of.items() if p == value and e not in taken), key=lambda e: (load[e], rng.random()))
            load[ev] += 1
            plan.awards.append(Award(usn, ev, value))
            plan.busy.add((usn, ev))

    for code, usns in sorted(by_department.items()):
        if len(usns) < STUDENTS_PER_DEPARTMENT:
            continue                                                    # no real roll (EI): it stays empty
        shuffled = rng.sample(usns, len(usns))
        lateral = [u for u in shuffled if students[u]["entry_type"] == "LATERAL"][:2 if code in SAMPLE_DEPARTMENTS else 1]
        regular = [u for u in shuffled if students[u]["entry_type"] == "REGULAR"][:STUDENTS_PER_DEPARTMENT - len(lateral)]
        plan.chosen[code] = regular + lateral
        patterns = [(40, 40, 20), (40, 20), (40, 40, 20), (40, 40), (40, 40), (40, 40)]
        for i, usn in enumerate(regular):
            give(usn, *(patterns[i] if i < len(patterns) else (rng.choice((10, 20, 25)),)))
        for usn, pattern in zip(lateral, ((40, 25, 10), (20, 10))):
            give(usn, *pattern)
        if code in SAMPLE_DEPARTMENTS:
            plan.samples += regular[:2] + lateral

    department = {u: code for code, usns in plan.chosen.items() for u in usns}
    asked: Counter = Counter()                                          # requests per department, kept even
    asked.update({code: 4 * sum(department[u] == code for u in plan.samples) for code in plan.chosen})
    forced: Counter = Counter()

    def request(kind, rtype, usn, ev):
        plan.requests.append((kind, rtype, usn, ev))
        if usn in plan.samples and forced[usn] < 4:
            forced[usn] += 1                                            # already counted above
        else:
            asked[department[usn]] += 1

    def evenly(candidates, key=lambda c: c.usn):
        return min(candidates, key=lambda c: (asked[department[key(c)]], rng.random()))

    for usn in plan.samples:                                            # one award of each sample student was claimed
        a = [a for a in plan.awards if a.usn == usn][-1]
        a.route = "claim"
        request("approved", "NEW_ACTIVITY", usn, a.event)
    for club in CLUBS:
        mine = [a for a in plan.awards if a.event[0] == club and a.usn not in plan.samples]
        while sum(a.route == "claim" for a in plan.awards if a.event[0] == club) < 4:
            a = evenly([a for a in mine if a.route == "list"])
            a.route = "claim"
            request("approved", "NEW_ACTIVITY", a.usn, a.event)
        if club in SUPPLEMENTARY:
            late = [a for a in mine if a.route == "list"]
            ev = max({a.event for a in late if a.event[1] > 0}, key=lambda e: sum(a.event == e for a in late))
            for _ in range(3):
                a = evenly([a for a in late if a.event == ev and a.route == "list"])
                a.route = "extra"
                request("resolved", "MISSING_FROM_LIST", a.usn, ev)
        a = evenly([a for a in mine if a.route == "list" and a.points == 20])
        a.listed = 10
        request("corrected", "CORRECTION", a.usn, a.event)

    def someone(club, usn=None):
        """A (student, event) of this club without an award or request yet."""
        options = [(u, (club, i)) for u in ([usn] if usn else department) for i in (1, 2, 3) if (u, (club, i)) not in plan.busy
                   and (usn or u not in plan.samples)]
        used = Counter(e for *_, e in plan.requests)
        u, ev = min(options, key=lambda o: (asked[department[o[0]]], used[o[1]], rng.random()))
        plan.busy.add((u, ev))
        return u, ev

    names, n = list(CLUBS), len(CLUBS)
    for i, club in enumerate(names):
        sample = [u for k, u in enumerate(plan.samples) if k % n == i]
        elsewhere = [u for k, u in enumerate(plan.samples) if (k + 2) % n == i]
        third = [u for k, u in enumerate(plan.samples) if (k + 4) % n == i]
        for kind, count, rtypes, own in (("club", 9, ("MISSING_FROM_LIST", "NEW_ACTIVITY"), sample),
                                         ("dean", 3, ("NEW_ACTIVITY", "MISSING_FROM_LIST"), elsewhere),
                                         ("club-rejected", 3, ("NEW_ACTIVITY", "MISSING_FROM_LIST"), third),
                                         ("dean-rejected", 1, ("NEW_ACTIVITY",), ()), ("withdrawn", 1, ("NEW_ACTIVITY",), ())):
            for k in range(count):
                u, ev = someone(club, own[k] if k < len(own) else None)
                request(kind, rtypes[k % len(rtypes)], u, ev)
        for _ in range(3):                                              # corrections waiting for the club
            asked_for = {(u, e) for _, _, u, e in plan.requests}
            a = evenly([a for a in plan.awards if a.event[0] == club and a.event[1] > 0 and a.route == "list"
                        and not a.listed and a.usn not in plan.samples and (a.usn, a.event) not in asked_for])
            request("club", "CORRECTION", a.usn, a.event)
    for i, name in enumerate([*UNREGISTERED, *[OPEN_EVENTS[0][0]] * 6]):
        u = min((u for u in department if u not in plan.samples and (u, name) not in plan.busy), key=lambda u: (asked[department[u]], rng.random()))
        plan.busy.add((u, name))
        request("dean", "NEW_ACTIVITY", u, name)
    return plan


# --- carrying it out -----------------------------------------------------------------------------------------------------

class Setup:
    def __init__(self, db, students: list[dict], password: str, reserved: list[str], today: date):
        self.db, self.rng, self.time = db, random.Random(2024), Timeline(today)
        self.students = {s["usn"]: s for s in students}
        self.reserved, self.password = reserved, password
        self.plan = make_plan(self.students, set(reserved), self.rng)
        self.storage, self.written, self.events, self.lead_of, self.login_of = get_storage(), [], {}, {}, {}
        self.files = 0

    # people
    def user(self, email) -> UserAccount:
        return self.db.get(UserAccount, email)

    def student(self, usn) -> UserAccount:
        return self.user(self.login_of[usn])

    def create_dean(self):
        self.shared_hash = hash_password(self.password)
        self.db.add(UserAccount(email=DEAN, password_hash=self.shared_hash, role=Role.DEAN, account_status=AccountStatus.ACTIVE))
        self.db.flush()
        audit(self.db, DEAN, "DEAN_ACCOUNT_CREATED", "user_account", new_values={"email": DEAN})

    def login(self, sample: bool, **account) -> str:
        """An account made by the Dean. A sample login then gets the shared password; any other keeps its random first
        password, which is not kept anywhere."""
        email = accounts.create(self.db, self.user(DEAN), AccountIn(**account)).email
        if sample:
            self.user(email).password_hash = self.shared_hash
            audit(self.db, email, accounts.PASSWORD_CHANGED, "user_account", new_values={"email": email})
        return email

    def create_logins(self):
        for code in self.plan.chosen:
            self.login(True, role="HOD", department_code=code, email=f"hod.{code.lower()}@vtu.edu.in")
        clubs = {c.club_name: c for c in self.db.scalars(select(Club))}
        for name, (email, *_) in CLUBS.items():
            self.lead_of[name] = self.login(True, role="CLUB_LEAD", club_id=clubs[name].club_id, email=email)
        samples = [*self.reserved, *self.plan.samples]
        for usn in [*samples, *sorted({r[2] for r in self.plan.requests} - set(samples))]:
            self.login_of[usn] = self.login(usn in samples, role="STUDENT", student_usn=usn)

    # events
    def add_event(self, key, name, club: Club | None, creator: str, points, day: int, final: str):
        if any(r in name.lower() for r in RESERVED_EVENTS):
            raise SystemExit(f"'{name}' is reserved for a genuine signed list.")
        when = self.time.today + timedelta(days=day)
        first = when.year if when.month >= 8 else when.year - 1
        hour = self.rng.choice((9, 10, 14))

        def create():
            user = self.user(creator)
            ev = events.create(self.db, user, EventIn(
                event_name=name, event_date=when, start_time=time(hour), end_time=time(hour + 3), venue=self.rng.choice(VENUES),
                standard_points=Decimal(points), academic_year=f"{first}-{(first + 1) % 100:02d}",
                description=f"{name}, organised by {club.club_name if club else 'the college'}. Open to all departments.",
                club_id=club.club_id if club else None))
            self.events[key] = ev
        at = self.time.at
        created = min(day - 25, -3)
        at(self.time.moment(created, 9), create)
        for status, on in (("PUBLISHED", created + 2), ("COMPLETED", day + 1), ("CLOSED", -60)):
            if final == "DRAFT":
                break
            at(self.time.moment(on, 11), lambda s=status: events.change_status(self.db, self.user(creator), self.events[key].event_id, s))
            if final == status:
                break

    # files
    def upload(self, email: str, kind: str, event_id: int | None, file_name: str, data: bytes) -> Document:
        self.files += 1
        key = f"{PREFIX}{self.files:04d}-{hashlib.sha256(data).hexdigest()[:16]}.pdf"
        self.storage.put(key, data)
        self.written.append(key)
        doc = Document(event_id=event_id, document_type=kind, file_name=file_name, storage_key=key, mime_type="application/pdf",
                       file_size_bytes=len(data), file_hash=hashlib.sha256(data).hexdigest(), uploaded_by=email,
                       uploaded_at=self.time.now, document_status="ACTIVE")
        self.db.add(doc)
        self.db.flush()
        audit(self.db, email, "DOCUMENT_UPLOADED", "document", doc.document_id, new_values=snapshot(doc, *documents.FIELDS))
        return doc

    def certificate_of(self, usn: str, ev: Event | None, name: str) -> Document:
        organiser = self.db.get(Club, ev.club_id).club_name if ev is not None and ev.club_id else "the organisers"
        day = ev.event_date if ev is not None else self.time.now.date() - timedelta(days=12)
        return self.upload(self.login_of[usn], "CERTIFICATE", ev.event_id if ev else None, f"{name} certificate.pdf",
                           certificate(self.students[usn]["name"].title(), usn, name, organiser, day))

    # signed lists
    def read_list(self, ev: Event, rows: list[dict], title: str | None = None, file_name: str | None = None) -> OcrBatch:
        club = self.db.get(Club, ev.club_id).club_name
        data, lines = signed_list(title or ev.event_name, club, ev.event_date, rows)
        batch = self.start_batch(ev, data, file_name or f"{ev.event_name} signed list.pdf")
        pipeline._store(self.db, batch.ocr_batch_id, self.db.get(Document, batch.document_id), rows_from_lines(lines, 1), "paddleocr")
        return batch

    def start_batch(self, ev: Event, data: bytes, file_name: str) -> OcrBatch:
        dean = self.user(DEAN)
        doc = self.upload(DEAN, "SIGNED_POINT_LIST", ev.event_id, file_name, data)
        batch = ocr.create_batch(self.db, dean, doc.document_id)
        batch.extracted_metadata = {**(batch.extracted_metadata or {}), "origin": ORIGIN}
        batch.status = OcrBatchStatus.PROCESSING
        self.db.flush()
        audit(self.db, DEAN, "OCR_BATCH_PROCESSING", "ocr_batch", batch.ocr_batch_id, old_values={"status": "QUEUED"},
              new_values={"status": "PROCESSING"})
        return batch

    def commit(self, batch: OcrBatch, ev: Event):
        dean, records = self.user(DEAN), select(OcrRecord).where(OcrRecord.ocr_batch_id == batch.ocr_batch_id)
        ocr.confirm_valid(self.db, dean, batch.ocr_batch_id, None)
        for r in self.db.scalars(records.where(OcrRecord.validation_status == ValidationStatus.EXCEPTION)).all():
            ocr.dismiss(self.db, dean, r.ocr_record_id, "NOT_REGISTERED", None)
        confirmed = self.db.scalars(records.where(OcrRecord.validation_status == ValidationStatus.CONFIRMED)).all()
        unusual = [g["points"] for g in ocr_review.points_check(confirmed, ev) if g["flags"]]
        ocr.commit_batch(self.db, dean, batch.ocr_batch_id, acknowledged_points=unusual)

    def row(self, usn: str, points, **extra) -> dict:
        return {"id": usn, "name": self.students[usn]["name"].title(), "points": str(points),
                "confidence": round(self.rng.uniform(0.94, 0.99), 3), **extra}

    def award_list(self, key, route: str):
        rows = [self.row(a.usn, a.listed or a.points) for a in self.plan.awards if a.event == key and a.route == route]
        ev = self.events[key]
        if not rows:
            return
        if route == "list" and key[1] % 2:
            rows.append({"id": self.unknown_id(), "name": "Visiting Student", "points": str(rows[0]["points"])})
        name = f"{ev.event_name} additional list.pdf" if route == "extra" else None
        self.commit(self.read_list(ev, rows, file_name=name), ev)

    def unknown_id(self) -> str:
        return next(i for n in range(999, 0, -1) if (i := f"1RV24CS{n:03d}") not in self.students)

    def review_lists(self):
        def event_of(club):
            return self.events[("other", club)]
        everyone = [u for usns in self.plan.chosen.values() for u in usns if u not in self.plan.samples]
        groups = [self.rng.sample(everyone, n) for n in (12, 15, 13)]
        ready, problems, retitled = (event_of(c) for c in REVIEW_LISTS)
        batch = self.read_list(ready, [self.row(u, 20) for u in groups[0]])
        ocr.confirm_valid(self.db, self.user(DEAN), batch.ocr_batch_id, None)
        rows = [self.row(u, 20) for u in groups[1]]
        rows[2]["read"] = "I" + rows[2]["id"][1:]                       # 1RV read as IRV
        rows[5]["points"] = ""
        rows[7]["confidence"] = 0.71
        rows[9].update(id=self.unknown_id(), name="Visiting Student")
        rows[11]["name"] = "Illegible Name"
        self.read_list(problems, rows)
        self.read_list(retitled, [self.row(u, 20) for u in groups[2]], title="Farm Technology Fair")

    def failed_list(self):
        ev = self.events[("other", "Team Vyoma")]
        batch = self.start_batch(ev, pdf([(60, 90, 16, "B", ev.event_name), (60, 120, 12, "H", "Covering letter. The list is attached separately.")]),
                                 f"{ev.event_name} covering letter.pdf")
        try:
            rows_from_lines([TextLine(1, ev.event_name, 0.99, (120, 150, 500, 180))], 1)
        except Exception as exc:
            batch.status, batch.error_message, batch.completed_at = OcrBatchStatus.FAILED, str(exc), self.time.now
        self.db.flush()
        audit(self.db, DEAN, "OCR_BATCH_FAILED", "ocr_batch", batch.ocr_batch_id, old_values={"status": "PROCESSING"},
              new_values=snapshot(batch, "status", "error_message"))

    # claims
    def claim(self, kind: str, rtype: str, usn: str, key):
        t, rng, state = self.time, self.rng, {}
        club = key[0] if isinstance(key, tuple) else None
        day = PAST_DAYS[key[1]] + 2 * list(CLUBS).index(club) if club else 0
        start = {"approved": day + 12, "resolved": day + 12, "corrected": day + 12, "club-rejected": day + 13,
                 "dean-rejected": day + 13, "withdrawn": day + 14, "club": -rng.randint(1, 13),
                 "dean": -rng.randint(9, 20) if club else -rng.randint(2, 12)}[kind]

        def when(extra):
            return t.moment(start + extra, rng.randint(4, 13), rng.randint(0, 59))

        def submit():
            ev = self.events.get(key)
            name = ev.event_name if ev else key
            award = self.db.scalar(select(PointLedger).where(PointLedger.usn == usn, PointLedger.event_id == ev.event_id,
                                                             PointLedger.status == "ACTIVE")) if rtype == "CORRECTION" else None
            points = award.points_awarded + 10 if award else ev.standard_points if ev else Decimal(rng.choice((10, 15, 20)))
            doc = self.certificate_of(usn, ev, name)
            state["doc"] = doc
            state["req"] = wf.submit(self.db, self.student(usn), RequestIn(
                request_type=rtype, event_id=ev.event_id if ev else None, claimed_event_name=None if ev else name,
                claimed_points=points, reason=rng.choice(REASONS[rtype]).format(e=name),
                correction_of_ledger_id=award.ledger_id if award else None))
            documents.attach_to_request(self.db, self.student(usn), state["req"].request_id, doc.document_id)

        def review(action, comment):
            wf.club_review(self.db, self.user(self.lead_of[club]), state["req"].request_id, action, comment)

        def decide(action, comment):
            wf.dean_review(self.db, self.user(DEAN), state["req"].request_id, action, comment)
            if action == "APPROVE":                                      # the certificate backs the award as well
                award = wf.active_award(self.db, usn, state["req"].event_id)
                documents.attach_to_ledger(self.db, self.student(usn), award.ledger_id, state["doc"].document_id)

        t.at(when(0), submit)
        if kind in ("approved", "corrected", "dean", "dean-rejected") and club:
            t.at(when(2), lambda: review("VERIFY", rng.choice(("Checked against our attendance sheet.", "Confirmed by the event coordinator.",
                                                              "Registered and present on the day."))))
        if kind in ("approved", "corrected"):
            t.at(when(4), lambda: decide("APPROVE", "Approved."))
        if kind == "club-rejected":
            t.at(when(2), lambda: review("REJECT", rng.choice(("Not on our attendance sheet.", "Registered, but did not attend."))))
        if kind == "dean-rejected":
            t.at(when(4), lambda: decide("REJECT", "The certificate does not show the event date. Please submit it again."))
        if kind == "withdrawn":
            t.at(when(1), lambda: wf.withdraw(self.db, self.student(usn), state["req"].request_id))

    def evidence(self, usn: str):
        """A certificate added to an award from a signed list (no new points), and a private archive document."""
        award = self.db.scalar(select(PointLedger).where(PointLedger.usn == usn, PointLedger.source_type == "BULK_APPROVAL",
                                                         PointLedger.status == "ACTIVE").limit(1))
        if award is not None:
            ev = self.db.get(Event, award.event_id)
            doc = self.certificate_of(usn, ev, ev.event_name)
            documents.attach_to_ledger(self.db, self.student(usn), award.ledger_id, doc.document_id)
        name = self.students[usn]["name"].title()
        self.upload(self.login_of[usn], "OTHER", None, "Internship letter.pdf",
                    pdf([(60, 90, 16, "B", "Internship completion letter"), (60, 125, 12, "H", name), (60, 145, 12, "H", usn)]))

    def club_files(self, key):
        ev, email = self.events[key], self.lead_of[key[0]]
        names = [self.students[a.usn]["name"].title() for a in self.plan.awards if a.event == key][:25]
        self.upload(email, "ATTENDANCE_SHEET", ev.event_id, f"{ev.event_name} attendance.pdf",
                    pdf([(60, 80, 16, "B", ev.event_name), (60, 102, 12, "H", f"Attendance, {ev.event_date:%d-%m-%Y}")]
                        + [(60, 135 + 22 * i, 11, "H", f"{i + 1}.  {n}") for i, n in enumerate(names)]))
        self.upload(email, "REPORT", ev.event_id, f"{ev.event_name} report.pdf",
                    pdf([(60, 80, 16, "B", f"{ev.event_name}: event report"), (60, 110, 12, "H", f"Date: {ev.event_date:%d %B %Y}"),
                         (60, 130, 12, "H", f"Venue: {ev.venue}"), (60, 150, 12, "H", "The event was completed as planned.")]))

    def build(self):
        t, clubs = self.time, {c.club_name: c for c in self.db.scalars(select(Club))}
        for club, (email, past, upcoming, draft) in CLUBS.items():
            shift = 2 * list(CLUBS).index(club)
            for i, (name, points) in enumerate(past):
                key, day = (club, i), PAST_DAYS[i] + shift
                self.add_event(key, name, clubs[club], email, points, day, "COMPLETED" if i else "CLOSED")
                t.at(t.moment(day + 3, 8), lambda k=key: self.club_files(k))
                t.at(t.moment(day + 9, 8), lambda k=key: self.award_list(k, "list"))
                t.at(t.moment(day + 20, 8), lambda k=key: self.award_list(k, "extra"))
            self.add_event((club, "next"), upcoming[0], clubs[club], email, upcoming[1], UPCOMING_DAY + shift, "PUBLISHED")
            self.add_event((club, "draft"), draft[0], clubs[club], email, draft[1], DRAFT_DAY + shift, "DRAFT")
        for name, club in clubs.items():
            if name not in CLUBS:
                title, points, day = OTHER_EVENTS.get(name, (f"{name} Open Day", 10, 25))
                self.add_event(("other", name), title, club, DEAN, points, day, "COMPLETED" if day < 0 else "PUBLISHED")
        for title, points, day in OPEN_EVENTS:
            self.add_event(title, title, None, DEAN, points, day, "COMPLETED" if day < 0 else "PUBLISHED")
        for request in self.plan.requests:
            self.claim(*request)
        for usn in self.plan.samples:
            t.at(t.moment(-24, 9), lambda u=usn: self.evidence(u))
        t.at(t.moment(-4, 9), self.failed_list)
        t.at(t.moment(-1, 15), self.review_lists)


def fill(db, departments: list[tuple], students: list[tuple], password: str, reserved: list[str], today: date | None = None) -> dict:
    """Everything, into an empty database. The caller commits; if anything fails, the files written are removed."""
    rows = [dict(zip(base.COLUMNS, s)) for s in students]
    for s in rows:                                                      # a made-up address of an earlier import: not known
        if s["email"].startswith(PLACEHOLDER_EMAIL):
            s["email"] = f"{s['usn'].lower()}@students.invalid"
    students = [tuple(s[c] for c in base.COLUMNS) for s in rows]
    missing = [u for u in reserved if u not in {s["usn"] for s in rows if s["student_status"] == "ACTIVE"}]
    if missing:
        raise SystemExit(f"{len(missing)} USN(s) in RESERVED_USNS are not active students on the roll. Check .env.main.")
    setup = Setup(db, rows, password, reserved, today or datetime.now(timezone.utc).date())
    t = setup.time
    try:
        with t.clock(db):
            t.at(t.moment(-300, 6), lambda: base.fill(db, departments, students))
            t.at(t.moment(-299, 6), setup.create_dean)
            t.at(t.moment(-299, 7), setup.create_logins)
            t.at(t.moment(-299, 8), setup.build)
            t.run()
            db.flush()
    except BaseException:
        for key in setup.written:
            setup.storage.discard(key)
        raise
    count = lambda model: db.scalar(select(func.count()).select_from(model))      # noqa: E731
    return {"students": count(Student), "logins": count(UserAccount), "events": count(Event), "documents": count(Document),
            "requests": count(PointRequest), "awards": count(PointLedger), "lists": count(OcrBatch)}


def sample_logins(db, password: str, reserved: list[str]) -> dict:
    """The sample logins, from the database: the accounts the setup gave the shared password."""
    emails = select(AuditLog.user_email).where(AuditLog.new_values["origin"].astext == ORIGIN,
                                               AuditLog.action.in_((accounts.PASSWORD_CHANGED, "DEAN_ACCOUNT_CREATED")))
    people = db.scalars(select(UserAccount).where(UserAccount.email.in_(emails), UserAccount.account_status == "ACTIVE")
                        .order_by(UserAccount.email)).all()
    of = lambda role: [u for u in people if u.role == role]                        # noqa: E731
    summary = {r.usn: r for r in db.execute(select(student_point_summary).where(
        student_point_summary.c.usn.in_([u.student_usn for u in of(Role.STUDENT)])))}

    def student(u: UserAccount) -> dict:
        s, points = db.get(Student, u.student_usn), summary[u.student_usn]
        state = "target reached" if points.target_reached else "in progress" if points.earned_points else "no points yet"
        return {"label": s.name.title(), "detail": f"{s.department_code} · {s.entry_type.title()} entry · {state} "
                f"({points.earned_points:.0f} of {points.required_points:.0f})", "id": s.usn}
    students = sorted(of(Role.STUDENT), key=lambda u: (reserved.index(u.student_usn) if u.student_usn in reserved else 99, u.student_usn))
    return {"password": password, "groups": [
        {"title": "Students", "logins": [student(u) for u in students]},
        {"title": "Dean", "logins": [{"label": "Dean", "detail": "All departments and clubs", "id": u.email} for u in of(Role.DEAN)]},
        {"title": "Heads of department", "logins": [{"label": u.department_code, "detail": db.get(Department, u.department_code).department_name,
                                                     "id": u.email} for u in of(Role.HOD)]},
        {"title": "Clubs", "logins": [{"label": db.get(Club, u.club_id).club_name, "detail": "Club lead", "id": u.email}
                                      for u in of(Role.CLUB_LEAD)]}]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logins", action="store_true", help="print the sample logins as JSON; writes nothing")
    a = ap.parse_args()
    password = os.environ.get("SAMPLE_PASSWORD", "")
    reserved = [u.strip().upper() for u in os.environ.get("RESERVED_USNS", "").split(",") if u.strip()]
    with SessionLocal() as db:
        connected = db.execute(text("SELECT current_database()")).scalar()
        if connected != TARGET:
            print(f"Refusing: connected to {connected!r}, not {TARGET!r}.", file=sys.stderr)
            return 2
        if not password:
            print("SAMPLE_PASSWORD is not set in .env.main.", file=sys.stderr)
            return 2
        if a.logins:
            print(json.dumps(sample_logins(db, password, reserved), ensure_ascii=False, indent=1))
            return 0
        if db.scalar(select(func.count()).select_from(Student)):
            print("The database is already filled: nothing added.")
            return 0
        departments, students = base.read_source()
        if not students:
            print("No student roll was found (vtu_ledger_frontend).", file=sys.stderr)
            return 1
        counts = fill(db, departments, students, password, reserved)
        db.commit()
        print("Created: " + ", ".join(f"{n} {what}" for what, n in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
