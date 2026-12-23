"""add band_profile about and tone

Revision ID: c3e7a5d18f04
Revises: f2b6d8a41c95
Create Date: 2026-12-23 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'c3e7a5d18f04'
down_revision = 'f2b6d8a41c95'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('band_profile', sa.Column('about', sa.Text(), nullable=True))
    op.add_column('band_profile', sa.Column('tone', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('band_profile', 'tone')
    op.drop_column('band_profile', 'about')
