"""Event and club association of a signed list (CLAUDE.md 9.4): what the document names, and how that compares with
the event/club the Dean associated with it.

OCR proposes, the database suggests, the Dean decides. Nothing here creates, selects or changes an EVENT or CLUB, and
nothing here is a confidence score: every result is a level (EXACT / PARTIAL) with a sentence saying why.

Two separate steps:

  extract_candidates(lines)   Names the document itself appears to use, with the evidence for each one: a quoted
                              title, an "our event X" / "participants of X" / "X, organised by" phrase, the subject
                              line, a heading repeated on several lines, a "... Club" / "... Sangha" phrase, a
                              letterhead line, an "organised by X" phrase. Organisations that are NOT the organiser
                              (sponsors, partners, the institution, departments) are listed separately as excluded,
                              so the first organisation on the page is never taken for the organising club.
  compare(a, b) / appears_in  How two names relate: EXACT (same words, ignoring case, spacing, punctuation and the
                              RVCE / R.V.C.E. / RV College of Engineering spellings), or PARTIAL (same name apart from
                              an edition or year, one name inside the other, an abbreviation, or most significant words
                              shared). PARTIAL is a suggestion for the Dean, never a match.

PROPOSED IMPLEMENTATION DECISIONS (heuristics, not source requirements; awaiting project-owner approval): the phrase
patterns, the generic-word lists and the PARTIAL rules below.
"""
import re
import unicodedata
from dataclasses import dataclass, field

STOP = {"the", "of", "and", "a", "an", "for", "by", "at", "in", "on", "to", "our", "with"}
# Words that say what kind of thing a name is, not which one: a name made only of these identifies nothing.
GENERIC = {
    "activity", "activities", "point", "points", "list", "lists", "student", "students", "participant",
    "participants", "aicte", "request", "event", "events", "overview", "description", "details", "detail", "report",
    "sl", "no", "usn", "name", "names", "date", "subject", "dean", "affairs", "college", "engineering", "rvce",
    "university", "institute", "institution", "president", "secretary", "vice", "chair", "chairperson", "pictures",
    "photos", "signature", "members", "member", "faculty", "coordinator", "coordinators", "principal", "sir", "madam",
    "respected", "thanking", "regards", "yours", "faithfully", "sincerely", "club", "clubs", "services", "service",
    "india", "bengaluru", "bangalore", "karnataka", "road", "mysore", "mysuru", "post", "team", "unit", "society",
    "sangha", "chapter", "forum", "cell", "association", "council", "collective", "organizer", "organiser",
    "organizing", "organising", "committee", "day", "days", "online", "offline", "total", "attached", "herewith",
    "hod", "head", "department", "staff", "advisor", "convener", "convenor", "office", "bearers", "core", "lead",
}
CLUB_WORDS = {"club", "sangha", "society", "chapter", "forum", "cell", "association", "council", "collective"}
INSTITUTION_WORDS = ("college of engineering", "university", "institute of", "autonomous", "vidyaniketan", "rv college",
                     "r v college")
ALIASES = (("rashtreeya vidyalaya college of engineering", "rvce"), ("r v college of engineering", "rvce"),
           ("rv college of engineering", "rvce"), ("r v c e", "rvce"))
ROMAN = {"ii", "iii", "iv", "vi", "vii", "viii", "ix", "x", "xi", "xii"}
MAX_CANDIDATES = 5
LETTERHEAD_LINES = 6


# --- names ------------------------------------------------------------------------------------------------------

