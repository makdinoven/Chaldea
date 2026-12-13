"""Tests for the quest_complete mission type (FEAT-218, task #11).

Progress = number of completed ``character_quests`` rows of all the user's
characters with ``completed_at >= season.start_date``. Every repeat of a
repeatable / daily quest keeps its own completed row (locations-service
migration 063), so repeats count.
"""

import pytest
from datetime import datetime, timedelta

from models import BpMission
from conftest import TEST_USER, Character, CharacterQuestMirror
import crud

pytestmark = pytest.mark.asyncio


def _cq(char_id, quest_id, status="completed", completed_at=None):
    return CharacterQuestMirror(
        character_id=char_id,
        quest_id=quest_id,
        status=status,
        completed_at=completed_at,
    )


async def _quest_mission(db, season):
    mission = BpMission(
        season_id=season.id, week_number=1, mission_type="quest_complete",
        description="Complete quests", target_count=3, xp_reward=40,
    )
    db.add(mission)
    await db.commit()
    await db.refresh(mission)
    return mission


class TestQuestCompleteProgress:
    async def test_not_a_stub_anymore(self):
        assert "quest_complete" not in crud.STUB_MISSION_TYPES

    async def test_counts_completions_since_season_start_incl_repeats(
        self, db_session, active_season, test_character,
    ):
        recent = datetime.utcnow() - timedelta(days=1)
        before = active_season.start_date - timedelta(days=1)
        db_session.add_all([
            # quest 1 completed three times this season (repeatable) -> 3
            _cq(100, 1, completed_at=recent),
            _cq(100, 1, completed_at=recent - timedelta(hours=2)),
            _cq(100, 1, completed_at=recent - timedelta(hours=4)),
            # quest 2 completed before the season -> ignored
            _cq(100, 2, completed_at=before),
            # active / abandoned rows -> ignored
            _cq(100, 1, status="active"),
            _cq(100, 3, status="abandoned", completed_at=None),
            # another user's character -> ignored
            _cq(555, 1, completed_at=recent),
        ])
        await db_session.commit()

        mission = await _quest_mission(db_session, active_season)
        progress = await crud.compute_mission_progress(
            db_session, TEST_USER.id, active_season, mission,
        )
        assert progress == 3

    async def test_sums_across_all_user_characters(
        self, db_session, active_season, test_character,
    ):
        db_session.add(Character(id=101, user_id=TEST_USER.id, name="Alt", level=3, is_npc=False))
        recent = datetime.utcnow() - timedelta(hours=1)
        db_session.add_all([
            _cq(100, 1, completed_at=recent),
            _cq(101, 1, completed_at=recent),
            _cq(101, 2, completed_at=recent),
        ])
        await db_session.commit()

        mission = await _quest_mission(db_session, active_season)
        progress = await crud.compute_mission_progress(
            db_session, TEST_USER.id, active_season, mission,
        )
        assert progress == 3

    async def test_zero_without_characters(self, db_session, active_season):
        mission = await _quest_mission(db_session, active_season)
        progress = await crud.compute_mission_progress(
            db_session, TEST_USER.id, active_season, mission,
        )
        assert progress == 0

    async def test_missions_endpoint_reports_progress_and_completion(
        self, client, db_session, season_with_missions, test_character,
    ):
        recent = datetime.utcnow() - timedelta(hours=1)
        db_session.add_all([_cq(100, 7, completed_at=recent) for _ in range(3)])
        await db_session.commit()

        resp = await client.get("/battle-pass/me/missions")
        assert resp.status_code == 200
        quest_missions = [
            m for m in resp.json()["missions"] if m["mission_type"] == "quest_complete"
        ]
        assert len(quest_missions) == 1
        assert quest_missions[0]["current_count"] == 3
