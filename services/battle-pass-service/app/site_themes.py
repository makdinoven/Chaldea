"""FEAT-263 — seasonal site themes («winter» = New Year) and the theme gift («Зимний свёрток»).

Owner decisions (features/FEAT-263-*.md):
- a theme has its own schedule (enabled + start/end) and switches itself on/off; only the Admin edits it
  (permission `themes:manage`, granted to no role — the admin gets every permission automatically);
- times are stored as naive UTC; the admin enters / sees Kyiv local time (converted here, DST-aware);
- the gift is claimed once per CHARACTER (not per account) while the theme is live; it is any mix of a title,
  an item × quantity and marks, set in the theme. No contents = no gift.

Exactly-once delivery, same scheme as the daily activities (activities.py): the claim row with a snapshot of the
contents is committed first (UNIQUE(theme_id, character_id) makes a double click / second tab lose the race),
then each part is delivered with an idempotency key built from (theme, character): the inventory
`operation_key`, the character-service ledger `idempotency_key`; the title grant is idempotent by itself
(`already_had`). A failed delivery leaves the row pending; the next claim retries it and can never grant twice.
"""
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import activities
import crud
from config import settings
from models import SiteTheme, SiteThemeGiftClaim

logger = logging.getLogger(__name__)

# Themes the frontend knows how to draw (class `theme-<slug>` on <html>). Extensible: add a slug here and its CSS.
KNOWN_THEMES = {"winter": "Зимняя (Новый год)"}
SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")

GIFT_MAX_QUANTITY = 99
GIFT_MAX_MARKS = 100_000
THEME_NAME_MAX = 64

GIFT_KEY_PREFIX = "site_theme_gift"
TITLE_GRANT_PATH = "/characters/internal/titles/grant"

STATUS_PENDING = activities.STATUS_PENDING
STATUS_GRANTED = activities.STATUS_GRANTED

MSG_NO_THEME = "Сейчас нет праздничного подарка"
MSG_NO_CONTENT = "Подарок этого праздника ещё не собран — загляните позже"
MSG_ALREADY = "Этот персонаж уже получил праздничный подарок"
MSG_THEME_NOT_FOUND = "Тема не найдена"
MSG_BAD_WINDOW = "Конец темы должен быть позже начала"
MSG_TITLE_NOT_FOUND = "Титул не найден"
MSG_HAS_CLAIMS = "Подарок этой темы уже получали — выключите тему вместо удаления"


class ThemeError(activities.ActivityError):
    pass


# ---------------------------------------------------------------------------
# Time: naive UTC in the DB, Kyiv local time in the admin
# ---------------------------------------------------------------------------