def _plain(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    # Dotted initials are one word: R.V.C.E. -> RVCE, R.V. College -> RV College.
    return re.sub(r"\b([A-Za-z])\.(?=[A-Za-z]\b)", r"\1", text)


def name_key(text: str | None) -> str:
    """The comparable form of a name: ASCII, lower case, punctuation as spaces, RVCE spellings unified, a word that is
    repeated straight after itself removed (OCR often reads a letterhead twice)."""
    words = re.sub(r"[^a-z0-9]+", " ", _plain(text).casefold()).split()
    k = f" {' '.join(words)} "
    for long, short in ALIASES:
        k = k.replace(f" {long} ", f" {short} ")
    out = []
    for w in k.split():
        if not out or out[-1] != w:
            out.append(w)
    return " ".join(out)


def _significant(key: str) -> list[str]:
    return [w for w in key.split() if w not in STOP]


def _identifying(key: str) -> list[str]:
    """The words that identify which event/club is meant (not "club", "event", "of", "rvce" ...)."""
    return [w for w in key.split() if w not in STOP and w not in GENERIC]


def base_key(key: str) -> str:
    """The name without a trailing edition or year: 'rush hours 6 0' -> 'rush hours', 'robowars 2026' -> 'robowars'."""
    words = key.split()
    while words and (words[-1].isdigit() or words[-1] in ROMAN or re.fullmatch(r"\d+(st|nd|rd|th)", words[-1])
                     or words[-1] in ("edition", "season")):
        words.pop()
    return " ".join(words)


def _contains(text_key: str, key: str) -> bool:
    return bool(key) and f" {key} " in f" {text_key} "


def _count(text_key: str, key: str) -> int:
    return f" {text_key} ".count(f" {key} ") if key else 0


def _initials(key: str) -> str:
    return "".join(w[0] for w in _significant(key) if w)


def compare(a: str, b: str) -> tuple[str, str] | None:
    """How the names a and b relate: ("EXACT" | "PARTIAL", why), or None when they are unrelated."""
    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return None
    if ka == kb:
        return "EXACT", "same name, ignoring case, spacing and punctuation"
    ba, bb = base_key(ka), base_key(kb)
    if ba and ba == bb and _identifying(ba):
        return "PARTIAL", f"same name apart from the edition or year ('{a}' / '{b}')"
    short, long = (ka, kb) if len(ka) <= len(kb) else (kb, ka)
    if _identifying(short) and _contains(long, short):
        return "PARTIAL", f"'{short}' is part of '{long}'"
    for one, other in ((ka, kb), (kb, ka)):
        if " " not in one and 2 <= len(one) <= 8 and len(_significant(other)) >= 2 and one == _initials(other):
            return "PARTIAL", f"'{one.upper()}' could be an abbreviation of '{other}'"
    ia, ib = set(_identifying(ka)), set(_identifying(kb))
    shared = ia & ib
    if len(shared) >= 2 and len(shared) / min(len(ia), len(ib)) >= 0.6:
        return "PARTIAL", f"shares the words {', '.join(sorted(shared))}"
    return None


def appears_in(text_key: str, name: str) -> tuple[str, str, int] | None:
    """Whether a registered name appears in the document text: ("EXACT" | "PARTIAL", why, mentions) or None."""
    k = name_key(name)
    if _contains(text_key, k):
        n = _count(text_key, k)
        return "EXACT", f"'{name}' appears in the document text ({_times(n)})", n
    b = base_key(k)
    if b and b != k and _identifying(b) and _contains(text_key, b):
        n = _count(text_key, b)
        return "PARTIAL", f"'{b}' appears ({_times(n)}), but not the full name '{name}'", n
    return None


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


# --- candidates -------------------------------------------------------------------------------------------------

_TOKEN = r"[A-Z0-9][\w'’&.\-]*"
_LINK = r"(?:of|the|and|&|for|de|a|OF|THE|AND|FOR)"
NAME = rf"{_TOKEN}(?:[ \t]+(?:{_TOKEN}|{_LINK}))*"          # one line only: never crosses a line break
_DASH = r"[-–—:]"
_Q_OPEN, _Q_CLOSE = r"[\"“”']{1,2}", r"[\"“”']{1,2}"

EVENT_PATTERNS = (
    (re.compile(rf"(?i:\b(?:our|the|this)[ \t]+event)[ \t]*{_DASH}?[ \t]*[\"“]?(?P<n>{NAME})"), "named as 'our event'"),
    (re.compile(rf"(?i:\bevent[ \t]+(?:titled|named|called))[ \t]*[\"“]?(?P<n>{NAME})"), "named as the event title"),
    (re.compile(rf"(?i:\bparticipants[ \t]+of)[ \t]+(?:(?i:the[ \t]+event)[ \t]*{_DASH}?[ \t]*)?[\"“]?(?P<n>{NAME})"),
     "named as the event the participants took part in"),
    (re.compile(rf"(?P<n>{NAME}),?[ \t]+(?i:(?:was[ \t]+)?(?:organi[sz]ed|conducted|hosted))[ \t]+(?i:by)"),
     "described as organised by someone"),
    (re.compile(rf"(?i:\bsubject)[ \t]*:[^\n]*?[ \t]{_DASH}[ \t]*[\"“]?(?P<n>{NAME})"), "named in the subject line"),
)
QUOTED = re.compile(r"[\"“”]\s*([A-Za-z0-9][^\"“”\n]{1,80}?)\s*[\"“”]")
# "Rush Hours 6.0 - Rotaract Club of RVCE - Activity Points List": a title whose last dash-separated part is a list
# heading names the event in its first part (unless that part is itself a club or society name).
TITLE_SPLIT = re.compile(r"[ \t]+[-–—][ \t]+")
LIST_HEADING = re.compile(r"(?i)(?:activity[ \t]+)?(?:points?|participants?|participation|attendance|winners?)"
                          r"(?:[ \t]+points?)?[ \t]+(?:list|sheet)|signed[ \t]+(?:point[ \t]+)?list")
CLUB_KW = r"(?:Club|CLUB|Sangha|SANGHA|Society|SOCIETY|Chapter|CHAPTER|Forum|FORUM|Cell|CELL|Association|ASSOCIATION|Council|COUNCIL|Collective|COLLECTIVE)"
CLUB_PHRASE = re.compile(rf"(?P<n>(?:{_TOKEN}[ \t]+){{1,4}}{CLUB_KW}(?:[ \t]+(?:of|OF)(?:[ \t]+(?:{_TOKEN}|of|OF)){{1,6}})?)")
ORGANISER = re.compile(rf"(?i:organi[sz]ed|conducted|hosted)[ \t]+(?i:by)[ \t]+(?:(?i:the)[ \t]+)?(?P<n>{NAME})")
NOT_ORGANISER = (
    (re.compile(rf"(?i:sponsored|supported|powered|funded)[ \t]+(?i:by)[ \t]+(?:(?i:the)[ \t]+)?(?P<n>{NAME})"),
     "SPONSOR", "named as a sponsor or supporter, not as the organiser"),
    (re.compile(rf"(?i:in[ \t]+(?:collaboration|association|partnership)[ \t]+with)[ \t]+(?:(?i:the)[ \t]+)?(?P<n>{NAME})"),
     "PARTNER", "named as a partner, not as the organiser"),
    (re.compile(rf"(?P<n>(?i:department)[ \t]+(?i:of)[ \t]+{NAME})"), "DEPARTMENT", "a department, not a club"),
)
LEAD_STOP = {"the", "our", "by", "rtr", "dear", "respected", "from", "to", "organised", "organized", "president",
             "secretary", "chair", "event", "and", "with", "for", "sponsored", "engineering", "college", "of", "a",
             "subject", "request", "members", "member", "participants", "points", "activity", "aicte", "this"}


@dataclass
class Candidate:
    variants: dict = field(default_factory=dict)            # display text -> times seen
    evidence: list = field(default_factory=list)
    mentions: int = 0

    @property
    def text(self) -> str:
        # The spelling seen most often; mixed case before ALL CAPS; then the shorter one.
        return max(self.variants, key=lambda v: (self.variants[v], not v.isupper(), -len(v)))

    def add(self, text: str, evidence: str | None, count: bool = True):
        self.variants[text] = self.variants.get(text, 0) + (1 if count else 0)
        if evidence and evidence not in self.evidence:
            self.evidence.append(evidence)


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" \t.,;:-–—'\"“”()")
    words = text.split()
    while words and words[0].casefold().strip(".") in LEAD_STOP:
        words.pop(0)
    while words and words[-1].casefold() in STOP:
        words.pop()
    return " ".join(words)


