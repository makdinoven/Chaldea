"""FEAT-260 QA — `quests.npc_secrets`: what a quest keeps secret from an NPC that takes part in it.

* the AI prompt and the memory rewrite of an unaware NPC: affairs, chips, talks, decision, hand-over, pinned lines,
  rumours; the moment he learns it is the character's REAL path, not a comparison of stage ids;
* `stages` mode: the giver knows the quest but not one ending;
* the quest itself (options, gates, counting) does not notice the secrets;
* the admin routes: validation, unchanged / cleared, deleted stages and NPCs, admins only; migration 093."""

import importlib.util
import os
import sys
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import npc_ai  # noqa: E402
import npc_ai_prompts  # noqa: E402
import npc_fates  # noqa: E402
import quest_secrets  # noqa: E402
import schemas  # noqa: E402
from feat257_helpers import (  # noqa: E402
    ANSWER_SELL, SELL, ai_env, ai_on, at_fork, build, choice_body, execute, prompts_of, publish, talk_gate,
)
from npc_ai_helpers import GOOD_MEMORY, GOOD_REPLY, resp  # noqa: E402
from quest219_sqlite import CHAR, HERB, LOC_A, NPC, NPC_B, bag, event_loop, scalar  # noqa: E402,F401
from stage220_helpers import (  # noqa: E402
    amulet_objectives, amulet_stages, create_quest, current, edit, obj, stage, staged_ids, stages_payload_of,
)
from test_handover_by_post import Bag, deliver, taken  # noqa: E402

TITLE = "Амулет у дороги"
ABOUT = "Наставник велел обокрасть её"


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine, Session = await build(tmp_path / "secrets.db")
    async with Session() as s:
        s.info["sessionmaker"] = Session
        await execute(s, "UPDATE characters SET current_location_id = :l WHERE id = :n", l=LOC_A, n=NPC_B)
        yield s
    await engine.dispose()


@pytest.fixture()
def env(monkeypatch, db):
    return ai_env(monkeypatch, db)


def unaware(npc=NPC_B, *learns):
    return {"npc_id": npc, "mode": "quest", "learns_at_stage_ids": list(learns)}


def hide(npc, *stages):
    return {"npc_id": npc, "mode": "stages", "hidden_stage_ids": list(stages)}


async def mark(db, qid, *entries):
    await db.rollback()
    await crud.update_quest(db, qid, schemas.QuestUpdate(npc_secrets=list(entries)).dict(exclude_unset=True))
    db.expunge_all()


async def answer(db, env, npc=NPC_B, **kw):
    """A post to the NPC and its AI answer -> (the reply prompt, everything the model was sent)."""
    await ai_on(db, npc)
    _d, ai, _n = await publish(db, gates=[talk_gate(npc)], chars=1500, **kw)
    client = env.use(resp(GOOD_REPLY), resp(GOOD_MEMORY))
    await env.run(ai)
    [prompt] = prompts_of(client)
    return prompt, "\n".join(str(c.kwargs["messages"]) for c in client.calls)


def tail(prompt, tag):
    return prompt.split(f"<{tag}>")[1].split(f"</{tag}>")[0] if f"<{tag}>" in prompt else ""


async def victim_quest(db, *secrets):
    """The giver sends the character to NPC_B: a talk and a chip on stage «Слежка», then «Разоблачение»."""
    chip = obj("rp_post", 0, description="Выведать тайну", count=1, params={
        "min_chars": 300, "intent": "npc_dialogue", "intent_target_id": NPC_B})
    w = await taken(db, obj("talk_to", 0, target=NPC_B, description="Втереться в доверие"), chip, obj("custom", 1),
                    stages=[stage("Слежка", next_index=1, sort_order=0, description="Проследить за ней"),
                            stage("Разоблачение", True, sort_order=1)],
                    title="Кража века", description=ABOUT)
    w.stages, w.objectives = await staged_ids(db, w.qid)
    if secrets:
        await mark(db, w.qid, *secrets)
    return w


