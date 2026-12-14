"""Technobook articles over 64 KB (FEAT-230 follow-up): ``game_rules.content`` TEXT -> MEDIUMTEXT (MySQL).

``TEXT`` holds 65 535 bytes; the «Задания» article (id 21) is already ~64.3 KB in UTF-8. ``MEDIUMTEXT`` holds
16 MB. MySQL only: the type is read first and the column is altered only when it is not MEDIUMTEXT yet (upgrade) /
not TEXT yet (downgrade), so both directions can be repeated. Other dialects (SQLite in tests) have no length-typed
TEXT — nothing to do. Downgrade truncation risk: an article over 64 KB would not fit back into TEXT (strict mode
refuses the ALTER) — shorten it first.

Revision ID: 076_rules_mediumtext
Revises: 075_quest_pools
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql

revision = '076_rules_mediumtext'
down_revision = '075_quest_pools'
branch_labels = None
depends_on = None

TABLE = 'game_rules'
COLUMN = 'content'


def column_type_name(bind) -> str:
    """The stored type of ``game_rules.content`` as an upper-case name ('TEXT', 'MEDIUMTEXT', …); '' if absent."""
    for col in inspect(bind).get_columns(TABLE):
        if col['name'] == COLUMN:
            return type(col['type']).__name__.upper()
    return ''


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != 'mysql':
        return
    current = column_type_name(bind)
    if current and current != 'MEDIUMTEXT':
        op.alter_column(TABLE, COLUMN, existing_type=sa.Text(), type_=mysql.MEDIUMTEXT(), existing_nullable=True)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != 'mysql':
        return
    current = column_type_name(bind)
    if current and current != 'TEXT':
        op.alter_column(TABLE, COLUMN, existing_type=mysql.MEDIUMTEXT(), type_=sa.Text(), existing_nullable=True)
