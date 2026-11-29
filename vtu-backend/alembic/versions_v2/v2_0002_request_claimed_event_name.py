"""POINT_REQUEST: a student may name an event that is not registered (owner-approved 2026-11-29, CLAUDE.md 18.5).

  * add point_request.claimed_event_name VARCHAR(200) NULL: the event name the student typed, kept as typed;
  * point_request.event_id becomes nullable: a claim for an unregistered activity has no EVENT row, and no EVENT
    is ever created for it automatically;
  * CHECKs: a request names a registered event or a typed name (or both, once the Dean links the claim to a
    registered event on approval); a typed name is not blank; only NEW_ACTIVITY requests may carry a typed name
    (MISSING_FROM_LIST and CORRECTION always concern a registered event).

Existing rows all have event_id, so they satisfy every new constraint; no data migration is needed.

Revision ID: v2_0002
Revises: v2_0001
"""
import sqlalchemy as sa
from alembic import op

revision = "v2_0002"
down_revision = "v2_0001"
branch_labels = None
depends_on = None

CHECKS = (
    ("ck_point_request_event_or_name", "event_id IS NOT NULL OR claimed_event_name IS NOT NULL"),
    ("ck_point_request_claimed_event_name", "claimed_event_name IS NULL OR btrim(claimed_event_name) <> ''"),
    ("ck_point_request_claimed_event_type", "claimed_event_name IS NULL OR request_type = 'NEW_ACTIVITY'"),
)


def upgrade():
    op.add_column("point_request", sa.Column("claimed_event_name", sa.String(200), nullable=True))
    op.alter_column("point_request", "event_id", existing_type=sa.BigInteger(), nullable=True)
    for name, condition in CHECKS:
        op.create_check_constraint(op.f(name), "point_request", condition)


def downgrade():
    # Fails (and changes nothing) while a request still has no registered event: such a claim cannot be kept.
    for name, _ in reversed(CHECKS):
        op.drop_constraint(op.f(name), "point_request", type_="check")
    op.alter_column("point_request", "event_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_column("point_request", "claimed_event_name")
