"""Quality alerts sent to Telegram (history, de-duplication, resolve)

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-17

One row per alert the quality watcher raised: which machine/run, rule
(FAR, DRIFT, SPREAD, GAP, MISMATCH) and parameter, when it fired and when the
condition cleared, plus the delivery status. Rows drive de-duplication
(once per run, cooldowns) across restarts.
"""

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE IF NOT EXISTS quality_alerts (
    id BIGSERIAL PRIMARY KEY,
    machine_id INTEGER NOT NULL REFERENCES machines(id),
    run_id BIGINT REFERENCES production_runs(id),
    rule VARCHAR(20) NOT NULL,
    parameter VARCHAR(30) NOT NULL DEFAULT '-',
    fired_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ,
    message TEXT NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    mode VARCHAR(10) NOT NULL,
    sent_at TIMESTAMPTZ,
    send_attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_quality_alerts_machine_rule ON quality_alerts (machine_id, rule, parameter, fired_at);
CREATE INDEX IF NOT EXISTS ix_quality_alerts_open ON quality_alerts (machine_id) WHERE resolved_at IS NULL;
""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS quality_alerts;")
