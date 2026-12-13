"""Riddle objectives (FEAT-225): attempt counters on the progress row.

* ``character_quest_progress.attempts_used`` INT NOT NULL DEFAULT 0 — answers spent on a ``riddle`` objective
  (a party run counts on its lowest row; the value is copied to the other rows for display).
* ``character_quest_progress.last_attempt_at`` DATETIME NULL — when the last answer was claimed (author cooldown
  and the fixed 5 s gap between attempts).
* The ``riddle`` objective type itself needs no DDL: ``quest_objectives.objective_type`` is a VARCHAR and the
  question / answers / limits live in ``quest_objectives.params`` (JSON).

Every step checks the schema first, so a half-applied run (MySQL DDL is not transactional) can be repeated.

Downgrade: the old code knows no ``riddle`` type — such objectives become ``custom`` (a moderator ticks them),
their params (answers) are dropped; then both columns are dropped.

Revision ID: 071_riddle_attempts
Revises: 070_quest_assignments
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = '071_riddle_attempts'
down_revision = '070_quest_assignments'
branch_labels = None
depends_on = None

PROGRESS = 'character_quest_progress'


def _columns(bind, table) -> dict:
    return {c['name']: c for c in inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind, PROGRESS)
    if 'attempts_used' not in columns:
        op.add_column(PROGRESS, sa.Column('attempts_used', sa.Integer(), nullable=False, server_default=sa.text('0')))
    if 'last_attempt_at' not in columns:
        op.add_column(PROGRESS, sa.Column('last_attempt_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text("UPDATE quest_objectives SET objective_type = 'custom', params = NULL "
                       "WHERE objective_type = 'riddle'"))
    columns = _columns(bind, PROGRESS)
    if 'last_attempt_at' in columns:
        op.drop_column(PROGRESS, 'last_attempt_at')
    if 'attempts_used' in columns:
        op.drop_column(PROGRESS, 'attempts_used')
