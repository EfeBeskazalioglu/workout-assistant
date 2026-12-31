"""create knowledge_chunks table

Revision ID: b7d2e61c4f08
Revises: a41f0c9d7e25
Create Date: 2026-12-31

"""
from typing import Sequence, Union

from alembic import op
from pgvector.sqlalchemy import Vector
import sqlalchemy as sa


revision: str = 'b7d2e61c4f08'
down_revision: Union[str, Sequence[str], None] = 'a41f0c9d7e25'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('CREATE EXTENSION IF NOT EXISTS vector')
    op.create_table(
        'knowledge_chunks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('source_id', sa.String(), nullable=False),
        sa.Column('section', sa.String(), nullable=False),
        sa.Column('text', sa.String(), nullable=False),
        sa.Column('embedding', Vector(1024).with_variant(sa.JSON(), 'sqlite'), nullable=False),
        sa.Column('version', sa.String(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # The vector extension stays: something else may use it
    op.drop_table('knowledge_chunks')
