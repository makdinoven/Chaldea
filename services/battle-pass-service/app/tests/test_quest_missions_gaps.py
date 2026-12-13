"""FEAT-218 (QA #16): quest_complete mission — gaps on top of test_quest_missions.py.

- the season start is inclusive; completed rows without completed_at are ignored;
- NPC characters of the user never count;
- the mission can be completed (claimed) once progress reaches the target, not before;
- a completed mission keeps its stored count even if more quests are completed later.
"""

import pytest
from datetime import datetime, timedelta

from models import BpMission
from conftest import TEST_USER, Character, CharacterQuestMirror
import crud

pytestmark = pytest.mark.asyncio


def _cq(char_id, quest_id, status="completed", completed_at=None):
    return CharacterQuestMirror(
        character_id=char_id, quest_id=quest_id, status=status, completed_at=completed_at,
    )


async def _quest_mission(db, season, target=3):
    mission = BpMission(
        season_id=season.id, week_number=1, mission_type="quest_complete",
        description="Выполнить задания", target_count=target, xp_reward=40,
    )
    db.add(mission)
    await db.commit()
    await db.refresh(mission)
    return mission


async def _progress(db, season, mission):
    return await crud.compute_mission_progress(db, TEST_USER.id, season, mission)


async def test_season_start_is_inclusive(db_session, active_season, test_character):
    db_session.add_all([
        _cq(100, 1, completed_at=active_season.start_date),
        _cq(100, 2, completed_at=active_season.start_date - timedelta(seconds=1)),
    ])
    await db_session.commit()
    mission = await _quest_mission(db_session, active_season)
    assert await _progress(db_session, active_season, mission) == 1


async def test_completed_without_timestamp_ignored(db_session, active_season, test_character):
    db_session.add(_cq(100, 1, completed_at=None))
    await db_session.commit()
    mission = await _quest_mission(db_session, active_season)
    assert await _progress(db_session, active_season, mission) == 0


async def test_npc_characters_of_the_user_do_not_count(db_session, active_season, test_character):
    db_session.add(Character(id=150, user_id=TEST_USER.id, name="НПС", level=1, is_npc=True))
    recent = datetime.utcnow() - timedelta(hours=1)
    db_session.add_all([_cq(150, 1, completed_at=recent), _cq(100, 1, completed_at=recent)])
    await db_session.commit()
    mission = await _quest_mission(db_session, active_season)
    assert await _progress(db_session, active_season, mission) == 1


async def test_complete_refused_below_target(client, db_session, active_season, test_character):
    db_session.add(_cq(100, 1, completed_at=datetime.utcnow() - timedelta(hours=1)))
    await db_session.commit()
    mission = await _quest_mission(db_session, active_season, target=2)

    resp = await client.post(f"/battle-pass/me/missions/{mission.id}/complete")

    assert resp.status_code == 400


async def test_complete_succeeds_and_freezes_count(client, db_session, active_season, test_character):
    recent = datetime.utcnow() - timedelta(hours=1)
    db_session.add_all([_cq(100, 5, completed_at=recent) for _ in range(2)])
    await db_session.commit()
    mission = await _quest_mission(db_session, active_season, target=2)

    resp = await client.post(f"/battle-pass/me/missions/{mission.id}/complete")
    assert resp.status_code == 200, resp.text

    # completed twice -> conflict, no double XP
    again = await client.post(f"/battle-pass/me/missions/{mission.id}/complete")
    assert again.status_code in (400, 409)

    # more completions later do not change the stored, completed mission
    db_session.add(_cq(100, 5, completed_at=recent))
    await db_session.commit()
    missions = (await client.get("/battle-pass/me/missions")).json()["missions"]
    mine = [m for m in missions if m["id"] == mission.id][0]
    assert mine["is_completed"] is True
    assert mine["current_count"] == 2
