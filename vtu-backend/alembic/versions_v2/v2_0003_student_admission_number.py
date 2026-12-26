"""STUDENT.admission_number, and student.usn changes that follow through (owner-approved 2026-12-26, CLAUDE.md 18.5).

  * add student.admission_number VARCHAR(20) NULL UNIQUE: the college admission number (e.g. RVCE24BCS001). A student
    has it from admission, before VTU issues the USN; either ID identifies the student.
  * the four foreign keys to student.usn become ON UPDATE CASCADE, so replacing the admission number held in
    student.usn by the official USN keeps the student's account, requests, awards and OCR records.

No table is added and no existing value changes. scripts/backfill_admission_numbers.py fills the new column.

Revision ID: v2_0003
Revises: v2_0002
"""
import sqlalchemy as sa
from alembic import op

revision = "v2_0003"
down_revision = "v2_0002"
branch_labels = None
depends_on = None

FKS = (("user_account", "student_usn"), ("ocr_record", "matched_student_usn"), ("point_request", "usn"),
       ("point_ledger", "usn"))


def _recreate_fks(onupdate):
    for table, column in FKS:
        name = f"fk_{table}_{column}_student"
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, "student", [column], ["usn"], onupdate=onupdate)


def upgrade():
    op.add_column("student", sa.Column("admission_number", sa.String(20), nullable=True))
    op.create_unique_constraint("uq_student_admission_number", "student", ["admission_number"])
    _recreate_fks("CASCADE")


def downgrade():
    _recreate_fks(None)
    op.drop_constraint("uq_student_admission_number", "student", type_="unique")
    op.drop_column("student", "admission_number")
