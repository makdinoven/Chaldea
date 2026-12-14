"""Courier quests (FEAT-229): items issued when a quest is taken, a failure penalty and stolen parcels.

* ``quests.issue_items`` JSON NULL — ``[{item_id, quantity, stolen_item_id|null}]`` put into the bag at accept;
* ``quests.fail_reputation_penalty`` INT NULL — reputation subtracted on a penalising failure (0..1000, app-checked);
* ``quests.fail_shadow_penalty`` INT NULL — «тень» added on a penalising failure (0..1000, app-checked);
* ``character_quests.fail_penalty_state`` VARCHAR(10) NULL — ``pending`` (claimed with the failure) / ``done``;
  index ``ix_cq_fail_penalty_state`` for the sweep;
* ``character_quests.fail_penalty`` JSON NULL — snapshot of what the failure costs (reputation / shadow / stolen map);
* ``quest_reward_grants.kind`` VARCHAR(10) NOT NULL DEFAULT 'reward' — ``reward`` | ``issue`` | ``stolen``;
* ``quest_reward_grants.source_item_id`` INT NULL — the issued item a ``stolen`` row replaces.

No FKs, no ENUM changes. Every step checks the schema first, so a half-applied run (MySQL DDL is not
transactional) can be repeated. Downgrade drops the index and the columns.

Revision ID: 074_courier_quests
Revises: 073_quest_shadow
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '074_courier_quests'
down_revision = '073_quest_shadow'
branch_labels = None
depends_on = None

QUESTS = 'quests'
CQ = 'character_quests'
GRANTS = 'quest_reward_grants'
STATE_INDEX = 'ix_cq_fail_penalty_state'


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def _indexes(bind, table) -> set:
    return {i['name'] for i in inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    quest_cols = _columns(bind, QUESTS)
    if 'issue_items' not in quest_cols:
        op.add_column(QUESTS, sa.Column('issue_items', sa.JSON(), nullable=True))
    if 'fail_reputation_penalty' not in quest_cols:
        op.add_column(QUESTS, sa.Column('fail_reputation_penalty', sa.Integer(), nullable=True))
    if 'fail_shadow_penalty' not in quest_cols:
        op.add_column(QUESTS, sa.Column('fail_shadow_penalty', sa.Integer(), nullable=True))

    cq_cols = _columns(bind, CQ)
    if 'fail_penalty_state' not in cq_cols:
        op.add_column(CQ, sa.Column('fail_penalty_state', sa.String(10), nullable=True))
    if 'fail_penalty' not in cq_cols:
        op.add_column(CQ, sa.Column('fail_penalty', sa.JSON(), nullable=True))
    if STATE_INDEX not in _indexes(bind, CQ):
        op.create_index(STATE_INDEX, CQ, ['fail_penalty_state'])

    grant_cols = _columns(bind, GRANTS)
    if 'kind' not in grant_cols:
        op.add_column(GRANTS, sa.Column('kind', sa.String(10), nullable=False, server_default=sa.text("'reward'")))
    if 'source_item_id' not in grant_cols:
        op.add_column(GRANTS, sa.Column('source_item_id', sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    grant_cols = _columns(bind, GRANTS)
    if 'source_item_id' in grant_cols:
        op.drop_column(GRANTS, 'source_item_id')
    if 'kind' in grant_cols:
        op.drop_column(GRANTS, 'kind')

    if STATE_INDEX in _indexes(bind, CQ):
        op.drop_index(STATE_INDEX, table_name=CQ)
    cq_cols = _columns(bind, CQ)
    if 'fail_penalty' in cq_cols:
        op.drop_column(CQ, 'fail_penalty')
    if 'fail_penalty_state' in cq_cols:
        op.drop_column(CQ, 'fail_penalty_state')

    quest_cols = _columns(bind, QUESTS)
    for column in ('fail_shadow_penalty', 'fail_reputation_penalty', 'issue_items'):
        if column in quest_cols:
            op.drop_column(QUESTS, column)
