"""Same-account checks between characters (FEAT-239; mirror of locations-service ``account_links.py``).

Two characters are «the same account» when both are player characters (``is_npc = 0``) with equal, non-NULL
account keys. FEAT-239: key = ``characters.user_id``; NPCs, mobs and unlinked characters have no key and are
never «the same account». FEAT-240 will make ``account_keys`` map user_id → moderator-linked account group with
one extra query — only the key functions change, no call site. Same function names in locations / battle /
inventory / character / party services.

Reads the shared ``characters`` table (owned by character-service) — read-only.
"""

from typing import Dict, Iterable, List, Optional, Set

from sqlalchemy import bindparam, text

SAME_ACCOUNT_MESSAGE = "Нельзя со своим персонажем"
BANK_SEND_MESSAGE = "Нельзя переводить деньги своему персонажу"
OWN_SHIP_MESSAGE = "Нельзя плыть на корабле своего персонажа"
BAIL_MESSAGE = "Нельзя вносить залог за своего персонажа"
FIGHT_MESSAGE = "Нельзя сражаться со своим персонажем"
ESCORT_MESSAGE = "Этот караван уже охраняет ваш персонаж"

def account_key(user_id, is_npc) -> Optional[int]:
    """Pure: the account key of a character row (None for NPCs/mobs/unlinked). The FEAT-240 seam."""
    if user_id is None or is_npc:
        return None
    return int(user_id)


def account_keys(db, character_ids: Iterable[int]) -> Dict[int, Optional[int]]:
    """{character_id: key} in ONE query; unknown ids map to None."""
    ids = sorted({int(c) for c in character_ids or [] if c is not None})
    if not ids:
        return {}
    rows = db.execute(
        text("SELECT id, user_id, is_npc FROM characters WHERE id IN :ids").bindparams(
            bindparam("ids", expanding=True)),
        {"ids": ids},
    ).fetchall()
    keys: Dict[int, Optional[int]] = {i: None for i in ids}
    for r in rows:
        keys[int(r[0])] = account_key(r[1], r[2])
    return keys


def characters_share_account(db, a: int, b: int) -> bool:
    """True when two DIFFERENT characters belong to the same account.
    ``a == b`` → False: a character is not «another character of the account»."""
    if a is None or b is None or int(a) == int(b):
        return False
    keys = account_keys(db, [a, b])
    ka, kb = keys.get(int(a)), keys.get(int(b))
    return ka is not None and ka == kb


def same_account_character_ids(db, character_id: int, candidate_ids: Iterable[int]) -> Set[int]:
    """The candidates (other than ``character_id`` itself) that share ``character_id``'s account. One query."""
    ids = sorted({int(c) for c in candidate_ids or [] if c is not None and int(c) != int(character_id)})
    if not ids:
        return set()
    keys = account_keys(db, ids + [int(character_id)])
    own = keys.get(int(character_id))
    if own is None:
        return set()
    return {i for i in ids if keys.get(i) == own}


def drop_conflicting(db, candidates: List[int], against: List[int]) -> List[int]:
    """Keeps order; removes candidates whose key is among ``against``'s keys or repeats an earlier
    candidate's key. Candidates without a key (NPCs) are always kept."""
    keys = account_keys(db, list(candidates or []) + list(against or []))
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
