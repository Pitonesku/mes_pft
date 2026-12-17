"""Manager tasks: items the owner assigns that cannot be checked automatically

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-17

The daily manager reminder (services/manager_digest) computes most items
live (reports waiting for approval, reports without MO, wrong QC spec, shifts
not posted to Odoo). Items that need a human answer (e.g. "where is the
production of shift X?") are stored here: the manager answers in the bot,
the admin closes or reopens.
"""

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE IF NOT EXISTS manager_tasks (
    id BIGSERIAL PRIMARY KEY,
    assignee_id INTEGER NOT NULL REFERENCES users(id),
    created_by_id INTEGER REFERENCES users(id),
    text TEXT NOT NULL,
    status VARCHAR(10) NOT NULL DEFAULT 'open',
    answer TEXT,
    answered_at TIMESTAMPTZ,
    closed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_manager_tasks_assignee ON manager_tasks (assignee_id, status);
""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS manager_tasks;")
