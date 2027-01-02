"""The API for the browser tests (vtu-ledger/e2e): a throw-away database with fictional data, a temporary file
store, and a stand-in for the OCR engine that returns one fixed list through the real table parser. Started by Playwright:

    python tests/e2e_server.py            # port 8010; the database vtu_e2e_test is dropped and created again

Only the project's Docker PostgreSQL and only a *_test database are accepted (tests/db_safety.py).
"""
import os
import secrets
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


def _password() -> str:
    if os.environ.get("DB_PASSWORD"):
        return os.environ["DB_PASSWORD"]
    return next(line.split("=", 1)[1].strip() for line in (ROOT / ".env").read_text().splitlines()
                if line.startswith("DB_PASSWORD="))


os.environ.update(DATABASE_URL=f"postgresql+psycopg://vtu:{_password()}@localhost:5433/vtu_e2e_test",
                  MIGRATION_DATABASE_URL="", JWT_SECRET=secrets.token_hex(32),
                  STORAGE_DIR=tempfile.mkdtemp(prefix="vtu-e2e-storage-"), CORS_ORIGINS="http://localhost:5175",
                  APP_ENVIRONMENT="presentation")

import psycopg  # noqa: E402
import uvicorn  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi import Response  # noqa: E402
from psycopg import sql  # noqa: E402

import app.db  # noqa: E402
from app.main import app as api  # noqa: E402
from app.ocr import get_extractor  # noqa: E402
from app.ocr.base import Extractor  # noqa: E402
from app.ocr.table import TextLine, rows_from_lines  # noqa: E402
from db_safety import check_connected_database, check_test_url  # noqa: E402
from scripts import seed  # noqa: E402

COLUMNS = (60, 330, 600, 760)
# serial, USN as read, name, points, confidence of the USN
LIST = [("1", "1RV22CD033", "Neha Patil", "5", 0.99),            # ready
        ("2", "1RV22CS001", "Aarav Sharma", "5", 0.99),          # ready
        ("3", "IRV22EC008", "Ishita Rao", "5", 0.93),            # misread first character: a suggestion
        ("4", "1RV23EI419", "Karthik Bhat", "5", 0.62),          # right, but OCR was unsure
        ("5", "1RV22CS099", "Sanjay K", "5", 0.99)]              # nobody registered


def _lines():
    yield TextLine(1, "Cloud Computing Workshop - Coding Club - Activity Points List", 0.99, (60, 40, 760, 62))
    for x, text in zip(COLUMNS, ("Sl No", "USN", "Name", "Points")):
        yield TextLine(1, text, 0.99, (x, 90, x + 60, 112))
    for i, (serial, usn, name, points, confidence) in enumerate(LIST):
        for x, text, score in zip(COLUMNS, (serial, usn, name, points), (0.99, confidence, 0.99, 0.99)):
            yield TextLine(1, text, score, (x, 130 + 40 * i, x + 12 * len(text), 152 + 40 * i))


class OneList(Extractor):
    name = "e2e"

    def extract(self, data, mime_type, progress=None):
        if progress:
            progress(1, 1)
        return rows_from_lines(list(_lines()), 1)


def prepare() -> None:
    url = app.db.engine.url
    check_test_url(url)
    with psycopg.connect(host=url.host, port=url.port, user=url.username, password=url.password, dbname="postgres",
                         autocommit=True) as admin:
        for statement in ("DROP DATABASE IF EXISTS {} WITH (FORCE)", "CREATE DATABASE {}"):
            admin.execute(sql.SQL(statement).format(sql.Identifier(url.database)))
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    with app.db.engine.begin() as connection:
        check_connected_database(connection, url.database)
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    seed.run()


@api.get("/e2e/list.pdf")
def signed_list(copy: int = 0):
    """A small PDF to upload. Its text does not matter: OneList decides what is "read"."""
    return Response(seed.tiny_pdf(["Cloud Computing Workshop", f"copy {copy}"]), media_type="application/pdf")


if __name__ == "__main__":
    prepare()
    api.dependency_overrides[get_extractor] = OneList
    uvicorn.run(api, host="127.0.0.1", port=8010, log_level="warning")
