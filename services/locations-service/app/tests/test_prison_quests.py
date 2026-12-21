"""FEAT-248: a prisoner may take, progress and hand in quests whose source stands inside their prison.

Covers:
  * `check_not_locked_for_quest`: free character (source never resolved), country prisoner inside / outside the
    prison district subtree, station prisoner (only the location they sit in), no source place (item / GM quests),
    another lock reason (guard encounter) wins;
  * `_quest_origin_location` (board -> board location, NPC -> giver location, item / place / personal -> None) and
    `_quest_turn_in_location` (NPC / board turn-in place, journal -> origin);
  * endpoints: accept (board quest inside -> taken, outside -> 409, free player unaffected), complete (inside ->
    past the lock, outside -> 409), dialogue action (`give_quest` inside passes, `teleport` inside is still 409),
    deliver to an NPC inside / outside the prison.
"""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import crud
import main
import schemas
from auth_http import UserRead, get_current_user_via_http
from database import get_db

pytestmark = pytest.mark.real_activity_lock

PLAYER = UserRead(id=10, username="prisoner", role="user", permissions=[])
CID = 1
CELL, CANTEEN, CHAPEL = 510, 511, 512     # the prison district subtree
TOWN = 200                                 # a free location outside the prison
SOON = datetime.utcnow() + timedelta(hours=5)
QUEST_ID = 1470
BOARD_ID = 90
NPC_INSIDE, NPC_OUTSIDE = 1516, 77


def _res(row=None):
    r = MagicMock()
    r.fetchone.return_value = row
    r.first.return_value = row
    r.fetchall.return_value = [row] if row is not None else []
    return r


def _session(jailed=None, encounter=None, location=CELL, district=500):
    """AsyncSession mock: the activity-lock row and (current_location_id, jail_district_id)."""
    session = AsyncMock()

    async def execute(query, params=None):
        q = str(query)
        if "jailed_until, law_encounter_id" in q and "FROM characters" in q:
            return _res((None, None, None, None, jailed, encounter, None))
        if "jail_district_id FROM characters" in q:
            return _res((location, district))
        return _res()

    session.execute = AsyncMock(side_effect=execute)
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


@pytest.fixture
def subtree(monkeypatch):
    mock = AsyncMock(return_value=[CELL, CANTEEN, CHAPEL])
    monkeypatch.setattr(crud, "prison_location_ids", mock)
    return mock


def _at(location_id):
    async def source():
        return location_id
    return source


# ===========================================================================
# 1. check_not_locked_for_quest
# ===========================================================================

class TestQuestLock:
    async def test_free_character_never_resolves_the_source(self, subtree):
        source = AsyncMock(return_value=TOWN)
        assert await main.check_not_locked_for_quest(_session(), CID, source) is False
        source.assert_not_awaited()
        subtree.assert_not_awaited()

    @pytest.mark.parametrize("loc", [CELL, CANTEEN, CHAPEL])
    async def test_country_prisoner_inside_the_prison(self, subtree, loc):
        assert await main.check_not_locked_for_quest(_session(jailed=SOON), CID, _at(loc)) is True
        assert subtree.await_args.args[1] == 500

    async def test_country_prisoner_outside_is_409(self, subtree):
        with pytest.raises(HTTPException) as exc:
            await main.check_not_locked_for_quest(_session(jailed=SOON), CID, _at(TOWN))
        assert exc.value.status_code == 409 and exc.value.detail.startswith("Персонаж в тюрьме")

    async def test_no_source_place_is_409(self, subtree):
        with pytest.raises(HTTPException) as exc:
            await main.check_not_locked_for_quest(_session(jailed=SOON), CID, _at(None))
        assert exc.value.status_code == 409

    async def test_station_prisoner_only_where_he_sits(self, subtree):
        s = _session(jailed=SOON, location=TOWN + 1, district=None)
        assert await main.check_not_locked_for_quest(s, CID, _at(TOWN + 1)) is True
        with pytest.raises(HTTPException):
            await main.check_not_locked_for_quest(s, CID, _at(CELL))
        subtree.assert_not_awaited()

    async def test_guard_encounter_still_blocks(self, subtree):
        with pytest.raises(HTTPException) as exc:
            await main.check_not_locked_for_quest(_session(encounter=4), CID, _at(CELL))
        assert exc.value.detail.startswith("Персонаж остановлен стражей")

    async def test_served_term_is_free(self, subtree):
        past = datetime.utcnow() - timedelta(minutes=1)
        source = AsyncMock(return_value=TOWN)
        assert await main.check_not_locked_for_quest(_session(jailed=past), CID, source) is False
        source.assert_not_awaited()


