"""court holidays and calendar feed

Revision ID: c9893e047c45
Revises: 073e8f2c9e9b
Create Date: 2026-12-21 16:51:10.069156
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = 'c9893e047c45'
down_revision = '073e8f2c9e9b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('court_holidays',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('tenant_id', sa.String(length=32), nullable=False),
    sa.Column('court', sa.String(length=200), nullable=False),
    sa.Column('holiday_date', sa.String(length=10), nullable=False),
    sa.Column('description', sa.String(length=200), nullable=False),
    sa.Column('created_by', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'court', 'holiday_date')
    )
    with op.batch_alter_table('court_holidays', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_court_holidays_holiday_date'), ['holiday_date'], unique=False)
        batch_op.create_index(batch_op.f('ix_court_holidays_tenant_id'), ['tenant_id'], unique=False)

    with op.batch_alter_table('memberships', schema=None) as batch_op:
        batch_op.add_column(sa.Column('calendar_token_hash', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('calendar_detail', sa.String(length=10), nullable=False, server_default='minimal'))
        batch_op.add_column(sa.Column('calendar_token_created_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index(batch_op.f('ix_memberships_calendar_token_hash'), ['calendar_token_hash'], unique=True)



def downgrade() -> None:
    with op.batch_alter_table('memberships', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_memberships_calendar_token_hash'))
        batch_op.drop_column('calendar_token_created_at')
        batch_op.drop_column('calendar_detail')
        batch_op.drop_column('calendar_token_hash')

    with op.batch_alter_table('court_holidays', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_court_holidays_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_court_holidays_holiday_date'))

    op.drop_table('court_holidays')
