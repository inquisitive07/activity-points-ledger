"""OCR_BATCH.status may be DISCARDED (owner-approved 2026-12-26, CLAUDE.md 18.5).

The Dean can close a reviewed list that will never be awarded (a duplicate upload, the wrong event). FAILED would say
that OCR failed, which is not what happened. No table, column or existing value changes.

Revision ID: v2_0004
Revises: v2_0003
"""
from alembic import op

revision = "v2_0004"
down_revision = "v2_0003"
branch_labels = None
depends_on = None

NAME = "ck_ocr_batch_status"
BEFORE = ("QUEUED", "PROCESSING", "REVIEW", "COMMITTED", "FAILED")


def _set(values):
    op.drop_constraint(op.f(NAME), "ocr_batch", type_="check")
    op.create_check_constraint(op.f(NAME), "ocr_batch", "status IN (" + ", ".join(f"'{v}'" for v in values) + ")")


def upgrade():
    _set((*BEFORE, "DISCARDED"))


def downgrade():
    _set(BEFORE)            # fails (and changes nothing) while a DISCARDED batch exists: its status cannot be kept