# ===========================================================================
# 2. where a quest is offered / handed in
# ===========================================================================

def _quest(source="board", board_id=BOARD_ID, npc_id=None):
    return SimpleNamespace(id=QUEST_ID, source_type=source, board_id=board_id, npc_id=npc_id,
                           turn_in_mode="journal", turn_in_npc_id=None, is_active=True)


class TestQuestPlaces:
    async def test_board_quest_origin_is_the_board_location(self):
        with patch("crud.get_board", AsyncMock(return_value=SimpleNamespace(location_id=CANTEEN))):
            assert await main._quest_origin_location(AsyncMock(), _quest()) == CANTEEN

    async def test_npc_quest_origin_is_the_giver_location(self):
        npc_loc = AsyncMock(return_value=CHAPEL)
        with patch("crud.get_npc_location", npc_loc):
            assert await main._quest_origin_location(AsyncMock(), _quest("npc", None, NPC_INSIDE)) == CHAPEL
        assert npc_loc.await_args.args[1] == NPC_INSIDE

    @pytest.mark.parametrize("source", ["item", "place", "personal"])
    async def test_other_sources_have_no_origin(self, source):
        assert await main._quest_origin_location(AsyncMock(), _quest(source, None, NPC_INSIDE)) is None

    async def test_missing_board_has_no_origin(self):
        with patch("crud.get_board", AsyncMock(return_value=None)):
            assert await main._quest_origin_location(AsyncMock(), _quest()) is None

    async def test_npc_turn_in_place(self):
        turn_in = {"mode": schemas.QUEST_TURN_IN_NPC, "location_id": TOWN}
        with patch("crud.resolve_turn_in", AsyncMock(return_value=turn_in)), \
                patch("crud.get_board", AsyncMock(return_value=SimpleNamespace(location_id=CANTEEN))):
            assert await main._quest_turn_in_location(AsyncMock(), _quest()) == TOWN

    async def test_journal_turn_in_falls_back_to_the_origin(self):
        turn_in = {"mode": schemas.QUEST_TURN_IN_JOURNAL, "location_id": None}
        with patch("crud.resolve_turn_in", AsyncMock(return_value=turn_in)), \
                patch("crud.get_board", AsyncMock(return_value=SimpleNamespace(location_id=CANTEEN))):
            assert await main._quest_turn_in_location(AsyncMock(), _quest()) == CANTEEN


# ===========================================================================
# 3. endpoints
# ===========================================================================

def _client(session):
    async def override():
        yield session

    main.app.dependency_overrides[get_db] = override
    main.app.dependency_overrides[get_current_user_via_http] = lambda: PLAYER
    return TestClient(main.app)


@pytest.fixture(autouse=True)
def _clean():
    main.app.dependency_overrides.clear()
    yield
    main.app.dependency_overrides.clear()


ACCEPTED = {"detail": "Квест принят", "character_quest_id": 9, "party": None}


def _accept(session, board_location):
    accept = AsyncMock(return_value=ACCEPTED)
    with patch("main.verify_character_ownership", new_callable=AsyncMock), \
            patch("crud.get_quest_by_id", AsyncMock(return_value=_quest())), \
            patch("crud.get_board", AsyncMock(return_value=SimpleNamespace(location_id=board_location))), \
            patch("crud.quest_source", AsyncMock(return_value="board")), \
            patch("main._require_source_take", new_callable=AsyncMock), \
            patch("main._require_in_pool", new_callable=AsyncMock), \
            patch("main._accept_and_notify", accept):
        r = _client(session).post(f"/locations/quests/{QUEST_ID}/accept",
                                  json={"character_id": CID, "board_id": BOARD_ID})
    return r, accept


class TestAcceptEndpoint:
    def test_prisoner_takes_a_quest_from_the_prison_board(self, subtree):
        r, accept = _accept(_session(jailed=SOON), CANTEEN)
        assert r.status_code == 200, r.text
        accept.assert_awaited_once()

    def test_prisoner_cannot_take_a_quest_outside(self, subtree):
        r, accept = _accept(_session(jailed=SOON), TOWN)
        assert r.status_code == 409 and r.json()["detail"].startswith("Персонаж в тюрьме")
        accept.assert_not_awaited()

    def test_free_player_is_unaffected(self, subtree):
        r, accept = _accept(_session(), TOWN)
        assert r.status_code == 200, r.text
        accept.assert_awaited_once()
        subtree.assert_not_awaited()