def _institution(key: str) -> bool:
    return key == "rvce" or any(w in f" {key} " for w in INSTITUTION_WORDS) or key.startswith("rvce ") and \
        not (set(key.split()) & CLUB_WORDS)


def _clubish(key: str) -> bool:
    return bool(set(key.split()) & CLUB_WORDS)


def _club_core(key: str) -> str:
    """What identifies a club: 'rotaract club of rvce' -> 'rotaract', 'raag club' -> 'raag'."""
    return " ".join(w for w in key.split() if w not in STOP and w not in CLUB_WORDS and w != "rvce")


def _contact_like(text: str) -> bool:
    """A phone number, address code, e-mail or web address: a number of 3+ digits that is not a year, '@' or 'www'."""
    if re.search(r"@|www|https?:|\.(?:com|in|org|edu)\b", text, re.I):
        return True
    return any(not re.fullmatch(r"(19|20)\d\d", n) for n in re.findall(r"\d{3,}", text))


def _usable_event(text: str) -> bool:
    k = name_key(text)
    words = _significant(k)
    return (bool(_identifying(k)) and 1 <= len(words) <= 8 and any(c.isalpha() for c in k) and not _contact_like(text)
            and not _clubish(k) and not _institution(k) and not re.fullmatch(r"[\d ]+", k))


