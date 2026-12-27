"""FEAT-219 QA task #9 — NPC turn-in (§3.2), reward choice (§3.3) and the completed-quests history (§3.5).

Real route functions (`main.complete_quest`, `main.get_npc_turn_ins`, `main.get_completed_quests`) on a real
aiosqlite session with the real ledger; only inventory-service and the after-commit side calls are patched
(see quest219_sqlite.turn_in). The concurrent turn-in runs two independent sessions on the same database file.
"""

import asyncio
import json
import os
import sys
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, LOC_A, LOC_B, NPC, NPC_B, NPC_DEAD, NPC_UNPLACED, OTHER_CHAR, OTHER_USER, RING, START_XP, SWORD,
    USER, Network, bag, completed, db, event_loop, gold, option, quest, scalar, status, turn_in, user, xp,
)

WRONG_PLACE_B = "Сдать задание можно только у НПС «Хранитель тропы» (Перекрёсток)"
NO_GATE = "Нужен пост-намерение «Диалог с НПС» с этим персонажем"


async def _ops(db):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT op_type, idempotency_key FROM econ_operations ORDER BY id"))).fetchall()]


async def _snapshot(db, cq_id):
    raw = await scalar(db, "SELECT reward_snapshot FROM character_quests WHERE id = :i", i=cq_id)
    return json.loads(raw) if isinstance(raw, str) else raw


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


# ═══════════════════════════════════════════════════════════════════════════════════ turn-in place