class TestUnaware:

    async def test_without_a_mark_he_knows(self, db, env):
        await victim_quest(db)
        prompt, _all = await answer(db, env)
        assert "Кража века" in prompt and ABOUT in prompt

    async def test_talk_and_chip_count_but_nothing_is_told(self, db, env):
        w = await victim_quest(db, unaware())
        prompt, everything = await answer(db, env, chips=[w.objectives["Выведать тайну"]])
        for leak in ("Кража века", ABOUT, "Слежка", "Проследить", "Втереться", "Выведать", "дела_скитальца>\n"):
            assert leak not in everything, leak
        assert npc_ai_prompts.BUSINESS_LABEL not in prompt  # as in plain talk
        assert await current(db, w.cq) == w.stages["Разоблачение"]  # both objectives counted

    async def test_the_other_npc_still_knows(self, db, env):
        await victim_quest(db, unaware())
        prompt, _all = await answer(db, env, npc=NPC)
        assert "Кража века" in prompt

    async def test_he_learns_when_the_stage_is_reached(self, db, env):
        w = await victim_quest(db)
        await mark(db, w.qid, unaware(NPC_B, w.stages["Разоблачение"]))
        assert not (await quest_secrets.load(db, NPC_B, CHAR)).knows(w.qid)
        prompt, _all = await answer(db, env, chips=[w.objectives["Выведать тайну"]])
        # the chip event runs before the AI task: the stage is reached by this very post
        assert "Кража века" in prompt

    async def test_a_neighbour_branch_with_a_bigger_id_does_not_count(self, db):
        w = await at_fork(db)
        faithful, profit = w.stages["Верность"], w.stages["Выгода"]
        assert profit > faithful
        await db.execute(text("UPDATE quests SET npc_secrets = :s"), {
            "s": f'[{{"npc_id": {NPC_B}, "mode": "quest", "learns_at_stage_ids": [{faithful}]}}]'})
        await db.commit()
        await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        assert await current(db, w.cq) == profit
        assert not (await quest_secrets.load(db, NPC_B, CHAR)).knows(w.qid)

    async def test_the_path_counts_after_the_stage_is_behind_and_only_of_the_newest_take(self, db):
        w = await at_fork(db)
        await execute(db, "UPDATE quests SET npc_secrets = :s", s=(
            f'[{{"npc_id": {NPC_B}, "mode": "quest", "learns_at_stage_ids": [{w.stages["Находка"]}]}}]'))
        assert (await quest_secrets.load(db, NPC_B, CHAR)).knows(w.qid)  # passed, not current
        assert not (await quest_secrets.load(db, NPC_B, CHAR + 1)).knows(w.qid)  # another character
        await execute(db, "UPDATE character_quests SET status = 'completed' WHERE id = :c", c=w.cq)
        await execute(db, "INSERT INTO character_quests (character_id, quest_id, status, accepted_at) "
                          "VALUES (:c, :q, 'active', '2026-12-21 10:00:00')", c=CHAR, q=w.qid)
        assert not (await quest_secrets.load(db, NPC_B, CHAR)).knows(w.qid)

    async def test_his_own_decision_only_what_was_said(self, db, env):
        """367 / 1543: the unaware NPC offers one of the options himself — it works, he gets the words told to him."""
        w = await at_fork(db, npc_id=NPC_B)
        await mark(db, w.qid, unaware())
        prompt, everything = await answer(db, env, choice=await choice_body(db, SELL, w.qid, NPC_B))
        assert await current(db, w.cq) == w.stages["Выгода"]
        block = tail(prompt, "решение")
        assert f"Что он тебе сказал (своими словами): {SELL}" in block and ANSWER_SELL in block
        assert TITLE not in everything and "Выгода" not in everything and "К чему это привело" not in everything
        assert npc_ai_prompts.BUSINESS_LABEL not in prompt

    async def test_his_decision_leads_to_where_he_learns(self, db, env):
        w = await at_fork(db, npc_id=NPC_B)
        await mark(db, w.qid, unaware(NPC_B, w.stages["Выгода"]))
        prompt, _all = await answer(db, env, choice=await choice_body(db, SELL, w.qid, NPC_B))
        assert TITLE in tail(prompt, "решение") and "К чему это привело: Выгода" in prompt

    async def test_the_pinned_decision_is_left_out_an_admin_line_stays(self, db):
        w = await at_fork(db, npc_id=NPC_B)
        await publish(db, choice=await choice_body(db, SELL, w.qid, NPC_B), gates=[talk_gate(NPC_B)])
        await npc_fates.pin_fact(db, character_id=CHAR, npc_id=NPC_B, fact="Он спас мою кошку",
                                 source=npc_fates.PIN_SOURCE_QUEST, quest_id=w.qid)
        await db.commit()
        full = await npc_fates.pinned_facts_for(db, CHAR, NPC_B)
        assert len(full) == 2 and any(SELL in f for f in full)
        for secrets in (quest_secrets.NpcSecrets(frozenset({w.qid})),
                        quest_secrets.NpcSecrets(hidden={w.qid: frozenset({w.stages["Выгода"]})})):
            assert await npc_fates.pinned_facts_for(db, CHAR, NPC_B, secrets) == ["Он спас мою кошку"]

    async def test_a_hand_over_only_the_thing(self, db, env):
        w = await taken(db, deliver(to=NPC_B), title="Подкинуть улику")
        await mark(db, w.qid, unaware())
        await bag(db, HERB, 2)
        prompt, everything = await answer(db, env)
        assert "<передача>" not in prompt  # he does not know that he waits for something
        prompt, everything = await answer(db, env, deliver=[w.pid], net=Bag(db))
        assert tail(prompt, "передача").strip() == "Он только что отдал тебе, вещь уже у тебя: «Трава» — 2 шт."
        assert "Подкинуть" not in everything and npc_ai_prompts.BUSINESS_LABEL not in prompt

    async def test_unreadable_secrets_mean_no_answer(self, db, env):
        await victim_quest(db, unaware())
        await ai_on(db, NPC_B)
        _d, ai, _n = await publish(db, gates=[talk_gate(NPC_B)])
        client = env.use(resp(GOOD_REPLY), resp(GOOD_MEMORY))
        with patch.object(quest_secrets, "load", AsyncMock(side_effect=RuntimeError("db"))):
            await env.run(ai)
        assert client.calls == []