def extract_candidates(lines: list[str]) -> dict:
    """{"events": [...], "clubs": [...], "excluded": [...]} named by the document. Each candidate is
    {"text", "mentions", "evidence": [sentences]}, best first; excluded is [{"text", "role", "reason"}]."""
    lines = [re.sub(r"\s+", " ", unicodedata.normalize("NFKC", l or "")).strip() for l in lines]
    lines = [l for l in lines if l]
    text_key = name_key(" ".join(lines))
    flat = " ".join(lines)
    events: dict[str, Candidate] = {}
    clubs: dict[str, Candidate] = {}
    excluded: dict[str, dict] = {}

    def add_event(raw: str, evidence: str):
        text = _clean(raw)
        if not _usable_event(text):
            return
        k = name_key(text)
        events.setdefault(base_key(k) or k, Candidate()).add(text, evidence)

    def add_club(raw: str, evidence: str | None, count: bool = True):
        text = _clean(raw)
        k = name_key(text)
        core = _club_core(k)
        if not core or not _identifying(core) or _institution(k) or len(core.split()) > 5:
            return
        clubs.setdefault(core, Candidate()).add(text, evidence, count)

    def exclude(raw: str, role: str, reason: str):
        text = _clean(raw)
        if role == "INSTITUTION" and (_contact_like(text) or any(e["role"] == role for e in excluded.values())):
            return                                           # the institution is listed once
        if text and name_key(text) and name_key(text) not in excluded:
            excluded[name_key(text)] = {"text": text, "role": role, "reason": reason}

    for m in QUOTED.finditer(flat):                          # quoted titles may run over a line break
        if len(m.group(1).split()) <= 10:
            add_event(m.group(1), "quoted in the document")
    for i, line in enumerate(lines):
        parts = TITLE_SPLIT.split(line)
        if len(parts) >= 2 and LIST_HEADING.fullmatch(parts[-1].strip()) and not CLUB_PHRASE.fullmatch(parts[0].strip()):
            add_event(parts[0], "named in the list title")
        for pattern, evidence in EVENT_PATTERNS:
            for m in pattern.finditer(line):
                add_event(m.group("n"), evidence)
        for m in ORGANISER.finditer(line):
            k = name_key(_clean(m.group("n")))
            if _institution(k):
                exclude(m.group("n"), "INSTITUTION", "the institution, not a club")
            else:
                add_club(m.group("n"), "named as the organiser ('organised by ...')", count=False)
        for pattern, role, reason in NOT_ORGANISER:
            for m in pattern.finditer(line):
                exclude(m.group("n"), role, reason)
        for m in CLUB_PHRASE.finditer(line):
            add_club(m.group("n"), "on the letterhead" if i < LETTERHEAD_LINES else None)
        k = name_key(line)
        if _institution(k) and len(_significant(k)) <= 4:
            exclude(line, "INSTITUTION", "the institution, not a club")

    heading_counts: dict[str, int] = {}
    heading_text: dict[str, str] = {}
    for line in lines:
        words = line.split()
        if 2 <= len(words) <= 6 and _usable_event(line) and any(w[:1].isupper() for w in words):
            k = name_key(line)
            heading_counts[k] = heading_counts.get(k, 0) + 1
            heading_text.setdefault(k, _clean(line))
    for k, n in heading_counts.items():
        if n >= 2:
            add_event(heading_text[k], f"a heading line repeated {n} times")

    # "Rtr. Amitansh Gupta Rotaract Club of RVCE" (a signature) is the Rotaract Club: a core that ends with another
    # club's core is merged into it. A club seen once with no evidence is dropped.
    for core in sorted(clubs, key=len, reverse=True):
        shorter = next((o for o in clubs if o != core and core.endswith(" " + o)), None)
        if shorter:
            for ev in clubs.pop(core).evidence:
                if ev not in clubs[shorter].evidence:
                    clubs[shorter].evidence.append(ev)
    # Sponsors and partners are not organisers: a club named only as one of them is dropped from the clubs.
    for core in list(clubs):
        sponsor = next((e for e in excluded.values() if _club_core(name_key(e["text"])) == core), None)
        if sponsor and not any("organiser" in ev for ev in clubs[core].evidence):
            del clubs[core]

    for key, c in events.items():
        c.mentions = _count(text_key, key)
    for core, c in list(clubs.items()):
        c.mentions = _count(text_key, core)
        if not c.evidence and c.mentions < 2:
            del clubs[core]

    def ranked(found: dict[str, Candidate], strong: tuple[str, ...]) -> list[dict]:
        def score(c: Candidate):
            return (sum(any(s in ev for s in strong) for ev in c.evidence), len(c.evidence), c.mentions)
        best = sorted(found.values(), key=score, reverse=True)[:MAX_CANDIDATES]
        return [{"text": c.text, "mentions": c.mentions,
                 "evidence": c.evidence + ([f"mentioned {_times(c.mentions)} in the document"] if c.mentions else [])}
                for c in best]

    return {"events": ranked(events, ("our event", "subject", "quoted", "event title", "participants", "list title")),
            "clubs": ranked(clubs, ("organiser", "letterhead")),
            "excluded": list(excluded.values())[:10]}


def strong_club(candidate: dict) -> bool:
    """A club candidate with evidence that it is the organiser (named as organiser, or on the letterhead)."""
    return any("organiser" in ev or "letterhead" in ev for ev in candidate.get("evidence", []))