def _complete(session, turn_in_location):
    turn_in = {"mode": schemas.QUEST_TURN_IN_NPC, "location_id": turn_in_location, "npc_id": NPC_INSIDE}
    # past the lock the handler asks whether the quest is completable -> None -> 404 «Активный квест не найден»
    completable = AsyncMock(return_value=None)
    with patch("main.verify_character_ownership", new_callable=AsyncMock), \
            patch("crud.get_quest_by_id", AsyncMock(return_value=_quest())), \
            patch("crud.resolve_turn_in", AsyncMock(return_value=turn_in)), \
            patch("main._refresh_quests", AsyncMock(return_value=[])), \
            patch("crud.check_quest_completable", completable), \
            patch("crud.latest_quest_failure", AsyncMock(return_value=None)):
        r = _client(session).post(f"/locations/quests/{QUEST_ID}/complete",
                                  json={"character_id": CID, "npc_id": NPC_INSIDE})
    return r, completable


class TestCompleteEndpoint:
    def test_prisoner_hands_in_inside_the_prison(self, subtree):
        r, completable = _complete(_session(jailed=SOON), CHAPEL)
        assert r.status_code == 404 and r.json()["detail"] == "Активный квест не найден"
        completable.assert_awaited_once()

    def test_prisoner_cannot_hand_in_outside(self, subtree):
        r, completable = _complete(_session(jailed=SOON), TOWN)
        assert r.status_code == 409 and r.json()["detail"].startswith("Персонаж в тюрьме")
        completable.assert_not_awaited()

    def test_free_player_is_unaffected(self, subtree):
        r, completable = _complete(_session(), TOWN)
        assert r.status_code == 404
        completable.assert_awaited_once()


def _action(session, npc_location, action_type, data):
    node = SimpleNamespace(action_type=action_type, action_data=data, claim_key="k")
    give = AsyncMock(return_value={"message": "Квест принят", "quest_id": QUEST_ID})
    teleport = AsyncMock(return_value={"message": "Вы прибыли на место", "location_id": TOWN})
    with patch("main.verify_character_ownership", new_callable=AsyncMock), \
            patch("crud.get_npc_location", AsyncMock(return_value=npc_location)), \
            patch("crud.get_dialogue_node", AsyncMock(return_value=node)), \
            patch("quest_choices.reachable_node", AsyncMock(return_value=(True, None))), \
            patch("main._require_npc_gate", new_callable=AsyncMock), \
            patch("main.check_not_in_battle", new_callable=AsyncMock), \
            patch("main._action_give_quest", give), \
            patch("main._action_teleport", teleport):
        r = _client(session).post(f"/locations/npcs/{NPC_INSIDE}/dialogue/5/action", json={"character_id": CID})
    return r, give, teleport


class TestDialogueAction:
    def test_prisoner_takes_a_quest_from_an_npc_inside(self, subtree):
        r, give, _ = _action(_session(jailed=SOON), CHAPEL, "give_quest", {"quest_id": QUEST_ID})
        assert r.status_code == 200, r.text
        give.assert_awaited_once()

    def test_prisoner_cannot_teleport_even_inside(self, subtree):
        r, _, teleport = _action(_session(jailed=SOON), CHAPEL, "teleport", {"location_id": TOWN})
        assert r.status_code == 409 and r.json()["detail"].startswith("Персонаж в тюрьме")
        teleport.assert_not_awaited()

    def test_prisoner_cannot_take_from_an_npc_outside(self, subtree):
        r, give, _ = _action(_session(jailed=SOON), TOWN, "give_quest", {"quest_id": QUEST_ID})
        assert r.status_code == 409
        give.assert_not_awaited()


def _deliver(session, npc_location):
    with patch("main.verify_character_ownership", new_callable=AsyncMock), \
            patch("crud.get_npc_location", AsyncMock(return_value=npc_location)), \
            patch("main._require_npc_gate", new_callable=AsyncMock), \
            patch("main.check_not_in_battle", new_callable=AsyncMock), \
            patch("main._refresh_quests", AsyncMock(return_value=[])), \
            patch("crud.get_delivery", AsyncMock(return_value=None)):
        return _client(session).post(f"/locations/npcs/{NPC_INSIDE}/deliver",
                                     json={"character_id": CID, "progress_id": 3})


class TestDeliver:
    def test_inside_passes_the_lock(self, subtree):
        r = _deliver(_session(jailed=SOON), CANTEEN)
        assert r.status_code == 404 and "доставку" in r.json()["detail"]

    def test_outside_is_409(self, subtree):
        r = _deliver(_session(jailed=SOON), TOWN)
        assert r.status_code == 409