class TestHiddenStages:

    async def test_the_giver_is_not_told_the_ending(self, db, env):
        w = await at_fork(db)
        await mark(db, w.qid, hide(NPC, w.stages["Выгода"]))
        prompt, everything = await answer(db, env, npc=NPC, choice=await choice_body(db, SELL, w.qid))
        block = tail(prompt, "решение")
        assert f"Дело: «{TITLE}»" in block and SELL in block and "Выгода" not in everything
        # later: he still sees no trace of it
        prompt, everything = await answer(db, env, npc=NPC)
        assert TITLE in prompt and "Выгода" not in everything and SELL not in prompt

    async def test_the_other_ending_is_told(self, db, env):
        w = await at_fork(db)
        await mark(db, w.qid, hide(NPC, w.stages["Верность"]))
        prompt, _all = await answer(db, env, npc=NPC, choice=await choice_body(db, SELL, w.qid))
        assert "К чему это привело: Выгода" in prompt

    async def test_goals_chips_and_things_of_a_hidden_stage(self, db, env):
        chip = obj("rp_post", 0, description="Солгать ему", count=2, params={
            "min_chars": 300, "intent": "npc_dialogue", "intent_target_id": NPC})
        w = await taken(db, chip, deliver(stage_index=0), stages=[stage("Обман", True, sort_order=0)], title="Дело")
        stages, objectives = await staged_ids(db, w.qid)
        await mark(db, w.qid, hide(NPC, stages["Обман"]))
        prompt, everything = await answer(db, env, npc=NPC, chips=[objectives["Солгать ему"]])
        assert "«Дело»" in prompt and "<передача>" not in prompt
        for leak in ("Обман", "Солгать", "Отнести"):
            assert leak not in everything, leak


