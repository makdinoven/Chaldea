# battle-service/app/crud.py
from datetime import datetime, timedelta
import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Sequence
from motor.motor_asyncio import AsyncIOMotorDatabase
from mongo_client import get_mongo_db

from fastapi import HTTPException

import account_links
import models, schemas


DEFAULT_DEADLINE_HOURS = 24


class SameAccountConflict(HTTPException):
    """FEAT-239 safety net: two characters of one account on opposite teams. Every creator maps to 409."""

    def __init__(self):
        super().__init__(status_code=409, detail=account_links.FIGHT_MESSAGE)


async def assert_no_cross_team_accounts(db: AsyncSession, player_ids, teams) -> None:
    """Raises SameAccountConflict when one account key sits on two different teams. Same-team duplicates
    are allowed here (server-forced rosters such as a sea monster raid); NPCs/mobs have no key."""
    if len(set(teams or [])) < 2:
        return
    keys = await account_links.account_keys(db, player_ids)
    team_of_key: dict = {}
    for cid, team in zip(player_ids, teams):
        k = keys.get(int(cid))
        if k is None:
            continue
        if k in team_of_key and team_of_key[k] != team:
            raise SameAccountConflict()
        team_of_key.setdefault(k, team)


async def create_battle(
    db: AsyncSession,
    player_ids: list[int],
    teams: list[int],
    battle_type: models.BattleType = models.BattleType.pve,
    location_id: int = None,
    dungeon_session_id: int = None,
    law_encounter_id: int = None,
    caravan_raid_id: int = None,
    sea_raid_id: int = None,
    sea_boarding_id: int = None,
) -> tuple[models.Battle, list[models.BattleParticipant]]:

    # FEAT-239: the single choke point — never two characters of one account against each other.
    await assert_no_cross_team_accounts(db, player_ids, teams)

    battle = models.Battle(
        battle_type=battle_type, location_id=location_id,
        dungeon_session_id=dungeon_session_id,
        law_encounter_id=law_encounter_id,  # FEAT-198: guard battles only
        caravan_raid_id=caravan_raid_id,  # FEAT-211: caravan raid battles only
        sea_raid_id=sea_raid_id,  # FEAT-214: sea raid battles only
        sea_boarding_id=sea_boarding_id,  # FEAT-217: boarding battles only
    )
    db.add(battle)
    await db.flush()

    participants = []
    joined_at = datetime.utcnow()
    for idx, cid in enumerate(player_ids):
        p = models.BattleParticipant(
            battle_id=battle.id,
            character_id=cid,
            team=teams[idx],
            joined_at=joined_at,  # FEAT-164: start of the busy interval
        )
        participants.append(p)
    db.add_all(participants)
    await db.commit()
    return battle, participants

async def write_turn(
    db: AsyncSession,
    battle_id: int,
    actor_participant_id: int,
    turn_number: int,
    skills,
    deadline_at,
):
    turn = models.BattleTurn(
        battle_id=battle_id,
        actor_participant_id=actor_participant_id,
        turn_number=turn_number,
        attack_skill_id=skills.attack_skill_id,
        defense_skill_id=skills.defense_skill_id,
        support_skill_id=skills.support_skill_id,
        item_id=skills.item_id,
        deadline_at=deadline_at,
    )
    db.add(turn)
    await db.commit()
    await db.refresh(turn)
    return turn

async def finish_battle(db: AsyncSession, battle_id: int) -> None:
    """Set battle status to 'finished' in MySQL."""
    await db.execute(
        sa.update(models.Battle)
        .where(models.Battle.id == battle_id)
        .values(status=models.BattleStatus.finished)
    )
    await db.commit()


async def get_battle(db: AsyncSession, battle_id: int) -> models.Battle | None:
    result = await db.execute(
        select(models.Battle).where(models.Battle.id == battle_id)
    )
    return result.scalar_one_or_none()

async def get_active_battle_for_character(
    db: AsyncSession, character_id: int
) -> int | None:
    """Return battle_id if character is in an active battle, else None."""
    result = await db.execute(
        sa.text("""
            SELECT b.id
            FROM battles b
            JOIN battle_participants bp ON b.id = bp.battle_id
            WHERE bp.character_id = :cid
              AND b.status IN ('pending', 'in_progress')
              AND bp.dropped_out_at IS NULL
            LIMIT 1
        """),
        {"cid": character_id},
    )
    row = result.fetchone()
    return row[0] if row else None


async def get_logs_for_turn(
    battle_id: int,
    turn_number: int,
    db: AsyncIOMotorDatabase | None = None
) -> Sequence[dict]:
    """
    Возвращает все события указанного хода, отсортированные по времени.

    Если `db` не передан, берём дефолтный `game` через get_mongo_db().
    """
    if db is None:                      # ← чтобы не приходилось передавать явно
        db = get_mongo_db("game")

    cursor = db.battle_logs.find(
        {"battle_id": battle_id, "turn_number": turn_number},
        sort=[("timestamp", 1)]         # motor-syntax «sort=[…]»
    )
    return await cursor.to_list(length=None)