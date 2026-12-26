"""platform admin rights need operator confirmation

Revision ID: a41f0c7d92be
Revises: e6cb478b208d
Create Date: 2026-12-26 12:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = 'a41f0c7d92be'
down_revision = 'e6cb478b208d'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing accounts start unconfirmed: a listed address may have been registered by someone else.
    # Confirm each real admin with `python -m app.platform_admin grant <email>`.
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('platform_admin_confirmed', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('platform_admin_confirmed')
