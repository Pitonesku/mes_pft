"""Plausibility checks on production reports

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-17

* production_reports.plausibility_checks - JSON list [{code, message}] of soft
  warnings computed when the report is saved (app/services/report_checks.py).
* production_reports.checks_acknowledged - TRUE when the operator saw the
  warnings on the tablet and sent the report without changing the values.

Additive and nullable: old reports simply have no checks.
"""

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
ALTER TABLE production_reports
    ADD COLUMN IF NOT EXISTS plausibility_checks TEXT NULL,
    ADD COLUMN IF NOT EXISTS checks_acknowledged BOOLEAN NULL;
""")


def downgrade() -> None:
    op.execute("""
ALTER TABLE production_reports
    DROP COLUMN IF EXISTS checks_acknowledged,
    DROP COLUMN IF EXISTS plausibility_checks;
""")
