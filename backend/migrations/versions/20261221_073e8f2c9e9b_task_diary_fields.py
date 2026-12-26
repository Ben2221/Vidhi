"""task diary fields

Revision ID: 073e8f2c9e9b
Revises: dd0104e568e5
Create Date: 2026-12-21 16:26:54.097259
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '073e8f2c9e9b'
down_revision = 'dd0104e568e5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('origin', sa.String(length=12), nullable=False, server_default='manual'))
        batch_op.add_column(sa.Column('review_status', sa.String(length=12), nullable=False, server_default='approved'))
        batch_op.add_column(sa.Column('document_id', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('page_number', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('source_quote', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('basis', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('outcome', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.create_foreign_key('fk_tasks_document_id_documents', 'documents', ['document_id'], ['id'], ondelete='SET NULL')



def downgrade() -> None:
    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.drop_constraint('fk_tasks_document_id_documents', type_='foreignkey')
        batch_op.drop_column('completed_at')
        batch_op.drop_column('outcome')
        batch_op.drop_column('basis')
        batch_op.drop_column('source_quote')
        batch_op.drop_column('page_number')
        batch_op.drop_column('document_id')
        batch_op.drop_column('review_status')
        batch_op.drop_column('origin')

