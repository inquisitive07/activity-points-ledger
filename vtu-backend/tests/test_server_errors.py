"""Server errors the browser can read, and /health reporting schema drift (app/errors.py, app/schema_status.py).

Background: the frontend API's database was one migration behind the code, so GET /requests raised UndefinedColumn.
That 500 left Starlette without CORS headers, the browser hid it, and the HOD dashboard said "Cannot reach the
server" while /health still answered "ok". Runs in the `db` fixture's transaction (nothing persists).
"""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import ProgrammingError

from app import schema_status

VITE = "http://localhost:5173"


@pytest.fixture
def lenient(client):
    """The same app and test session as `client`, but a 500 is returned to the test instead of raised."""
    return TestClient(client.app, raise_server_exceptions=False)


def test_health_is_ok_on_a_migrated_database(client):
    r = client.get("/health")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok" and body["up_to_date"] is True
    assert body["database_revision"] == body["expected_revision"] == schema_status.expected_revision()
    assert schema_status.expected_revision() is not None          # the shipped migration scripts are readable


def test_health_reports_a_database_behind_the_code(client, monkeypatch):
    monkeypatch.setattr(schema_status, "database_revision", lambda db: "v2_0001")
    r = client.get("/health", headers={"Origin": VITE})
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "schema_out_of_date" and body["up_to_date"] is False
    assert body["database_revision"] == "v2_0001" and body["expected_revision"] == schema_status.expected_revision()
    assert "alembic upgrade head" in body["detail"]
    assert r.headers["access-control-allow-origin"] == VITE


def test_an_unhandled_error_is_a_json_500_with_cors_headers(lenient, monkeypatch):
    def boom(db):
        raise RuntimeError("secret internal detail")
    monkeypatch.setattr(schema_status, "check", boom)
    r = lenient.get("/health", headers={"Origin": VITE})
    assert r.status_code == 500
    assert r.headers["access-control-allow-origin"] == VITE        # the browser can read it: no fake network error
    detail = r.json()["detail"]
    assert "reference" in detail and "secret internal detail" not in detail


def test_the_exception_still_reaches_the_server(client, monkeypatch):
    """Like Starlette's own handler, the error is re-raised after the response (logged by the server, seen by tests)."""
    def boom(db):
        raise RuntimeError("still raised")
    monkeypatch.setattr(schema_status, "check", boom)
    with pytest.raises(RuntimeError, match="still raised"):
        client.get("/health")


def test_a_database_error_names_the_schema_drift(lenient, monkeypatch):
    monkeypatch.setattr(schema_status, "_last_seen", {"database_revision": "v2_0001", "expected_revision": "v2_0002",
                                                      "up_to_date": False})

    def undefined_column(db):
        raise ProgrammingError("SELECT ...", {}, Exception("column point_request.claimed_event_name does not exist"))
    monkeypatch.setattr(schema_status, "check", undefined_column)
    r = lenient.get("/health", headers={"Origin": VITE})
    assert r.status_code == 500 and r.headers["access-control-allow-origin"] == VITE
    detail = r.json()["detail"]
    assert "v2_0001" in detail and "v2_0002" in detail and "claimed_event_name" not in detail


def test_errors_already_handled_keep_their_status(client):
    """The guard only catches what nothing else handled: a 401 is still a 401 with CORS headers."""
    r = client.get("/requests", headers={"Origin": VITE})
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == VITE


@pytest.mark.parametrize("method, path, body", [
    ("GET", "/requests/9223372036854775808", None),                         # beyond a 64-bit integer
    ("GET", "/events?club_id=99999999999999999999", None),
    ("GET", "/students?q=%00", None),                                       # a NUL character
    ("POST", "/events", {"event_name": "a\u0000b", "event_date": "2026-12-01", "academic_year": "2026-27"}),
    ("POST", "/events", {"event_name": "a\ud800b", "event_date": "2026-12-01", "academic_year": "2026-27"}),
])
def test_a_value_the_database_cannot_hold_is_refused_not_a_server_error(client, db, method, path, body):
    """`client` raises on a 500, so this also proves nothing is re-raised. Nothing is written."""
    token = client.post("/auth/login", json={"email": "dean@vtu.edu.in", "password": "vtu@123"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}", "Origin": VITE, "Content-Type": "application/json"}
    r = client.request(method, path, headers=headers, content=json.dumps(body) if body else None)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] and r.headers["access-control-allow-origin"] == VITE
