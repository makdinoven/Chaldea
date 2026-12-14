"""Add quests:monitor permission for the region quest admin (FEAT-231)

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-14

Adds:
- RBAC permission: quests:monitor (the «Квесты краёв» admin page: region quest map,
  the «Требует внимания» list with its «Принято» / «В работе» marks, admin quest notes)
- Admin (role_id=4) gets all permissions automatically — no explicit assignment needed
- Moderator (role_id=3): quests:monitor
- Editor   (role_id=2): nothing

Pattern follows 0037_quest_assign_perm.py (idempotent SELECT-then-INSERT).
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0038'
down_revision = '0037'
branch_labels = None
depends_on = None

PERMISSIONS = [
    ("quests", "monitor", "Задания: квесты краёв — карта, «Требует внимания», заметки"),
]

# Role assignments: (role_id, list of actions)
# Admin (role_id=4) gets all permissions automatically — no explicit assignment needed
# Moderator (role_id=3): monitor
ROLE_ACTIONS = {
    3: ["monitor"],
}


def upgrade() -> None:
    conn = op.get_bind()

    for module, action, description in PERMISSIONS:
        # Insert permission (skip if already exists)
        existing = conn.execute(
            sa.text("SELECT id FROM permissions WHERE module = :m AND action = :a"),
            {"m": module, "a": action}
        ).fetchone()

        if existing:
            perm_id = existing[0]
        else:
            conn.execute(
                sa.text("INSERT INTO permissions (module, action, description) VALUES (:m, :a, :d)"),
                {"m": module, "a": action, "d": description}
            )
            perm_id = conn.execute(sa.text("SELECT LAST_INSERT_ID()")).scalar()

        # Assign to roles based on ROLE_ACTIONS mapping
        for role_id, actions in ROLE_ACTIONS.items():
            if action in actions:
                existing_rp = conn.execute(
                    sa.text("SELECT 1 FROM role_permissions WHERE role_id = :r AND permission_id = :p"),
                    {"r": role_id, "p": perm_id}
                ).fetchone()
                if not existing_rp:
                    conn.execute(
                        sa.text("INSERT INTO role_permissions (role_id, permission_id) VALUES (:r, :p)"),
                        {"r": role_id, "p": perm_id}
                    )


def downgrade() -> None:
    conn = op.get_bind()
    # Only this revision's row.
    rows = conn.execute(
        sa.text("SELECT id FROM permissions WHERE module = 'quests' AND action = 'monitor'")
    ).fetchall()
    perm_ids = [r[0] for r in rows]
    if perm_ids:
        ids_str = ",".join(str(int(pid)) for pid in perm_ids)
        op.execute(f"DELETE FROM user_permissions WHERE permission_id IN ({ids_str})")
        op.execute(f"DELETE FROM role_permissions WHERE permission_id IN ({ids_str})")
        op.execute(f"DELETE FROM permissions WHERE id IN ({ids_str})")
