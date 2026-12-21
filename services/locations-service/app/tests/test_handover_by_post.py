"""FEAT-259 QA — the items of a `deliver` objective are handed over by a post («Передать»).

The real publishing routes, crud, quest engine and the shared core run; inventory-service is played by `Bag`: it takes
from `character_inventory` all-or-nothing, exactly once per operation key, and can fail before or after the take."""

import os
import re
import sys
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import activity_lock  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import quest_choices  # noqa: E402
import quest_handover  # noqa: E402
import schemas  # noqa: E402
from feat257_helpers import (  # noqa: E402
    SELL, Net, at_fork, build, choice_body, count, execute, fork_tree, open_gate, patches, publish, talk_gate,
)
from quest219_sqlite import (  # noqa: E402,F401  (event_loop is a fixture)
    CHAR, HERB, LOC_A, LOC_B, NPC, NPC_B, OTHER_CHAR, OTHER_USER, SWORD, USER, bag, event_loop, scalar, user,
)
from stage220_helpers import accept, create_quest, current, obj, stage, staged_ids  # noqa: E402

ROUTES = ("create", "move")
NPC_C = 40
SHORT = "Не хватает предметов: "


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine, Session = await build(tmp_path / "handover.db")
    async with Session() as s:
        s.info["sessionmaker"] = Session
        await s.execute(text("INSERT INTO characters (id, name, is_npc, npc_status, current_location_id) "
                             "VALUES (:i, 'Марта', 1, 'alive', :l)"), {"i": NPC_C, "l": LOC_A})
        await s.commit()
        yield s
    await engine.dispose()


class Bag(Net):
    """`fail` = None | 'before' (a timeout, nothing taken) | 'after' (taken, the answer is lost) | an HTTP status."""

    def __init__(self, db, fail=None, on_take=None, **kw):
        super().__init__(**kw)
        self.db, self.fail, self.on_take, self.takes, self.timeouts = db, fail, on_take, [], []
        self.receipts = db.info.setdefault("receipts", set())  # inventory-service keeps them between requests

    def client(self, *a, **kw):
        c = super().client()
        plain = c.post

        async def _post(url, **req):
            if not url.endswith("/items/take"):
                return await plain(url, **req)
            self.timeouts.append(kw.get("timeout"))
            return await self._take(int(re.search(r"/characters/(\d+)/", url).group(1)), req["json"])
        c.post = _post
        return c

    async def _take(self, char, body):
        self.takes.append(body["operation_key"])
        if self.on_take is not None:
            await self.on_take()
        if self.fail == "before":
            raise httpx.ReadTimeout("slow")
        if isinstance(self.fail, int):
            return MagicMock(status_code=self.fail, json=MagicMock(return_value={}))
        if body["operation_key"] in self.receipts:
            return MagicMock(status_code=200, json=MagicMock(return_value={"replayed": True}))
        async with self.db.info["sessionmaker"]() as s:
            held_now = await crud.held_item_counts(s, char, [i["item_id"] for i in body["items"]])
            short = [{"item_id": i["item_id"], "held": held_now.get(i["item_id"], 0), "required": i["quantity"]}
                     for i in body["items"] if held_now.get(i["item_id"], 0) < i["quantity"]]
            if short:
                return MagicMock(status_code=409, json=MagicMock(return_value={"shortages": short}))
            for i in body["items"]:
                await s.execute(text("UPDATE character_inventory SET quantity = quantity - :q "
                                     "WHERE character_id = :c AND item_id = :i"),
                                {"q": i["quantity"], "c": char, "i": i["item_id"]})
            await s.commit()
        self.receipts.add(body["operation_key"])
        if self.fail == "after":
            raise httpx.ReadTimeout("the answer is lost")
        return MagicMock(status_code=200, json=MagicMock(return_value={"replayed": False}))


def deliver(item=HERB, n=2, to=NPC, **kw):
    return obj("deliver", kw.pop("stage_index", None), target=item, count=n, target_npc_id=to,
               description=kw.pop("description", "Отнести"), **kw)


