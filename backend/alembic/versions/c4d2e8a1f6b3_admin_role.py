"""Administrator roles: view-only Monitor accounts

Review of 29 Nov 2026: team members (assistant trainers, the call team) get
accounts that can see test results, live monitor, tutorial tracking, learner
details and the dashboards, but not edit anything — editing stays with the
super admin. NULL keeps every existing administrator exactly as before.

Revision ID: c4d2e8a1f6b3
Revises: b8e4d6f0a2c1
Create Date: 2026-11-29
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4d2e8a1f6b3"
down_revision: Union[str, Sequence[str], None] = "b8e4d6f0a2c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("admin_role", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "admin_role")
