"""FEAT-247: style rules and reference replies of the AI NPCs are editable in the admin page.

``npc_ai_settings`` + ``style_text TEXT NULL`` and ``reply_examples TEXT NULL``. NULL = the default from code
(``npc_ai_prompts.DEFAULT_STYLE_TEXT`` / the player-post fragments). No data change: the singleton keeps its values.
Every step checks the schema first, so a half-applied run can be repeated. Downgrade drops both columns.

Revision ID: 085_npc_ai_custom_style
Revises: 084_npc_ai_replies
Create Date: 2026-12-18

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '085_npc_ai_custom_style'
down_revision = '084_npc_ai_replies'
branch_labels = None
depends_on = None

SETTINGS = 'npc_ai_settings'
COLUMNS = ('style_text', 'reply_examples')


def _columns(bind) -> set:
    return {c['name'] for c in inspect(bind).get_columns(SETTINGS)}


def upgrade() -> None:
    existing = _columns(op.get_bind())
    for name in COLUMNS:
        if name not in existing:
            op.add_column(SETTINGS, sa.Column(name, sa.Text(), nullable=True))


def downgrade() -> None:
    existing = _columns(op.get_bind())
    for name in reversed(COLUMNS):
        if name in existing:
            op.drop_column(SETTINGS, name)
