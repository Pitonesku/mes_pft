"""Machines: is_combiner flag (combined filters run only on combiners)

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-17

A combined filter (Dual / Triple) is made from our own base rods on a
combiner. An MO with base rods in its BoM may only run on a machine flagged
is_combiner (services/shift_lifecycle.check_machine_for_po). The existing
"Combiner 1" / "Combiner 2" machines get the flag.
"""

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE machines ADD COLUMN IF NOT EXISTS is_combiner BOOLEAN NOT NULL DEFAULT FALSE")
    op.execute("UPDATE machines SET is_combiner = TRUE WHERE name ILIKE 'combiner%'")


def downgrade() -> None:
    op.execute("ALTER TABLE machines DROP COLUMN IF EXISTS is_combiner")
