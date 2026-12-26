"""Report exports (/reports/*) and the club list importer (scripts/import_clubs.py)."""
import csv
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.models import AuditLog, Club, Event, Student, UserAccount
from scripts import import_clubs
from test_ocr import AARAV, DEAN, HOD, NEHA, ROBOTICS, api, as_, fake  # noqa: F401


def rows(r):
    assert r.status_code == 200, r.text
    return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))


def test_student_export_matches_the_directory_and_its_filters(api, as_, db):
    get = lambda q="": rows(api.get(f"/reports/students?format=csv{q}", headers=as_(DEAN)))
    listed = api.get("/students", headers=as_(DEAN)).json()
    assert {(r["USN"], r["Earned points"]) for r in get()} == {(s["usn"], s["earned_points"]) for s in listed}
    assert {r["Department"] for r in get("&department=cs")} == {"CS"}
    assert {r["Target reached"] for r in get("&target_reached=false")} == {"No"}
    assert {r["Admission year"] for r in get("&admission_year=2023")} == {"2023"}


def test_a_hod_exports_only_their_department(api, as_):
    assert {r["Department"] for r in rows(api.get("/reports/students", headers=as_(HOD)))} == {"CS"}
    assert rows(api.get("/reports/students?department=EC", headers=as_(HOD))) == []
    assert {r["Department"] for r in rows(api.get("/reports/requests", headers=as_(HOD)))} == {"CS"}


@pytest.mark.parametrize("who,report,status", [
    (AARAV, "students", 403), (AARAV, "requests", 403), (ROBOTICS, "students", 403), (ROBOTICS, "requests", 403),
    (ROBOTICS, "clubs", 403), (HOD, "clubs", 403), (DEAN, "clubs", 200), (None, "students", 401)])
def test_export_access(api, as_, who, report, status):
    assert api.get(f"/reports/{report}", headers=as_(who) if who else {}).status_code == status


def test_excel_file_opens_and_formulas_are_neutralised(api, as_, db):
    db.get(Student, NEHA).name = '=HYPERLINK("http://x","y")'
    db.flush()
    r = api.get("/reports/students?format=xlsx", headers=as_(DEAN))
    assert r.status_code == 200 and r.headers["content-disposition"].endswith('.xlsx"')
    sheet = load_workbook(io.BytesIO(r.content)).active
    cell = next(c for line in sheet.iter_rows() for c in line if "HYPERLINK" in str(c.value))
    assert cell.data_type == "s" and cell.value.startswith("'=")
    names = [r["Name"] for r in rows(api.get("/reports/students", headers=as_(DEAN)))]
    assert not any(n.startswith("=") for n in names)


def test_exports_are_audited_with_counts_only(api, as_, db):
    n = len(rows(api.get("/reports/requests?status=PENDING_DEAN", headers=as_(DEAN))))
    entry = db.scalars(select(AuditLog).where(AuditLog.action == "REPORT_EXPORTED").order_by(AuditLog.audit_id.desc())).first()
    assert entry.new_values == {"report": "requests", "format": "csv", "rows": n, "filters": {"status": "PENDING_DEAN"}}


def test_club_import_renames_in_place_adds_the_rest_and_is_repeatable(db):
    data = import_clubs.load(import_clubs.DEFAULT_FILE)
    old = db.scalar(select(Club).where(Club.club_name == "Robotics Club"))
    club_id, events = old.club_id, db.scalar(select(func.count()).select_from(Event).where(Event.club_id == old.club_id))
    assert events
    import_clubs.sync(db, data)
    db.expire_all()
    now = db.get(Club, club_id)
    assert (now.club_name, now.club_email) == ("Astra Robotics", None)
    assert db.scalar(select(func.count()).select_from(Event).where(Event.club_id == club_id)) == events
    assert db.scalar(select(UserAccount.club_id).where(UserAccount.email == ROBOTICS)) == club_id
    assert set(db.scalars(select(Club.club_name))) == {c["name"] for c in data["clubs"]}
    assert import_clubs.sync(db, data) == []
