"""Add npc_knowledge:read/update/approve permissions (FEAT-261)

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-22

Adds:
- RBAC permissions of the «Знания жителей» admin page (knowledge cards by layer, the craft / organisation
  directory, NPC tags, the «Что будет знать житель» preview):
  npc_knowledge:read, npc_knowledge:update (drafts), npc_knowledge:approve (a card reaches the AI)
- Admin (role_id=4) gets all permissions automatically — no explicit assignment needed
- Moderator (role_id=3): read, update
- Editor   (role_id=2): read, update
- approve: Admin only (owner decision 2026-12-22)

Pattern follows 0038_quest_monitor_perm.py (idempotent SELECT-then-INSERT).
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0040'
down_revision = '0039'
branch_labels = None
depends_on = None

MODULE = "npc_knowledge"
PERMISSIONS = [
    ("npc_knowledge", "read", "Знания жителей: просмотр памяток, справочника и того, что знает житель"),
    ("npc_knowledge", "update", "Знания жителей: черновики памяток, справочник ремёсел и организаций, ремесло жителя"),
    ("npc_knowledge", "approve", "Знания жителей: одобрение памяток (одобренную памятку получает ИИ)"),
]

# Role assignments: (role_id, list of actions)
# Admin (role_id=4) gets all permissions automatically — no explicit assignment needed
ROLE_ACTIONS = {
    3: ["read", "update"],
    2: ["read", "update"],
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
    # Only this revision's rows.
    rows = conn.execute(
        sa.text("SELECT id FROM permissions WHERE module = :m AND action IN ('read', 'update', 'approve')"),
        {"m": MODULE}
    ).fetchall()
    perm_ids = [r[0] for r in rows]
    if perm_ids:
        ids_str = ",".join(str(int(pid)) for pid in perm_ids)
        op.execute(f"DELETE FROM user_permissions WHERE permission_id IN ({ids_str})")
        op.execute(f"DELETE FROM role_permissions WHERE permission_id IN ({ids_str})")
        op.execute(f"DELETE FROM permissions WHERE id IN ({ids_str})")
