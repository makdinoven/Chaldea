"""FEAT-239: remove house links between characters of one account (data only).

A house owner's other player characters (same ``characters.user_id``, ``is_npc = 0``) can no longer be the
house's residents, guests or heir. This one-time cleanup deletes such ``house_residents`` (their
``house_resident_rooms`` go with them — explicit delete first, the FK also cascades) and ``house_guests`` rows,
and clears ``houses.heir_character_id`` pointing at the owner's own account. Idempotent (a second run finds
nothing). Pre-beta: losing these links is accepted by the owner. Downgrade is a no-op (data is not restored).

Revision ID: 081_same_account_cleanup
Revises: 080_post_skill_uses
Create Date: 2026-12-16

"""
from alembic import op
from sqlalchemy import inspect, text

revision = '081_same_account_cleanup'
down_revision = '080_post_skill_uses'
branch_labels = None
depends_on = None

# House rows whose member character belongs to the owner's account (both player characters).
_SAME_ACCOUNT_RESIDENTS = (
    "SELECT r.id FROM house_residents r "
    "JOIN houses h ON h.id = r.house_id "
    "JOIN characters o ON o.id = h.owner_character_id "
    "JOIN characters m ON m.id = r.character_id "
    "WHERE r.character_id <> h.owner_character_id AND o.user_id IS NOT NULL AND o.is_npc = 0 "
    "AND m.is_npc = 0 AND m.user_id = o.user_id"
)
_SAME_ACCOUNT_GUESTS = (
    "SELECT g.id FROM house_guests g "
    "JOIN houses h ON h.id = g.house_id "
    "JOIN characters o ON o.id = h.owner_character_id "
    "JOIN characters m ON m.id = g.character_id "
    "WHERE g.character_id <> h.owner_character_id AND o.user_id IS NOT NULL AND o.is_npc = 0 "
    "AND m.is_npc = 0 AND m.user_id = o.user_id"
)
_SAME_ACCOUNT_HEIRS = (
    "SELECT h.id FROM houses h "
    "JOIN characters o ON o.id = h.owner_character_id "
    "JOIN characters m ON m.id = h.heir_character_id "
    "WHERE h.heir_character_id <> h.owner_character_id AND o.user_id IS NOT NULL AND o.is_npc = 0 "
    "AND m.is_npc = 0 AND m.user_id = o.user_id"
)


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    if not {'houses', 'characters'} <= tables:
        return
    # MySQL forbids selecting from the table being modified in a subquery — wrap it in a derived table.
    if 'house_residents' in tables:
        if 'house_resident_rooms' in tables:
            bind.execute(text(
                "DELETE FROM house_resident_rooms WHERE resident_id IN "
                f"(SELECT id FROM ({_SAME_ACCOUNT_RESIDENTS}) AS x)"))
        bind.execute(text(
            f"DELETE FROM house_residents WHERE id IN (SELECT id FROM ({_SAME_ACCOUNT_RESIDENTS}) AS x)"))
    if 'house_guests' in tables:
        bind.execute(text(
            f"DELETE FROM house_guests WHERE id IN (SELECT id FROM ({_SAME_ACCOUNT_GUESTS}) AS x)"))
    bind.execute(text(
        f"UPDATE houses SET heir_character_id = NULL WHERE id IN (SELECT id FROM ({_SAME_ACCOUNT_HEIRS}) AS x)"))


def downgrade() -> None:
    pass  # data-only cleanup; removed links are not restored