async def taken(db, *objectives, stages=None, title="Посылка", char=CHAR, **kw):
    """An accepted quest -> namespace(qid, cq, pids in objective order)."""
    qid = await create_quest(db, stages, list(objectives) or [deliver()], title=title, **kw)
    cq = await accept(db, qid, char)
    pids = [int(r[0]) for r in (await db.execute(text(
        "SELECT id FROM character_quest_progress WHERE character_quest_id = :c ORDER BY objective_id"), {"c": cq}))]
    await db.commit()
    return SimpleNamespace(qid=qid, cq=cq, pids=pids, pid=pids[0])


async def held(db, item=HERB, char=CHAR):
    await db.rollback()
    return (await crud.held_item_counts(db, char, [item])).get(item, 0)


async def done(db, pid):
    await db.rollback()
    return bool(await scalar(db, "SELECT is_completed FROM character_quest_progress WHERE id = :p", p=pid))


async def marker(db):
    await db.rollback()
    return await count(db, "quest_event_receipts", "source_key LIKE 'quest_deliver:%'")


async def options(db, char=CHAR, loc=LOC_A, who=None, post_id=None):
    return schemas.PostQuestOptionsResponse(**await main.post_quest_options(
        loc, char, post_id, session=db, current_user=who or user(USER))).dict()["deliveries"]


async def button(db, pid, net, *, npc=NPC, char=CHAR, uid=USER):
    with ExitStack() as stack:
        patches(stack, db, net)
        return await main.deliver_to_npc(npc, schemas.DeliverRequest(character_id=char, progress_id=pid),
                                         session=db, current_user=user(uid))


async def refused(db, pids, *, status, detail=None, net=None, posts=0, **kw):
    """A refusal before the post: nothing saved, nothing spent."""
    net = net or Bag(db)
    kw.setdefault("gates", [talk_gate()])
    with pytest.raises(HTTPException) as exc:
        await publish(db, deliver=pids, net=net, **kw)
    assert exc.value.status_code == status, exc.value.detail
    if detail is not None:
        assert exc.value.detail == detail
    await db.rollback()
    assert await count(db, "posts") == posts and net.takes == [] and not net.urls("consume_stamina")
    return exc.value.detail


