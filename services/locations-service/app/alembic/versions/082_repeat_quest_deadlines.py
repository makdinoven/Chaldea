"""FEAT-242: deadlines of daily / weekly quests (schema + data).

* ``character_quests.quiet_expiry`` (BOOLEAN NOT NULL DEFAULT 0): the row's deadline is the daily / weekly
  repeat limit — missing it removes the quest quietly (status 'expired', no failure, no penalty).
* Back-fill: every ACTIVE row of a daily / weekly quest without issued items (courier quests keep their own
  rules) that has NO deadline gets ``deadline_at = accepted_at + 24 h`` (daily) / ``+ 7 d`` (weekly) and
  ``quiet_expiry = 1``; a missing ``accepted_at`` counts from now. Rows already overdue by that are removed
  quietly by the next sweep / read. Rows that already have a deadline (own ``time_limit_minutes``) are kept.

Idempotent (column checked first; a second run finds no row without a deadline). Downgrade drops the column
(the back-filled deadlines stay — harmless FEAT-221 timers).

Revision ID: 082_repeat_quest_deadlines
Revises: 081_same_account_cleanup
Create Date: 2026-12-16

"""
import json
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect, text

revision = '082_repeat_quest_deadlines'
down_revision = '081_same_account_cleanup'
branch_labels = None
depends_on = None

# Same values as quest_failure.REPEAT_LIMIT_MINUTES (migrations never import the app)
REPEAT_LIMIT_MINUTES = {"daily": 24 * 60, "weekly": 7 * 24 * 60}


def _has_issue_items(raw) -> bool:
    """A non-empty ``quests.issue_items`` list (courier quest)."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return False
    return isinstance(raw, list) and any(isinstance(e, dict) and e.get("item_id") for e in raw)


def _as_datetime(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is None else \
            (value - value.utcoffset()).replace(tzinfo=None)
    if isinstance(value, str):
        try:
            return _as_datetime(datetime.fromisoformat(value))
        except ValueError:
            return None
    return None


def backfill_deadline(quest_type, issue_items, accepted_at, now):
    """The deadline of an active row without one, None when the rule does not apply (not daily / weekly, or a
    courier quest). `accepted_at` missing (or unreadable) -> counted from `now`."""
    limit = REPEAT_LIMIT_MINUTES.get(quest_type or "")
    if limit is None or _has_issue_items(issue_items):
        return None
    start = _as_datetime(accepted_at) or now
    return start + timedelta(minutes=limit)


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    if not {'character_quests', 'quests'} <= tables:
        return
    columns = {c['name'] for c in inspect(bind).get_columns('character_quests')}
    if 'quiet_expiry' not in columns:
        op.add_column('character_quests', sa.Column('quiet_expiry', sa.Boolean(), nullable=False,
                                                    server_default=sa.text('0')))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = bind.execute(text(
        "SELECT cq.id, q.quest_type, q.issue_items, cq.accepted_at FROM character_quests cq "
        "JOIN quests q ON q.id = cq.quest_id "
        "WHERE cq.status = 'active' AND cq.deadline_at IS NULL AND q.quest_type IN ('daily', 'weekly')")).fetchall()
    for cq_id, quest_type, issue_items, accepted_at in rows:
        deadline = backfill_deadline(quest_type, issue_items, accepted_at, now)
        if deadline is None:
            continue
        bind.execute(text("UPDATE character_quests SET deadline_at = :d, quiet_expiry = 1 "
                          "WHERE id = :id AND deadline_at IS NULL"), {"d": deadline, "id": int(cq_id)})


def downgrade() -> None:
    bind = op.get_bind()
    if 'character_quests' not in set(inspect(bind).get_table_names()):
        return
    columns = {c['name'] for c in inspect(bind).get_columns('character_quests')}
    if 'quiet_expiry' in columns:
        op.drop_column('character_quests', 'quiet_expiry')
