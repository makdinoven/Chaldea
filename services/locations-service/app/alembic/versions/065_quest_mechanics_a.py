"""Quest mechanics, stage A (FEAT-219): chains, NPC turn-in, reward choice, objective params, history.

* ``quests.turn_in_mode`` (``journal`` | ``npc``, default ``journal``) and ``quests.turn_in_npc_id``
  (NPC mode only; NULL = the quest giver).
* ``quest_objectives.params`` — per-type objective parameters (JSON, whitelisted keys; e.g. the
  location / region filter of kill objectives, ``min_chars`` / ``intent`` of ``rp_post``).
* ``character_quests.reward_option_id`` (no FK on purpose — the history survives option deletion),
  ``reward_snapshot`` (what a completion really gave), ``ready_notified_at`` (the «можно сдать»
  push is sent once) and the history index ``ix_cq_char_status_done``.
* ``quest_prerequisites`` — quest chains (all-of). ``quest_id`` -> quests CASCADE,
  ``required_quest_id`` -> quests RESTRICT (a link of a chain cannot be deleted). The primary key
  starts with ``quest_id`` and ``ix_qp_required`` backs the second FK (MySQL needs an index per FK).
* ``quest_reward_options`` — 0 or 2..6 reward variants per quest; ``ix_qro_quest`` backs the FK.

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be
repeated. No data backfill: all new columns are nullable or defaulted.

Downgrade drops the new tables, columns and index. That is **lossy**: quest chains, reward
variants, objective parameters, chosen options / reward snapshots of completed quests and the
NPC turn-in settings are gone. New tables are dropped whole (their FK-backing indexes go with them).

Revision ID: 065_quest_mechanics_a
Revises: 064_quest_progress_repair
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '065_quest_mechanics_a'
down_revision = '064_quest_progress_repair'
branch_labels = None
depends_on = None

QUESTS = 'quests'
OBJECTIVES = 'quest_objectives'
CHAR_QUESTS = 'character_quests'
PREREQS = 'quest_prerequisites'
OPTIONS = 'quest_reward_options'

HISTORY_INDEX = 'ix_cq_char_status_done'
PREREQ_REQUIRED_INDEX = 'ix_qp_required'
OPTION_QUEST_INDEX = 'ix_qro_quest'


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def _index_names(bind, table) -> set:
    return {i['name'] for i in inspect(bind).get_indexes(table)}


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()

    # --- quests: turn-in mode ---------------------------------------------------------------
    quest_cols = _columns(bind, QUESTS)
    if 'turn_in_mode' not in quest_cols:
        op.add_column(QUESTS, sa.Column('turn_in_mode', sa.String(10), nullable=False,
                                        server_default=sa.text("'journal'")))
    if 'turn_in_npc_id' not in quest_cols:
        op.add_column(QUESTS, sa.Column('turn_in_npc_id', sa.Integer(), nullable=True))

    # --- quest_objectives.params ------------------------------------------------------------
    if 'params' not in _columns(bind, OBJECTIVES):
        op.add_column(OBJECTIVES, sa.Column('params', sa.JSON(), nullable=True))

    # --- character_quests: chosen option, reward snapshot, ready push, history index --------
    cq_cols = _columns(bind, CHAR_QUESTS)
    if 'reward_option_id' not in cq_cols:
        op.add_column(CHAR_QUESTS, sa.Column('reward_option_id', sa.BigInteger(), nullable=True))
    if 'reward_snapshot' not in cq_cols:
        op.add_column(CHAR_QUESTS, sa.Column('reward_snapshot', sa.JSON(), nullable=True))
    if 'ready_notified_at' not in cq_cols:
        op.add_column(CHAR_QUESTS, sa.Column('ready_notified_at', sa.DateTime(), nullable=True))
    if HISTORY_INDEX not in _index_names(bind, CHAR_QUESTS):
        op.create_index(HISTORY_INDEX, CHAR_QUESTS, ['character_id', 'status', 'completed_at'])

    tables = _tables(bind)
    # --- quest_prerequisites ----------------------------------------------------------------
    if PREREQS not in tables:
        op.create_table(
            PREREQS,
            sa.Column('quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='CASCADE', name='fk_qp_quest'), nullable=False),
            sa.Column('required_quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='RESTRICT', name='fk_qp_required'), nullable=False),
            sa.PrimaryKeyConstraint('quest_id', 'required_quest_id'),
            sa.Index(PREREQ_REQUIRED_INDEX, 'required_quest_id'),
        )

    # --- quest_reward_options ---------------------------------------------------------------
    if OPTIONS not in tables:
        op.create_table(
            OPTIONS,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='CASCADE', name='fk_qro_quest'), nullable=False),
            sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('title', sa.String(100), nullable=True),
            sa.Column('reward_currency', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('reward_exp', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('reward_items', sa.JSON(), nullable=True),
            sa.Index(OPTION_QUEST_INDEX, 'quest_id'),
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    # New tables: dropped whole (never drop their FK-backing indexes first).
    for table in (OPTIONS, PREREQS):
        if table in tables:
            op.drop_table(table)

    if HISTORY_INDEX in _index_names(bind, CHAR_QUESTS):
        op.drop_index(HISTORY_INDEX, table_name=CHAR_QUESTS)
    cq_cols = _columns(bind, CHAR_QUESTS)
    for col in ('ready_notified_at', 'reward_snapshot', 'reward_option_id'):
        if col in cq_cols:
            op.drop_column(CHAR_QUESTS, col)

    if 'params' in _columns(bind, OBJECTIVES):
        op.drop_column(OBJECTIVES, 'params')

    quest_cols = _columns(bind, QUESTS)
    for col in ('turn_in_npc_id', 'turn_in_mode'):
        if col in quest_cols:
            op.drop_column(QUESTS, col)