class TestPublish:

    @pytest.mark.parametrize("route", ROUTES)
    async def test_post_take_complete_then_ai(self, db, route):
        w = await taken(db)
        await bag(db, HERB, 3)
        seen = []

        async def _on_take():
            async with db.info["sessionmaker"]() as s:
                seen.append(await count(s, "posts"))
        net = Bag(db, on_take=_on_take)
        data, ai, _n = await publish(db, route=route, deliver=[w.pid, w.pid], gates=[talk_gate()], net=net)
        [h] = data["hand_overs"]
        assert h == {"progress_id": w.pid, "npc_id": NPC, "npc_name": h["npc_name"], "quest_id": w.qid,
                     "quest_title": "Посылка", "item_name": "Трава", "quantity": 2, "status": "received",
                     "message": "Предмет передан"} and h["npc_name"]
        assert seen == [1] and len(net.takes) == 1  # the post is saved first; a repeated id is one hand-over
        assert net.timeouts == [quest_handover.TAKE_TIMEOUT_S]
        assert await held(db) == 1 and await done(db, w.pid)
        assert [x.as_dict() for x in ai[0]["handed"]] == [h]
        schemas.PostResponse(**data)

    @pytest.mark.parametrize("route", ROUTES)
    async def test_without_the_field_nothing_changes(self, db, route):
        w = await taken(db)
        await bag(db, HERB, 2)
        net = Bag(db)
        data, ai, _n = await publish(db, route=route, gates=[talk_gate()], net=net)
        assert not data.get("hand_overs") and "handed" not in ai[0] and net.takes == []
        assert not await done(db, w.pid)

    async def test_an_orm_post_has_no_hand_overs(self):
        fake = MagicMock(id=1, character_id=1, location_id=1, content="x", created_at=crud._utcnow(),
                         law_encounter=None, law_slipped=None)
        assert schemas.PostResponse.from_orm(fake).hand_overs == []

    async def test_two_npcs_one_fails(self, db):
        w = await taken(db, deliver(HERB, 1), deliver(SWORD, 1, to=NPC_C))
        await bag(db, HERB, 1)
        await bag(db, SWORD, 1)

        async def _lose_the_sword():
            async with db.info["sessionmaker"]() as s:
                await execute(s, "UPDATE character_inventory SET quantity = 0 WHERE item_id = :i", i=SWORD)
        net = Bag(db, on_take=_lose_the_sword)
        data, _ai, _n = await publish(db, deliver=w.pids, gates=[talk_gate(NPC, NPC_C)], net=net)
        assert [(h["npc_id"], h["status"]) for h in data["hand_overs"]] == [(NPC, "received"), (NPC_C, "failed")]
        assert data["hand_overs"][1]["message"].startswith(SHORT)
        assert await count(db, "posts") == 1 and await done(db, w.pids[0]) and not await done(db, w.pids[1])

    async def test_unreachable_inventory_stops_the_rest(self, db):
        w = await taken(db, deliver(HERB, 1), deliver(SWORD, 1))
        await bag(db, HERB, 1)
        await bag(db, SWORD, 1)
        net = Bag(db, fail="before")
        data, _ai, _n = await publish(db, deliver=w.pids, gates=[talk_gate()], net=net)
        assert [h["status"] for h in data["hand_overs"]] == ["failed", "failed"] and len(net.takes) == 1
        assert [h["message"] for h in data["hand_overs"]] == [quest_handover.MSG_UNCONFIRMED, quest_handover.MSG_FAILED]
        assert await count(db, "posts") == 1

    async def test_an_unexpected_error_is_a_result(self, db):
        w = await taken(db)
        await bag(db, HERB, 2)
        data, _ai, _n = await publish(db, deliver=[w.pid], gates=[talk_gate()], net=Bag(db), extra=[
            patch.object(crud, "complete_delivery", AsyncMock(side_effect=RuntimeError("secret detail")))])
        assert data["hand_overs"][0]["message"] == quest_handover.MSG_FAILED
        assert await count(db, "posts") == 1

    async def test_no_gate_created_means_no_take(self, db):
        w = await taken(db)
        await bag(db, HERB, 2)
        net = Bag(db)
        data, _ai, _n = await publish(db, deliver=[w.pid], gates=[talk_gate()], net=net, extra=[
            patch.object(crud, "create_action_gates", AsyncMock(side_effect=RuntimeError()))])
        assert data["hand_overs"][0]["status"] == "failed" and net.takes == [] and await held(db) == 2


