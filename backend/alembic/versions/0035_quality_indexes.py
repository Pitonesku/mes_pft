"""Indexes for quality lookups by sample and run

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-17

quality_measurements is read per sample (aggregation: count/avg per sample)
and per run (run quality, certificates, operator analytics), but had only
id / shift_id indexes, so every lookup was a sequential scan (~207k rows,
~30 ms each; the operator-performance backfill took ~30 min).
"""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_quality_measurements_sample ON quality_measurements (sample_id);
CREATE INDEX IF NOT EXISTS ix_quality_measurements_run ON quality_measurements (run_id);
CREATE INDEX IF NOT EXISTS ix_quality_samples_run ON quality_samples (run_id);
""")


def downgrade() -> None:
    op.execute("""
DROP INDEX IF EXISTS ix_quality_samples_run;
DROP INDEX IF EXISTS ix_quality_measurements_run;
DROP INDEX IF EXISTS ix_quality_measurements_sample;
""")
