"""The API's own database account (scripts/db_roles.py) and the JWT secret rule."""
import psycopg
import pytest
from psycopg import errors, sql

from app.config import Settings
from scripts import db_roles

ROLE = "ledger_role_test"


@pytest.fixture
def limited(db_engine):
    owner = db_engine.url
    app = owner.set(username=ROLE, password="only-for-this-test")
    text = lambda u: u.render_as_string(hide_password=False)
    db_roles.apply(text(owner), text(app))
    db_roles.apply(text(owner), text(app))                                  # safe to repeat
    connect = lambda u: psycopg.connect(host=u.host, port=u.port, user=u.username, password=u.password, dbname=u.database)
    conn = connect(app)
    yield conn
    conn.close()
    with connect(owner) as c:
        c.execute(sql.SQL("DROP OWNED BY {r}; DROP ROLE {r}").format(r=sql.Identifier(ROLE)))


@pytest.mark.parametrize("statement", [
    "UPDATE audit_log SET action = 'X'", "DELETE FROM audit_log", "TRUNCATE audit_log", "DELETE FROM point_ledger",
    "DELETE FROM student", "ALTER TABLE audit_log DISABLE TRIGGER ALL", "DROP TABLE club", "CREATE TABLE public.extra (i int)",
    "UPDATE alembic_version SET version_num = 'x'"])
def test_the_api_account_cannot(limited, statement):
    with pytest.raises(errors.InsufficientPrivilege):
        limited.execute(statement)


def test_the_api_account_can_do_its_work(limited):
    limited.execute("INSERT INTO audit_log (action, entity_type, entity_id, created_at) VALUES ('T', 'club', 0, now())")
    limited.execute("INSERT INTO club (club_name) VALUES ('Role Test Club')")
    limited.execute("UPDATE club SET club_email = 'r@vtu.edu.in' WHERE club_name = 'Role Test Club'")
    assert limited.execute("SELECT count(*) FROM student_point_summary").fetchone()[0] > 0
    limited.rollback()


def test_both_accounts_must_differ_and_name_one_database():
    with pytest.raises(SystemExit):
        db_roles.apply("postgresql://a:x@db/one", "postgresql://a:x@db/one")
    with pytest.raises(SystemExit):
        db_roles.apply("postgresql://a:x@db/one", "postgresql://b:x@db/two")


@pytest.mark.parametrize("secret,fine", [("change-me-in-production", False), ("short", False), ("a" * 31, False),
                                         ("replace-with-a-long-random-value-different-from-.env", False), ("ab" * 32, True)])
def test_a_known_or_short_secret_is_refused(secret, fine):
    assert (Settings(jwt_secret=secret, _env_file=None).jwt_secret_problem == "") is fine