class TestTurnInPlace:

    async def test_journal_mode_ignores_npc_id(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], reward_currency=10)
        result = await turn_in(db, 1, npc_id=NPC_B)
        assert result["success"] is True and await status(db, 1) == "completed"

    @pytest.mark.parametrize("npc_id", [None, NPC, 999])
    async def test_npc_mode_elsewhere_is_409_and_changes_nothing(self, db, npc_id):
        await quest(db, 1, [(11, "custom", None, 1)], reward_currency=10, reward_exp=10,
                    turn_in_mode="npc", turn_in_npc_id=NPC_B)
        assert await _refused(turn_in(db, 1, npc_id=npc_id)) == (409, WRONG_PLACE_B)
        assert await status(db, 1) == "active"
        assert (await gold(db), await xp(db), await _ops(db)) == (0, START_XP, [])

    async def test_npc_mode_without_the_dialogue_gate_is_403(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=NPC_B)
        assert await _refused(turn_in(db, 1, npc_id=NPC_B, gate=False)) == (403, NO_GATE)
        assert await status(db, 1) == "active"

    async def test_npc_mode_with_the_gate_completes_and_checks_the_right_place(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], reward_currency=10, turn_in_mode="npc",
                    turn_in_npc_id=NPC_B)
        gate = AsyncMock(return_value=True)
        await turn_in(db, 1, npc_id=NPC_B, gate=gate)
        assert await status(db, 1) == "completed"
        args = gate.await_args.args
        assert args[1:] == (CHAR, LOC_B, "npc_dialogue", NPC_B)

    async def test_npc_mode_defaults_to_the_quest_giver(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc")
        assert await _refused(turn_in(db, 1, npc_id=NPC_B)) == (
            409, "Сдать задание можно только у НПС «Наставник» (Застава)")
        assert (await turn_in(db, 1, npc_id=NPC))["success"] is True

    async def test_npc_reputation_tier_gate_is_403(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=NPC_B)
        with patch.object(main.reputation_read, "npc_gate_failure",
                          AsyncMock(return_value="Нужна репутация: Свой человек")):
            assert await _refused(turn_in(db, 1, npc_id=NPC_B)) == (403, "Нужна репутация: Свой человек")
        assert await status(db, 1) == "active"

    @pytest.mark.parametrize("npc_id, setup", [
        (NPC_DEAD, None),                                                       # dead
        (NPC_UNPLACED, None),                                                   # not in a location
        (777, None),                                                            # row deleted
        (OTHER_CHAR, None),                                                     # a player, not an NPC
        (NPC_B, "DELETE FROM characters WHERE id = 10"),                        # deleted after saving
    ])
    async def test_unavailable_npc_falls_back_to_the_journal(self, db, npc_id, setup):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=npc_id)
        if setup:
            await db.execute(text(setup))
            await db.commit()
        assert (await turn_in(db, 1))["success"] is True
        assert await status(db, 1) == "completed"

    async def test_journal_fields_show_where_to_turn_in(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=NPC_B)
        await quest(db, 2, [(21, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=NPC_DEAD)
        journal = {q["quest_id"]: q for q in await crud.get_active_quests(db, CHAR)}
        assert {k: journal[1][k] for k in ("turn_in_mode", "turn_in_npc_id", "turn_in_npc_name",
                                           "turn_in_location_id", "turn_in_location_name",
                                           "can_turn_in_from_journal")} == {
            "turn_in_mode": "npc", "turn_in_npc_id": NPC_B, "turn_in_npc_name": "Хранитель тропы",
            "turn_in_location_id": LOC_B, "turn_in_location_name": "Перекрёсток",
            "can_turn_in_from_journal": False}
        assert (journal[2]["turn_in_mode"], journal[2]["can_turn_in_from_journal"]) == ("journal", True)


class TestChecksBeforeTheTake:
    """A refused turn-in must not take the collected items (and must not leave the take marker)."""

    async def _seed(self, db, **cols):
        await quest(db, 1, [(11, "collect", HERB, 3, False)], **cols)
        await bag(db, HERB, 5)

    async def _assert_untouched(self, db, net):
        assert net.takes() == []
        assert await scalar(db, "SELECT COUNT(*) FROM quest_event_receipts") == 0
        assert await status(db, 1) == "active"

    async def test_wrong_place(self, db):
        await self._seed(db, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        net = Network()
        assert (await _refused(turn_in(db, 1, net=net)))[0] == 409
        await self._assert_untouched(db, net)

    async def test_missing_gate(self, db):
        await self._seed(db, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        net = Network()
        assert (await _refused(turn_in(db, 1, npc_id=NPC_B, net=net, gate=False)))[0] == 403
        await self._assert_untouched(db, net)

    async def test_missing_choice(self, db):
        await self._seed(db)
        await option(db, 7, 1, currency=10)
        await option(db, 8, 1, exp=10)
        net = Network()
        assert await _refused(turn_in(db, 1, net=net)) == (400, "Выберите награду")
        await self._assert_untouched(db, net)

    async def test_a_valid_turn_in_does_take(self, db):
        await self._seed(db, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        net = Network()
        await turn_in(db, 1, npc_id=NPC_B, net=net)
        assert len(net.takes()) == 1
        assert await status(db, 1) == "completed"


# ═════════════════════════════════════════════════════════════════════════════════════ turn-in offers

class TestTurnInOffers:

    async def test_ready_and_missing(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=NPC_B,
                    reward_currency=50, reward_items=[{"item_id": SWORD, "quantity": 1}])
        await quest(db, 2, [(21, "craft_item", None, 3, False), (22, "custom", None, 1)],
                    turn_in_mode="npc", turn_in_npc_id=NPC_B)
        await quest(db, 3, [(31, "collect", HERB, 4)], turn_in_mode="npc", turn_in_npc_id=NPC_B)
        await quest(db, 4, [(41, "custom", None, 1)])                                   # journal
        await quest(db, 5, [(51, "custom", None, 1)], turn_in_mode="npc")               # at NPC (giver)
        await option(db, 7, 1, title="А", currency=1)
        await option(db, 8, 1, title="Б", exp=1, sort=1)
        await bag(db, HERB, 1)
        offers = {o["quest_id"]: o for o in await crud.get_npc_turn_in_offers(db, CHAR, NPC_B)}
        assert set(offers) == {1, 2, 3}
        assert (offers[1]["ready"], offers[1]["missing"], offers[1]["character_quest_id"]) == (True, [], 1)
        assert offers[1]["reward_items"] == [{"item_id": SWORD, "quantity": 1, "item_name": "Меч",
                                              "item_image": None}]
        assert [o["title"] for o in offers[1]["reward_options"]] == ["А", "Б"]
        assert (offers[2]["ready"], offers[2]["missing"]) == (False, ["Цель 21: 0/3"])
        assert (offers[3]["ready"], offers[3]["missing"]) == (False, ["Цель 31: 1/4"])

    async def test_dead_npc_has_no_offers(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=NPC_DEAD)
        assert await crud.get_npc_turn_in_offers(db, CHAR, NPC_DEAD) == []

    async def test_route_is_private(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=NPC_B)
        mine = await main.get_npc_turn_ins(NPC_B, character_id=CHAR, session=db, current_user=user())
        assert [o["quest_id"] for o in mine] == [1]
        for who in (None, user(OTHER_USER)):
            assert (await _refused(main.get_npc_turn_ins(NPC_B, character_id=CHAR, session=db,
                                                         current_user=who)))[0] == 403
        assert (await _refused(main.get_npc_turn_ins(NPC_B, character_id=4242, session=db,
                                                     current_user=user())))[0] == 404


# ══════════════════════════════════════════════════════════════════════════════════════ reward choice

async def _quest_with_options(db, qid=1, **cols):
    base = dict(reward_currency=50, reward_exp=100, reward_items=[{"item_id": SWORD, "quantity": 1}])
    base.update(cols)
    await quest(db, qid, [(qid * 10 + 1, "custom", None, 1)], **base)
    await option(db, qid * 10 + 7, qid, title="Кошель марок", currency=120)
    await option(db, qid * 10 + 8, qid, title="Опыт странствий", exp=200, sort=1)
    await option(db, qid * 10 + 9, qid, title="Снаряжение", items=[{"item_id": RING, "quantity": 2}], sort=2)


class TestRewardChoice:

    async def test_missing_choice_is_400(self, db):
        await _quest_with_options(db)
        assert await _refused(turn_in(db, 1)) == (400, "Выберите награду")
        assert await status(db, 1) == "active"

    async def test_foreign_or_stale_option_is_400(self, db):
        await _quest_with_options(db, 1)
        await _quest_with_options(db, 2)
        for stale in (27, 9999):          # an option of quest 2, a deleted option
            assert await _refused(turn_in(db, 1, option_id=stale)) == (
                400, "Варианты награды изменились — выберите снова")
        assert await status(db, 1) == "active" and await _ops(db) == []

    async def test_gold_option_one_ledger_posting_with_the_total(self, db):
        await _quest_with_options(db)
        result = await turn_in(db, 1, option_id=17)
        assert result["reward_currency"] == 170 and result["new_balance"] == 170
        assert await gold(db) == 170
        assert await _ops(db) == [("quest_reward", "quest_reward:cq:1")]
        assert result["chosen_option"]["id"] == 17 and result["chosen_option"]["title"] == "Кошель марок"
        assert await scalar(db, "SELECT reward_option_id FROM character_quests WHERE id = 1") == 17
        assert await _snapshot(db, 1) == {"currency": 170, "exp": 100,
                                          "items": [{"item_id": SWORD, "quantity": 1}],
                                          "option": {"id": 17, "title": "Кошель марок"}}

    async def test_xp_option_sum_gets_the_book_multiplier_once(self, db):
        await _quest_with_options(db)
        result = await turn_in(db, 1, option_id=18, net=Network(multiplier=1.5))
        assert result["reward_exp"] == 450                       # (100 + 200) * 1.5
        assert await xp(db) == START_XP + 450
        assert (await _snapshot(db, 1))["exp"] == 450
        assert await gold(db) == 50

    async def test_item_option_merged_into_grants(self, db):
        await _quest_with_options(db)
        net = Network()
        result = await turn_in(db, 1, option_id=19, net=net)
        assert sorted((a["item_id"], a["quantity"]) for a in net.adds()) == [(SWORD, 1), (RING, 2)]
        grants = (await db.execute(text("SELECT item_id, quantity, status FROM quest_reward_grants "
                                        "ORDER BY item_id"))).fetchall()
        assert [tuple(g) for g in grants] == [(SWORD, 1, "granted"), (RING, 2, "granted")]
        assert [(i["item_id"], i["item_name"]) for i in result["reward_items"]] == [(SWORD, "Меч"), (RING, "Кольцо")]
        assert (await _snapshot(db, 1))["items"] == [{"item_id": SWORD, "quantity": 1},
                                                     {"item_id": RING, "quantity": 2}]

    async def test_failed_option_item_stays_pending_and_is_never_doubled(self, db):
        await _quest_with_options(db)
        result = await turn_in(db, 1, option_id=19, net=Network(add_status=503))
        assert {g["item_id"] for g in result["pending_rewards"]} == {SWORD, RING}
        assert await scalar(db, "SELECT COUNT(*) FROM quest_reward_grants") == 2
        assert (await _refused(turn_in(db, 1, option_id=19)))[0] == 404
        assert await scalar(db, "SELECT COUNT(*) FROM quest_reward_grants") == 2

    async def test_quest_without_options_ignores_a_choice_and_still_snapshots(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], reward_currency=30)
        result = await turn_in(db, 1, option_id=12345)
        assert result["chosen_option"] is None
        assert await scalar(db, "SELECT reward_option_id FROM character_quests WHERE id = 1") is None
        assert await _snapshot(db, 1) == {"currency": 30, "exp": 0, "items": [], "option": None}

    async def test_repeat_turn_in_is_404_and_pays_nothing(self, db):
        await _quest_with_options(db)
        await turn_in(db, 1, option_id=17)
        assert (await _refused(turn_in(db, 1, option_id=18)))[0] == 404
        assert (await gold(db), await xp(db)) == (170, START_XP + 100)
        assert await _ops(db) == [("quest_reward", "quest_reward:cq:1")]
        assert await scalar(db, "SELECT reward_option_id FROM character_quests WHERE id = 1") == 17


class TestConcurrentChoice:
    """Two tabs pick two different options at the same time: one wins, the other gets 404 and nothing."""

    async def test_two_sessions_two_options_one_payout(self, db):
        await _quest_with_options(db)
        other = db.info["sessionmaker"]()
        second_result = {}

        real_multiplier = crud.get_character_xp_multiplier

        async def _interleave(character_id, source):
            # request A is past every check (and its choice) — request B runs to the end on its own session
            if "started" not in second_result:
                second_result["started"] = True
                second_result["value"] = await turn_in(other, 1, option_id=17)
            return await real_multiplier(character_id, source)

        try:
            with patch.object(crud, "get_character_xp_multiplier", _interleave):
                code, detail = await _refused(turn_in(db, 1, option_id=18))
        finally:
            await other.close()
        assert (code, detail) == (404, "Активный квест не найден")
        assert second_result["value"]["chosen_option"]["id"] == 17
        await db.rollback()
        assert await gold(db) == 170
        assert await xp(db) == START_XP + 100, "the losing XP option must not be paid"
        assert await _ops(db) == [("quest_reward", "quest_reward:cq:1")]
        assert await scalar(db, "SELECT reward_option_id FROM character_quests WHERE id = 1") == 17
        assert await scalar(db, "SELECT COUNT(*) FROM quest_reward_grants") == 1   # base sword only


# ═════════════════════════════════════════════════════════════════════════════════════════ history

class TestHistory:

    async def _seed(self, db):
        await quest(db, 1, active=False, title="Первый", reward_currency=7,
                    reward_items=[{"item_id": HERB, "quantity": 2}], quest_type="repeatable")
        await quest(db, 2, active=False, title="Второй")
        await completed(db, 50, 1, completed_at="2026-12-01 10:00:00")                     # legacy (no snapshot)
        await completed(db, 51, 2, completed_at="2026-12-03 10:00:00", snapshot=json.dumps(
            {"currency": 120, "exp": 0, "items": [{"item_id": RING, "quantity": 1}],
             "option": {"id": 7, "title": "Кошель марок"}}, ensure_ascii=False))
        await completed(db, 52, 1, completed_at="2026-12-02 10:00:00")                     # repeatable again
        await completed(db, 53, 2, completed_at="2026-12-03 10:00:00")                     # same time, higher id
        await completed(db, 60, 2, char=OTHER_CHAR)                                         # someone else
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                              "VALUES (61, :c, 2, 'active')"), {"c": CHAR})
        await db.commit()

    async def test_paging_and_order(self, db):
        await self._seed(db)
        page1 = await crud.get_completed_quests(db, CHAR, 1, 3)
        assert (page1["total"], page1["page"], page1["page_size"]) == (4, 1, 3)
        assert [i["id"] for i in page1["items"]] == [53, 51, 52]
        page2 = await crud.get_completed_quests(db, CHAR, 2, 3)
        assert [i["id"] for i in page2["items"]] == [50]
        assert (await crud.get_completed_quests(db, CHAR, 3, 3))["items"] == []

    async def test_snapshot_and_legacy_rewards(self, db):
        await self._seed(db)
        items = {i["id"]: i for i in (await crud.get_completed_quests(db, CHAR))["items"]}
        assert items[51]["rewards"] == {"currency": 120, "exp": 0, "shadow": 0, "titles": [], "wanted": None, "option": {"id": 7, "title": "Кошель марок"},
                                        "items": [{"item_id": RING, "quantity": 1, "item_name": "Кольцо",
                                                   "item_image": "ring.png"}]}
        assert items[50]["rewards"] == {"currency": 7, "exp": 0, "shadow": 0, "titles": [], "wanted": None, "option": None,
                                        "items": [{"item_id": HERB, "quantity": 2, "item_name": "Трава",
                                                   "item_image": "herb.png"}]}
        assert (items[50]["title"], items[50]["npc_name"], items[50]["quest_type"]) == \
            ("Первый", "Наставник", "repeatable")

    async def test_real_turn_in_lands_in_the_history(self, db):
        await _quest_with_options(db)
        await turn_in(db, 1, option_id=17)
        page = await crud.get_completed_quests(db, CHAR)
        assert page["total"] == 1
        assert page["items"][0]["rewards"]["currency"] == 170
        assert page["items"][0]["rewards"]["option"] == {"id": 17, "title": "Кошель марок"}

    async def test_route_is_private(self, db):
        await self._seed(db)
        own = await main.get_completed_quests(CHAR, page=1, page_size=20, session=db, current_user=user())
        assert own["total"] == 4
        staff = user(99, role="admin", permissions=["characters:read"])
        assert (await main.get_completed_quests(CHAR, page=1, page_size=20, session=db,
                                                current_user=staff))["total"] == 4
        for who in (None, user(OTHER_USER), user(99, role="moderator")):
            assert (await _refused(main.get_completed_quests(CHAR, page=1, page_size=20, session=db,
                                                             current_user=who)))[0] == 403


class TestHistoryBounds:

    @pytest.mark.parametrize("query", ["page=0", "page=-1", "page_size=0", "page_size=51", "page=abc"])
    def test_out_of_range_is_422(self, client, query):
        assert client.get(f"/locations/quests/completed?character_id={CHAR}&{query}").status_code == 422

    def test_character_id_is_required(self, client):
        assert client.get("/locations/quests/completed").status_code == 422


# ════════════════════════════════════════════════════════════════════════════════ notifications + security

class TestTurnInSideEffects:

    async def test_unlock_notification_after_a_successful_turn_in_only(self, db):
        await quest(db, 1, [(11, "custom", None, 1)], turn_in_mode="npc", turn_in_npc_id=NPC_B)
        unlocks = AsyncMock()
        with patch.object(main.quest_notify, "notify_unlocks", unlocks):
            await _refused(turn_in(db, 1))                       # wrong place
            unlocks.assert_not_awaited()
            await turn_in(db, 1, npc_id=NPC_B)
        unlocks.assert_awaited_once_with(CHAR, 1)

    async def test_cumulative_gold_is_the_total(self, db):
        await _quest_with_options(db)
        stats = AsyncMock()
        with patch.object(main, "_track_cumulative_stats", stats):
            net = Network()
            # turn_in() patches _track_cumulative_stats itself — run the route with our mock kept in place
            from quest219_sqlite import route_patches
            patches = [p for p in route_patches(net) if p.attribute != "_track_cumulative_stats"]
            for p in patches:
                p.start()
            try:
                await main.complete_quest(
                    quest_id=1, body=schemas.QuestCompleteRequest(character_id=CHAR, reward_option_id=17),
                    request=None, session=db, current_user=user())
            finally:
                for p in reversed(patches):
                    p.stop()
        stats.assert_awaited_once_with(CHAR, {"quests_completed": 1, "total_gold_earned": 170})


class TestSecurity:

    async def test_foreign_character_turn_in_is_403_and_changes_nothing(self, db):
        await _quest_with_options(db)
        assert (await _refused(turn_in(db, 1, option_id=17, uid=OTHER_USER)))[0] == 403
        assert await status(db, 1) == "active" and await gold(db) == 0

    async def test_turn_in_of_an_unknown_character_is_404(self, db):
        assert (await _refused(turn_in(db, 1, char=4242)))[0] == 404

    async def test_foreign_accept_is_403(self, db):
        await quest(db, 1, active=False)
        with pytest.raises(HTTPException) as exc:
            await main.accept_quest(1, schemas.QuestAcceptRequest(character_id=CHAR), session=db,
                                    current_user=user(OTHER_USER))
        assert exc.value.status_code == 403
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0

    def test_complete_without_a_token_is_401(self, client):
        assert client.post("/locations/quests/1/complete",
                           json={"character_id": CHAR, "npc_id": NPC_B, "reward_option_id": 17}).status_code == 401

    def test_injection_like_option_id_is_422_not_500(self, client):
        from unittest.mock import MagicMock
        with patch("auth_http.requests.get", MagicMock(return_value=MagicMock(
                status_code=200, json=MagicMock(return_value={"id": USER, "username": "u", "role": "user"})))):
            resp = client.post("/locations/quests/1/complete", headers={"Authorization": "Bearer t"},
                               json={"character_id": CHAR, "reward_option_id": "7; DROP TABLE quests"})
        assert resp.status_code == 422