class TestRefusals:

    @pytest.mark.parametrize("route", ROUTES)
    async def test_short(self, db, route):
        w = await taken(db)
        await bag(db, HERB, 1)
        assert await refused(db, [w.pid], status=400, route=route) == SHORT + "Трава (1 из 2)"

    async def test_one_item_for_two_objectives(self, db):
        w = await taken(db, deliver(HERB, 2), deliver(HERB, 2, to=NPC_C))
        await bag(db, HERB, 3)
        detail = await refused(db, w.pids, status=400, gates=[talk_gate(NPC, NPC_C)])
        assert detail == SHORT + "Трава (3 из 4)"
        data, _ai, _n = await publish(db, deliver=[w.pids[1]], gates=[talk_gate(NPC_C)], net=Bag(db))
        assert data["hand_overs"][0]["status"] == "received"

    @pytest.mark.parametrize("route", ROUTES)
    async def test_repeat_after_success(self, db, route):
        w = await taken(db, deliver(), obj("custom", None, description="Ещё"))
        await bag(db, HERB, 4)
        await publish(db, route=route, deliver=[w.pid], gates=[talk_gate()], net=Bag(db))
        await refused(db, [w.pid], status=409, detail="Предмет уже передан", posts=1, route=route)
        assert await held(db) == 2

    async def test_foreign_row_tells_nothing(self, db):
        w = await taken(db, char=OTHER_CHAR, title="Тайна")
        await bag(db, HERB, 2)
        await refused(db, [w.pid], status=409, detail=quest_handover.MSG_CHANGED)
        await refused(db, [987654], status=409, detail=quest_handover.MSG_CHANGED)
        await refused(db, [w.pid], status=403, uid=OTHER_USER)  # somebody else's character

    async def test_wrong_stage(self, db):
        w = await taken(db, obj("custom", 0), deliver(stage_index=1),
                        stages=[stage("А", next_index=1, sort_order=0), stage("Б", True, sort_order=1)])
        await bag(db, HERB, 2)
        await refused(db, [w.pids[1]], status=409, detail=quest_handover.MSG_CHANGED)
        assert await options(db) == []

    @pytest.mark.parametrize("change", [
        "UPDATE characters SET current_location_id = 2 WHERE id = 9",
        "UPDATE characters SET npc_status = 'dead' WHERE id = 9",
        "UPDATE characters SET unconscious_until = '2099-01-01 00:00:00' WHERE id = 9",
        "UPDATE character_quests SET status = 'failed'",
        "UPDATE character_quests SET deadline_at = '2020-01-01 00:00:00'",
    ])
    async def test_npc_gone_or_quest_over(self, db, change):
        w = await taken(db)
        await bag(db, HERB, 2)
        await execute(db, change)
        await refused(db, [w.pid], status=409, detail=quest_handover.MSG_CHANGED,
                      extra=[patch.object(main, "_refresh_quests", AsyncMock())])
        assert await options(db) == []

    async def test_npc_not_addressed_even_with_an_older_gate(self, db):
        w = await taken(db)
        await bag(db, HERB, 2)
        await open_gate(db)
        await refused(db, [w.pid], status=403, detail=quest_choices.MSG_ADDRESS_NPC, gates=[])
        await refused(db, [w.pid], status=403, detail=quest_choices.MSG_ADDRESS_NPC, gates=[talk_gate(NPC_C)])

    async def test_reputation_tier(self, db):
        w = await taken(db)
        await bag(db, HERB, 2)
        with patch.object(quest_handover.reputation_read, "npc_gate_failure",
                          AsyncMock(return_value="Нужна репутация: друг")):
            await refused(db, [w.pid], status=403, detail="Нужна репутация: друг")
            assert (await options(db))[0]["disabled_reason"] == "Нужна репутация: друг"

    async def test_battle(self, db):
        w = await taken(db)
        await bag(db, HERB, 2)
        await refused(db, [w.pid], status=409, extra=[patch.object(
            main, "check_not_in_battle", AsyncMock(side_effect=HTTPException(409, "бой")))])

    async def test_schema_limits(self):
        for bad in ([1, 2, 3, 4, 5, 6], [0], [-1], ["1; DROP TABLE posts"]):
            with pytest.raises(ValidationError):
                schemas.PostCreate(character_id=1, location_id=1, content="x", deliver_progress_ids=bad)


