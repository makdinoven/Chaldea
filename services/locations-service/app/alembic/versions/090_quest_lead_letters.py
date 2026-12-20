"""FEAT-249 stage 3: letters («письмо-зазывалка», source 3) and after-quest hints (source 4).

* ``quests.lead_hint`` (TEXT NULL) — «намёк»: the gist the AI rumours retell and the notebook shows (never the title).
* ``quests.lead_letter`` (TEXT NULL) — the letter text written by content authors.
* ``quests.lead_letter_trigger`` (JSON NULL) — when the letter goes out: ``{kind: 'enter_region', region_id}``,
  ``{kind: 'reach_level', level}`` or ``{kind: 'complete_quest', quest_id}`` (validated on save, one per quest).
* ``quest_after_leads`` — «после сдачи даёт зацепки»: (quest_id, lead_quest_id), both FKs ON DELETE CASCADE, the
  ``lead_quest_id`` FK backed by its own index (created before the FK).
* ``quest_letters_sent`` — one row per (character, quest) letter: the exactly-once claim (INSERT IGNORE + rowcount),
  the seal (``seal_name``, the sender at sending time) and the RP opening: a letter arrives SEALED and is opened
  by a post with the «Вскрыть письмо» action (``opened_at`` + ``opened_post_id``, the plate under that post).
  The quest FK cascades.

Checks first, so a half-applied run can be repeated. Downgrade drops the tables and the columns.

Revision ID: 090_quest_lead_letters
Revises: 089_quest_escorts
Create Date: 2026-12-20

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '090_quest_lead_letters'
down_revision = '089_quest_escorts'
branch_labels = None
depends_on = None

QUESTS = 'quests'
AFTER = 'quest_after_leads'
AFTER_LEAD_INDEX = 'ix_qal_lead'
AFTER_QUEST_FK = 'fk_qal_quest'
AFTER_LEAD_FK = 'fk_qal_lead'
SENT = 'quest_letters_sent'
SENT_QUEST_INDEX = 'ix_qls_quest'
SENT_QUEST_FK = 'fk_qls_quest'
SENT_POST_INDEX = 'ix_qls_post'
QUEST_COLUMNS = (
    ('lead_hint', sa.Text),
    ('lead_letter', sa.Text),
    ('lead_letter_trigger', sa.JSON),
)


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _columns(bind, table) -> set:
    return {c.get('name') for c in inspect(bind).get_columns(table)}


def _index_names(bind, table) -> set:
    return {i.get('name') for i in inspect(bind).get_indexes(table)}


def _fk_names(bind, table) -> set:
    return {fk.get('name') for fk in inspect(bind).get_foreign_keys(table)}


def upgrade() -> None:
    bind = op.get_bind()
    existing = _columns(bind, QUESTS)
    for name, type_ in QUEST_COLUMNS:
        if name not in existing:
            op.add_column(QUESTS, sa.Column(name, type_(), nullable=True))

    if AFTER not in _tables(bind):
        op.create_table(
            AFTER,
            sa.Column('quest_id', sa.BigInteger(), primary_key=True, autoincrement=False),
            sa.Column('lead_quest_id', sa.BigInteger(), primary_key=True, autoincrement=False),
            # the backing index is declared with the table, so it exists before (with) the FK
            sa.Index(AFTER_LEAD_INDEX, 'lead_quest_id'),
            sa.ForeignKeyConstraint(['quest_id'], ['quests.id'], name=AFTER_QUEST_FK, ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['lead_quest_id'], ['quests.id'], name=AFTER_LEAD_FK, ondelete='CASCADE'),
        )
    if AFTER_LEAD_INDEX not in _index_names(bind, AFTER):
        op.create_index(AFTER_LEAD_INDEX, AFTER, ['lead_quest_id'])
    fks = _fk_names(bind, AFTER)
    if AFTER_QUEST_FK not in fks:
        op.create_foreign_key(AFTER_QUEST_FK, AFTER, QUESTS, ['quest_id'], ['id'], ondelete='CASCADE')
    if AFTER_LEAD_FK not in fks:
        op.create_foreign_key(AFTER_LEAD_FK, AFTER, QUESTS, ['lead_quest_id'], ['id'], ondelete='CASCADE')

    if SENT not in _tables(bind):
        op.create_table(
            SENT,
            sa.Column('character_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('quest_id', sa.BigInteger(), primary_key=True, autoincrement=False),
            sa.Column('seal_name', sa.String(255), nullable=True),
            sa.Column('sent_at', sa.DateTime(), nullable=False),
            sa.Column('opened_at', sa.DateTime(), nullable=True),
            sa.Column('opened_post_id', sa.BigInteger(), nullable=True),
            sa.Index(SENT_QUEST_INDEX, 'quest_id'),
            sa.Index(SENT_POST_INDEX, 'opened_post_id'),
            sa.ForeignKeyConstraint(['quest_id'], ['quests.id'], name=SENT_QUEST_FK, ondelete='CASCADE'),
        )
    if SENT_QUEST_INDEX not in _index_names(bind, SENT):
        op.create_index(SENT_QUEST_INDEX, SENT, ['quest_id'])
    if SENT_POST_INDEX not in _index_names(bind, SENT):
        op.create_index(SENT_POST_INDEX, SENT, ['opened_post_id'])
    if SENT_QUEST_FK not in _fk_names(bind, SENT):
        op.create_foreign_key(SENT_QUEST_FK, SENT, QUESTS, ['quest_id'], ['id'], ondelete='CASCADE')


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if SENT in tables:
        op.drop_table(SENT)
    if AFTER in tables:
        op.drop_table(AFTER)
    existing = _columns(bind, QUESTS)
    for name, _type in reversed(QUEST_COLUMNS):
        if name in existing:
            op.drop_column(QUESTS, name)
