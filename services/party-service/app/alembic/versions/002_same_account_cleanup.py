"""FEAT-239: no two characters of one account in a squad — remove legacy duplicates (data only).

For each party the rows are grouped by account (``characters.user_id`` of a player character, ``is_npc = 0``).
Per account the leader's row is kept, else the earliest accepted row, else the earliest invited row; the other
rows of that account are deleted. Rows of characters without an account (NPC / unlinked) are untouched.
Idempotent (a second run finds nothing to delete). Pre-beta: losing such memberships is accepted by the owner.
Downgrade is a no-op (data is not restored).

Revision ID: 002_same_account_cleanup
Revises: 001_initial_party
Create Date: 2026-12-16
"""
from alembic import op
from sqlalchemy import inspect, text

revision = '002_same_account_cleanup'
down_revision = '001_initial_party'
branch_labels = None
depends_on = None


def _rank(is_leader, status, joined_at, row_id):
    """Lower = kept first: leader, then accepted, then invited; earlier join, then lower id."""
    return (
        0 if is_leader else 1,
        0 if str(status) == 'accepted' else 1,
        joined_at is None,
        str(joined_at) if joined_at is not None else '',
        int(row_id),
    )


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    if not {'party_members', 'characters'} <= tables:
        return
    rows = bind.execute(text(
        "SELECT pm.id, pm.party_id, c.user_id, pm.is_leader, pm.status, pm.joined_at "
        "FROM party_members pm JOIN characters c ON c.id = pm.character_id "
        "WHERE c.user_id IS NOT NULL AND c.is_npc = 0"
    )).fetchall()
    groups = {}
    for r in rows:
        groups.setdefault((int(r[1]), int(r[2])), []).append(r)
    doomed = []
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda r: _rank(r[3], r[4], r[5], r[0]))
        doomed.extend(int(r[0]) for r in members[1:])
    for row_id in doomed:
        bind.execute(text("DELETE FROM party_members WHERE id = :id"), {"id": row_id})


def downgrade() -> None:
    pass  # data-only cleanup; removed memberships are not restored
