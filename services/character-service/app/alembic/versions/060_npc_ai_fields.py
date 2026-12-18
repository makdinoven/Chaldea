"""FEAT-246: NPC fields for AI replies — «Отвечает сам» toggle and «Отношение к романам».

* ``characters.npc_ai_enabled`` BOOLEAN NOT NULL DEFAULT 0 — the NPC answers intent posts itself
  (read by locations-service). Meaningful only for ``is_npc=1``.
* ``characters.npc_romance`` VARCHAR(10) NULL — ``open`` | ``shy`` | ``closed`` | ``taken``; NULL = not set.
  A plain string, not an ENUM (ENUM alterations are painful on MySQL).

Additive, no backfill. Downgrade drops both columns.

Revision ID: 060_npc_ai_fields
Revises: 059_mob_avatar_backfill
"""

import sqlalchemy as sa
from alembic import op


revision = "060_npc_ai_fields"
down_revision = "059_mob_avatar_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "characters",
        sa.Column("npc_ai_enabled", sa.Boolean(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("characters", sa.Column("npc_romance", sa.String(length=10), nullable=True))


def downgrade() -> None:
    op.drop_column("characters", "npc_romance")
    op.drop_column("characters", "npc_ai_enabled")
