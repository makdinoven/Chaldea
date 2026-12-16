"""Same-account checks between characters (FEAT-238 §3.10, FEAT-239, seam for FEAT-240).

One choke point for «these two characters belong to the same player»: today the account key is
``characters.user_id`` of a player character (``is_npc = 0``); NPCs, mobs and unlinked characters have no key
and are never «the same account». FEAT-240 will make ``account_keys`` map user_id → moderator-linked account
group with one extra query — only the key functions change, no call site. The same contract is mirrored in
inventory / battle / character / party services (``account_links.py``).

Reads the shared ``characters`` table (owned by character-service) — read-only.
"""

from typing import Dict, Iterable, List, Optional, Set

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

SAME_ACCOUNT_MESSAGE = "Нельзя со своим персонажем"
GATE_TARGET_MESSAGE = "Нельзя выбрать своего персонажа"
LOOT_PICKUP_MESSAGE = "Нельзя подобрать вещь, оставленную своим персонажем"
HOUSE_MEMBER_MESSAGE = "Нельзя поселить или пригласить своего персонажа"
HOUSE_BUY_MESSAGE = "Нельзя купить дом у своего персонажа"


def account_key(user_id, is_npc) -> Optional[int]:
    """Pure: the account key of a character row (None for NPCs/mobs/unlinked). The FEAT-240 seam."""
    if user_id is None or is_npc:
        return None
    return int(user_id)


async def account_keys(session: AsyncSession, character_ids: Iterable[int]) -> Dict[int, Optional[int]]:
    """{character_id: key} in ONE query; unknown ids map to None."""
    ids = sorted({int(c) for c in character_ids or [] if c is not None})
    if not ids:
        return {}
    rows = (await session.execute(
        text("SELECT id, user_id, is_npc FROM characters WHERE id IN :ids").bindparams(
            bindparam("ids", expanding=True)),
        {"ids": ids},
    )).fetchall()
    keys: Dict[int, Optional[int]] = {i: None for i in ids}
    for r in rows:
        keys[int(r[0])] = account_key(r[1], r[2])
    return keys


async def characters_share_account(session: AsyncSession, a: int, b: int) -> bool:
    """True when two DIFFERENT characters belong to the same account.
    ``a == b`` → False: a character is not «another character of the account»."""
    if a is None or b is None or int(a) == int(b):
        return False
    keys = await account_keys(session, [a, b])
    ka, kb = keys.get(int(a)), keys.get(int(b))
    return ka is not None and ka == kb


async def same_account_character_ids(session: AsyncSession, character_id: int,
                                     candidate_ids: Iterable[int]) -> Set[int]:
    """The candidates (other than ``character_id`` itself) that share ``character_id``'s account. One query."""
    ids = sorted({int(c) for c in candidate_ids or [] if c is not None and int(c) != int(character_id)})
    if not ids:
        return set()
    keys = await account_keys(session, ids + [int(character_id)])
    own = keys.get(int(character_id))
    if own is None:
        return set()
    return {i for i in ids if keys.get(i) == own}


async def drop_conflicting(session: AsyncSession, candidates: List[int], against: List[int]) -> List[int]:
    """Keeps order; removes candidates whose key is among ``against``'s keys or repeats an earlier
    candidate's key. Candidates without a key (NPCs) are always kept."""
    keys = await account_keys(session, list(candidates or []) + list(against or []))
    taken = {keys.get(int(a)) for a in against or []} - {None}
    out: List[int] = []
    for c in candidates or []:
        k = keys.get(int(c))
        if k is not None:
            if k in taken:
                continue
            taken.add(k)
        out.append(c)
    return out
