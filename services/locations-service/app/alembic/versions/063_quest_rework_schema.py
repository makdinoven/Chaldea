"""Quest system repair, schema part (FEAT-218).

* ``quest_objectives.target_npc_id`` — the NPC a ``deliver`` objective is handed to
  (NULL = the quest giver).
* ``character_quests.active_slot`` — stored generated column (1 while ``status = 'active'``,
  NULL otherwise) and ``UNIQUE (character_id, quest_id, active_slot)`` instead of
  ``uq_character_quest``: re-accepting a repeatable / daily quest keeps the completed rows
  (history), the DB still allows at most one active row per character and quest.
  MySQL FK rule: ``character_quests.quest_id`` (FK -> quests.id) must keep an index of its own
  when ``uq_character_quest`` goes, so one is ensured **before** the old key is dropped.
* ``quest_reward_grants`` — per reward item delivery state of a completion (pending / granted /
  failed / failed_permanent / dismissed), retried from the journal; ``grant_key`` (UUID, unique)
  is the stable part of its inventory operation key.
* ``quest_event_receipts`` — processed ``source_key`` of a progress batch (replay = no-op).
* ``dialogue_nodes.claim_key`` — stable node identity across tree re-saves (UUID backfilled per
  existing row, then NOT NULL + index).
* ``dialogue_node_claims`` — "once per character" claims of dialogue node actions.

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional)
can simply be repeated.

Downgrade drops the new tables and columns and restores ``uq_character_quest``. That is
**lossy**: to fit the old one-row-per-pair key, only the newest ``character_quests`` row of each
(character_id, quest_id) is kept — older history rows (and their progress, by cascade) are
deleted. The quest_id index ensured by the upgrade is left in place (it is harmless and may be
the one backing the FK).

Revision ID: 063_quest_rework_schema
Revises: 062_pirate_havens
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.dialects.mysql import TINYINT

revision = '063_quest_rework_schema'
down_revision = '062_pirate_havens'
branch_labels = None
depends_on = None

OBJECTIVES = 'quest_objectives'
CHAR_QUESTS = 'character_quests'
NODES = 'dialogue_nodes'
GRANTS = 'quest_reward_grants'
RECEIPTS = 'quest_event_receipts'
CLAIMS = 'dialogue_node_claims'

OLD_UNIQUE = 'uq_character_quest'
NEW_UNIQUE = 'uq_character_quest_active'
QUEST_ID_INDEX = 'ix_character_quests_quest_id'
CLAIM_KEY_INDEX = 'ix_dialogue_nodes_claim_key'
GRANT_KEY_UNIQUE = 'uq_quest_reward_grants_grant_key'
ACTIVE_SLOT_EXPR = "CASE WHEN status = 'active' THEN 1 ELSE NULL END"
# UUIDs are ASCII. One fixed collation on both claim_key columns, so a JOIN between
# dialogue_nodes (legacy table default collation) and dialogue_node_claims never hits
# "Illegal mix of collations".
CLAIM_KEY_TYPE = sa.CHAR(36).with_variant(mysql.CHAR(36, charset='ascii', collation='ascii_bin'), 'mysql')


def _columns(bind, table) -> set:
    return {c['name'] for c in inspect(bind).get_columns(table)}


def _indexes(bind, table) -> list:
    """Indexes and unique keys of the table: [(name, [columns])]."""
    insp = inspect(bind)
    out = {i['name']: list(i['column_names']) for i in insp.get_indexes(table)}
    for uc in insp.get_unique_constraints(table):
        out.setdefault(uc['name'], list(uc['column_names']))
    return list(out.items())


def _index_names(bind, table) -> set:
    return {name for name, _ in _indexes(bind, table)}


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def _ensure_quest_id_index(bind) -> None:
    """The FK on character_quests.quest_id needs an index whose first column is quest_id."""
    if not any(cols and cols[0] == 'quest_id' for _, cols in _indexes(bind, CHAR_QUESTS)):
        op.create_index(QUEST_ID_INDEX, CHAR_QUESTS, ['quest_id'])


def upgrade() -> None:
    bind = op.get_bind()

    # --- quest_objectives.target_npc_id ---------------------------------------------------
    if 'target_npc_id' not in _columns(bind, OBJECTIVES):
        op.add_column(OBJECTIVES, sa.Column('target_npc_id', sa.Integer(), nullable=True))

    # --- character_quests: history rows + one active row ----------------------------------
    if 'active_slot' not in _columns(bind, CHAR_QUESTS):
        op.add_column(
            CHAR_QUESTS,
            sa.Column('active_slot', TINYINT(), sa.Computed(ACTIVE_SLOT_EXPR, persisted=True), nullable=True),
        )
    if NEW_UNIQUE not in _index_names(bind, CHAR_QUESTS):
        op.create_unique_constraint(NEW_UNIQUE, CHAR_QUESTS, ['character_id', 'quest_id', 'active_slot'])
    _ensure_quest_id_index(bind)
    if OLD_UNIQUE in _index_names(bind, CHAR_QUESTS):
        op.drop_constraint(OLD_UNIQUE, CHAR_QUESTS, type_='unique')

    # --- quest_reward_grants ----------------------------------------------------------------
    if GRANTS not in _tables(bind):
        op.create_table(
            GRANTS,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('character_quest_id', sa.BigInteger(),
                      sa.ForeignKey('character_quests.id', ondelete='CASCADE'), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('quest_id', sa.BigInteger(), nullable=False),
            sa.Column('item_id', sa.Integer(), nullable=False),
            sa.Column('quantity', sa.Integer(), nullable=False),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'pending'")),
            sa.Column('attempts', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('last_error', sa.String(255), nullable=True),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=sa.func.now()),
            sa.Column('granted_at', sa.TIMESTAMP(), nullable=True),
            sa.Index('ix_quest_reward_grants_character_quest_id', 'character_quest_id'),
            sa.Index('ix_qrg_character_status', 'character_id', 'status'),
        )
    # grant_key: stable UUID of the grant — the inventory operation key is built from it, never from the
    # AUTO_INCREMENT id (ids restart after a table rebuild while item_operation_receipts outlive it).
    if 'grant_key' not in _columns(bind, GRANTS):
        op.add_column(GRANTS, sa.Column('grant_key', CLAIM_KEY_TYPE, nullable=True))
    op.execute(sa.text(f"UPDATE {GRANTS} SET grant_key = UUID() WHERE grant_key IS NULL"))
    grant_col = next(c for c in inspect(bind).get_columns(GRANTS) if c['name'] == 'grant_key')
    if grant_col['nullable']:
        op.alter_column(GRANTS, 'grant_key', existing_type=CLAIM_KEY_TYPE, type_=CLAIM_KEY_TYPE, nullable=False)
    if GRANT_KEY_UNIQUE not in _index_names(bind, GRANTS):
        op.create_index(GRANT_KEY_UNIQUE, GRANTS, ['grant_key'], unique=True)

    # --- quest_event_receipts ---------------------------------------------------------------
    if RECEIPTS not in _tables(bind):
        op.create_table(
            RECEIPTS,
            sa.Column('source_key', sa.String(128), primary_key=True),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=sa.func.now()),
        )

    # --- dialogue_nodes.claim_key -----------------------------------------------------------
    if 'claim_key' not in _columns(bind, NODES):
        op.add_column(NODES, sa.Column('claim_key', CLAIM_KEY_TYPE, nullable=True))
    # UUID() is evaluated per row; covers rows left NULL by an interrupted run too.
    op.execute(sa.text(f"UPDATE {NODES} SET claim_key = UUID() WHERE claim_key IS NULL"))
    claim_col = next(c for c in inspect(bind).get_columns(NODES) if c['name'] == 'claim_key')
    if claim_col['nullable']:
        op.alter_column(NODES, 'claim_key', existing_type=CLAIM_KEY_TYPE, type_=CLAIM_KEY_TYPE, nullable=False)
    if CLAIM_KEY_INDEX not in _index_names(bind, NODES):
        op.create_index(CLAIM_KEY_INDEX, NODES, ['claim_key'])

    # --- dialogue_node_claims ---------------------------------------------------------------
    if CLAIMS not in _tables(bind):
        op.create_table(
            CLAIMS,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('claim_key', CLAIM_KEY_TYPE, nullable=False),
            sa.Column('node_id', sa.BigInteger(), nullable=True),
            sa.Column('action_type', sa.String(30), nullable=False),
            sa.Column('status', sa.String(20), nullable=False),
            sa.Column('ref_id', sa.BigInteger(), nullable=True),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.TIMESTAMP(), nullable=True),
            sa.UniqueConstraint('character_id', 'claim_key', name='uq_dialogue_claim'),
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    # New tables: drop them whole (their FK-backing indexes go with them — never drop those first).
    for table in (CLAIMS, RECEIPTS, GRANTS):
        if table in tables:
            op.drop_table(table)

    # dialogue_nodes.claim_key
    if CLAIM_KEY_INDEX in _index_names(bind, NODES):
        op.drop_index(CLAIM_KEY_INDEX, table_name=NODES)
    if 'claim_key' in _columns(bind, NODES):
        op.drop_column(NODES, 'claim_key')

    # character_quests: back to one row per (character_id, quest_id) — LOSSY, keeps the newest row.
    if OLD_UNIQUE not in _index_names(bind, CHAR_QUESTS):
        op.execute(sa.text(
            f"DELETE cq FROM {CHAR_QUESTS} cq "
            f"JOIN (SELECT character_id, quest_id, MAX(id) AS keep_id FROM {CHAR_QUESTS} "
            f"      GROUP BY character_id, quest_id HAVING COUNT(*) > 1) d "
            f"  ON d.character_id = cq.character_id AND d.quest_id = cq.quest_id "
            f"WHERE cq.id < d.keep_id"
        ))
        op.create_unique_constraint(OLD_UNIQUE, CHAR_QUESTS, ['character_id', 'quest_id'])
    _ensure_quest_id_index(bind)
    if NEW_UNIQUE in _index_names(bind, CHAR_QUESTS):
        op.drop_constraint(NEW_UNIQUE, CHAR_QUESTS, type_='unique')
    if 'active_slot' in _columns(bind, CHAR_QUESTS):
        op.drop_column(CHAR_QUESTS, 'active_slot')

    # quest_objectives.target_npc_id
    if 'target_npc_id' in _columns(bind, OBJECTIVES):
        op.drop_column(OBJECTIVES, 'target_npc_id')
