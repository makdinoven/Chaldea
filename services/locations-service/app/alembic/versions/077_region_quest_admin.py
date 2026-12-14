"""Region quest admin (FEAT-231): attention marks, admin quest notes, the staff-alert claim of the chronicle.

* new table ``quest_attention_acks`` — the admin's «Принято» / «В работе» mark + note of a «Требует внимания» item:
  ``item_key`` VARCHAR(191) UNIQUE (the item's stable key), ``status`` VARCHAR(12), ``note`` VARCHAR(2000) NULL,
  ``region_id`` BIGINT NULL (informational), ``updated_by_user_id``, ``updated_at``, ``resolved_at`` NULL. No FKs;
* new table ``quest_admin_notes`` — ``quest_id`` BIGINT PK + FK ``fk_qan_quest`` -> ``quests.id`` ON DELETE CASCADE
  (the PK doubles as the FK index), ``note`` TEXT, ``updated_by_user_id``, ``updated_at``;
* ``world_events.staff_notified_at`` DATETIME NULL + index ``ix_we_staff_notified`` — when admins / moderators were
  alerted about the event (the claim of ``world_alerts``). Every row that exists already is stamped with its
  ``created_at``, so the deploy never mass-alerts the old chronicle.

No ENUM changes. Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be
repeated; the backfill only touches NULL rows. Downgrade drops the index, the column and both tables.

Revision ID: 077_region_quest_admin
Revises: 076_rules_mediumtext
Create Date: 2026-12-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '077_region_quest_admin'
down_revision = '076_rules_mediumtext'
branch_labels = None
depends_on = None

ACKS = 'quest_attention_acks'
NOTES = 'quest_admin_notes'
EVENTS = 'world_events'
COLUMN = 'staff_notified_at'
INDEX = 'ix_we_staff_notified'


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def _indexes(bind, table) -> set:
    return {i['name'] for i in inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if ACKS not in tables:
        op.create_table(
            ACKS,
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('item_key', sa.String(191), nullable=False),
            sa.Column('status', sa.String(12), nullable=False),
            sa.Column('note', sa.String(2000), nullable=True),
            sa.Column('region_id', sa.BigInteger(), nullable=True),
            sa.Column('updated_by_user_id', sa.Integer(), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.Column('resolved_at', sa.DateTime(), nullable=True),
            sa.UniqueConstraint('item_key', name='uq_quest_attention_acks_key'),
        )
    if NOTES not in tables:
        op.create_table(
            NOTES,
            sa.Column('quest_id', sa.BigInteger(), primary_key=True, autoincrement=False),
            sa.Column('note', sa.Text(), nullable=False),
            sa.Column('updated_by_user_id', sa.Integer(), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['quest_id'], ['quests.id'], name='fk_qan_quest', ondelete='CASCADE'),
        )
    if EVENTS in tables:
        if COLUMN not in _columns(bind, EVENTS):
            op.add_column(EVENTS, sa.Column(COLUMN, sa.DateTime(), nullable=True))
        if INDEX not in _indexes(bind, EVENTS):
            op.create_index(INDEX, EVENTS, [COLUMN])
        # the old chronicle is history — never alert it after the deploy
        op.execute(sa.text(f"UPDATE {EVENTS} SET {COLUMN} = created_at WHERE {COLUMN} IS NULL"))


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if EVENTS in tables:
        if INDEX in _indexes(bind, EVENTS):
            op.drop_index(INDEX, table_name=EVENTS)
        if COLUMN in _columns(bind, EVENTS):
            op.drop_column(EVENTS, COLUMN)
    if NOTES in tables:
        op.drop_table(NOTES)
    if ACKS in tables:
        op.drop_table(ACKS)
