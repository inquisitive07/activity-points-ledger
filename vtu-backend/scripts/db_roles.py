"""Give the API's own database account the rights it needs, and no more. Runs at every start, after the migrations.

The account named in DATABASE_URL may read and write the application tables. It may not delete any row (the application
never does), change or empty the audit log, change the schema, or open another environment's database. It is created here
by the owner account in MIGRATION_DATABASE_URL. Safe to repeat. Without MIGRATION_DATABASE_URL nothing is done.
"""
import sys

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from app.config import settings

READ_ONLY = {"alembic_version"}
INSERT_ONLY = {"audit_log"}


def apply(owner_url: str, app_url: str) -> str:
    owner, app = make_url(owner_url), make_url(app_url)
    if app.username == owner.username:
        raise SystemExit("DATABASE_URL must name a different account from MIGRATION_DATABASE_URL")
    if app.database != owner.database:
        raise SystemExit("DATABASE_URL and MIGRATION_DATABASE_URL must name the same database")
    role, database = sql.Identifier(app.username), sql.Identifier(app.database)
    with psycopg.connect(host=owner.host, port=owner.port or 5432, user=owner.username, password=owner.password,
                         dbname=owner.database) as conn:
        def run(text, **parts):
            conn.execute(sql.SQL(text).format(role=role, database=database, **parts))
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app.username,)).fetchone()
        run(("ALTER" if exists else "CREATE") + " ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {password}",
            password=sql.Literal(app.password))
        run("REVOKE ALL ON DATABASE {database} FROM PUBLIC")
        run("GRANT CONNECT ON DATABASE {database} TO {role}")
        run("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        run("GRANT USAGE ON SCHEMA public TO {role}")
        relations = conn.execute("SELECT c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                 "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v')").fetchall()
        for name, kind in relations:
            kind = kind.decode() if isinstance(kind, bytes) else kind
            rights = ("SELECT" if kind == "v" or name in READ_ONLY else "SELECT, INSERT" if name in INSERT_ONLY
                      else "SELECT, INSERT, UPDATE")
            run("REVOKE ALL ON {table} FROM {role}", table=sql.Identifier(name))
            run(f"GRANT {rights} ON {{table}} TO {{role}}", table=sql.Identifier(name))
        run("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {role}")
    return f"{app.username}: access to {len(relations)} tables and views of {app.database}, without deleting"


if __name__ == "__main__":
    if not settings.migration_database_url:
        print("MIGRATION_DATABASE_URL is not set: database accounts left as they are")
        sys.exit(0)
    print(apply(settings.migration_database_url, settings.database_url))
