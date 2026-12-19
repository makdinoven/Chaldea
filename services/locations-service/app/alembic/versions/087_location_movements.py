"""FEAT-250: the movement feed («Кто приходил и уходил») + the genitive of a location name.

* ``location_movements`` — one row per shown line: a ``leave`` row at the old location and an ``arrive`` row at the
  new one. ``kind`` is ``walk`` (with ``other_location_id`` = where from / where to) or an exotic kind (teleport,
  jail, flee, eject, ashore, appear — no direction). ``character_id`` / ``other_location_id`` have no FK (like
  ``posts.character_id``); ``location_id`` cascades from ``Locations``. The FK's backing index
  (``location_id, created_at``) is created together with the table, before the FK constraint. VARCHAR, not ENUM.
* ``Locations.name_genitive`` — optional admin-set genitive («Холма Эха») for «со стороны …» / «в сторону …».
* Data step: the old quick-move auto-posts ``<em>*Имя прибывает в локацию*</em>`` are deleted (the exact historical
  shape, anchored at both ends; ``post_likes`` / ``post_versions`` cascade, the other references SET NULL).

Every schema step checks first, so a half-applied run can be repeated. Downgrade drops the table and the column;
**the deleted auto-posts are not restored** (owner decision, pre-beta).

Revision ID: 087_location_movements
Revises: 086_quest_leads
Create Date: 2026-12-19

"""
import logging
import re

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '087_location_movements'
down_revision = '086_quest_leads'
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

MOVEMENTS = 'location_movements'
LOCATION_INDEX = 'ix_lm_location_created'
CREATED_INDEX = 'ix_lm_created'
LOCATION_FK = 'fk_lm_location'
GENITIVE = 'name_genitive'

# the one shape the quick move ever wrote (main.quick_move before FEAT-250)
AUTO_POST_PATTERN = '<em>*% прибывает в локацию*</em>'
# LIKE's `%` may span markup and is case-insensitive in MySQL: every candidate is re-checked against the exact shape
# (one plain name — no tags, asterisks or line breaks — of at most a `characters.name` length).
AUTO_POST_EXACT = re.compile(r'<em>\*[^<>*\r\n]{1,255} прибывает в локацию\*</em>')
DELETE_CHUNK = 1000


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _index_names(bind, table) -> set:
    return {i.get('name') for i in inspect(bind).get_indexes(table)}


def _fk_names(bind, table) -> set:
    return {fk.get('name') for fk in inspect(bind).get_foreign_keys(table)}


def _column_names(bind, table) -> set:
    return {c.get('name') for c in inspect(bind).get_columns(table)}


def _delete_auto_posts(bind) -> int:
    if 'posts' not in _tables(bind):
        return 0
    ids = [int(r[0]) for r in bind.execute(
        sa.text("SELECT id, content FROM posts WHERE content LIKE :pattern ORDER BY id"),
        {"pattern": AUTO_POST_PATTERN}).fetchall()
        if r[1] is not None and AUTO_POST_EXACT.fullmatch(r[1])]
    for start in range(0, len(ids), DELETE_CHUNK):
        chunk = ids[start:start + DELETE_CHUNK]
        params = {f"p{i}": pid for i, pid in enumerate(chunk)}
        placeholders = ", ".join(f":p{i}" for i in range(len(chunk)))
        bind.execute(sa.text(f"DELETE FROM posts WHERE id IN ({placeholders})"), params)
    return len(ids)


def upgrade() -> None:
    bind = op.get_bind()
    if MOVEMENTS not in _tables(bind):
        op.create_table(
            MOVEMENTS,
            sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True,
                      autoincrement=True),
            sa.Column('location_id', sa.BigInteger(), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('direction', sa.String(8), nullable=False),
            sa.Column('kind', sa.String(16), nullable=False),
            sa.Column('other_location_id', sa.BigInteger(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Index(LOCATION_INDEX, 'location_id', 'created_at'),
            sa.Index(CREATED_INDEX, 'created_at'),
        )
    # a half-applied run: the table exists, an index / the FK may not
    indexes = _index_names(bind, MOVEMENTS)
    if LOCATION_INDEX not in indexes:
        op.create_index(LOCATION_INDEX, MOVEMENTS, ['location_id', 'created_at'])
    if CREATED_INDEX not in indexes:
        op.create_index(CREATED_INDEX, MOVEMENTS, ['created_at'])
    if LOCATION_FK not in _fk_names(bind, MOVEMENTS) and bind.dialect.name != 'sqlite':
        op.create_foreign_key(LOCATION_FK, MOVEMENTS, 'Locations', ['location_id'], ['id'], ondelete='CASCADE')
    if GENITIVE not in _column_names(bind, 'Locations'):
        op.add_column('Locations', sa.Column(GENITIVE, sa.String(255), nullable=True))
    deleted = _delete_auto_posts(bind)
    logger.info("FEAT-250: deleted %s old quick-move auto-posts", deleted)


def downgrade() -> None:
    bind = op.get_bind()
    if MOVEMENTS in _tables(bind):
        op.drop_table(MOVEMENTS)
    if GENITIVE in _column_names(bind, 'Locations'):
        op.drop_column('Locations', GENITIVE)
