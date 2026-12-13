"""Quest boards (FEAT-222): notice boards in locations as a second quest source next to NPCs.

* ``quest_boards`` — boards of a location (name, description, on/off, access conditions in the dialogue-condition
  format, optional faction + rank gate, sort order). ``location_id`` -> Locations CASCADE (backed by
  ``ix_quest_boards_location``); ``faction_id`` / ``min_faction_rank_id`` have no FK (character-service tables).
* ``quests``: ``npc_id`` becomes NULLable (a board quest has no giver NPC; ``ix_quests_npc_id`` is kept),
  ``source_type`` ('npc' | 'board', default 'npc' — every existing row stays an NPC quest), ``board_id``
  (``ix_quests_board`` backs ``fk_quests_board`` -> quest_boards SET NULL: a deleted board leaves its quests
  «без источника»), ``customer_text`` / ``customer_npc_id`` (the signature on a note; the NPC is a link only, no
  FK), ``notice_style`` / ``seal_color`` (note look, NULL = read-time default). Plain VARCHARs validated in
  Python — no ENUM. ``turn_in_mode`` VARCHAR(10) already fits the new value 'board'.

No backfill: every existing quest is an NPC quest with a giver, so it behaves exactly as before.

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be repeated.
Foreign keys added to EXISTING tables are created only on MySQL (SQLite cannot ALTER constraints; the SQLite
test fixtures build tables from the models).

Downgrade is **lossy**: board quests (``npc_id`` NULL) get ``npc_id = 0`` (orphaned, invisible — no NPC 0),
the FK goes before its backing index, the six new ``quests`` columns are dropped, ``npc_id`` is NOT NULL again
and ``quest_boards`` is dropped — boards, sources, customers and note looks are gone; a quest whose
``turn_in_mode`` is 'board' is switched to 'journal' (the old code knows no 'board').

Revision ID: 068_quest_boards
Revises: 067_quest_fail_party_c
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '068_quest_boards'
down_revision = '067_quest_fail_party_c'
branch_labels = None
depends_on = None

QUESTS = 'quests'
BOARDS = 'quest_boards'

BOARD_LOCATION_INDEX = 'ix_quest_boards_location'
BOARD_LOCATION_FK = 'fk_quest_boards_location'
QUEST_BOARD_INDEX = 'ix_quests_board'
QUEST_BOARD_FK = 'fk_quests_board'

QUEST_COLUMNS = (
    ('source_type', lambda: sa.Column('source_type', sa.String(10), nullable=False,
                                      server_default=sa.text("'npc'"))),
    ('board_id', lambda: sa.Column('board_id', sa.Integer(), nullable=True)),
    ('customer_text', lambda: sa.Column('customer_text', sa.String(120), nullable=True)),
    ('customer_npc_id', lambda: sa.Column('customer_npc_id', sa.Integer(), nullable=True)),
    ('notice_style', lambda: sa.Column('notice_style', sa.String(10), nullable=True)),
    ('seal_color', lambda: sa.Column('seal_color', sa.String(10), nullable=True)),
)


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

    # --- quest_boards -------------------------------------------------------------------------
    if BOARDS not in _tables(bind):
        op.create_table(
            BOARDS,
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('location_id', sa.BigInteger(),
                      sa.ForeignKey('Locations.id', ondelete='CASCADE', name=BOARD_LOCATION_FK), nullable=False),
            sa.Column('name', sa.String(100), nullable=False),
            sa.Column('description', sa.String(500), nullable=True),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('1')),
            sa.Column('access_conditions', sa.JSON(), nullable=True),
            sa.Column('faction_id', sa.Integer(), nullable=True),
            sa.Column('min_faction_rank_id', sa.Integer(), nullable=True),
            sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=sa.func.now()),
            sa.Index(BOARD_LOCATION_INDEX, 'location_id', 'sort_order'),
        )

    # --- quests: giver optional, source / board / customer / note look ---------------------------
    quest_cols = _columns(bind, QUESTS)
    if is_mysql and not quest_cols['npc_id'].get('nullable', False):
        op.alter_column(QUESTS, 'npc_id', existing_type=sa.Integer(), nullable=True)
    for name, column in QUEST_COLUMNS:
        if name not in quest_cols:
            op.add_column(QUESTS, column())
    if QUEST_BOARD_INDEX not in _index_names(bind, QUESTS):
        op.create_index(QUEST_BOARD_INDEX, QUESTS, ['board_id'])
    if is_mysql and QUEST_BOARD_FK not in _fk_names(bind, QUESTS):
        op.create_foreign_key(QUEST_BOARD_FK, QUESTS, BOARDS, ['board_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    bind = op.get_bind()
    is_mysql = bind.dialect.name == 'mysql'

    quest_cols = _columns(bind, QUESTS)
    # the old code knows no 'board' turn-in and no giver-less quest
    if 'turn_in_mode' in quest_cols:
        op.execute(sa.text("UPDATE quests SET turn_in_mode = 'journal' WHERE turn_in_mode = 'board'"))
    op.execute(sa.text("UPDATE quests SET npc_id = 0 WHERE npc_id IS NULL"))

    # the FK first, then its backing index, then the columns (MySQL errno 1553 otherwise)
    if QUEST_BOARD_FK in _fk_names(bind, QUESTS):
        op.drop_constraint(QUEST_BOARD_FK, QUESTS, type_='foreignkey')
    if QUEST_BOARD_INDEX in _index_names(bind, QUESTS):
        op.drop_index(QUEST_BOARD_INDEX, table_name=QUESTS)
    for name, _column in reversed(QUEST_COLUMNS):
        if name in quest_cols:
            op.drop_column(QUESTS, name)
    if is_mysql and quest_cols['npc_id'].get('nullable', False):
        op.alter_column(QUESTS, 'npc_id', existing_type=sa.Integer(), nullable=False)

    if BOARDS in _tables(bind):
        op.drop_table(BOARDS)
