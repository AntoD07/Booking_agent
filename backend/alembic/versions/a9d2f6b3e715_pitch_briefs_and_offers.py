"""venue briefs, offers, and the band's pitch settings

Also completes Gipsy Tonic's own profile with the facts the band gave, only
where a field is still empty (or holds the old first-name-only signature).
The old email templates (template_fr / template_en) stay in the table, unused.

Revision ID: a9d2f6b3e715
Revises: c3e7a5d18f04
Create Date: 2026-12-24 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'a9d2f6b3e715'
down_revision = 'c3e7a5d18f04'
branch_labels = None
depends_on = None

_FACTS = {
    'phone': '+41 78 679 42 35',
    'email': 'booking@gipsytonic.com',
    'epk_url': 'https://www.gipsytonic.com/epk',
    'video1_url': 'https://www.youtube.com/watch?v=0Fq7dg52E0w',
    'video2_url': 'https://youtu.be/_FYqIK4sneQ',
}


def upgrade() -> None:
    op.add_column('venues', sa.Column('offer', sa.JSON(), nullable=True))
    op.add_column('venues', sa.Column('pitch_brief', sa.JSON(), nullable=True))
    op.add_column('email_drafts', sa.Column('brief', sa.JSON(), nullable=True))
    op.add_column('band_profile', sa.Column('offer', sa.JSON(), nullable=True))
    op.add_column('band_profile', sa.Column('presentations', sa.JSON(), nullable=True))
    op.add_column('band_profile', sa.Column('pitch_model', sa.String(60), nullable=True))
    op.add_column('band_profile', sa.Column('video1_title', sa.String(200), nullable=True))
    op.add_column('band_profile', sa.Column('video2_title', sa.String(200), nullable=True))

    conn = op.get_bind()
    ours = "lower(trim(band_name)) = 'gipsy tonic'"
    for column, value in _FACTS.items():
        conn.execute(
            sa.text(
                f"UPDATE band_profile SET {column} = :value "
                f"WHERE {ours} AND ({column} IS NULL OR {column} = '')"
            ),
            {'value': value},
        )
    conn.execute(
        sa.text(
            "UPDATE band_profile SET signature_name = 'Antony Doukhan' "
            f"WHERE {ours} AND signature_name = 'Antony'"
        )
    )


def downgrade() -> None:
    for column in ('video2_title', 'video1_title', 'pitch_model', 'presentations', 'offer'):
        op.drop_column('band_profile', column)
    op.drop_column('email_drafts', 'brief')
    op.drop_column('venues', 'pitch_brief')
    op.drop_column('venues', 'offer')