def utc_naive(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.utcnow()
    if now.tzinfo is not None:
        return now.astimezone(timezone.utc).replace(tzinfo=None)
    return now


def kyiv_to_utc(local: datetime) -> datetime:
    """A naive Kyiv wall-clock time (what the admin typed) -> naive UTC."""
    if local.tzinfo is not None:
        return utc_naive(local)
    return local.replace(tzinfo=activities.KYIV_TZ).astimezone(timezone.utc).replace(tzinfo=None)


def utc_to_kyiv(value: datetime) -> datetime:
    """Naive UTC -> naive Kyiv wall-clock time (for the admin form)."""
    return value.replace(tzinfo=timezone.utc).astimezone(activities.KYIV_TZ).replace(tzinfo=None)


def _iso_utc(value: datetime) -> str:
    return value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def theme_state(theme: SiteTheme, now: Optional[datetime] = None) -> str:
    """off (disabled) / upcoming / active / ended — the window is half-open [starts_at, ends_at)."""
    if not theme.enabled:
        return "off"
    current = utc_naive(now)
    if current < theme.starts_at:
        return "upcoming"
    if current >= theme.ends_at:
        return "ended"
    return "active"


async def active_theme(db: AsyncSession, now: Optional[datetime] = None) -> Optional[SiteTheme]:
    current = utc_naive(now)
    return (await db.execute(
        select(SiteTheme)
        .where(SiteTheme.enabled.is_(True), SiteTheme.starts_at <= current, SiteTheme.ends_at > current)
        .order_by(SiteTheme.starts_at.desc())
        .limit(1)
    )).scalars().first()


async def public_active(db: AsyncSession, now: Optional[datetime] = None) -> Dict[str, Any]:
    theme = await active_theme(db, now)
    if theme is None:
        return {"theme": None, "starts_at": None, "ends_at": None}
    return {"theme": theme.slug, "starts_at": _iso_utc(theme.starts_at), "ends_at": _iso_utc(theme.ends_at)}


# ---------------------------------------------------------------------------
# The gift
# ---------------------------------------------------------------------------

def gift_has_content(theme: SiteTheme) -> bool:
    return bool(
        theme.gift_title_id
        or (theme.gift_item_id and int(theme.gift_item_quantity or 0) > 0)
        or int(theme.gift_marks or 0) > 0
    )


def gift_key(theme_id: int, character_id: int) -> str:
    return f"{GIFT_KEY_PREFIX}:t:{theme_id}:c:{character_id}"


async def title_info(db: AsyncSession, title_id: Optional[int]) -> Optional[Dict[str, Any]]:
    """Name / rarity of a title (character-service table `titles`, read via the shared DB)."""
    if not title_id:
        return None
    row = (await db.execute(
        text("SELECT id_title, name, rarity FROM titles WHERE id_title = :tid"), {"tid": int(title_id)},
    )).fetchone()
    return {"id": int(row[0]), "name": row[1], "rarity": row[2]} if row else None


async def _deliver_title(character_id: int, title_id: int) -> None:
    """POST character-service /characters/internal/titles/grant — idempotent (`already_had` on a repeat)."""
    url = f"{settings.CHARACTER_SERVICE_URL}{TITLE_GRANT_PATH}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json={"character_id": character_id, "title_id": title_id},
            headers=crud._internal_token_headers(),
        )
        resp.raise_for_status()


async def _deliver_claim(db: AsyncSession, row: SiteThemeGiftClaim) -> bool:
    base_key = gift_key(row.theme_id, row.character_id)
    row.attempts = int(row.attempts or 0) + 1
    try:
        if row.title_id:
            await _deliver_title(row.character_id, row.title_id)
        if row.item_id and int(row.quantity or 0) > 0:
            await crud._deliver_item(
                row.character_id, row.item_id, int(row.quantity), operation_key=f"{base_key}:item",
            )
        if int(row.marks or 0) > 0:
            await crud._deliver_gold_xp(
                row.character_id, xp=0, gold=int(row.marks), idempotency_key=f"{base_key}:marks",
            )
    except Exception as exc:  # noqa: BLE001 — any failure leaves the row pending for a retry
        logger.error("Theme gift %s delivery failed: %s", base_key, exc)
        row.last_error = str(exc)[:255]
        await db.commit()
        return False
    row.status = STATUS_GRANTED
    row.granted_at = datetime.utcnow()
    row.last_error = None
    await db.commit()
    return True


async def _claim_of(db: AsyncSession, theme_id: int, character_id: int) -> Optional[SiteThemeGiftClaim]:
    return (await db.execute(
        select(SiteThemeGiftClaim).where(
            SiteThemeGiftClaim.theme_id == theme_id, SiteThemeGiftClaim.character_id == character_id,
        )
    )).scalars().first()


async def _contents_out(db: AsyncSession, row: SiteThemeGiftClaim) -> Dict[str, Any]:
    info = await activities.item_info(db, [row.item_id])
    title = await title_info(db, row.title_id)
    item = info.get(int(row.item_id)) if row.item_id else None
    return {
        "title_id": row.title_id,
        "title_name": title["name"] if title else None,
        "title_rarity": title["rarity"] if title else None,
        "item_id": row.item_id,
        "item_name": item["name"] if item else None,
        "item_image": item["image"] if item else None,
        "item_rarity": item["rarity"] if item else None,
        "quantity": int(row.quantity or 0),
        "marks": int(row.marks or 0),
    }


