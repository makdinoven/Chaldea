"""FEAT-253: «Сопроводить жителя» — the NPC follow pointer.

* ``characters.npc_follow_character_id`` INT NULL — on an NPC row: the player it currently follows (an active
  escort of locations-service ``quest_escorts``). character-service is the only writer; battle-service and
  locations-service read it. Index ``ix_characters_npc_follow`` (the follow-on-move lookup by player id).

Additive, no backfill. Guarded (information_schema), so a re-run is a no-op. Downgrade drops index + column.

Revision ID: 061_npc_follow
Revises: 060_npc_ai_fields
"""

import sqlalchemy as sa
from alembic import op


revision = "061_npc_follow"
down_revision = "060_npc_ai_fields"
branch_labels = None
depends_on = None

_TABLE = "characters"
_COLUMN = "npc_follow_character_id"
_INDEX = "ix_characters_npc_follow"


def _has_column(bind) -> bool:
    return bind.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
        "AND TABLE_NAME = :t AND COLUMN_NAME = :c"), {"t": _TABLE, "c": _COLUMN}).scalar() > 0


def _has_index(bind) -> bool:
    return bind.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() "
        "AND TABLE_NAME = :t AND INDEX_NAME = :i"), {"t": _TABLE, "i": _INDEX}).scalar() > 0


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_column(bind):
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.Integer(), nullable=True))
    if not _has_index(bind):
        op.create_index(_INDEX, _TABLE, [_COLUMN])


def downgrade() -> None:
    bind = op.get_bind()
    if _has_index(bind):
        op.drop_index(_INDEX, table_name=_TABLE)
    if _has_column(bind):
        op.drop_column(_TABLE, _COLUMN)
