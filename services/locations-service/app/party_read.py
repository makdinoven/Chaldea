"""FEAT-221 §3.4.1 — party-service tables, read side of locations-service (party quests).

``parties`` / ``party_members`` belong to party-service (shared DB); this module only READS them with plain
parameterised SQL. A character has at most ONE ``accepted`` membership (party-service enforces it); ``invited``
rows are not members. When the leader leaves, party-service promotes the earliest-joined accepted member
(``parties.leader_character_id``); a disband deletes the rows — so "party gone" = no ``parties`` row.

Errors are NOT swallowed: a party read that fails must never be mistaken for "the party is gone" (that would
fail every participant's quest). Read-only, no commit, no HTTP — safe inside any transaction.
"""

from dataclasses import dataclass
from typing import FrozenSet, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

MEMBER_ACCEPTED = "accepted"

SQL_MEMBERSHIP = text(
    "SELECT pm.party_id, p.leader_character_id FROM party_members pm "
    "JOIN parties p ON p.id = pm.party_id "
    "WHERE pm.character_id = :cid AND pm.status = :accepted "
    "ORDER BY pm.id LIMIT 1"
)
SQL_PARTY = text("SELECT leader_character_id FROM parties WHERE id = :pid")
SQL_MEMBERS = text(
    "SELECT character_id FROM party_members WHERE party_id = :pid AND status = :accepted ORDER BY id")


@dataclass(frozen=True)
class PartyInfo:
    party_id: int
    leader_character_id: int
    members: FrozenSet[int]  # accepted members, the leader included


async def party_members(session: AsyncSession, party_id: int) -> Optional[FrozenSet[int]]:
    """Accepted member character ids of the party; None when the party no longer exists (disbanded)."""
    if (await session.execute(SQL_PARTY, {"pid": int(party_id)})).first() is None:
        return None
    rows = (await session.execute(SQL_MEMBERS, {"pid": int(party_id), "accepted": MEMBER_ACCEPTED})).fetchall()
    return frozenset(int(r[0]) for r in rows)


async def party_of(session: AsyncSession, character_id: int) -> Optional[PartyInfo]:
    """The character's accepted party (id, current leader, accepted members) or None (not in a party)."""
    row = (await session.execute(
        SQL_MEMBERSHIP, {"cid": int(character_id), "accepted": MEMBER_ACCEPTED})).first()
    if row is None:
        return None
    party_id = int(row[0])
    members = await party_members(session, party_id) or frozenset()
    return PartyInfo(party_id=party_id, leader_character_id=int(row[1]), members=members)
