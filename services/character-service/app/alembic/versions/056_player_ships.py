"""FEAT-217: own player ships, hull / sinking, boarding and NPC pirates (features/FEAT-217 §3.2).

* ``sea_ship_classes`` — ship classes sold by the «Владелец порта» + seed (insert-if-missing by ``code``, mirrors
  ``sea_owned_core.DEFAULT_CLASSES``);
* ``sea_ships`` + 15 columns: kind (line | owned), owner, class, home port, hull / hull_max, merchant guards, hired NPC
  sailors, declared voyage + ticket price, autopilot, last order, sinking / restore state; indexes owner, (kind, status);
  existing ships become ``kind = 'line'`` with hull 300 / 300 (column defaults);
* ``sea_passes`` + ``payout_op_id`` (own-ship fare paid out of ``sea_escrow`` to the owner);
* ``sea_raids`` + ``kind`` (monster | pirate), ``hull_applied_at``, ``loot_done``; ``hull_applied_at`` is BACKFILLED for
  every existing raid (``COALESCE(ended_at, created_at)``) so no retroactive hull damage appears on deploy;
* ``sea_pirate_seas`` — per-sea NPC pirate config (like ``sea_storm_seas``);
* ``sea_boardings`` / ``sea_boarding_groups`` — player boardings and their battles;
* ``sea_settings`` + 22 columns (§3.4).

``econ_caravan_raids.kind`` gains the value ``boarding`` and ``econ_caravans.sea_stage`` the value ``sunk`` (VARCHAR,
no DDL); the account kind ``sea_escrow`` and the ship ops need no DDL (created lazily, econ_core).

No ENUM, no FK. Every step is guarded (information_schema), so a re-run is a no-op. Downgrade drops the four tables,
every added column / index and the class seed (with its table).

Revision ID: 056_player_ships
Revises: 055_customs_smuggling
"""

import sqlalchemy as sa
from alembic import op


revision = "056_player_ships"
down_revision = "055_customs_smuggling"
branch_labels = None
depends_on = None

_TAIL = ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"

# (code, name, price, hull_max, capacity, crew_slots, min_crew, cargo_capacity, zone_minutes, repair_price_per_point,
#  sort_order) — mirrors sea_owned_core.DEFAULT_CLASSES (§3.3)
CLASSES = (
    ("sloop", "Шлюп", 2000, 100, 4, 2, 1, 1, 8, 5, 10),
    ("brig", "Бриг", 8000, 250, 10, 4, 2, 3, 10, 8, 20),
    ("galleon", "Галеон", 25000, 500, 20, 8, 4, 6, 12, 12, 30),
)

_COLUMNS = [
    ("sea_ships", "kind", "VARCHAR(10) NOT NULL DEFAULT 'line'"),
    ("sea_ships", "owner_character_id", "INT NULL"),
    ("sea_ships", "class_id", "BIGINT NULL"),
    ("sea_ships", "home_port_id", "BIGINT NULL"),
    ("sea_ships", "hull_max", "INT NOT NULL DEFAULT 300"),
    ("sea_ships", "hull", "INT NOT NULL DEFAULT 300"),
    ("sea_ships", "guard_count", "INT NOT NULL DEFAULT 0"),
    ("sea_ships", "npc_sailors", "INT NOT NULL DEFAULT 0"),
    ("sea_ships", "voyage_port_id", "BIGINT NULL"),
    ("sea_ships", "ticket_price", "INT NULL"),
    ("sea_ships", "autopilot", "TINYINT(1) NOT NULL DEFAULT 0"),
    ("sea_ships", "last_order_at", "DATETIME NULL"),
    ("sea_ships", "sunk_at", "DATETIME NULL"),
    ("sea_ships", "restore_ready_at", "DATETIME NULL"),
    ("sea_ships", "sink_count", "INT NOT NULL DEFAULT 0"),
    ("sea_passes", "payout_op_id", "BIGINT NULL"),
    ("sea_raids", "kind", "VARCHAR(10) NOT NULL DEFAULT 'monster'"),
    ("sea_raids", "hull_applied_at", "DATETIME NULL"),
    ("sea_raids", "loot_done", "TINYINT(1) NOT NULL DEFAULT 0"),
    ("sea_settings", "player_deck_region_id", "BIGINT NULL"),
    ("sea_settings", "owner_max_ships", "INT NOT NULL DEFAULT 1"),
    ("sea_settings", "npc_sailor_wage", "INT NOT NULL DEFAULT 20"),
    ("sea_settings", "owner_idle_minutes", "INT NOT NULL DEFAULT 60"),
    ("sea_settings", "autopilot_slow_mult", "DECIMAL(4,2) NOT NULL DEFAULT 2.00"),
    ("sea_settings", "hull_storm_pct", "DECIMAL(5,2) NOT NULL DEFAULT 5"),
    ("sea_settings", "hull_monster_pct", "DECIMAL(5,2) NOT NULL DEFAULT 10"),
    ("sea_settings", "hull_pirate_pct", "DECIMAL(5,2) NOT NULL DEFAULT 15"),
    ("sea_settings", "hull_boarding_pct", "DECIMAL(5,2) NOT NULL DEFAULT 20"),
    ("sea_settings", "line_hull_max_default", "INT NOT NULL DEFAULT 300"),
    ("sea_settings", "sink_ko_minutes", "INT NOT NULL DEFAULT 60"),
    ("sea_settings", "restore_pct", "DECIMAL(5,2) NOT NULL DEFAULT 30"),
    ("sea_settings", "restore_hours", "INT NOT NULL DEFAULT 24"),
    ("sea_settings", "boarding_marks_pct", "DECIMAL(5,2) NOT NULL DEFAULT 10"),
    ("sea_settings", "piracy_wanted_points", "INT NOT NULL DEFAULT 80"),
    ("sea_settings", "pirate_cargo_loss_pct", "DECIMAL(5,2) NOT NULL DEFAULT 50"),
    ("sea_settings", "pirate_marks_pct", "DECIMAL(5,2) NOT NULL DEFAULT 10"),
    ("sea_settings", "pirate_skip_harbour_zones", "TINYINT(1) NOT NULL DEFAULT 1"),
    ("sea_settings", "pirate_season_mult_spring", "DECIMAL(4,2) NOT NULL DEFAULT 1.00"),
    ("sea_settings", "pirate_season_mult_summer", "DECIMAL(4,2) NOT NULL DEFAULT 1.50"),
    ("sea_settings", "pirate_season_mult_autumn", "DECIMAL(4,2) NOT NULL DEFAULT 1.00"),
    ("sea_settings", "pirate_season_mult_winter", "DECIMAL(4,2) NOT NULL DEFAULT 0.50"),
]

