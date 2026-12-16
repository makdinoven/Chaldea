"""Retroactive active XP: active_experience += passive_experience (FEAT-241)

From FEAT-241 on every passive XP gain brings the same amount of active XP
(1:1). Owner decision 2026-12-16: characters get the active XP they would have
earned so far, once — each row's current passive_experience is added to its
active_experience. Alembic runs a revision exactly once, which is what makes
this one-shot UPDATE safe.

Revision ID: 010_active_xp_backfill
Revises: 009_add_stealth
Create Date: 2026-12-16

"""
from alembic import op

revision = '010_active_xp_backfill'
down_revision = '009_add_stealth'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE character_attributes "
        "SET active_experience = COALESCE(active_experience, 0) + COALESCE(passive_experience, 0) "
        "WHERE COALESCE(passive_experience, 0) > 0"
    )


def downgrade() -> None:
    # No-op on purpose: after this revision active XP is spent on skills and keeps
    # growing with play, so the granted share cannot be told apart and taken back.
    pass
