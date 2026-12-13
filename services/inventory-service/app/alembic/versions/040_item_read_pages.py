"""Item read pages (FEAT-225): `items.read_text` → `items.read_pages`.

    read_pages  JSON NULL — what the player reads from the item («Прочитать»),
                now a book: [{"title": str | null, "text": str}], up to 50 pages
                of ≤3000 chars (validated by the API, not the DB). Never exposed
                in public item bodies (those carry only `has_read_text`).

Upgrade: add `read_pages` (if missing); every non-blank `read_text` becomes
pages — one page, or several when the text is longer than 3000 chars (split at
the last blank line / line break / space before the limit, hard cut otherwise);
then drop `read_text` (FEAT-223 was never deployed, so there is no second
source of truth to keep).

Downgrade: re-add `read_text TEXT`, fill it with the pages joined
(`title\\n\\ntext`, pages separated by a blank line) clipped to 5000 chars, drop
`read_pages`.

Plain TEXT / JSON columns only — no `item_type` / other ENUM change (an ENUM
change locks the big `items` table). Every step is idempotent (column checks),
so a run interrupted by MySQL's non-transactional DDL can be repeated.

Revision ID: 040_item_read_pages
Revises: 039_item_read_text
Create Date: 2026-12-13

"""
import json

from alembic import op
import sqlalchemy as sa

revision = '040_item_read_pages'
down_revision = '039_item_read_text'
branch_labels = None
depends_on = None

TABLE = 'items'
OLD_COLUMN = 'read_text'
NEW_COLUMN = 'read_pages'

PAGE_TEXT_MAX = 3000     # schemas.READ_PAGE_TEXT_MAX
OLD_TEXT_MAX = 5000      # FEAT-223 ITEM_READ_TEXT_MAX (downgrade clip)
_SEPARATORS = ("\n\n", "\n", " ")


def _has_column(table, column):
    inspector = sa.inspect(op.get_bind())
    return column in {c['name'] for c in inspector.get_columns(table)}


def split_read_text(text, limit=PAGE_TEXT_MAX):
    """Old single text → list of page texts, each ≤ `limit` chars, stripped.

    A text longer than `limit` is cut at the last blank line, else line break,
    else space inside the first `limit` chars; with none of them — a hard cut.
    Blank input → [].
    """
    text = (text or "").strip()
    pages = []
    while text:
        if len(text) <= limit:
            pages.append(text)
            break
        window = text[:limit]
        cut = -1
        for sep in _SEPARATORS:
            cut = window.rfind(sep)
            if cut > 0:
                break
        if cut <= 0:
            cut = limit
        chunk = text[:cut].strip()
        if chunk:
            pages.append(chunk)
        text = text[cut:].strip()
    return pages


def text_to_pages(text):
    """Old single text → stored pages ([{"title": None, "text": ...}]) or None."""
    pages = [{"title": None, "text": chunk} for chunk in split_read_text(text)]
    return pages or None


def pages_to_text(pages, limit=OLD_TEXT_MAX):
    """Stored pages → old single text (downgrade), clipped to `limit`; None when empty."""
    if isinstance(pages, str):
        try:
            pages = json.loads(pages)
        except ValueError:
            return None
    if not isinstance(pages, list):
        return None
    parts = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        text = (page.get("text") or "").strip() if isinstance(page.get("text"), str) else ""
        title = (page.get("title") or "").strip() if isinstance(page.get("title"), str) else ""
        if not text and not title:
            continue
        parts.append(f"{title}\n\n{text}" if title and text else (title or text))
    joined = "\n\n".join(parts)[:limit].strip()
    return joined or None


def upgrade():
    if not _has_column(TABLE, NEW_COLUMN):
        op.add_column(TABLE, sa.Column(NEW_COLUMN, sa.JSON(), nullable=True))
    if _has_column(TABLE, OLD_COLUMN):
        bind = op.get_bind()
        rows = bind.execute(sa.text(
            f"SELECT id, {OLD_COLUMN} FROM {TABLE} "
            f"WHERE {OLD_COLUMN} IS NOT NULL AND {NEW_COLUMN} IS NULL"
        )).fetchall()
        for item_id, text in rows:
            pages = text_to_pages(text)
            if pages is None:
                continue
            bind.execute(
                sa.text(f"UPDATE {TABLE} SET {NEW_COLUMN} = :pages WHERE id = :id"),
                {"pages": json.dumps(pages, ensure_ascii=False), "id": item_id},
            )
        op.drop_column(TABLE, OLD_COLUMN)


def downgrade():
    if not _has_column(TABLE, OLD_COLUMN):
        op.add_column(TABLE, sa.Column(OLD_COLUMN, sa.Text(), nullable=True))
    if _has_column(TABLE, NEW_COLUMN):
        bind = op.get_bind()
        rows = bind.execute(sa.text(
            f"SELECT id, {NEW_COLUMN} FROM {TABLE} "
            f"WHERE {NEW_COLUMN} IS NOT NULL AND {OLD_COLUMN} IS NULL"
        )).fetchall()
        for item_id, pages in rows:
            text = pages_to_text(pages)
            if text is None:
                continue
            bind.execute(
                sa.text(f"UPDATE {TABLE} SET {OLD_COLUMN} = :text WHERE id = :id"),
                {"text": text, "id": item_id},
            )
        op.drop_column(TABLE, NEW_COLUMN)