async def gift_status(db: AsyncSession, user: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    """For the /home button: is there a gift for the active character right now? Read-only."""
    theme = await active_theme(db, now)
    char = await crud.get_active_character(db, user)
    out: Dict[str, Any] = {
        "theme": theme.slug if theme else None,
        "theme_id": theme.id if theme else None,
        "has_gift": bool(theme and gift_has_content(theme)),
        "available": False,
        "claimed": False,
        "reason": None,
        "character_id": char["id"] if char else None,
    }
    if theme is None:
        out["reason"] = MSG_NO_THEME
        return out
    if not char:
        out["reason"] = activities.MSG_NO_CHARACTER
        return out
    row = await _claim_of(db, theme.id, char["id"])
    if row is not None and row.status == STATUS_GRANTED:
        out["claimed"] = True
        out["reason"] = MSG_ALREADY
        return out
    if row is not None:  # pending: the button stays, a click retries the delivery
        out["available"] = True
        return out
    if not out["has_gift"]:
        out["reason"] = MSG_NO_CONTENT
        return out
    out["available"] = True
    return out


async def claim_gift(db: AsyncSession, user: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    char = await activities._require_character(db, user)
    theme = await active_theme(db, now)
    if theme is None:
        raise ThemeError(404, MSG_NO_THEME)

    row = await _claim_of(db, theme.id, char["id"])
    if row is None:
        if not gift_has_content(theme):
            raise ThemeError(404, MSG_NO_CONTENT)
        has_item = bool(theme.gift_item_id and int(theme.gift_item_quantity or 0) > 0)
        row = SiteThemeGiftClaim(
            theme_id=theme.id,
            character_id=char["id"],
            user_id=user.id,
            title_id=theme.gift_title_id or None,
            item_id=theme.gift_item_id if has_item else None,
            quantity=int(theme.gift_item_quantity or 0) if has_item else 0,
            marks=int(theme.gift_marks or 0),
            status=STATUS_PENDING,
            attempts=0,
        )
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            row = await _claim_of(db, theme.id, char["id"])
            if row is None:
                raise ThemeError(409, activities.MSG_IN_PROGRESS)

    if row.status == STATUS_GRANTED:
        raise ThemeError(409, MSG_ALREADY)

    if not await _deliver_claim(db, row):
        raise ThemeError(502, activities.MSG_DELIVERY_FAILED)

    return {
        "theme": theme.slug,
        "theme_id": theme.id,
        "character_id": row.character_id,
        "character_name": await activities._character_name(db, row.character_id),
        "contents": await _contents_out(db, row),
    }


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

async def _theme_out(db: AsyncSession, theme: SiteTheme, now: Optional[datetime] = None) -> Dict[str, Any]:
    info = await activities.item_info(db, [theme.gift_item_id])
    item = info.get(int(theme.gift_item_id)) if theme.gift_item_id else None
    title = await title_info(db, theme.gift_title_id)
    claims = (await db.execute(
        select(SiteThemeGiftClaim.status).where(SiteThemeGiftClaim.theme_id == theme.id)
    )).scalars().all()
    return {
        "id": theme.id,
        "slug": theme.slug,
        "name": theme.name,
        "enabled": bool(theme.enabled),
        "starts_at": _iso_utc(theme.starts_at),
        "ends_at": _iso_utc(theme.ends_at),
        "starts_at_kyiv": utc_to_kyiv(theme.starts_at).strftime("%Y-%m-%dT%H:%M"),
        "ends_at_kyiv": utc_to_kyiv(theme.ends_at).strftime("%Y-%m-%dT%H:%M"),
        "state": theme_state(theme, now),
        "gift_title_id": theme.gift_title_id,
        "gift_title_name": title["name"] if title else None,
        "gift_item_id": theme.gift_item_id,
        "gift_item_name": item["name"] if item else None,
        "gift_item_image": item["image"] if item else None,
        "gift_item_quantity": int(theme.gift_item_quantity or 0),
        "gift_marks": int(theme.gift_marks or 0),
        "has_gift": gift_has_content(theme),
        "claims_granted": sum(1 for s in claims if s == STATUS_GRANTED),
        "claims_pending": sum(1 for s in claims if s != STATUS_GRANTED),
    }


async def admin_list(db: AsyncSession, now: Optional[datetime] = None) -> Dict[str, Any]:
    themes = (await db.execute(select(SiteTheme).order_by(SiteTheme.starts_at.desc(), SiteTheme.id))).scalars().all()
    return {
        "themes": [await _theme_out(db, t, now) for t in themes],
        "known_slugs": [{"slug": s, "label": label} for s, label in KNOWN_THEMES.items()],
    }


async def _validate(db: AsyncSession, data: Any, theme_id: Optional[int]) -> Dict[str, Any]:
    starts_at = kyiv_to_utc(data.starts_at_kyiv)
    ends_at = kyiv_to_utc(data.ends_at_kyiv)
    if ends_at <= starts_at:
        raise ThemeError(422, MSG_BAD_WINDOW)
    if data.gift_item_id:
        await activities.ensure_items_exist(db, [data.gift_item_id])
    if data.gift_title_id and await title_info(db, data.gift_title_id) is None:
        raise ThemeError(400, MSG_TITLE_NOT_FOUND)
    if data.enabled:
        clash = (await db.execute(
            select(SiteTheme).where(
                SiteTheme.enabled.is_(True),
                SiteTheme.starts_at < ends_at,
                SiteTheme.ends_at > starts_at,
                SiteTheme.id != (theme_id or 0),
            ).limit(1)
        )).scalars().first()
        if clash is not None:
            raise ThemeError(409, f"Время пересекается с включённой темой «{clash.name}» — выключите её или сдвиньте даты")
    return {
        "slug": data.slug,
        "name": data.name.strip(),
        "enabled": bool(data.enabled),
        "starts_at": starts_at,
        "ends_at": ends_at,
        "gift_title_id": data.gift_title_id or None,
        "gift_item_id": data.gift_item_id or None,
        "gift_item_quantity": int(data.gift_item_quantity or 0) if data.gift_item_id else 0,
        "gift_marks": int(data.gift_marks or 0),
    }


async def admin_create(db: AsyncSession, data: Any) -> Dict[str, Any]:
    values = await _validate(db, data, None)
    theme = SiteTheme(**values)
    db.add(theme)
    await db.commit()
    await db.refresh(theme)
    return await _theme_out(db, theme)


async def admin_update(db: AsyncSession, theme_id: int, data: Any) -> Dict[str, Any]:
    theme = await db.get(SiteTheme, theme_id)
    if theme is None:
        raise ThemeError(404, MSG_THEME_NOT_FOUND)
    values = await _validate(db, data, theme_id)
    for key, value in values.items():
        setattr(theme, key, value)
    theme.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(theme)
    return await _theme_out(db, theme)


async def admin_delete(db: AsyncSession, theme_id: int) -> None:
    theme = await db.get(SiteTheme, theme_id)
    if theme is None:
        raise ThemeError(404, MSG_THEME_NOT_FOUND)
    has_claims = (await db.execute(
        select(SiteThemeGiftClaim.id).where(SiteThemeGiftClaim.theme_id == theme_id).limit(1)
    )).first()
    if has_claims:
        # keeps the «once per character» history: a re-created theme would hand the gift out again
        raise ThemeError(409, MSG_HAS_CLAIMS)
    await db.delete(theme)
    await db.commit()
