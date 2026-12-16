"""Operator performance analytics foundation

Revision ID: 0033
Revises: 0032
Create Date: 2026-11-10

Additive, non-destructive foundation for the Operator Performance & Analytics
module (raw KPIs per production run, AI-ready event log):

* production_runs.operator_id      - operator snapshot at run creation
  (takeovers/mid-shift rotations stay attributed to the right run).
* roles.can_view_analytics        - gate for the web Analytics section
  (granted to admin/superadmin/manager in the same migration).
* machines.rated_rods_per_min     - per-machine rated speed used for the
  THEORETICAL efficiency calculation (NULL = system default 4700).
* operator_performance            - one row per run: denormalized facts
  (output, efficiency, waste, quality, manual-test adherence, NCR count).
  Versioned + fingerprinted like shift_summaries; a worker recomputes rows
  flagged is_stale.
* operator_events                 - append-only event log (shift open/close,
  MO switch, report verify, manual check, NCR, ...) for LLM narratives.
"""

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

_UP = """
ALTER TABLE production_runs
    ADD COLUMN IF NOT EXISTS operator_id INTEGER NULL REFERENCES users(id);
CREATE INDEX IF NOT EXISTS ix_production_runs_operator
    ON production_runs (operator_id);

-- Backfill: attribute existing runs to the operator of their shift.
UPDATE production_runs pr
SET operator_id = ss.operator_id
FROM shift_sessions ss
WHERE ss.id = pr.shift_id
  AND pr.operator_id IS NULL
  AND ss.operator_id IS NOT NULL;

ALTER TABLE roles
    ADD COLUMN IF NOT EXISTS can_view_analytics BOOLEAN NOT NULL DEFAULT FALSE;
UPDATE roles SET can_view_analytics = TRUE
WHERE LOWER(role_name) IN ('admin', 'superadmin', 'manager');

ALTER TABLE machines
    ADD COLUMN IF NOT EXISTS rated_rods_per_min INTEGER NULL;

CREATE TABLE IF NOT EXISTS operator_performance (
    id BIGSERIAL PRIMARY KEY,
    run_id BIGINT NOT NULL UNIQUE REFERENCES production_runs(id),
    operator_id INTEGER NULL REFERENCES users(id),
    machine_id INTEGER NULL REFERENCES machines(id),
    po_id INTEGER NULL REFERENCES purchase_orders(id),
    shift_id BIGINT NULL REFERENCES shift_sessions(id),
    shift_name VARCHAR(50) NULL,
    occurred_day DATE NULL,
    started_at TIMESTAMPTZ NULL,
    ended_at TIMESTAMPTZ NULL,
    duration_min NUMERIC(10,2) NULL,
    rated_rods_per_min INTEGER NULL,
    rods_produced BIGINT NULL,
    rods_expected BIGINT NULL,
    efficiency_pct NUMERIC(8,2) NULL,
    input_kg NUMERIC(14,3) NULL,
    waste_kg NUMERIC(14,3) NULL,
    scrap_by_reason JSONB NULL,
    waste_rate_pct NUMERIC(8,3) NULL,
    waste_per_million NUMERIC(10,2) NULL,
    rods_tested INTEGER NULL,
    rods_rejected INTEGER NULL,
    reject_rate_pct NUMERIC(8,3) NULL,
    quality_status VARCHAR(10) NULL,
    quality_compliance_pct NUMERIC(8,2) NULL,
    parameter_pass_rates JSONB NULL,
    manual_checks_count INTEGER NULL,
    manual_checks_expected NUMERIC(10,2) NULL,
    manual_adherence_pct NUMERIC(8,2) NULL,
    ncr_count INTEGER NULL,
    version INTEGER NOT NULL DEFAULT 1,
    input_fingerprint VARCHAR(64) NULL,
    is_stale BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_op_operator_day ON operator_performance (operator_id, occurred_day);
CREATE INDEX IF NOT EXISTS ix_op_machine_day ON operator_performance (machine_id, occurred_day);
CREATE INDEX IF NOT EXISTS ix_op_po ON operator_performance (po_id);
CREATE INDEX IF NOT EXISTS ix_op_shift ON operator_performance (shift_id);
CREATE INDEX IF NOT EXISTS ix_op_stale ON operator_performance (is_stale) WHERE is_stale;

CREATE TABLE IF NOT EXISTS operator_events (
    id BIGSERIAL PRIMARY KEY,
    occurred_at TIMESTAMPTZ NOT NULL,
    operator_id INTEGER NULL REFERENCES users(id),
    machine_id INTEGER NULL REFERENCES machines(id),
    shift_id BIGINT NULL REFERENCES shift_sessions(id),
    run_id BIGINT NULL REFERENCES production_runs(id),
    event_type VARCHAR(30) NOT NULL,
    payload JSONB NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_operator_events_occurred ON operator_events (occurred_at DESC);
CREATE INDEX IF NOT EXISTS ix_operator_events_operator ON operator_events (operator_id, occurred_at);
"""

_DOWN = """
DROP TABLE IF EXISTS operator_events;
DROP TABLE IF EXISTS operator_performance;
ALTER TABLE machines DROP COLUMN IF EXISTS rated_rods_per_min;
ALTER TABLE roles DROP COLUMN IF EXISTS can_view_analytics;
ALTER TABLE production_runs DROP COLUMN IF EXISTS operator_id;
"""


def upgrade() -> None:
    op.execute(_UP)


def downgrade() -> None:
    op.execute(_DOWN)
