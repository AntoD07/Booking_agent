"""add a live video; Gipsy Tonic's second video becomes the album teaser

Revision ID: b4c8e1a7d206
Revises: a9d2f6b3e715
Create Date: 2026-12-26 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'b4c8e1a7d206'
down_revision = 'a9d2f6b3e715'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('band_profile', sa.Column('live_video_url', sa.String(500), nullable=True))
    op.add_column('band_profile', sa.Column('live_video_title', sa.String(200), nullable=True))
    # The old title described the video being replaced, so it goes with it.
    op.get_bind().execute(
        sa.text(
            "UPDATE band_profile SET video2_url = :teaser, video2_title = NULL "
            "WHERE lower(trim(band_name)) = 'gipsy tonic' "
            "AND (video2_url IS NULL OR video2_url <> :teaser)"
        ),
        {'teaser': 'https://www.youtube.com/watch?v=tdThXfaYVe8'},
    )


def downgrade() -> None:
    op.drop_column('band_profile', 'live_video_title')
    op.drop_column('band_profile', 'live_video_url')
