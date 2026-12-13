"""Quest mechanics, stage B (FEAT-220): quest stages, branches / endings, dialogue conditions.

* ``quest_stages`` — 0 or 1..20 stages per quest (``quest_id`` -> quests CASCADE, backed by
  ``ix_qs_quest (quest_id, sort_order)``). ``next_stage_id`` has no FK (same quest, validated by the app);
  ending stages carry an ending title and a fixed reward bonus.
* ``quest_objectives.stage_id`` — the stage the objective belongs to (NULL = the quest has no stages);
  ``ix_qo_stage`` backs ``fk_qo_stage`` -> quest_stages CASCADE.
* ``character_quests.current_stage_id`` / ``ending_stage_id`` — no FK on purpose (reconciled by the app;
  the history survives stage deletion).
* ``character_quest_stages`` — the stage path of a character quest (entered / completed, the dialogue
  choice that led there); ``ix_cqs_cq (character_quest_id, entered_at)`` backs ``fk_cqs_cq`` -> CASCADE.
* ``dialogue_options.conditions`` / ``quest_effect`` (JSON) and ``show_locked`` (bool, default 0).

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be
repeated. No backfill: stageless quests keep ``stage_id`` / ``current_stage_id`` NULL (= one implicit stage).
Foreign keys added to EXISTING tables are created only on MySQL (SQLite cannot ALTER constraints; the
SQLite test fixtures build tables from the models).

Downgrade is **lossy**: stages, endings, the stage path / choices of character quests and the dialogue
conditions / branch effects are gone. ``fk_qo_stage`` is dropped before its backing index; the new tables
are dropped whole (their FK-backing indexes go with them).

Revision ID: 066_quest_stages_b
Revises: 065_quest_mechanics_a
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '066_quest_stages_b'
down_revision = '065_quest_mechanics_a'
branch_labels = None
depends_on = None

STAGES = 'quest_stages'
CQ_STAGES = 'character_quest_stages'
OBJECTIVES = 'quest_objectives'
CHAR_QUESTS = 'character_quests'
OPTIONS = 'dialogue_options'

STAGE_QUEST_INDEX = 'ix_qs_quest'
OBJECTIVE_STAGE_INDEX = 'ix_qo_stage'
OBJECTIVE_STAGE_FK = 'fk_qo_stage'
CQS_CQ_INDEX = 'ix_cqs_cq'


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def _index_names(bind, table) -> set:
    return {i['name'] for i in inspect(bind).get_indexes(table)}


def _fk_names(bind, table) -> set:
    return {fk.get('name') for fk in inspect(bind).get_foreign_keys(table)}


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    is_mysql = bind.dialect.name == 'mysql'

    # --- quest_stages -----------------------------------------------------------------------
    if STAGES not in _tables(bind):
        op.create_table(
            STAGES,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='CASCADE', name='fk_qs_quest'), nullable=False),
            sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('title', sa.String(255), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('is_ending', sa.Boolean(), nullable=False, server_default=sa.text('0')),
            sa.Column('next_stage_id', sa.BigInteger(), nullable=True),
            sa.Column('ending_title', sa.String(100), nullable=True),
            sa.Column('reward_currency', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('reward_exp', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('reward_items', sa.JSON(), nullable=True),
            sa.Index(STAGE_QUEST_INDEX, 'quest_id', 'sort_order'),
        )

    # --- quest_objectives.stage_id (+ own index, then the FK) -------------------------------
    if 'stage_id' not in _columns(bind, OBJECTIVES):
        op.add_column(OBJECTIVES, sa.Column('stage_id', sa.BigInteger(), nullable=True))
    if OBJECTIVE_STAGE_INDEX not in _index_names(bind, OBJECTIVES):
        op.create_index(OBJECTIVE_STAGE_INDEX, OBJECTIVES, ['stage_id'])
    if is_mysql and OBJECTIVE_STAGE_FK not in _fk_names(bind, OBJECTIVES):
        op.create_foreign_key(OBJECTIVE_STAGE_FK, OBJECTIVES, STAGES, ['stage_id'], ['id'], ondelete='CASCADE')

    # --- character_quests: current / ending stage (no FK) -----------------------------------
    cq_cols = _columns(bind, CHAR_QUESTS)
    if 'current_stage_id' not in cq_cols:
        op.add_column(CHAR_QUESTS, sa.Column('current_stage_id', sa.BigInteger(), nullable=True))
    if 'ending_stage_id' not in cq_cols:
        op.add_column(CHAR_QUESTS, sa.Column('ending_stage_id', sa.BigInteger(), nullable=True))

    # --- character_quest_stages (stage path) ------------------------------------------------
    if CQ_STAGES not in _tables(bind):
        op.create_table(
            CQ_STAGES,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('character_quest_id', sa.BigInteger(),
                      sa.ForeignKey('character_quests.id', ondelete='CASCADE', name='fk_cqs_cq'), nullable=False),
            sa.Column('stage_id', sa.BigInteger(), nullable=False),
            sa.Column('stage_title', sa.String(255), nullable=False),
            sa.Column('via', sa.String(16), nullable=False),
            sa.Column('choice_text', sa.String(500), nullable=True),
            sa.Column('npc_id', sa.Integer(), nullable=True),
            sa.Column('entered_at', sa.DateTime(), nullable=False),
            sa.Column('completed_at', sa.DateTime(), nullable=True),
            sa.Index(CQS_CQ_INDEX, 'character_quest_id', 'entered_at'),
        )

    # --- dialogue_options: conditions, branch effect, show-locked ---------------------------
    if OPTIONS in _tables(bind):
        opt_cols = _columns(bind, OPTIONS)
        if 'conditions' not in opt_cols:
            op.add_column(OPTIONS, sa.Column('conditions', sa.JSON(), nullable=True))
        if 'quest_effect' not in opt_cols:
            op.add_column(OPTIONS, sa.Column('quest_effect', sa.JSON(), nullable=True))
        if 'show_locked' not in opt_cols:
            op.add_column(OPTIONS, sa.Column('show_locked', sa.Boolean(), nullable=False,
                                             server_default=sa.text('0')))


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if OPTIONS in tables:
        opt_cols = _columns(bind, OPTIONS)
        for col in ('show_locked', 'quest_effect', 'conditions'):
            if col in opt_cols:
                op.drop_column(OPTIONS, col)

    if CQ_STAGES in tables:
        op.drop_table(CQ_STAGES)

    cq_cols = _columns(bind, CHAR_QUESTS)
    for col in ('ending_stage_id', 'current_stage_id'):
        if col in cq_cols:
            op.drop_column(CHAR_QUESTS, col)

    # the FK first, then its backing index, then the column (MySQL errno 1553 otherwise)
    if OBJECTIVE_STAGE_FK in _fk_names(bind, OBJECTIVES):
        op.drop_constraint(OBJECTIVE_STAGE_FK, OBJECTIVES, type_='foreignkey')
    if OBJECTIVE_STAGE_INDEX in _index_names(bind, OBJECTIVES):
        op.drop_index(OBJECTIVE_STAGE_INDEX, table_name=OBJECTIVES)
    if 'stage_id' in _columns(bind, OBJECTIVES):
        op.drop_column(OBJECTIVES, 'stage_id')

    if STAGES in _tables(bind):
        op.drop_table(STAGES)
