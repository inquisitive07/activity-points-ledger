"""Whether the connected database is migrated to the revision this code expects.

The Compose services run `alembic upgrade head` only when the container starts, while uvicorn --reload picks up new
code at once. A migration added while the API is running therefore leaves new code querying an old schema, and every
affected endpoint fails (for example GET /requests after v2_0002 added point_request.claimed_event_name). /health and
the startup log report that state explicitly instead of answering "ok". Nothing here migrates anything.
"""
from functools import lru_cache
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent
_last_seen: dict = {}


@lru_cache(maxsize=1)
def expected_revision() -> str | None:
    """The head revision of the migration scripts shipped with this code (None if they cannot be read)."""
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "alembic"))
        return ScriptDirectory.from_config(cfg).get_current_head()
    except Exception:  # noqa: BLE001 - reporting only; never stop the API over it
        return None


def database_revision(db: Session) -> str | None:
    try:
        with db.begin_nested():
            return db.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:  # noqa: BLE001 - no alembic_version table: an unmigrated database
        return None


def check(db: Session) -> dict:
    """{"database_revision", "expected_revision", "up_to_date"}; also remembered for error messages."""
    current, expected = database_revision(db), expected_revision()
    state = {"database_revision": current, "expected_revision": expected,
             "up_to_date": expected is None or current == expected}
    _last_seen.clear()
    _last_seen.update(state)
    return state


def drift_message(state: dict | None = None) -> str | None:
    state = state or _last_seen
    if not state or state.get("up_to_date", True):
        return None
    return (f"The database schema is at revision {state['database_revision'] or 'none'} but this API version expects "
            f"{state['expected_revision']}. Apply the pending migration (alembic upgrade head) and restart the API")
