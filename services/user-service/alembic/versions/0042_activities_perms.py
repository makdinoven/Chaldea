"""Add activities:read/update permissions (FEAT-265)

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-24

Adds:
- RBAC permissions of the «Активности» admin pages (Tarot cards, login calendar slots;
  battle-pass-service `/battle-pass/admin/activities/...`):
  activities:read, activities:update
- Admin (role_id=4) gets all permissions automatically — no explicit assignment needed
- No other role gets them: the owner wants these pages Admin-only (2026-12-24)

Pattern follows 0040_npc_knowledge_perms.py (idempotent SELECT-then-INSERT).
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0042'
down_revision = '0041'
branch_labels = None
depends_on = None

MODULE = "activities"
PERMISSIONS = [
    ("activities", "read", "Активности: просмотр карт Таро и календаря входов"),
    ("activities", "update", "Активности: настройка карт Таро и слотов календаря входов"),
]

# Role assignments: (role_id, list of actions)
# Admin (role_id=4) gets all permissions automatically — no explicit assignment needed
ROLE_ACTIONS = {}


def upgrade() -> None:
    conn = op.get_bind()

    for module, action, description in PERMISSIONS:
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
    rows = conn.execute(
        sa.text("SELECT id FROM permissions WHERE module = :m AND action IN ('read', 'update')"),
        {"m": MODULE}
    ).fetchall()
    perm_ids = [r[0] for r in rows]
    if perm_ids:
        ids_str = ",".join(str(int(pid)) for pid in perm_ids)
        op.execute(f"DELETE FROM user_permissions WHERE permission_id IN ({ids_str})")
        op.execute(f"DELETE FROM role_permissions WHERE permission_id IN ({ids_str})")
        op.execute(f"DELETE FROM permissions WHERE id IN ({ids_str})")
