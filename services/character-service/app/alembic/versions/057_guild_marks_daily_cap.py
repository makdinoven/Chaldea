"""FEAT-226: per-character daily cap on guild-order payouts.

* ``econ_guild_xp_days.marks`` — marks paid to the character by guild orders on that UTC day (00:00 UTC = 03:00 MSK);
  the hand-in locks the row (it already did for the XP counter) and adds the payout, so the cap is race-safe;
* ``econ_sim_settings.params.guild_marks_daily_cap`` = 40 — written into the stored JSON only when the key is missing
  (an admin value is kept); 0 = no limit. The code default (``econ_sim.SimParams``) is also 40.

No ENUM, no FK, no index. Every step is guarded, so a re-run is a no-op. Downgrade drops the column and the key.

Revision ID: 057_guild_marks_daily_cap
Revises: 056_player_ships
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "057_guild_marks_daily_cap"
down_revision = "056_player_ships"
branch_labels = None
depends_on = None

PARAM_KEY = "guild_marks_daily_cap"
DEFAULT_CAP = 40


def _has_table(conn, table: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = :t"
    ), {"t": table}).scalar())


def _has_column(conn, table: str, column: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() "
        "AND table_name = :t AND column_name = :c"
    ), {"t": table, "c": column}).scalar())


def _load_params(conn):
    raw = conn.execute(sa.text("SELECT params FROM econ_sim_settings WHERE id = 1")).scalar()
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    params = json.loads(raw) if isinstance(raw, str) else raw
    return params if isinstance(params, dict) else None


def _save_params(conn, params: dict) -> None:
    conn.execute(sa.text("UPDATE econ_sim_settings SET params = :p WHERE id = 1"),
                 {"p": json.dumps(params, ensure_ascii=False)})


def upgrade():
    conn = op.get_bind()
    if _has_table(conn, "econ_guild_xp_days") and not _has_column(conn, "econ_guild_xp_days", "marks"):
        op.execute("ALTER TABLE econ_guild_xp_days ADD COLUMN marks INT NOT NULL DEFAULT 0")
    if _has_table(conn, "econ_sim_settings"):
        params = _load_params(conn)
        if params is not None and PARAM_KEY not in params:
            params[PARAM_KEY] = DEFAULT_CAP
            _save_params(conn, params)


def downgrade():
    conn = op.get_bind()
    if _has_table(conn, "econ_sim_settings"):
        params = _load_params(conn)
        if params is not None and PARAM_KEY in params:
            params.pop(PARAM_KEY)
            _save_params(conn, params)
    if _has_table(conn, "econ_guild_xp_days") and _has_column(conn, "econ_guild_xp_days", "marks"):
        op.execute("ALTER TABLE econ_guild_xp_days DROP COLUMN marks")
