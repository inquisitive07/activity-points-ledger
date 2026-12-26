"""Stop real student data from being committed: this repository may be public.

    python3 vtu-backend/scripts/check_private_data.py                                  # patterns only (also run in CI)
    python3 vtu-backend/scripts/check_private_data.py --names-from "../private/*.csv"  # and every name in these files

Checks the files Git tracks or would add. Patterns: spreadsheets and CSV files, database dumps, private .env files, mobile
numbers, and email addresses outside the invented domains. With --names-from it also looks for every person's name found in
a name column of those (ignored) CSV files. By default it uses the ignored roster and import CSVs in the repository root,
if there are any. It prints where a match is, never the name itself. Exit code 1 when something was found.
"""
import argparse
import csv
import glob
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILE_RULE = re.compile(r"(\.(csv|xlsx?|dump|sql\.gz|tar)|(^|/)\.env(\.(?!.*example)[^/]*)?)$", re.I)
PHONE = re.compile(r"(?<![\w.])[6-9]\d{9}(?![\w.])")
EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,})")
INVENTED_PHONES = {"9000000001", "9876543210", "9999999999"}
INVENTED_DOMAINS = ("vtu.edu.in", ".invalid", "example.com", "example.edu", "example.org", "anthropic.com")
SKIP = re.compile(r"(^|/)(package-lock\.json)$|^vtu-ledger-git-backup/")
# The fictional seeded people (scripts/seed.py), who may share a name with someone real.
DEMO_NAMES = {"aarav sharma", "diya nair", "ishita rao", "neha patil", "karthik bhat", "rohan gowda", "ananya hegde"}


def words(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


def names_in(patterns: list[str]) -> set[str]:
    found = set()
    for path in (p for pattern in patterns for p in glob.glob(pattern)):
        with open(path, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                found |= {" ".join(words(v)) for k, v in row.items() if k and "name" in k.lower() and isinstance(v, str)}
    return {n for n in found if " " in n and len(n) >= 7} - DEMO_NAMES


def problems(files: list[str], names: set[str]) -> list[str]:
    out = []
    for name in files:
        if SKIP.search(name):
            continue
        if FILE_RULE.search(name):
            out.append(f"{name}: this kind of file must not be committed")
            continue
        try:
            lines = (ROOT / name).read_text(encoding="utf-8").split("\n")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        for number, line in enumerate(lines, 1):
            if any(p not in INVENTED_PHONES for p in PHONE.findall(line)):
                out.append(f"{name}:{number}: looks like a mobile number")
            if any(not d.lower().endswith(INVENTED_DOMAINS) for d in EMAIL.findall(line)):
                out.append(f"{name}:{number}: an email address of a real domain")
            found = words(line) if names else []
            if any(" ".join(found[i:i + k]) in names for i in range(len(found)) for k in range(2, 6)):
                out.append(f"{name}:{number}: a name from the student files")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--names-from", nargs="*", default=[str(ROOT / "*.csv")], metavar="GLOB")
    names = names_in(ap.parse_args().names_from)
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.splitlines()
    found = problems(files, names)
    print("\n".join(found) or f"No private data found ({len(files)} files, {len(names)} student names checked).")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