class TestRecovery:

    async def test_taken_but_not_completed_is_offered_as_ready(self, db):
        w = await taken(db)
        await bag(db, HERB, 2)
        first = Bag(db, fail="after")
        data, _ai, _n = await publish(db, deliver=[w.pid], gates=[talk_gate()], net=first)
        assert data["hand_overs"][0]["message"] == quest_handover.MSG_UNCONFIRMED
        assert await held(db) == 0 and not await done(db, w.pid) and await marker(db) == 1
        [row] = await options(db)
        assert (row["resume"], row["held"], row["required"], row["disabled_reason"]) == (True, 2, 2, None)
        [offer] = await crud.get_npc_deliveries(db, CHAR, NPC)
        assert offer["resume"] and offer["held"] == 2  # the button of the dialogue window is enabled
        second = Bag(db)
        await button(db, w.pid, second)
        assert await done(db, w.pid) and second.takes == first.takes  # the same key

    async def test_a_chip_repeats_it_too(self, db):
        w = await taken(db)
        await bag(db, HERB, 2)
        await publish(db, deliver=[w.pid], gates=[talk_gate()], net=Bag(db, fail="after"))
        data, _ai, _n = await publish(db, deliver=[w.pid], gates=[talk_gate()], net=Bag(db))
        assert data["hand_overs"][0]["status"] == "received" and await held(db) == 0

    @pytest.mark.parametrize("fail", ["before", 500, 502])
    async def test_unknown_answer_keeps_the_marker_a_shortage_clears_it(self, db, fail):
        w = await taken(db)
        await bag(db, HERB, 2)
        await open_gate(db)
        with pytest.raises(HTTPException) as exc:
            await button(db, w.pid, Bag(db, fail=fail))
        assert exc.value.status_code == 502 and await marker(db) == 1
        await execute(db, "UPDATE character_inventory SET quantity = 1")
        with pytest.raises(HTTPException) as exc:
            await button(db, w.pid, Bag(db))
        assert (exc.value.status_code, exc.value.detail) == (400, SHORT + "Трава (1 из 2)")
        assert await marker(db) == 0
        [row] = await options(db)
        assert not row["resume"] and row["held"] == 1 and row["disabled_reason"] == "Не хватает 1: в сумке 1 из 2"

    async def test_button_statuses(self, db):
        w = await taken(db, deliver(), obj("custom", None))
        await bag(db, HERB, 2)
        await open_gate(db)
        net = Bag(db)
        answer = await button(db, w.pid, net)
        assert answer["message"] == "Предмет передан" and net.timeouts == [main.QUEST_TAKE_TIMEOUT]
        with pytest.raises(HTTPException) as exc:
            await button(db, w.pid, net)
        assert (exc.value.status_code, exc.value.detail) == (409, "Предмет уже передан")
        with pytest.raises(HTTPException) as exc:
            await button(db, w.pid, net, uid=OTHER_USER)
        assert exc.value.status_code == 403


class TestMove:

    async def test_a_move_with_a_hand_over(self, db):
        w = await taken(db, deliver(to=NPC_B))
        await bag(db, HERB, 2)
        spies = []
        data, _ai, _n = await publish(db, deliver=[w.pid], gates=[talk_gate(NPC_B)], loc=LOC_B, frm=LOC_A, net=Bag(db),
                                      spies_out=spies)
        assert data["hand_overs"][0]["status"] == "received" and spies[0].move.await_count == 1

    @pytest.mark.parametrize("broken", ["move", "stamina"])
    async def test_failed_move_takes_nothing(self, db, broken):
        w = await taken(db, deliver(to=NPC_B))
        await bag(db, HERB, 2)
        net = Bag(db, consume=500 if broken == "stamina" else 200)
        extra = [patch.object(main, "_update_character_location", AsyncMock(side_effect=HTTPException(502, "нет")))] \
            if broken == "move" else []
        with pytest.raises(HTTPException):
            await publish(db, deliver=[w.pid], gates=[talk_gate(NPC_B)], loc=LOC_B, frm=LOC_A, net=net, extra=extra)
        assert net.takes == [] and await held(db) == 2 and not await done(db, w.pid)

    @pytest.mark.parametrize("trap", ["battle", "jail"])
    async def test_stopped_on_arrival(self, db, trap):
        w = await taken(db, deliver(to=NPC_B))
        await bag(db, HERB, 2)
        net = Bag(db)
        if trap == "battle":
            extra = [patch.object(main, "check_not_in_battle", AsyncMock(side_effect=[None, HTTPException(400, "бой")]))]
        else:
            extra = [patch.object(main, "check_not_locked_for_quest",
                                  AsyncMock(side_effect=HTTPException(409, "Вы под стражей")))]
        data, _ai, _n = await publish(db, deliver=[w.pid], gates=[talk_gate(NPC_B)], loc=LOC_B, frm=LOC_A, net=net,
                                      extra=extra)
        assert data["hand_overs"][0]["status"] == "failed" and net.takes == [] and await held(db) == 2


