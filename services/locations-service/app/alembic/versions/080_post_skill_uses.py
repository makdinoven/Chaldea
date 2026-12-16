"""Skill gate in posts (FEAT-238): per-character written-post counter + skill uses in posts.

``character_post_counters`` — one row per character, ``post_seq`` = how many WRITTEN posts the character has
published (location posts and house posts; auto-posts do not count). Monotonic, never decremented: posts are
hard-deleted, so counting ``posts`` rows is not a stable clock. The skill cooldown is measured in this counter.

``post_skill_uses`` — one row per (post, skill) used in it: the author's ``post_seq`` of that post, the resolved
cooldown at use time, a snapshot of the skill card (name / image / level / perk names), the spent costs, the
optional peaceful target and the REAL applied amounts. Rows outlive a deleted post (cooldown / audit).

No FKs on purpose (posts are hard-deleted; the MySQL FK-index gotcha), no ENUMs, no ALTER of existing tables.
Column types match the referenced keys: ``posts.id`` / ``characters.id`` / ``skills.id`` INT; ``skill_name``
VARCHAR(100) like ``skills.name``, ``skill_image`` TEXT like ``skills.skill_image``. The steps check the schema
first, so a half-applied run can be repeated. No backfill: the counter starts at 0 (cooldown is relative).
Downgrade drops both tables.

Revision ID: 080_post_skill_uses
Revises: 079_post_quest_objectives
Create Date: 2026-12-16

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '080_post_skill_uses'
down_revision = '079_post_quest_objectives'
branch_labels = None
depends_on = None

COUNTERS = 'character_post_counters'
USES = 'post_skill_uses'


def _tables(bind) -> set:
    return set(inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if COUNTERS not in tables:
        op.create_table(
            COUNTERS,
            sa.Column('character_id', sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column('post_seq', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('updated_at', sa.TIMESTAMP(), nullable=False,
                      server_default=sa.text('CURRENT_TIMESTAMP')),
        )
    if USES not in tables:
        op.create_table(
            USES,
            sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column('post_id', sa.Integer(), nullable=False),
            sa.Column('character_id', sa.Integer(), nullable=False),
            sa.Column('skill_id', sa.Integer(), nullable=False),
            sa.Column('post_seq', sa.Integer(), nullable=False),
            sa.Column('cooldown', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('skill_name', sa.String(100), nullable=False),
            sa.Column('skill_image', sa.Text(), nullable=True),
            sa.Column('skill_level', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('perk_names', sa.JSON(), nullable=True),
            sa.Column('cost_mana', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('cost_energy', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('target_character_id', sa.Integer(), nullable=True),
            sa.Column('target_name', sa.String(255), nullable=True),
            sa.Column('applied', sa.JSON(), nullable=True),
            sa.Column('created_at', sa.TIMESTAMP(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('post_id', 'skill_id', name='uq_psu_post_skill'),
            sa.Index('ix_psu_char_skill_seq', 'character_id', 'skill_id', 'post_seq'),
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if USES in tables:
        op.drop_table(USES)
    if COUNTERS in tables:
        op.drop_table(COUNTERS)
