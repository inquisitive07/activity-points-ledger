"""Bring CLUB in line with app/data/clubs.json: rename the demo clubs to the real ones, then add the missing clubs.

    python scripts/import_clubs.py --database vtu_ledger_frontend            # dry run: prints what would change
    python scripts/import_clubs.py --database vtu_ledger_frontend --apply    # writes, in one transaction

A renamed club keeps its club_id, so its events, requests, awards and login accounts stay with it. Names are compared
without case or spacing; a club that is already there is left alone, so a second run changes nothing. No club is ever
deleted and no login is created. The demo clubs' fictional @vtu.edu.in contact emails are cleared. Audited by name.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select, text  # noqa: E402

from app.audit import audit  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Club  # noqa: E402

DEFAULT_FILE = ROOT / "app" / "data" / "clubs.json"
DEMO_EMAILS = {"robotics@vtu.edu.in", "cultural@vtu.edu.in", "nss@vtu.edu.in", "coding@vtu.edu.in"}


def key(name: str) -> str:
    return "".join(name.split()).casefold()


def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    names = [c["name"] for c in data["clubs"]]
    if len({key(n) for n in names}) != len(names):
        raise SystemExit("clubs.json lists a club twice.")
    if any(not n.strip() or len(n) > 150 for n in names):
        raise SystemExit("clubs.json has an empty or over-long club name.")
    missing = [r["to"] for r in data.get("renames", []) if key(r["to"]) not in {key(n) for n in names}]
    if missing:
        raise SystemExit(f"Rename target(s) not in the club list: {', '.join(missing)}")
    return data


def sync(db, data: dict) -> list[str]:
    """Apply the file to the session (the caller commits or rolls back) and return one line per change."""
    done = []
    clubs = {key(c.club_name): c for c in db.scalars(select(Club))}

    def change(club: Club, action: str, old: dict | None):
        db.flush()
        audit(db, None, action, "club", club.club_id, old_values=old,
              new_values={"club_name": club.club_name, "club_email": club.club_email})

    for r in data.get("renames", []):
        club = clubs.get(key(r["from"]))
        if club is None:
            continue
        if key(r["to"]) in clubs:
            done.append(f"skipped  {club.club_name}: {r['to']} already exists as a separate club; merge by hand")
            continue
        old = {"club_name": club.club_name, "club_email": club.club_email}
        clubs[key(r["to"])] = clubs.pop(key(r["from"]))
        club.club_name = r["to"]
        done.append(f"rename   {old['club_name']} -> {club.club_name}")
        change(club, "CLUB_UPDATED", old)
    for c in data["clubs"]:
        club = clubs.get(key(c["name"]))
        if club is None:
            club = clubs[key(c["name"])] = Club(club_name=c["name"], club_email=c.get("email"))
            db.add(club)
            done.append(f"add      {club.club_name}")
            change(club, "CLUB_CREATED", None)
        elif club.club_email in DEMO_EMAILS or (c.get("email") and club.club_email is None):
            old = {"club_name": club.club_name, "club_email": club.club_email}
            club.club_email = c.get("email")
            done.append(f"email    {club.club_name}: demo address cleared" if club.club_email is None
                        else f"email    {club.club_name}: set")
            change(club, "CLUB_UPDATED", old)
    listed = {key(c["name"]) for c in data["clubs"]}
    done += [f"kept     {c.club_name}: not in the file" for k, c in clubs.items() if k not in listed]
    return done


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--database", required=True, help="the database DATABASE_URL must point at")
    ap.add_argument("--file", type=Path, default=DEFAULT_FILE)
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    a = ap.parse_args()
    data = load(a.file)
    with SessionLocal() as db:
        connected = db.execute(text("SELECT current_database()")).scalar()
        if connected != a.database:
            print(f"Refusing: connected to {connected!r}, not {a.database!r}.", file=sys.stderr)
            return 2
        lines = sync(db, data)
        print("\n".join(lines) or "Nothing to change.")
        if a.apply:
            db.commit()
            print("Applied.")
        else:
            db.rollback()
            print("Dry run: nothing written. Add --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