class TestStages:

    async def test_next_stage_and_talk_and_chip_of_the_same_stage(self, db):
        chip = obj("rp_post", 0, description="Рассказать", count=1, params={
            "min_chars": 300, "intent": "npc_dialogue", "intent_target_id": NPC})
        w = await taken(db, deliver(stage_index=0), obj("talk_to", 0, target=NPC, description="Поговорить"), chip,
                        deliver(SWORD, 1, stage_index=1), obj("custom", 2),
                        stages=[stage("А", next_index=1, sort_order=0), stage("Б", next_index=2, sort_order=1),
                                stage("В", True, sort_order=2)])
        await bag(db, HERB, 2)
        stages, objectives = await staged_ids(db, w.qid)
        data, _ai, _n = await publish(db, deliver=[w.pid], gates=[talk_gate()], net=Bag(db),
                                      chips=[objectives["Рассказать"]])
        assert data["hand_overs"][0]["status"] == "received"
        await db.rollback()
        assert await current(db, w.cq) == stages["Б"]
        assert [r["item_id"] for r in await options(db)] == [SWORD]

    async def test_opens_a_fork_decided_by_the_next_post(self, db):
        w = await taken(db, deliver(stage_index=0), stages=[
            stage("Находка", sort_order=0), stage("Развилка", sort_order=1),
            stage("Верность", True, sort_order=2), stage("Выгода", True, sort_order=3)])
        stages, _o = await staged_ids(db, w.qid)
        await fork_tree(db, w.qid, stages)
        await bag(db, HERB, 2)
        await publish(db, deliver=[w.pid], gates=[talk_gate()], net=Bag(db))
        await db.rollback()
        assert await current(db, w.cq) == stages["Развилка"]
        await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        assert await current(db, w.cq) == stages["Выгода"]

    @pytest.mark.parametrize("route", ROUTES)
    async def test_with_a_decision_of_another_quest(self, db, route):
        fork = await at_fork(db)
        w = await taken(db)
        await bag(db, HERB, 2)
        data, ai, _n = await publish(db, route=route, deliver=[w.pid], choice=await choice_body(db, SELL, fork.qid),
                                     gates=[talk_gate()], net=Bag(db))
        assert data["hand_overs"][0]["status"] == "received" and data["choice_mark"] and data["quest_update"]
        assert ai[0]["handed"] and ai[0]["choice_post_id"]

    async def test_the_same_quest_is_refused_whatever_quest_id_the_client_names(self, db):
        w = await taken(db, deliver(stage_index=0), title="Одно дело", stages=[
            stage("Развилка", sort_order=0), stage("Верность", True, sort_order=1),
            stage("Выгода", True, sort_order=2)])
        stages, _o = await staged_ids(db, w.qid)
        await fork_tree(db, w.qid, stages)
        await bag(db, HERB, 2)
        choice = await choice_body(db, SELL, w.qid)
        for quest_id in (w.qid, w.qid + 1):
            await refused(db, [w.pid], status=409, choice={**choice, "quest_id": quest_id},
                          detail=quest_handover.MSG_SAME_QUEST_DECISION.format(title="Одно дело"))