class TestPastMatters:
    """Prod 2026-12-21, quest 891: Ализа took the notebook as a pledge, the quest went on to somebody else, her first
    answer failed (no memory) and the next post without a chip met «про тетрадь я первый раз слышу»."""

    PLEDGE, LATER = "Тетрадь лежит у неё под стойкой", "Аделина прячет тетрадь в погреб"
    NOW = "сейчас он и пришёл"

    async def _alisa(self, db, *, kind="chip", title="Тетрадь", last=None):
        aimed = {"chip": obj("rp_post", 0, description="Оставить тетрадь в залог", count=1, params={
                     "min_chars": 300, "intent": "npc_dialogue", "intent_target_id": NPC_B}),
                 "talk": obj("talk_to", 0, target=NPC_B, description="Оставить тетрадь в залог")}[kind]
        w = await taken(db, aimed, last or obj("custom", 1), title=title, description=ABOUT, stages=[
            stage("Залог", next_index=1, sort_order=0, description=self.PLEDGE),
            stage("Погреб", next_index=2, sort_order=1, description=self.LATER),
            stage("Развязка", True, sort_order=2, description="Никто не должен знать")])
        w.stages, w.objectives = await staged_ids(db, w.qid)
        return w

    async def _first(self, db, env, w, npc=NPC_B, chip="Оставить тетрадь в залог"):
        """The post with the chip counts, its answer fails: no memory is written."""
        await ai_on(db, npc)
        _d, ai, _n = await publish(db, gates=[talk_gate(npc)], chars=1500, chips=[w.objectives[chip]] if chip else [])
        client = env.use(RuntimeError("no answer"))
        await env.run(ai)
        assert len(client.calls) == 1 and await scalar(db, "SELECT COUNT(*) FROM npc_ai_memories") == 0
        await db.rollback()

    async def _finish(self, db, w, days=1):
        from datetime import timedelta
        await execute(db, "UPDATE character_quests SET status = 'completed', completed_at = :t, ending_stage_id = :s, "
                          "current_stage_id = NULL WHERE id = :c",
                      t=(crud._utcnow() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"),
                      s=w.stages["Развязка"], c=w.cq)

    async def test_the_second_post_without_a_chip(self, db, env):
        w = await self._alisa(db)
        await self._first(db, env, w)
        assert await current(db, w.cq) == w.stages["Погреб"]
        prompt, everything = await answer(db, env)
        block = tail(prompt, "дела_скитальца")
        assert "«Тетрадь»" in block and ABOUT in block and self.PLEDGE in block
        assert "это с тобой уже случилось: Оставить тетрадь в залог" in block and "ты не знаешь" in block
        assert self.NOW not in block and npc_ai_prompts.BUSINESS_LABEL not in prompt
        for leak in (self.LATER, "Погреб", "Развязка", "Никто не должен знать", "  сейчас:"):
            assert leak not in everything, leak
        assert everything.count(self.PLEDGE) == 2  # the memory rewrite is told as well

    async def test_a_talk_objective_works_the_same(self, db, env):
        w = await self._alisa(db, kind="talk")
        await self._first(db, env, w, chip=None)
        prompt, everything = await answer(db, env)
        assert self.PLEDGE in tail(prompt, "дела_скитальца") and self.LATER not in everything

    async def test_done_on_the_current_stage(self, db, env):
        """Two chips on one stage: his is done, the other one keeps the quest there."""
        chips = [obj("rp_post", 0, description=d, count=1, params={
            "min_chars": 300, "intent": "npc_dialogue", "intent_target_id": n}) for d, n in (("Его", NPC_B), ("Чужая", NPC))]
        w = await taken(db, *chips, stages=[stage("Залог", True, sort_order=0, description=self.PLEDGE)], title="Два дела")
        w.stages, w.objectives = await staged_ids(db, w.qid)
        await self._first(db, env, w, chip="Его")
        block = tail((await answer(db, env))[0], "дела_скитальца")
        assert "уже случилось: Его" in block and self.PLEDGE in block and "Чужая" not in block

    async def test_not_yet_met_not_told(self, db, env):
        w = await self._alisa(db, last=obj("rp_post", 1, description="Допросить", count=1, params={
            "min_chars": 300, "intent": "npc_dialogue", "intent_target_id": NPC}))
        prompt, _all = await answer(db, env, npc=NPC)  # the giver, aimed at on the NEXT stage only
        assert "Допросить" not in prompt and self.LATER not in prompt
        assert await current(db, w.cq) == w.stages["Залог"]

    async def test_a_skipped_objective_is_not_called_done(self, db, env):
        """The stage was left without him (an admin or a decision moved it): he knows the matter, not a visit."""
        w = await self._alisa(db)
        await self._first(db, env, w)
        await execute(db, "UPDATE character_quest_progress SET is_completed = 0")
        block = tail((await answer(db, env))[0], "дела_скитальца")
        assert self.PLEDGE in block and "уже случилось" not in block

    async def test_secrets(self, db, env):
        w = await self._alisa(db)
        await self._first(db, env, w)
        for mark_ in (unaware(), unaware(NPC_B, w.stages["Развязка"]), hide(NPC_B, w.stages["Залог"])):
            await mark(db, w.qid, mark_)
            _p, everything = await answer(db, env)
            for leak in ("Тетрадь", ABOUT, "Залог", "в залог"):
                assert leak not in everything, (leak, mark_)
        await mark(db, w.qid, unaware(NPC_B, w.stages["Залог"]))  # reached: he knows his part
        assert self.PLEDGE in (await answer(db, env))[0]

    async def test_completed_lately_and_long_ago(self, db, env):
        w = await self._alisa(db)
        await self._first(db, env, w)
        await self._finish(db, w, days=13)
        prompt, everything = await answer(db, env)
        block = tail(prompt, "дела_скитальца")
        assert self.PLEDGE in block and self.LATER not in everything and "Развязка" not in everything
        assert "награда выдана" not in block  # neither gave it nor took it in: he does not know the end
        await mark(db, w.qid, unaware())
        assert "Тетрадь" not in (await answer(db, env))[1]
        await mark(db, w.qid)
        await self._finish(db, w, days=15)
        await execute(db, "DELETE FROM npc_ai_memories")
        assert "Тетрадь" not in (await answer(db, env))[1]

    async def test_completed_and_given_by_him_is_listed_once(self, db, env):
        w = await self._alisa(db)
        await self._first(db, env, w)
        await self._finish(db, w)
        await execute(db, "UPDATE quests SET npc_id = :n WHERE id = :q", n=NPC_B, q=w.qid)
        prompt, _all = await answer(db, env)
        assert prompt.count("«Тетрадь»") == 1 and "работа принята, награда выдана" in tail(prompt, "дела_скитальца")
        # no part of his own in it: the short line of <задания> stays
        await execute(db, "UPDATE quest_objectives SET params = NULL")
        prompt, _all = await answer(db, env)
        assert prompt.count("«Тетрадь»") == 1 and "«Тетрадь»" in tail(prompt, "задания")

    async def test_turned_in_to_him_he_saw_the_end(self, db, env):
        w = await self._alisa(db)
        await self._first(db, env, w)
        await self._finish(db, w)
        await execute(db, "UPDATE quests SET turn_in_mode = 'npc', turn_in_npc_id = :n WHERE id = :q", n=NPC_B, q=w.qid)
        block = tail((await answer(db, env))[0], "дела_скитальца")
        assert self.LATER in block and "награда выдана" in block and "ты не знаешь" not in block

    async def test_the_limit_and_the_order(self, db, env):
        old = await self._alisa(db, title="Законченное")
        await self._first(db, env, old)
        await self._finish(db, old)
        for title in ("Прошлое А", "Прошлое Б"):
            await self._first(db, env, await self._alisa(db, title=title))
        block = tail((await answer(db, env))[0], "дела_скитальца")
        assert block.index("«Прошлое Б»") < block.index("«Прошлое А»") < block.index("«Законченное»")
        await self._alisa(db, title="Текущее")
        block = tail((await answer(db, env))[0], "дела_скитальца")
        assert block.index("«Текущее»") < block.index("«Прошлое Б»") < block.index("«Прошлое А»")
        assert "«Законченное»" not in block


# ------------------------------------------------------------------------------------------------- admin

async def _view(db, qid):
    return schemas.QuestRead(**await crud.quest_admin_view(db, await crud.get_quest_by_id(db, qid)))


async def _quest(db, **kw):
    qid = await create_quest(db, amulet_stages(), amulet_objectives() + [
        obj("talk_to", 0, target=NPC_B, description="Поговорить")], **kw)
    return qid, (await staged_ids(db, qid))[0]


class TestAdmin:

    async def test_round_trip_candidates_unchanged_and_clear(self, db):
        qid, stages = await _quest(db)
        view = await _view(db, qid)
        assert view.npc_secrets == [] and {(c.npc_id, c.is_giver) for c in view.npc_secret_candidates} == {
            (NPC, True), (NPC_B, False)}
        await mark(db, qid, unaware(NPC_B, stages["Верность"]), hide(NPC, stages["Выгода"]))
        await edit(db, qid, title="Другое имя")
        stored = {e.npc_id: e for e in (await _view(db, qid)).npc_secrets}
        assert stored[NPC_B].mode == "quest" and stored[NPC_B].learns_at_stage_ids == [stages["Верность"]]
        assert stored[NPC].mode == "stages" and stored[NPC].hidden_stage_ids == [stages["Выгода"]]
        assert stored[NPC].npc_name
        await mark(db, qid)
        assert await scalar(db, "SELECT npc_secrets FROM quests WHERE id = :q", q=qid) is None

    async def _refused(self, db, qid, message, *entries):
        with pytest.raises(HTTPException) as exc:
            await mark(db, qid, *entries)
        assert exc.value.status_code == 422 and exc.value.detail[0]["msg"] == message
        assert exc.value.detail[0]["loc"][:2] == ["body", "npc_secrets"]
        await db.rollback()
        db.expunge_all()

    async def test_refusals(self, db):
        qid, stages = await _quest(db)
        _other, foreign = await _quest(db)
        await self._refused(db, qid, quest_secrets.MSG_GIVER, unaware(NPC))
        await self._refused(db, qid, quest_secrets.MSG_NOT_INVOLVED, unaware(12))
        await self._refused(db, qid, quest_secrets.MSG_NOT_INVOLVED, unaware(CHAR))
        await self._refused(db, qid, crud.MSG_COND_STAGE_NOT_OF_QUEST, unaware(NPC_B, foreign["Верность"]))
        await self._refused(db, qid, crud.MSG_COND_STAGE_NOT_OF_QUEST, hide(NPC, 999999))
        # the giver changes to an NPC who must not know the quest
        await mark(db, qid, unaware(NPC_B))
        with pytest.raises(HTTPException) as exc:
            await edit(db, qid, npc_id=NPC_B)
        assert exc.value.detail[0]["msg"] == quest_secrets.MSG_GIVER

    @pytest.mark.parametrize("entries", [
        [{"npc_id": 1, "mode": "all"}], [{"npc_id": 1, "mode": "stages"}],
        [{"npc_id": 1, "mode": "quest", "hidden_stage_ids": [1]}],
        [{"npc_id": 1, "mode": "stages", "hidden_stage_ids": [1], "learns_at_stage_ids": [2]}],
        [{"npc_id": 1, "mode": "quest"}, {"npc_id": 1, "mode": "stages", "hidden_stage_ids": [1]}],
        [{"npc_id": i, "mode": "quest"} for i in range(1, 12)], [{"npc_id": "1; DROP TABLE quests", "mode": "quest"}]])
    async def test_shapes(self, entries):
        for schema in (schemas.QuestUpdate, schemas.QuestCreate):
            base = {} if schema is schemas.QuestUpdate else {"title": "x", "npc_id": 1}
            with pytest.raises(ValidationError):
                schema(**base, npc_secrets=entries)

    async def test_marks_at_creation(self, db):
        qid, _s = await _quest(db, npc_secrets=[unaware(NPC_B)])
        assert [e.npc_id for e in (await _view(db, qid)).npc_secrets] == [NPC_B]

    async def test_a_deleted_stage_is_dropped(self, db):
        qid, stages = await _quest(db)
        await mark(db, qid, unaware(NPC_B, stages["Выгода"]), hide(NPC, stages["Выгода"]))
        kept = [s for s in amulet_stages() if s["title"] != "Выгода"] + [stage("Иначе", True, sort_order=3)]
        await edit(db, qid, stages=stages_payload_of(stages, kept))
        [only] = (await _view(db, qid)).npc_secrets  # nothing is hidden from the giver any more
        assert only.npc_id == NPC_B and only.learns_at_stage_ids == []  # he just never learns it

    async def test_an_npc_no_longer_involved_is_kept_a_deleted_one_is_dropped(self, db):
        qid, _stages = await _quest(db)
        await mark(db, qid, unaware(NPC_B))
        await execute(db, "DELETE FROM quest_objectives WHERE target_id = :n AND objective_type = 'talk_to'", n=NPC_B)
        db.expunge_all()
        await mark(db, qid, unaware(NPC_B))
        assert len((await _view(db, qid)).npc_secrets) == 1
        await execute(db, "DELETE FROM characters WHERE id = :n", n=NPC_B)
        assert (await _view(db, qid)).npc_secrets[0].npc_name is None
        await edit(db, qid, title="Дальше")
        assert (await _view(db, qid)).npc_secrets == []

    async def test_players_never_see_it(self, db):
        qid, _s = await _quest(db, npc_secrets=[unaware(NPC_B)])
        cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        await crud.accept_quest(db, qid, CHAR)
        journal = await crud.get_active_quests(db, CHAR)
        assert cards and journal and "npc_secret" not in str(cards) + str(journal)
        for name in dir(schemas):
            model = getattr(schemas, name)
            if isinstance(model, type) and issubclass(model, schemas.BaseModel) and "npc_secrets" in model.__fields__:
                assert name in ("QuestCreate", "QuestUpdate", "QuestRead")
        routes = [r for r in main.router.routes if getattr(r, "response_model", None) is schemas.QuestRead]
        assert routes and all("/admin/" in r.path for r in routes)


async def test_malformed_marks_are_skipped():
    assert quest_secrets.parse("not json") == [] and quest_secrets.parse({"npc_id": 1}) == []
    assert quest_secrets.parse([None, 5, {"npc_id": "x", "mode": "quest"}, {"npc_id": 3, "mode": "?"},
                                {"npc_id": 3, "mode": "quest"}]) == [
        {"npc_id": 3, "mode": "quest", "learns_at_stage_ids": []}]


async def test_migration_093_chain():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "093_quest_npc_secrets.py")
    spec = importlib.util.spec_from_file_location("m093", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == ("093_quest_npc_secrets", "092_quest_show_stages")
    assert len(module.revision) <= 32 and models.Quest.__table__.columns["npc_secrets"].nullable
