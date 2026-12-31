"""Rank 4 «Грандмастер» for every profession (FEAT-276)

- profession_ranks: one row per profession, rank_number 4, 6000 XP.
  The rank-up loop (crud.award_profession_xp) picks up the next rank row by
  itself, so no code path needs a change for the rank to be reachable.
- Rank 3 «Мастер» was seeded as «Высший ранг профессии»; it no longer is the
  top one, so its seed description is reworded (only if untouched by admins).
- Characters already at rank 3 with >= 6000 XP are promoted right away
  (otherwise they would wait for their next XP gain). Their rank-4 base
  recipes are learned by the lazy sync on the next recipes/profession read.

Idempotent: insert only where the profession has no rank 4.

Revision ID: 042_grandmaster_rank
Revises: 041_item_is_drink
Create Date: 2026-12-31

"""
from alembic import op
import sqlalchemy as sa

revision = '042_grandmaster_rank'
down_revision = '041_item_is_drink'
branch_labels = None
depends_on = None

GRANDMASTER_RANK = 4
GRANDMASTER_NAME = 'Грандмастер'
GRANDMASTER_DESCRIPTION = 'Вершина мастерства профессии'
GRANDMASTER_XP = 6000
MASTER_RANK = 3
MASTER_OLD_DESCRIPTION = 'Высший ранг профессии'
MASTER_NEW_DESCRIPTION = 'Старший ранг профессии'


def upgrade() -> None:
    conn = op.get_bind()
    professions = conn.execute(sa.text("SELECT id FROM professions ORDER BY id")).fetchall()
    for (profession_id,) in professions:
        exists = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM profession_ranks "
                "WHERE profession_id = :pid AND rank_number = :rn"
            ),
            {"pid": profession_id, "rn": GRANDMASTER_RANK},
        ).scalar()
        if exists:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO profession_ranks "
                "(profession_id, rank_number, name, description, required_experience) "
                "VALUES (:pid, :rn, :name, :descr, :xp)"
            ),
            {
                "pid": profession_id,
                "rn": GRANDMASTER_RANK,
                "name": GRANDMASTER_NAME,
                "descr": GRANDMASTER_DESCRIPTION,
                "xp": GRANDMASTER_XP,
            },
        )

    conn.execute(
        sa.text(
            "UPDATE profession_ranks SET description = :new "
            "WHERE rank_number = :rn AND description = :old"
        ),
        {"new": MASTER_NEW_DESCRIPTION, "old": MASTER_OLD_DESCRIPTION, "rn": MASTER_RANK},
    )

    # Promote characters who already have the XP (one-off; later ones rank up live)
    conn.execute(
        sa.text(
            "UPDATE character_professions cp "
            "JOIN profession_ranks r ON r.profession_id = cp.profession_id "
            "AND r.rank_number = :rn "
            "SET cp.current_rank = :rn "
            "WHERE cp.current_rank = :prev AND cp.experience >= r.required_experience"
        ),
        {"rn": GRANDMASTER_RANK, "prev": MASTER_RANK},
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text("UPDATE character_professions SET current_rank = :prev WHERE current_rank >= :rn"),
        {"prev": MASTER_RANK, "rn": GRANDMASTER_RANK},
    )
    conn.execute(
        sa.text("DELETE FROM profession_ranks WHERE rank_number = :rn AND name = :name"),
        {"rn": GRANDMASTER_RANK, "name": GRANDMASTER_NAME},
    )
    conn.execute(
        sa.text(
            "UPDATE profession_ranks SET description = :old "
            "WHERE rank_number = :rn AND description = :new"
        ),
        {"new": MASTER_NEW_DESCRIPTION, "old": MASTER_OLD_DESCRIPTION, "rn": MASTER_RANK},
    )