class TestParty:

    async def _run(self, db):
        party = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES ('Отряд', :l)"),
                                  {"l": CHAR})).lastrowid
        for cid in (CHAR, OTHER_CHAR):
            await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                                  "VALUES (:p, :c, :lead, 'accepted')"), {"p": party, "c": cid, "lead": cid == CHAR})
        await db.commit()
        w = await taken(db, is_party=True)
        await bag(db, HERB, 2)
        run = await scalar(db, "SELECT party_run_id FROM character_quests WHERE id = :c", c=w.cq)
        oid = await scalar(db, "SELECT objective_id FROM character_quest_progress WHERE id = :p", p=w.pid)
        return w, run, oid

    async def test_busy(self, db):
        w, run, oid = await self._run(db)
        assert await crud.claim_party_delivery(db, run, oid)
        net = Bag(db)
        data, _ai, _n = await publish(db, deliver=[w.pid], gates=[talk_gate()], net=net)
        assert (data["hand_overs"][0]["status"], data["hand_overs"][0]["message"]) == ("failed", main.MSG_DELIVERY_BUSY)
        assert net.takes == []

    async def test_finished_by_another_member_meanwhile(self, db):
        w, _run, _oid = await self._run(db)

        async def _mirror():
            async with db.info["sessionmaker"]() as s:
                await execute(s, "UPDATE character_quest_progress SET is_completed = 1")
        data, _ai, _n = await publish(
            db, deliver=[w.pid], gates=[talk_gate()], net=Bag(db, on_take=_mirror),
            extra=[patch.object(main, "_deliver_reward_grants", AsyncMock(side_effect=lambda _s, _c, g: [1] * len(g)))])
        [h] = data["hand_overs"]
        assert (h["status"], h["message"]) == ("already", main.MSG_DELIVERY_REFUNDED)

    async def test_a_failed_claim_cleanup_keeps_the_hand_over(self, db):
        w, _run, _oid = await self._run(db)
        data, _ai, _n = await publish(
            db, deliver=[w.pid], gates=[talk_gate()], net=Bag(db),
            extra=[patch.object(crud, "release_party_delivery", AsyncMock(side_effect=RuntimeError("db")))])
        assert data["hand_overs"][0]["status"] == "received"
        assert await scalar(db, "SELECT is_completed FROM character_quest_progress WHERE id = :p", p=w.pid)


class TestOptions:

    async def test_a_chip(self, db):
        w = await taken(db)
        await bag(db, HERB, 1)
        [row] = await options(db)
        assert row == {"progress_id": w.pid, "objective_id": row["objective_id"], "quest_id": w.qid,
                       "quest_title": "Посылка", "description": "Отнести", "item_id": HERB, "item_name": "Трава",
                       "item_image": row["item_image"], "held": 1, "required": 2, "resume": False, "npc_id": NPC,
                       "npc_name": row["npc_name"], "disabled_reason": "Не хватает 1: в сумке 1 из 2"}

    async def test_recipient_defaults_to_the_giver_and_other_places_are_empty(self, db):
        await taken(db, deliver(to=None))
        assert [r["npc_id"] for r in await options(db)] == [NPC]
        assert await options(db, loc=LOC_B) == []

    async def test_collect_is_not_listed(self, db):
        await taken(db, obj("collect", None, target=HERB, count=1))
        assert await options(db) == []

    async def test_private_and_empty_while_editing(self, db):
        await taken(db)
        with pytest.raises(HTTPException) as exc:
            await options(db, who=user(OTHER_USER))
        assert exc.value.status_code == 403
        with patch.object(crud, "post_quest_options_for_edit", AsyncMock(return_value=[])):
            assert await options(db, post_id=1) == []


async def test_a_prisoner_hands_over_inside_the_prison(db):
    w = await taken(db)
    await bag(db, HERB, 2)
    jail = {"locked": True, "reason": activity_lock.REASON_JAIL}
    data, _ai, _n = await publish(db, route="create", deliver=[w.pid], gates=[talk_gate()], net=Bag(db), extra=[
        patch.object(activity_lock, "get_activity_lock", AsyncMock(return_value=jail)),
        patch.object(main, "check_not_locked_for_post", AsyncMock(return_value=main.POST_IN_PLACE)),
        patch.object(main, "_prison_locations", AsyncMock(return_value={LOC_A}))])
    assert data["hand_overs"][0]["status"] == "received"
