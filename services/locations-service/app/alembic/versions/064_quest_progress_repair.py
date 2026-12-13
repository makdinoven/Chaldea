"""Quest system repair, one-off data part (FEAT-218, rules R9 + R15).

1. Objective type ``kill`` is gone: ``kill`` objectives become ``kill_mob`` when a target mob is
   set and ``kill_mob_any`` otherwise.
2. Progress rows frozen by the old off-by-one (``is_completed = 1`` while
   ``current_count < target_count``) on **active** quests are credited: ``current_count`` is set
   to the target (decision Q2 — the player was blocked by our bug, not by the game).
   Rows of completed / abandoned quests are not touched.
3. Active ``character_quests`` that miss a progress row for some objective of their quest (rows
   lost when the admin re-saved the quest) get the row at ``0 / not completed``.

``deliver`` / ``custom`` rows need nothing; ``collect`` is a live count from now on.
Every statement is idempotent (a re-run changes nothing) and portable SQL (no UPDATE ... JOIN),
so the same file also runs on the SQLite test schemas. Counts are printed to the deploy log.

Downgrade is a no-op on purpose: the frozen / missing state is a bug and ``kill`` is no longer
an accepted type, so there is nothing worth restoring.

Revision ID: 064_quest_progress_repair
Revises: 063_quest_rework_schema
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa

revision = '064_quest_progress_repair'
down_revision = '063_quest_rework_schema'
branch_labels = None
depends_on = None

KILL_TO_SPECIFIC = sa.text(
    "UPDATE quest_objectives "
    "SET objective_type = CASE WHEN target_id IS NULL THEN 'kill_mob_any' ELSE 'kill_mob' END "
    "WHERE objective_type = 'kill'"
)

CREDIT_FROZEN = sa.text(
    "UPDATE character_quest_progress "
    "SET current_count = (SELECT o.target_count FROM quest_objectives o "
    "                     WHERE o.id = character_quest_progress.objective_id) "
    "WHERE is_completed = 1 "
    "  AND character_quest_id IN (SELECT cq.id FROM character_quests cq WHERE cq.status = 'active') "
    "  AND current_count < (SELECT o.target_count FROM quest_objectives o "
    "                       WHERE o.id = character_quest_progress.objective_id)"
)

INSERT_MISSING = sa.text(
    "INSERT INTO character_quest_progress (character_quest_id, objective_id, current_count, is_completed) "
    "SELECT cq.id, o.id, 0, 0 "
    "FROM character_quests cq "
    "JOIN quest_objectives o ON o.quest_id = cq.quest_id "
    "WHERE cq.status = 'active' "
    "  AND NOT EXISTS (SELECT 1 FROM character_quest_progress p "
    "                  WHERE p.character_quest_id = cq.id AND p.objective_id = o.id)"
)


def upgrade() -> None:
    bind = op.get_bind()
    kills = bind.execute(KILL_TO_SPECIFIC).rowcount
    frozen = bind.execute(CREDIT_FROZEN).rowcount
    missing = bind.execute(INSERT_MISSING).rowcount
    print(
        f"[064_quest_progress_repair] kill objectives mapped: {kills}; "
        f"frozen active progress rows credited: {frozen}; missing progress rows inserted: {missing}"
    )


def downgrade() -> None:
    # Intentionally a no-op: the repaired state is a bug fix, not schema (see module docstring).
    pass
