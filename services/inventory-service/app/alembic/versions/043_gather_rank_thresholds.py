"""Raise gathering-skill rank thresholds 0/10/25/50/100 -> 0/25/75/150/300 (FEAT-276)

- gathering_skill_ranks.required_experience is rewritten per rank_number for
  every gathering skill (bonuses are untouched).
- character_gathering_skills keeps `experience` / `experience_total`
  (cumulative XP); only `current_rank` is recomputed as the highest rank whose
  threshold the character's XP reaches. Characters can drop a rank.

Idempotent: re-running writes the same values.

Revision ID: 043_gather_rank_thresholds
Revises: 042_grandmaster_rank
Create Date: 2026-12-31

"""
from alembic import op
import sqlalchemy as sa

revision = '043_gather_rank_thresholds'
down_revision = '042_grandmaster_rank'
branch_labels = None
depends_on = None

# rank_number -> required cumulative XP
NEW_THRESHOLDS = {1: 0, 2: 25, 3: 75, 4: 150, 5: 300}
OLD_THRESHOLDS = {1: 0, 2: 10, 3: 25, 4: 50, 5: 100}


def _apply(thresholds: dict) -> None:
    conn = op.get_bind()
    for rank_number, xp in thresholds.items():
        conn.execute(
            sa.text(
                "UPDATE gathering_skill_ranks SET required_experience = :xp "
                "WHERE rank_number = :rn"
            ),
            {"xp": xp, "rn": rank_number},
        )
    # Recompute every character's rank from its kept XP (never above max_rank)
    conn.execute(
        sa.text(
            "UPDATE character_gathering_skills cgs "
            "JOIN gathering_skills s ON s.id = cgs.skill_id "
            "SET cgs.current_rank = COALESCE(("
            "  SELECT MAX(r.rank_number) FROM gathering_skill_ranks r "
            "  WHERE r.skill_id = cgs.skill_id "
            "    AND r.required_experience <= cgs.experience "
            "    AND r.rank_number <= s.max_rank"
            "), 1)"
        )
    )


def upgrade() -> None:
    _apply(NEW_THRESHOLDS)


def downgrade() -> None:
    _apply(OLD_THRESHOLDS)
