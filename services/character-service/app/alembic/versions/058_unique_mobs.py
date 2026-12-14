"""FEAT-227: unique mobs (features/FEAT-227 §3.2 / §3.5).

* ``mob_templates.is_unique`` — a unique creature exists once: killed (outside dungeons) it never comes back until an
  admin resets it. Backfill: every ``tier = 'boss'`` template becomes unique — only when the column is added by this
  run, so a re-run never overwrites an admin's choice. Named templates (ids differ between local and prod) are
  flipped by hand in the admin form after deploy.
* ``unique_mob_deaths`` — the truth about deaths of unique mobs, with reset history. The stored generated
  ``open_slot`` (1 while not reset) + UNIQUE(mob_template_id, open_slot) = at most one un-reset death per template
  (same pattern as ``character_quests.active_slot``). ``active_mob_id`` / ``mob_character_id`` / ``location_id`` /
  ``battle_id`` have no FK (active mobs are deleted on despawn; the record outlives them). The FK to
  ``mob_templates`` has its own index ``ix_umd_template``.

No ENUM change. Every step is guarded (information_schema), so a re-run is a no-op. Downgrade drops the table and
the column.

Revision ID: 058_unique_mobs
Revises: 057_guild_marks_daily_cap
"""

import sqlalchemy as sa
from alembic import op


revision = "058_unique_mobs"
down_revision = "057_guild_marks_daily_cap"
branch_labels = None
depends_on = None

_DEATHS_DDL = (
    "CREATE TABLE unique_mob_deaths ("
    " id INT NOT NULL AUTO_INCREMENT,"
    " mob_template_id INT NOT NULL,"
    " active_mob_id INT NULL,"
    " mob_character_id INT NULL,"
    " location_id BIGINT NULL,"
    " battle_id INT NULL,"
    " killer_character_ids JSON NULL,"
    " killed_at DATETIME NOT NULL,"
    " reset_at DATETIME NULL,"
    " reset_by_user_id INT NULL,"
    " open_slot TINYINT GENERATED ALWAYS AS (CASE WHEN reset_at IS NULL THEN 1 ELSE NULL END) STORED,"
    " PRIMARY KEY (id),"
    " KEY ix_umd_template (mob_template_id),"
    " UNIQUE KEY uq_umd_open (mob_template_id, open_slot),"
    " KEY ix_umd_killed (killed_at),"
    " CONSTRAINT fk_umd_template FOREIGN KEY (mob_template_id) REFERENCES mob_templates (id) ON DELETE CASCADE"
    ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
)


def _has_table(conn, table: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = :t"
    ), {"t": table}).scalar())


def _has_column(conn, table: str, column: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() "
        "AND table_name = :t AND column_name = :c"
    ), {"t": table, "c": column}).scalar())


def upgrade():
    conn = op.get_bind()
    if not _has_column(conn, "mob_templates", "is_unique"):
        op.execute("ALTER TABLE mob_templates ADD COLUMN is_unique TINYINT(1) NOT NULL DEFAULT 0")
        op.execute("UPDATE mob_templates SET is_unique = 1 WHERE tier = 'boss'")
    if not _has_table(conn, "unique_mob_deaths"):
        op.execute(_DEATHS_DDL)


def downgrade():
    conn = op.get_bind()
    if _has_table(conn, "unique_mob_deaths"):
        op.execute("DROP TABLE unique_mob_deaths")
    if _has_column(conn, "mob_templates", "is_unique"):
        op.execute("ALTER TABLE mob_templates DROP COLUMN is_unique")
