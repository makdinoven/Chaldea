"""Same-account checks between characters (FEAT-238 §3.10, shared with FEAT-239 / FEAT-240).

One choke point for «these two characters belong to the same player»: today it is the same
``characters.user_id``; FEAT-240 will extend it with moderator-marked linked accounts. FEAT-239 mirrors the
same function names and semantics in inventory / battle / party services.

Reads the shared ``characters`` table (owned by character-service) — read-only.
"""

from typing import Iterable, Set

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

SAME_ACCOUNT_MESSAGE = "Нельзя со своим персонажем"


async def characters_share_account(session: AsyncSession, a: int, b: int) -> bool:
    """True when two DIFFERENT characters belong to the same account (both ``user_id`` set and equal).
    ``a == b`` → False: a character is not «another character of the account»."""
    if a is None or b is None or int(a) == int(b):
        return False
    rows = (await session.execute(
        text("SELECT id, user_id FROM characters WHERE id IN :ids").bindparams(
            bindparam("ids", expanding=True)),
        {"ids": [int(a), int(b)]},
    )).fetchall()
    owners = {int(r[0]): r[1] for r in rows}
    ua, ub = owners.get(int(a)), owners.get(int(b))
    return ua is not None and ub is not None and int(ua) == int(ub)


async def same_account_character_ids(session: AsyncSession, character_id: int,
                                     candidate_ids: Iterable[int]) -> Set[int]:
    """The candidates (other than ``character_id`` itself) that share ``character_id``'s account. One query."""
    ids = sorted({int(c) for c in candidate_ids or [] if c is not None and int(c) != int(character_id)})
    if not ids:
        return set()
    owner = (await session.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"), {"cid": int(character_id)},
    )).scalar()
    if owner is None:
        return set()
    rows = (await session.execute(
        text("SELECT id FROM characters WHERE id IN :ids AND user_id = :uid").bindparams(
            bindparam("ids", expanding=True)),
        {"ids": ids, "uid": int(owner)},
    )).fetchall()
    return {int(r[0]) for r in rows}
