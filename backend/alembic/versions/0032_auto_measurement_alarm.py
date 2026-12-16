"""Auto-measurement alarm settings (per machine)

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-10

Adds two nullable, non-destructive machine settings that drive the tablet
auto-measurement alarm (a wrong MO number typed on the measuring station is
the classic way measurements stop connecting to the order):

* machines.auto_measurement_alarm_minutes (INTEGER)
    Minutes without ANY station measurement before the operator app raises
    the "no recent automatic measurements" alarm. NULL or 0 = disabled
    (opt-in per machine, same semantics as reminder_interval_minutes).
* machines.auto_measurement_mismatch_enabled (BOOLEAN, default TRUE)
    Raise the alarm when recent station measurements arrive with an MO that
    matches no run of the machine's open shift (link_status MO_MISMATCH).
    On by default; the web console Settings screen can disable it per machine.
"""

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

_UP = """
ALTER TABLE machines
    ADD COLUMN IF NOT EXISTS auto_measurement_alarm_minutes INTEGER NULL;
ALTER TABLE machines
    ADD COLUMN IF NOT EXISTS auto_measurement_mismatch_enabled BOOLEAN NOT NULL DEFAULT TRUE;
"""

_DOWN = """
ALTER TABLE machines DROP COLUMN IF EXISTS auto_measurement_mismatch_enabled;
ALTER TABLE machines DROP COLUMN IF EXISTS auto_measurement_alarm_minutes;
"""


def upgrade() -> None:
    op.execute(_UP)


def downgrade() -> None:
    op.execute(_DOWN)