_INDEXES = [
    ("sea_ships", "ix_sea_ships_owner", "owner_character_id"),
    ("sea_ships", "ix_sea_ships_kind", "kind, status"),
]

_TABLES = [
    ("sea_ship_classes", (
        "CREATE TABLE sea_ship_classes ("
        " id BIGINT NOT NULL AUTO_INCREMENT,"
        " code VARCHAR(32) NOT NULL,"
        " name VARCHAR(100) NOT NULL,"
        " price INT NOT NULL,"
        " hull_max INT NOT NULL,"
        " capacity INT NOT NULL,"
        " crew_slots INT NOT NULL,"
        " min_crew INT NOT NULL,"
        " cargo_capacity INT NOT NULL,"
        " zone_minutes INT NOT NULL,"
        " repair_price_per_point INT NOT NULL,"
        " deck_image_url VARCHAR(512) NULL,"
        " sort_order INT NOT NULL DEFAULT 0,"
        " is_active TINYINT(1) NOT NULL DEFAULT 1,"
        " created_at DATETIME NOT NULL,"
        " updated_at DATETIME NOT NULL,"
        " PRIMARY KEY (id),"
        " UNIQUE KEY uq_sea_ship_classes_code (code)" + _TAIL)),
    ("sea_pirate_seas", (
        "CREATE TABLE sea_pirate_seas ("
        " region_id BIGINT NOT NULL,"
        " is_enabled TINYINT(1) NOT NULL DEFAULT 0,"
        " attack_pct DECIMAL(5,2) NOT NULL DEFAULT 0,"
        " mob_template_ids JSON NOT NULL,"
        " pack_size INT NOT NULL DEFAULT 3,"
        " updated_at DATETIME NOT NULL,"
        " PRIMARY KEY (region_id)" + _TAIL)),
    ("sea_boardings", (
        "CREATE TABLE sea_boardings ("
        " id BIGINT NOT NULL AUTO_INCREMENT,"
        " attacker_ship_id BIGINT NOT NULL,"
        " victim_ship_id BIGINT NOT NULL,"
        " active_attacker_id BIGINT NULL,"
        " active_victim_id BIGINT NULL,"
        " zone_id BIGINT NOT NULL,"
        " initiator_character_id INT NOT NULL,"
        " departure_port_id BIGINT NULL,"
        " region_id BIGINT NULL,"
        " attacker_ids JSON NOT NULL,"
        " defender_ids JSON NOT NULL,"
        " guard_count INT NOT NULL DEFAULT 0,"
        " caravan_ids JSON NULL,"
        " status VARCHAR(12) NOT NULL,"
        " hull_damage INT NOT NULL DEFAULT 0,"
        " hull_applied_at DATETIME NULL,"
        " loot_done TINYINT(1) NOT NULL DEFAULT 0,"
        " law_done TINYINT(1) NOT NULL DEFAULT 0,"
        " created_at DATETIME NOT NULL,"
        " started_at DATETIME NULL,"
        " ended_at DATETIME NULL,"
        " PRIMARY KEY (id),"
        " UNIQUE KEY uq_sea_boardings_victim (active_victim_id),"
        " UNIQUE KEY uq_sea_boardings_attacker (active_attacker_id),"
        " KEY ix_sea_boardings_status (status, created_at),"
        " KEY ix_sea_boardings_victim (victim_ship_id, status),"
        " KEY ix_sea_boardings_attacker (attacker_ship_id, status)" + _TAIL)),
    ("sea_boarding_groups", (
        "CREATE TABLE sea_boarding_groups ("
        " id BIGINT NOT NULL AUTO_INCREMENT,"
        " boarding_id BIGINT NOT NULL,"
        " group_no INT NOT NULL,"
        " attacker_ids JSON NOT NULL,"
        " defender_ids JSON NOT NULL,"
        " guard_mob_ids JSON NULL,"
        " guard_template_id INT NULL,"
        " placed_attacker_ids JSON NULL,"
        " placed_defender_ids JSON NULL,"
        " battle_id BIGINT NULL,"
        " status VARCHAR(10) NOT NULL,"
        " mobs_despawned TINYINT(1) NOT NULL DEFAULT 0,"
        " created_at DATETIME NOT NULL,"
        " started_at DATETIME NULL,"
        " ended_at DATETIME NULL,"
        " PRIMARY KEY (id),"
        " UNIQUE KEY uq_sea_boarding_groups (boarding_id, group_no),"
        " KEY ix_sea_boarding_groups_battle (battle_id),"
        " KEY ix_sea_boarding_groups_status (status, created_at)" + _TAIL)),
]


