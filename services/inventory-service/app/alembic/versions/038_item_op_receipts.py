"""Item operation receipts (FEAT-218): exactly-once internal grants and takes.

    item_operation_receipts
      operation_key VARCHAR(128) PK   — the caller's idempotency key
      kind          VARCHAR(10)       — grant | take
      character_id  INT               — no FK (characters is owned by character-service)
      payload       JSON NULL         — what the operation did (replay answer)
      created_at    DATETIME          — default CURRENT_TIMESTAMP

A receipt is inserted in the same transaction as the item rows, so a replayed
`POST /inventory/internal/characters/{cid}/items` with the same
`operation_key` adds nothing, and a replayed `.../items/take` takes nothing.

Idempotent: the table is created only if it does not exist yet.
Downgrade: drops the table (receipts are only a dedup log — nothing else
reads them).

Revision ID: 038_item_op_receipts
Revises: 037_stolen_bales
Create Date: 2026-12-13

"""
from alembic import op
import sqlalchemy as sa

revision = '038_item_op_receipts'
down_revision = '037_stolen_bales'
branch_labels = None
depends_on = None

TABLE = 'item_operation_receipts'


def _has_table(name):
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade():
    if _has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column('operation_key', sa.String(128), primary_key=True),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('character_id', sa.Integer(), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=True),
        sa.Column(
            'created_at', sa.DateTime(), nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
    )
    op.create_index('ix_ior_character', TABLE, ['character_id'])


def downgrade():
    if _has_table(TABLE):
        op.drop_table(TABLE)
