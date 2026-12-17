"""Spawned mobs without a picture get their template's avatar (data only).

A spawned mob copies ``mob_templates.avatar`` into its own ``characters`` row at spawn time. Mobs placed before the
template picture was uploaded kept an empty avatar, so their battle card showed no picture. From now on a template
picture change is passed on by the upload / update code; this migration fixes the mobs already standing.

Only rows with an empty avatar change, so a re-run is a no-op. No schema change; downgrade does nothing (the
previous value was empty).

Revision ID: 059_mob_avatar_backfill
Revises: 058_unique_mobs
"""

from alembic import op


revision = "059_mob_avatar_backfill"
down_revision = "058_unique_mobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE characters c "
        "JOIN active_mobs am ON am.character_id = c.id "
        "JOIN mob_templates mt ON mt.id = am.mob_template_id "
        "SET c.avatar = mt.avatar "
        "WHERE (c.avatar IS NULL OR c.avatar = '') "
        "AND mt.avatar IS NOT NULL AND mt.avatar <> ''"
    )


def downgrade() -> None:
    pass
