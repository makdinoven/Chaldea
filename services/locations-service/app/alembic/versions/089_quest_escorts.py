"""FEAT-253: «Сопроводить жителя» — escort state.

* ``quest_escorts`` — one attempt of an ``escort_npc`` objective: who leads (``leader_character_id``), which NPC,
  where it came from (``home_location_id``, the return point), where it goes, the deadline and how it ended.
  ``active_slot`` = stored generated column (1 while ``starting`` / ``active``, NULL otherwise) and two unique
  keys on it: one NPC walks with one leader at a time, one attempt per (character quest, objective) at a time.
  ``stop_pending`` marks a character-service stop call still owed (retried by the quest sweep). No FKs (history).

The follow pointer itself lives on ``characters.npc_follow_character_id`` (character-service migration
061_npc_follow). Checks first, so a half-applied run can be repeated. Downgrade drops the table.

Revision ID: 089_quest_escorts
Revises: 088_npc_fates
Create Date: 2026-12-20

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects.mysql import TINYINT

revision = '089_quest_escorts'
down_revision = '088_npc_fates'
branch_labels = None
depends_on = None

TABLE = 'quest_escorts'
ACTIVE_SLOT_EXPR = "CASE WHEN status IN ('starting', 'active') THEN 1 ELSE NULL END"


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE in set(inspect(bind).get_table_names()):
        return
    op.create_table(
        TABLE,
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True, autoincrement=True),
        sa.Column('character_quest_id', sa.BigInteger(), nullable=False),
        sa.Column('objective_id', sa.BigInteger(), nullable=False),
        sa.Column('quest_id', sa.BigInteger(), nullable=False),
        sa.Column('party_run_id', sa.BigInteger(), nullable=True),
        sa.Column('npc_id', sa.Integer(), nullable=False),
        sa.Column('leader_character_id', sa.Integer(), nullable=False),
        sa.Column('home_location_id', sa.BigInteger(), nullable=True),
        sa.Column('destination_location_id', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('end_reason', sa.String(20), nullable=True),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('deadline_at', sa.DateTime(), nullable=True),
        sa.Column('ended_at', sa.DateTime(), nullable=True),
        sa.Column('returned_home', sa.Boolean(), nullable=False, server_default=sa.text('0')),
        sa.Column('stop_pending', sa.Boolean(), nullable=False, server_default=sa.text('0')),
        sa.Column('active_slot', TINYINT().with_variant(sa.SmallInteger(), 'sqlite'),
                  sa.Computed(ACTIVE_SLOT_EXPR, persisted=True), nullable=True),
        sa.UniqueConstraint('npc_id', 'active_slot', name='uq_qe_npc_active'),
        sa.UniqueConstraint('character_quest_id', 'objective_id', 'active_slot', name='uq_qe_cq_obj_active'),
        sa.Index('ix_qe_status_deadline', 'status', 'deadline_at'),
        sa.Index('ix_qe_leader', 'leader_character_id', 'status'),
        sa.Index('ix_qe_stop_pending', 'stop_pending'),
        sa.Index('ix_qe_cq', 'character_quest_id'),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE in set(inspect(bind).get_table_names()):
        op.drop_table(TABLE)
