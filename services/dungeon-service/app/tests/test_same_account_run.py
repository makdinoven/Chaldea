"""FEAT-239: a party run never takes two characters of one account (legacy squads / FEAT-240 links)."""

import pytest
from fastapi import HTTPException
from sqlalchemy import select, func

import gameplay
from models import DungeonSession
from dungeon_harness import fake_redis, world, build_dungeon  # noqa: F401

SAME_ACCOUNT = "Нельзя быть в одном отряде со своим персонажем"


def test_account_key_of_a_profile():
    assert gameplay._account_key({"user_id": 4}) == 4
    assert gameplay._account_key({"user_id": 4, "is_npc": True}) is None
    assert gameplay._account_key({"user_id": None}) is None
    assert gameplay._account_key({}) is None


async def test_party_run_with_two_characters_of_one_account_is_refused(db_session, world):
    d, _, _ = await build_dungeon(db_session)
    world.add_character(13, user_id=1)  # the leader's (user 1) second character in the squad
    world.party = {"party_id": 1, "leader_character_id": 10, "member_character_ids": [10, 11, 13]}
    with pytest.raises(HTTPException) as exc:
        await gameplay.start_run(db_session, d.id, 10, 1, party=True)
    assert (exc.value.status_code, exc.value.detail) == (409, SAME_ACCOUNT)
    assert (await db_session.execute(select(func.count()).select_from(DungeonSession))).scalar() == 0
    assert world.lock_of(10)["locked"] is False


async def test_party_run_of_different_accounts_still_starts(db_session, world):
    d, _, _ = await build_dungeon(db_session)
    world.add_character(13, user_id=4)
    world.party = {"party_id": 1, "leader_character_id": 10, "member_character_ids": [10, 11, 13]}
    state = await gameplay.start_run(db_session, d.id, 10, 1, party=True)
    assert sorted(m.character_id for m in state.members) == [10, 11, 13]
