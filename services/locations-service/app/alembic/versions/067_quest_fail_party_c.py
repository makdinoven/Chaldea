"""Quest mechanics, stage C (FEAT-221): time limits, failure, retake cooldown, fail conditions, party quests.

* ``quests``: ``time_limit_minutes`` (NULL = no limit), ``retry_cooldown_minutes`` (NULL / 0 = retake right
  away), ``fail_is_final`` (a failure closes the quest for the character), ``fail_conditions`` (JSON, any-of
  records ``{kind, ...params, not}``), ``is_party`` (taken by a party leader for the whole party).
* ``quest_stages.fail_conditions`` — fail conditions active only while a holder stands on that stage.
* ``quest_party_runs`` — one row per party run of a party quest (status active | completed | failed).
  ``quest_id`` -> quests CASCADE (backed by ``ix_qpr_quest``); ``party_id`` has no FK (party-service table,
  rows are deleted on disband). ``ix_qpr_status_checked`` drives the sweep (oldest ``checked_at`` first).
* ``character_quests``: ``deadline_at``, ``failed_at``, ``fail_reason``, ``fail_text``, ``turn_in_started_at``
  (turn-in reservation against expiry), ``fail_checked_at`` (sweep round robin), ``party_run_id``
  (``ix_cq_party_run`` backs ``fk_cq_party_run`` -> quest_party_runs SET NULL), the «Проваленные» history
  index ``ix_cq_char_status_failed`` and the expiry index ``ix_cq_status_deadline``.

``status`` stays VARCHAR(20): ``'failed'`` fits and the generated ``active_slot`` is NULL for it (a failed row
never blocks a retake). No backfill — every existing row has no deadline and is not a party row, so quests
without the new settings behave exactly as before.

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be repeated.
Foreign keys added to EXISTING tables are created only on MySQL (SQLite cannot ALTER constraints; the SQLite
test fixtures build tables from the models).

Downgrade is **lossy**: rows with ``status = 'failed'`` become ``'abandoned'`` first (the old code knows no
``failed``), then the FK goes before its backing index, the columns and the runs table are dropped — time
limits, cooldowns, fail conditions, party runs and failure reasons are gone.

Revision ID: 067_quest_fail_party_c
Revises: 066_quest_stages_b
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '067_quest_fail_party_c'
down_revision = '066_quest_stages_b'
branch_labels = None
depends_on = None

QUESTS = 'quests'
STAGES = 'quest_stages'
RUNS = 'quest_party_runs'
CHAR_QUESTS = 'character_quests'

RUN_QUEST_INDEX = 'ix_qpr_quest'
RUN_STATUS_INDEX = 'ix_qpr_status_checked'
CQ_RUN_INDEX = 'ix_cq_party_run'
CQ_RUN_FK = 'fk_cq_party_run'
CQ_FAILED_INDEX = 'ix_cq_char_status_failed'
CQ_DEADLINE_INDEX = 'ix_cq_status_deadline'

QUEST_COLUMNS = (
    ('time_limit_minutes', lambda: sa.Column('time_limit_minutes', sa.Integer(), nullable=True)),
    ('retry_cooldown_minutes', lambda: sa.Column('retry_cooldown_minutes', sa.Integer(), nullable=True)),
    ('fail_is_final', lambda: sa.Column('fail_is_final', sa.Boolean(), nullable=False,
                                        server_default=sa.text('0'))),
    ('fail_conditions', lambda: sa.Column('fail_conditions', sa.JSON(), nullable=True)),
    ('is_party', lambda: sa.Column('is_party', sa.Boolean(), nullable=False, server_default=sa.text('0'))),
)
CQ_COLUMNS = (
    ('deadline_at', lambda: sa.Column('deadline_at', sa.DateTime(), nullable=True)),
    ('failed_at', lambda: sa.Column('failed_at', sa.DateTime(), nullable=True)),
    ('fail_reason', lambda: sa.Column('fail_reason', sa.String(20), nullable=True)),
    ('fail_text', lambda: sa.Column('fail_text', sa.String(255), nullable=True)),
    ('turn_in_started_at', lambda: sa.Column('turn_in_started_at', sa.DateTime(), nullable=True)),
    ('fail_checked_at', lambda: sa.Column('fail_checked_at', sa.DateTime(), nullable=True)),
    ('party_run_id', lambda: sa.Column('party_run_id', sa.BigInteger(), nullable=True)),
)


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

    # --- quests: time limit, cooldown / final failure, fail conditions, party flag -----------
    quest_cols = _columns(bind, QUESTS)
    for name, column in QUEST_COLUMNS:
        if name not in quest_cols:
            op.add_column(QUESTS, column())

    # --- quest_stages.fail_conditions --------------------------------------------------------
    if STAGES in _tables(bind) and 'fail_conditions' not in _columns(bind, STAGES):
        op.add_column(STAGES, sa.Column('fail_conditions', sa.JSON(), nullable=True))

    # --- quest_party_runs ---------------------------------------------------------------------
    if RUNS not in _tables(bind):
        op.create_table(
            RUNS,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='CASCADE', name='fk_qpr_quest'), nullable=False),
            sa.Column('party_id', sa.Integer(), nullable=False),
            sa.Column('leader_character_id', sa.Integer(), nullable=False),
            sa.Column('status', sa.String(16), nullable=False, server_default=sa.text("'active'")),
            sa.Column('fail_reason', sa.String(20), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('closed_at', sa.DateTime(), nullable=True),
            sa.Column('checked_at', sa.DateTime(), nullable=True),
            sa.Index(RUN_QUEST_INDEX, 'quest_id'),
            sa.Index(RUN_STATUS_INDEX, 'status', 'checked_at'),
        )

    # --- character_quests: deadline, failure, reservation, sweep stamp, party run -------------
    cq_cols = _columns(bind, CHAR_QUESTS)
    for name, column in CQ_COLUMNS:
        if name not in cq_cols:
            op.add_column(CHAR_QUESTS, column())
    cq_indexes = _index_names(bind, CHAR_QUESTS)
    if CQ_RUN_INDEX not in cq_indexes:
        op.create_index(CQ_RUN_INDEX, CHAR_QUESTS, ['party_run_id'])
    if CQ_FAILED_INDEX not in cq_indexes:
        op.create_index(CQ_FAILED_INDEX, CHAR_QUESTS, ['character_id', 'status', 'failed_at'])
    if CQ_DEADLINE_INDEX not in cq_indexes:
        op.create_index(CQ_DEADLINE_INDEX, CHAR_QUESTS, ['status', 'deadline_at'])
    if is_mysql and CQ_RUN_FK not in _fk_names(bind, CHAR_QUESTS):
        op.create_foreign_key(CQ_RUN_FK, CHAR_QUESTS, RUNS, ['party_run_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    bind = op.get_bind()

    # the old code knows no 'failed' status — such rows read as abandoned history
    op.execute(sa.text("UPDATE character_quests SET status = 'abandoned' WHERE status = 'failed'"))

    # the FK first, then its backing index, then the columns (MySQL errno 1553 otherwise)
    if CQ_RUN_FK in _fk_names(bind, CHAR_QUESTS):
        op.drop_constraint(CQ_RUN_FK, CHAR_QUESTS, type_='foreignkey')
    cq_indexes = _index_names(bind, CHAR_QUESTS)
    for index in (CQ_DEADLINE_INDEX, CQ_FAILED_INDEX, CQ_RUN_INDEX):
        if index in cq_indexes:
            op.drop_index(index, table_name=CHAR_QUESTS)
    cq_cols = _columns(bind, CHAR_QUESTS)
    for name, _column in reversed(CQ_COLUMNS):
        if name in cq_cols:
            op.drop_column(CHAR_QUESTS, name)

    if RUNS in _tables(bind):
        op.drop_table(RUNS)

    if STAGES in _tables(bind) and 'fail_conditions' in _columns(bind, STAGES):
        op.drop_column(STAGES, 'fail_conditions')

    quest_cols = _columns(bind, QUESTS)
    for name, _column in reversed(QUEST_COLUMNS):
        if name in quest_cols:
            op.drop_column(QUESTS, name)