def _has_table(conn, table: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = :t"
    ), {"t": table}).scalar())


def _has_column(conn, table: str, column: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() "
        "AND table_name = :t AND column_name = :c"
    ), {"t": table, "c": column}).scalar())


def _has_index(conn, table: str, index: str) -> bool:
    return bool(conn.execute(sa.text(
        "SELECT COUNT(*) FROM information_schema.statistics "
        "WHERE table_schema = DATABASE() AND table_name = :t AND index_name = :i"
    ), {"t": table, "i": index}).scalar())


def upgrade():
    conn = op.get_bind()
    backfill_raids = _has_table(conn, "sea_raids") and not _has_column(conn, "sea_raids", "hull_applied_at")
    for table, column, ddl in _COLUMNS:
        if _has_table(conn, table) and not _has_column(conn, table, column):
            op.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    if backfill_raids:
        # every raid that existed before 056 is history: never apply its hull damage retroactively
        op.execute("UPDATE sea_raids SET hull_applied_at = COALESCE(ended_at, created_at)")
    for table, index, cols in _INDEXES:
        if _has_table(conn, table) and not _has_index(conn, table, index):
            op.execute(f"CREATE INDEX {index} ON {table} ({cols})")
    for name, ddl in _TABLES:
        if not _has_table(conn, name):
            op.execute(ddl)
    for code, name, price, hull_max, capacity, crew_slots, min_crew, cargo, zone_minutes, repair, order in CLASSES:
        conn.execute(sa.text(
            "INSERT INTO sea_ship_classes (code, name, price, hull_max, capacity, crew_slots, min_crew, "
            "cargo_capacity, zone_minutes, repair_price_per_point, deck_image_url, sort_order, is_active, "
            "created_at, updated_at) "
            "SELECT :code, :name, :price, :hull_max, :capacity, :crew_slots, :min_crew, :cargo, :zone_minutes, "
            ":repair, NULL, :ord, 1, UTC_TIMESTAMP(), UTC_TIMESTAMP() FROM DUAL "
            "WHERE NOT EXISTS (SELECT 1 FROM sea_ship_classes WHERE code = :code)"),
            {"code": code, "name": name, "price": price, "hull_max": hull_max, "capacity": capacity,
             "crew_slots": crew_slots, "min_crew": min_crew, "cargo": cargo, "zone_minutes": zone_minutes,
             "repair": repair, "ord": order})


def downgrade():
    conn = op.get_bind()
    for name, _ddl in reversed(_TABLES):          # the class seed goes with its table
        if _has_table(conn, name):
            op.execute(f"DROP TABLE {name}")
    for table, index, _cols in reversed(_INDEXES):
        if _has_table(conn, table) and _has_index(conn, table, index):
            op.execute(f"DROP INDEX {index} ON {table}")
    for table, column, _ddl in reversed(_COLUMNS):
        if _has_table(conn, table) and _has_column(conn, table, column):
            op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
