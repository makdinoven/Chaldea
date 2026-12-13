"""Quests from items and places (FEAT-223): two more quest sources next to NPCs and boards.

* ``quests``: ``consume_source_item`` (take the note at accept, default 1), ``place_location_id`` (the location
  of a «находка»; ``ix_quests_place_location`` backs ``fk_quests_place_location`` -> Locations SET NULL — a
  deleted location leaves the quest «без источника»), ``discovery_text`` (the scene), ``discovery_hidden_until_met``
  (default 1: invisible until the requirements are met) and ``turn_in_board_id`` (the board where the quest is
  turned in, any source; ``ix_quests_turn_in_board`` backs ``fk_quests_turn_in_board`` -> quest_boards SET NULL).
  ``source_type`` VARCHAR(10) already fits the new values 'item' / 'place' — no ENUM.
* ``character_quests``: ``anchor_location_id`` (the region anchor of an item quest turned in from the journal,
  fixed at accept) and ``source_item_id`` (the note read to take it). No FKs (history / cross-service).
* ``quest_source_items`` — item -> quest links (``item_id`` UNIQUE: one item opens at most one quest; no FK to
  inventory ``items``), ``quest_id`` -> quests CASCADE.
* ``character_quest_discoveries`` — per-character «вы что-то заметили» push claim and «Пройти мимо».
* ``quest_item_takes`` — item-loss safety ledger of «take the note, then accept» (no FK: outlives the quest).

No backfill: every existing quest is an NPC or a board quest and behaves exactly as before
(``turn_in_board_id`` NULL = a board quest's own board).

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be repeated.
Foreign keys added to EXISTING tables are created only on MySQL (SQLite cannot ALTER constraints; the SQLite
test fixtures build tables from the models). New tables carry their FKs inline.

Downgrade: item / place quests lose their source and are switched off (``is_active = 0``) — the old code would
treat them as board quests without a board; a quest turned in at a foreign board (``turn_in_board_id`` set on a
non-board quest) goes back to the journal. Then the three tables, the two ``character_quests`` columns and the
five ``quests`` columns (FKs before their backing indexes) are dropped. NPC / board quests are untouched.

Revision ID: 069_quest_items_places
Revises: 068_quest_boards
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql

revision = '069_quest_items_places'
down_revision = '068_quest_boards'
branch_labels = None
depends_on = None

QUESTS = 'quests'
CHARACTER_QUESTS = 'character_quests'
SOURCE_ITEMS = 'quest_source_items'
DISCOVERIES = 'character_quest_discoveries'
ITEM_TAKES = 'quest_item_takes'

PLACE_INDEX = 'ix_quests_place_location'
PLACE_FK = 'fk_quests_place_location'
TURN_IN_BOARD_INDEX = 'ix_quests_turn_in_board'
TURN_IN_BOARD_FK = 'fk_quests_turn_in_board'

QUEST_COLUMNS = (
    ('consume_source_item', lambda: sa.Column('consume_source_item', sa.Boolean(), nullable=False,
                                              server_default=sa.text('1'))),
    ('place_location_id', lambda: sa.Column('place_location_id', sa.BigInteger(), nullable=True)),
    ('discovery_text', lambda: sa.Column('discovery_text', sa.Text(), nullable=True)),
    ('discovery_hidden_until_met', lambda: sa.Column('discovery_hidden_until_met', sa.Boolean(), nullable=False,
                                                     server_default=sa.text('1'))),
    ('turn_in_board_id', lambda: sa.Column('turn_in_board_id', sa.Integer(), nullable=True)),
)

CHARACTER_QUEST_COLUMNS = (
    ('anchor_location_id', lambda: sa.Column('anchor_location_id', sa.BigInteger(), nullable=True)),
    ('source_item_id', lambda: sa.Column('source_item_id', sa.Integer(), nullable=True)),
)


def _claim_key_type():
    return sa.CHAR(36).with_variant(mysql.CHAR(36, charset='ascii', collation='ascii_bin'), 'mysql')


def _columns(bind, table) -> dict:
    return {c['name']: c for c in inspect(bind).get_columns(table)}


def _index_names(bind, table) -> set:
    return {i['name'] for i in inspect(bind).get_indexes(table)}


def _fk_names(bind, table) -> set:
    return {fk.get('name') for fk in inspect(bind).get_foreign_keys(table)}


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    is_mysql = bind.dialect.name == 'mysql'

    # --- quests: item / place source config + turn-in board ----------------------------------------
    quest_cols = _columns(bind, QUESTS)
    for name, column in QUEST_COLUMNS:
        if name not in quest_cols:
            op.add_column(QUESTS, column())
    quest_indexes = _index_names(bind, QUESTS)
    if PLACE_INDEX not in quest_indexes:
        op.create_index(PLACE_INDEX, QUESTS, ['place_location_id'])
    if TURN_IN_BOARD_INDEX not in quest_indexes:
        op.create_index(TURN_IN_BOARD_INDEX, QUESTS, ['turn_in_board_id'])
    if is_mysql:
        quest_fks = _fk_names(bind, QUESTS)
        if PLACE_FK not in quest_fks:
            op.create_foreign_key(PLACE_FK, QUESTS, 'Locations', ['place_location_id'], ['id'], ondelete='SET NULL')
        if TURN_IN_BOARD_FK not in quest_fks:
            op.create_foreign_key(TURN_IN_BOARD_FK, QUESTS, 'quest_boards', ['turn_in_board_id'], ['id'],
                                  ondelete='SET NULL')

    # --- character_quests: anchor at accept + the note read -----------------------------------------
    cq_cols = _columns(bind, CHARACTER_QUESTS)
    for name, column in CHARACTER_QUEST_COLUMNS:
        if name not in cq_cols:
            op.add_column(CHARACTER_QUESTS, column())

    tables = _tables(bind)
    # --- quest_source_items ---------------------------------------------------------------------------
    if SOURCE_ITEMS not in tables:
        op.create_table(
            SOURCE_ITEMS,
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='CASCADE', name='fk_quest_source_items_quest'),
                      nullable=False),
            sa.Column('item_id', sa.Integer(), nullable=False),
            sa.UniqueConstraint('item_id', name='uq_quest_source_items_item'),
            sa.Index('ix_quest_source_items_quest', 'quest_id'),
        )

    # --- character_quest_discoveries -----------------------------------------------------------------
    if DISCOVERIES not in tables:
        op.create_table(
            DISCOVERIES,
            sa.Column('character_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='CASCADE', name='fk_cqd_quest'),
                      primary_key=True, autoincrement=False),
            sa.Column('notified_at', sa.DateTime(), nullable=True),
            sa.Column('dismissed_at', sa.DateTime(), nullable=True),
            sa.Index('ix_cqd_quest', 'quest_id'),
        )

    # --- quest_item_takes ------------------------------------------------------------------------------
    if ITEM_TAKES not in tables:
        op.create_table(
            ITEM_TAKES,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('op_key', _claim_key_type(), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('quest_id', sa.BigInteger(), nullable=False),
            sa.Column('item_id', sa.Integer(), nullable=False),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'taking'")),
            sa.Column('character_quest_id', sa.BigInteger(), nullable=True),
            sa.Column('last_error', sa.String(255), nullable=True),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.TIMESTAMP(), nullable=True),
            sa.UniqueConstraint('op_key', name='uq_quest_item_takes_op_key'),
            sa.Index('ix_qit_character_status', 'character_id', 'status'),
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_mysql = bind.dialect.name == 'mysql'

    quest_cols = _columns(bind, QUESTS)
    # the old code knows only npc / board sources and a board quest's own board
    op.execute(sa.text("UPDATE quests SET is_active = 0 WHERE source_type IN ('item', 'place')"))
    if 'turn_in_board_id' in quest_cols:
        op.execute(sa.text(
            "UPDATE quests SET turn_in_mode = 'journal' "
            "WHERE turn_in_mode = 'board' AND source_type <> 'board'"))

    tables = _tables(bind)
    for table in (ITEM_TAKES, DISCOVERIES, SOURCE_ITEMS):
        if table in tables:
            op.drop_table(table)

    cq_cols = _columns(bind, CHARACTER_QUESTS)
    for name, _column in reversed(CHARACTER_QUEST_COLUMNS):
        if name in cq_cols:
            op.drop_column(CHARACTER_QUESTS, name)

    # the FKs first, then their backing indexes, then the columns (MySQL errno 1553 otherwise)
    if is_mysql:
        quest_fks = _fk_names(bind, QUESTS)
        if TURN_IN_BOARD_FK in quest_fks:
            op.drop_constraint(TURN_IN_BOARD_FK, QUESTS, type_='foreignkey')
        if PLACE_FK in quest_fks:
            op.drop_constraint(PLACE_FK, QUESTS, type_='foreignkey')
    quest_indexes = _index_names(bind, QUESTS)
    if TURN_IN_BOARD_INDEX in quest_indexes:
        op.drop_index(TURN_IN_BOARD_INDEX, table_name=QUESTS)
    if PLACE_INDEX in quest_indexes:
        op.drop_index(PLACE_INDEX, table_name=QUESTS)
    for name, _column in reversed(QUEST_COLUMNS):
        if name in quest_cols:
            op.drop_column(QUESTS, name)
