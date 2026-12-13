"""Personal quests from a GM (FEAT-224): GM assignments = offers + audit.

* ``quest_assignments`` — one row per (GM action, character): ``mode`` offer | direct, ``status`` offered ->
  accepted | declined | revoked, a refused attempt = failed_to_assign (+ ``fail_reason``). ``quest_id`` ->
  quests ON DELETE SET NULL (inline FK ``fk_qa_quest``, backed by ``ix_qa_quest``) + ``quest_title`` snapshot —
  the audit outlives the quest. ``open_slot`` = stored generated column (1 while 'offered', NULL otherwise) and
  ``UNIQUE (character_id, quest_id, open_slot)`` — at most one open offer per character and quest (the
  ``character_quests.active_slot`` pattern of 063). Character / user ids have no FK (convention).
* ``character_quests.assignment_id`` — the assignment a row was taken through (no FK: history), indexed.
* ``quests.source_type`` VARCHAR(10) already fits the new value 'personal' — no ENUM, no backfill.

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be repeated.

Downgrade: personal quests are switched off (``is_active = 0`` — the old code would treat them as board quests
without a board), then the index + column and the table are dropped.

Revision ID: 070_quest_assignments
Revises: 069_quest_items_places
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects.mysql import TINYINT

revision = '070_quest_assignments'
down_revision = '069_quest_items_places'
branch_labels = None
depends_on = None

ASSIGNMENTS = 'quest_assignments'
CHARACTER_QUESTS = 'character_quests'
CQ_ASSIGNMENT_INDEX = 'ix_cq_assignment'
OPEN_SLOT_EXPR = "CASE WHEN status = 'offered' THEN 1 ELSE NULL END"


def _columns(bind, table) -> dict:
    return {c['name']: c for c in inspect(bind).get_columns(table)}


def _index_names(bind, table) -> set:
    return {i['name'] for i in inspect(bind).get_indexes(table)}


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()

    if ASSIGNMENTS not in _tables(bind):
        op.create_table(
            ASSIGNMENTS,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('quest_id', sa.BigInteger(),
                      sa.ForeignKey('quests.id', ondelete='SET NULL', name='fk_qa_quest'), nullable=True),
            sa.Column('quest_title', sa.String(255), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('requested_character_id', sa.Integer(), nullable=True),
            sa.Column('mode', sa.String(10), nullable=False, server_default=sa.text("'offer'")),
            sa.Column('ignore_requirements', sa.Boolean(), nullable=False, server_default=sa.text('0')),
            sa.Column('message', sa.String(500), nullable=True),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'offered'")),
            sa.Column('fail_reason', sa.String(255), nullable=True),
            sa.Column('character_quest_id', sa.BigInteger(), nullable=True),
            sa.Column('assigned_by_user_id', sa.Integer(), nullable=False),
            sa.Column('revoked_by_user_id', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('responded_at', sa.DateTime(), nullable=True),
            sa.Column('revoked_at', sa.DateTime(), nullable=True),
            sa.Column('open_slot', TINYINT().with_variant(sa.SmallInteger(), 'sqlite'),
                      sa.Computed(OPEN_SLOT_EXPR, persisted=True), nullable=True),
            sa.UniqueConstraint('character_id', 'quest_id', 'open_slot', name='uq_quest_assignments_open'),
            sa.Index('ix_qa_character_status', 'character_id', 'status'),
            sa.Index('ix_qa_quest', 'quest_id'),
            sa.Index('ix_qa_created', 'created_at'),
        )

    if 'assignment_id' not in _columns(bind, CHARACTER_QUESTS):
        op.add_column(CHARACTER_QUESTS, sa.Column('assignment_id', sa.BigInteger(), nullable=True))
    if CQ_ASSIGNMENT_INDEX not in _index_names(bind, CHARACTER_QUESTS):
        op.create_index(CQ_ASSIGNMENT_INDEX, CHARACTER_QUESTS, ['assignment_id'])


def downgrade() -> None:
    bind = op.get_bind()
    # the old code knows no 'personal' source (it would read it as a board quest without a board)
    op.execute(sa.text("UPDATE quests SET is_active = 0 WHERE source_type = 'personal'"))

    if CQ_ASSIGNMENT_INDEX in _index_names(bind, CHARACTER_QUESTS):
        op.drop_index(CQ_ASSIGNMENT_INDEX, table_name=CHARACTER_QUESTS)
    if 'assignment_id' in _columns(bind, CHARACTER_QUESTS):
        op.drop_column(CHARACTER_QUESTS, 'assignment_id')
    if ASSIGNMENTS in _tables(bind):
        op.drop_table(ASSIGNMENTS)
