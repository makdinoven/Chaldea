"""FEAT-257 QA task #9 — a resident who answers by AI offers one quest at a time (§3.8).

`offer_state` over real `npc_ai_replies` / gates / quest cards: every state of the design and «nobody gets stuck»; the
server-side enforcement (accept, `give_quest`, the list) and what it must leave alone (boards, GM, residents without
AI, taken quests); the mandatory `[задание N]` line — one retry, `offer_untagged`, at most two model calls; rotation
above eight quests; the current offer in the prompt. The model client is always fake."""

import os
import sys
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import npc_ai  # noqa: E402
import npc_ai_context  # noqa: E402
import npc_ai_prompts as prompts  # noqa: E402
import npc_offers  # noqa: E402
import schemas  # noqa: E402
from feat257_helpers import (  # noqa: E402
    ai_env, ai_on, build, count, execute, in_app, npc_posts, open_gate, prompts_of, publish, replies, run_action,
    talk_gate,
)
from npc_ai_helpers import GOOD_MEMORY, GOOD_REPLY, resp  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (event_loop is a fixture)
    CHAR, LOC_A, NPC, NPC_B, OTHER_CHAR, OTHER_USER, USER, event_loop, user,
)
from stage220_helpers import create_quest, create_tree, obj  # noqa: E402

OPEN = npc_offers.MODE_OPEN
SINGLE = npc_offers.MODE_SINGLE


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine, Session = await build(tmp_path / "offer.db")
    async with Session() as s:
        s.info["sessionmaker"] = Session
        yield s
    await engine.dispose()


@pytest.fixture()
def env(monkeypatch, db):
    return ai_env(monkeypatch, db)


@pytest_asyncio.fixture()
async def ai(env, db):
    await ai_on(db)
    return env


async def _quests(db, *titles, npc_id=NPC, **kw):
    return [await create_quest(db, None, [obj("kill_mob_any", count=1, description=f"Цель {t}")], title=t,
                               npc_id=npc_id, **kw) for t in titles]


_post_ids = iter(range(5000, 9000))


async def _reply(db, status="done", *, quest=None, reason=None, age=0, char=CHAR, npc_id=NPC):
    """A stored answer of the NPC, `age` minutes old. -> its source post id"""
    pid = next(_post_ids)
    db.add(models.NpcAiReply(source_post_id=pid, npc_id=npc_id, character_id=char, user_id=USER, location_id=LOC_A,
                             purpose="chat", status=status, reason=reason, offered_quest_id=quest,
                             created_at=crud._utcnow() - timedelta(minutes=age)))
    await db.commit()
    return pid


async def _gate(db, post_id, age=0, npc_id=NPC, status="open"):
    db.add(models.ActionGate(character_id=CHAR, location_id=LOC_A, post_id=post_id, action_type="npc_dialogue",
                             target_ref=npc_id, status=status, created_at=crud._utcnow() - timedelta(minutes=age)))
    await db.commit()


async def _offer(db, npc_id=NPC, char=CHAR):
    offer = await npc_offers.offer_state(db, npc_id, char)
    return offer.mode, offer.quest_id


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _take(db, quest_id, char=CHAR, uid=USER, **kw):
    return (await in_app(db, lambda: main.accept_quest(
        quest_id=quest_id, body=schemas.QuestAcceptRequest(character_id=char, **kw), session=db,
        current_user=user(uid))))[0]


async def _list(db, npc_id=NPC):
    cards = (await in_app(db, lambda: main.get_npc_quests(
        npc_id, character_id=CHAR, session=db, current_user=user())))[0]
    return [c["title"] for c in cards]


# ------------------------------------------------------------------------------------------------- the state

class TestModeOpen:

    async def test_without_a_key(self, db):
        await ai_on(db)
        assert await _offer(db) == (OPEN, None)

    async def test_an_npc_without_ai(self, db, env):
        assert await _offer(db) == (OPEN, None)

    @pytest.mark.parametrize("sql", [
        "UPDATE npc_ai_settings SET enabled = 0", "UPDATE npc_ai_settings SET monthly_limit_usd = 0",
        "UPDATE characters SET current_location_id = NULL WHERE id = 9"])
    async def test_switched_off_fuse_no_place(self, db, ai, sql):
        await execute(db, sql)
        assert await _offer(db) == (OPEN, None)

    @pytest.mark.parametrize("status, reason", [
        ("failed", "timeout"), ("failed", "validation: x"), ("failed", "stale"), ("skipped", "no_key"),
        ("skipped", "disabled"), ("skipped", "fuse"), ("skipped", "npc_off"), ("done", "offer_untagged")])
    async def test_a_failed_answer_opens_the_list(self, db, ai, status, reason):
        [a] = await _quests(db, "А")
        await _reply(db, quest=a, age=30)
        assert await _offer(db) == (SINGLE, a)
        await _reply(db, status, reason=reason)
        assert await _offer(db) == (OPEN, None)
        await _reply(db)  # the next good answer closes it again, the old offer stands
        assert await _offer(db) == (SINGLE, a)

    async def test_a_lost_answer_opens_the_list(self, db, ai):
        """A restart: the post is there (its gate), the reply row never appeared."""
        [a] = await _quests(db, "А")
        first = await _reply(db, quest=a, age=60)
        await _gate(db, first, age=60)
        assert await _offer(db) == (SINGLE, a)
        await _gate(db, first + 1000, age=4)
        assert await _offer(db) == (SINGLE, a)  # it may still come
        await _gate(db, first + 1001, age=6, status="expired")
        assert await _offer(db) == (OPEN, None)

    async def test_a_lost_first_answer(self, db, ai):
        await _gate(db, 77, age=6)
        assert await _offer(db) == (OPEN, None)

    async def test_somebody_elses_gate_does_not_matter(self, db, ai):
        await _gate(db, 77, age=6, npc_id=NPC_B)
        assert (await _offer(db))[0] == SINGLE

    async def test_pending_waits_five_minutes(self, db, ai):
        [a] = await _quests(db, "А")
        await _reply(db, quest=a, age=30)
        await _reply(db, "pending", age=4)
        state = await npc_offers.offer_state(db, NPC, CHAR)
        assert (state.mode, state.quest_id, state.pending) == (SINGLE, a, True)
        await execute(db, "UPDATE npc_ai_replies SET created_at = :t WHERE status = 'pending'",
                      t=crud._utcnow() - timedelta(minutes=6))
        assert await _offer(db) == (OPEN, None)


class TestModeSingle:

    async def test_nothing_offered_yet(self, db, ai):
        state = await npc_offers.offer_state(db, NPC, CHAR)
        assert (state.mode, state.quest_id, state.hint) == (SINGLE, None, npc_offers.HINT_NOTHING)
        await _quests(db, "А")
        assert (await npc_offers.offer_state(db, NPC, CHAR)).hint == npc_offers.HINT_ASK

    async def test_a_chat_keeps_the_offer_and_a_new_offer_replaces_it(self, db, ai):
        a, b = await _quests(db, "А", "Б")
        await _reply(db, quest=a)
        await _reply(db)
        assert await _offer(db) == (SINGLE, a)
        await _reply(db, quest=b)
        assert await _offer(db) == (SINGLE, b)
        await _reply(db, quest=a)
        assert await _offer(db) == (SINGLE, a)

    @pytest.mark.parametrize("reason", npc_offers.IGNORED_REASONS)
    async def test_a_badly_addressed_post_does_not_open_the_list(self, db, ai, reason):
        [a] = await _quests(db, "А")
        await _reply(db, quest=a)
        pid = await _reply(db, "skipped", reason=reason, age=6)
        await _gate(db, pid, age=6)
        assert await _offer(db) == (SINGLE, a)

    async def test_an_unavailable_offer_ends(self, db, ai):
        a, _b = await _quests(db, "А", "Б")
        await _reply(db, quest=a)
        await execute(db, "UPDATE quests SET is_active = 0 WHERE id = :q", q=a)
        state = await npc_offers.offer_state(db, NPC, CHAR)
        assert (state.mode, state.quest_id, state.hint) == (SINGLE, None, npc_offers.HINT_ASK)

    async def test_a_locked_offer_ends(self, db, ai):
        [a] = await _quests(db, "А")
        await _reply(db, quest=a)
        await execute(db, "UPDATE quests SET min_level = 50 WHERE id = :q", q=a)
        assert await _offer(db) == (SINGLE, None)

    async def test_offers_are_per_pair(self, db, ai):
        [a] = await _quests(db, "А")
        await _reply(db, quest=a, char=OTHER_CHAR)
        await _reply(db, quest=a, npc_id=NPC_B)
        assert await _offer(db) == (SINGLE, None) and await _offer(db, char=OTHER_CHAR) == (SINGLE, a)


# ------------------------------------------------------------------------------------------------- enforcement

class TestEnforcement:

    async def test_accept_only_what_is_offered(self, db, ai):
        a, b = await _quests(db, "А", "Б")
        assert await _refused(_take(db, a)) == (409, npc_offers.MSG_ASK_FIRST)
        await _reply(db, quest=a)
        assert await _refused(_take(db, b)) == (409, npc_offers.MSG_OTHER_OFFER.format(npc="Наставник"))
        assert await count(db, "character_quests") == 0
        await _take(db, a)
        assert await count(db, "character_quests", "quest_id = :q AND status = 'active'", q=a) == 1
        assert await _offer(db) == (SINGLE, None)
        assert await _refused(_take(db, b)) == (409, npc_offers.MSG_ASK_FIRST)
        code, detail = await _refused(_take(db, a))  # taken already: its own answer, not «ask first»
        assert detail not in (npc_offers.MSG_ASK_FIRST,) and code in (400, 409)

    async def test_the_list(self, db, ai):
        a, b, _c = await _quests(db, "А", "Б", "В")
        assert await _list(db) == []
        await _reply(db, quest=a)
        assert await _list(db) == ["А"]
        await _take(db, a)
        await _reply(db, quest=b)
        assert sorted(await _list(db)) == ["А", "Б"]
        await _reply(db, "failed", reason="timeout")
        assert sorted(await _list(db)) == ["А", "Б", "В"]
        await _take(db, _c)  # the open list really gives

    async def test_hint_leads_come_from_the_visible_cards(self, db, ai, monkeypatch):
        a, _b = await _quests(db, "А", "Б")
        await _reply(db, quest=a)
        hints = AsyncMock()
        monkeypatch.setattr(main, "_record_hint_leads", hints)
        await _list(db)
        assert [c["title"] for c in hints.await_args.kwargs["cards"]] == ["А"]

    async def test_give_quest_of_the_dialogue(self, db, ai):
        a, b = await _quests(db, "А", "Б")
        _t, [root], _o = await create_tree(db, [{"npc_text": "Есть дело.", "is_root": True, "sort_order": 0,
                                                 "action_type": "give_quest", "action_data": {"quest_id": b},
                                                 "options": []}])
        await open_gate(db)
        await _reply(db, quest=a)
        assert (await _refused(run_action(db, root)))[0] == 409 and await count(db, "character_quests") == 0
        await _reply(db, quest=b)
        await run_action(db, root)
        assert await count(db, "character_quests", "quest_id = :q", q=b) == 1

    async def test_residents_without_ai_are_as_before(self, db, env):
        a, b = await _quests(db, "А", "Б")
        assert sorted(await _list(db)) == ["А", "Б"]
        await _take(db, b)
        await _take(db, a)

    async def test_the_crud_level_stays_free(self, db, ai):
        """Boards, notes, places and GM offers take through `crud.accept_quest`: the rule is not there."""
        [a] = await _quests(db, "А")
        assert (await crud.accept_quest(db, a, CHAR)).id
        assert "npc_offers" not in open(crud.__file__, encoding="utf-8").read()

    async def test_another_source_with_an_npc_giver(self, db, ai):
        """A board quest may name an NPC (the hand-in): the offer rule must not speak, the board's own rule does."""
        [a] = await _quests(db, "А")
        await execute(db, "UPDATE quests SET source_type = 'board', board_id = NULL WHERE id = :q", q=a)
        _code, detail = await _refused(_take(db, a))
        assert detail not in (npc_offers.MSG_ASK_FIRST, npc_offers.MSG_OTHER_OFFER.format(npc="Наставник"))

    async def test_a_party_quest_needs_the_leaders_offer(self, db, ai):
        [a] = await _quests(db, "Облава", is_party=True)
        pid = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES ('Отряд', :l)"),
                                {"l": CHAR})).lastrowid
        for cid in (CHAR, OTHER_CHAR):
            await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) VALUES "
                                  "(:p, :c, :lead, 'accepted')"), {"p": pid, "c": cid, "lead": int(cid == CHAR)})
        await db.commit()
        await _reply(db, quest=a, char=OTHER_CHAR)
        assert (await _refused(_take(db, a)))[0] == 409
        await _reply(db, quest=a)
        await _take(db, a)
        assert await count(db, "character_quests", "quest_id = :q", q=a) == 2

    async def test_talk_state_tells_the_offer(self, db, ai):
        [a] = await _quests(db, "А")
        await _reply(db, quest=a)
        state = (await in_app(db, lambda: main.get_npc_talk_state(NPC, character_id=CHAR, session=db,
                                                                  current_user=user())))[0]
        assert state["offer"].dict() == {"mode": "single", "quest_id": a, "quest_title": "А", "pending": False,
                                         "hint": None}


# ------------------------------------------------------------------------------------------------- the tag

TITLES = {1: "Волчья тропа", 2: "Травы для отвара"}


class TestTagProblem:

    @pytest.mark.parametrize("number, body, work, ok", [
        (1, "текст", False, True), (2, "текст", True, True), (0, "просто болтовня", False, True),
        (None, "текст", False, False), (3, "текст", False, False), (0, "текст", True, False),
        (0, "Сходи на «Волчью тропу»", False, True),          # declined: not the exact title
        (0, "Есть дело — «ВОЛЧЬЯ  тропа».", False, False), (0, "волчья тропа!", False, False)])
    def test_cases(self, number, body, work, ok):
        assert (prompts.offer_tag_problem(number, TITLES, body, work) == "") is ok

    def test_nothing_to_offer_nothing_to_check(self):
        assert prompts.offer_tag_problem(None, {}, "x", True) == ""

    @pytest.mark.parametrize("raw", ["Привет [задание 1] друг", "Привет[Задание №2]", "Привет [ задание 12 ]"])
    def test_a_stray_tag_never_reaches_a_post(self, raw):
        assert "[" not in prompts.strip_stray_quest_tags(raw)


class TestTagProtocol:

    async def _run(self, db, env, *effects, purpose=None):
        purposes = [{"npc_id": NPC, "purpose": purpose}] if purpose else ()
        _d, ai, _n = await publish(db, gates=[talk_gate()], purposes=purposes)
        client = env.use(*effects)
        await env.run(ai)
        return client, (await replies(db))[-1]

    async def test_a_tagged_offer(self, db, ai):
        a, b = await _quests(db, "А-дело", "Б-дело")
        client, row = await self._run(db, ai, resp(GOOD_REPLY + "\n[задание 2]"), resp(GOOD_MEMORY), purpose="quests")
        assert (row["status"], row["reason"], row["offered_quest_id"]) == ("done", None, b)
        assert '"quests"' not in str(row["actions"]) and "'quests'" not in str(row["actions"])
        assert len(prompts_of(client)) == 1 and "[" not in (await npc_posts(db))[-1]["content"]
        assert await _offer(db) == (SINGLE, b)

    async def test_a_chat_keeps_the_quests_button(self, db, ai):
        await _quests(db, "А-дело")
        _c, row = await self._run(db, ai, resp(GOOD_REPLY + "\n[задание 0]"), resp(GOOD_MEMORY))
        assert row["offered_quest_id"] is None and row["reason"] is None and "quests" in str(row["actions"])

    @pytest.mark.parametrize("first", ["", "\n[задание 9]", "\n[задание 0]"])
    async def test_one_retry_then_good(self, db, ai, first):
        [a] = await _quests(db, "А-дело")
        client, row = await self._run(db, ai, resp(GOOD_REPLY + first), resp(GOOD_REPLY + "\n[задание 1]"),
                                      resp(GOOD_MEMORY), purpose="quests")
        assert (row["status"], row["offered_quest_id"]) == ("done", a) and row["retried"]
        assert len(prompts_of(client)) == 2 and len(await npc_posts(db)) == 1

    @pytest.mark.parametrize("second", [
        resp(GOOD_REPLY + "\n[задание 7]"), resp(GOOD_REPLY), resp("коротко"), resp("", stop="refusal"),
        resp(GOOD_REPLY, stop="max_tokens"), RuntimeError("api")],
        ids=["bad", "none", "invalid", "refusal", "max_tokens", "error"])
    async def test_twice_untagged_publishes_and_opens_the_list(self, db, ai, second):
        await _quests(db, "А-дело", "Б-дело")
        client, row = await self._run(db, ai, resp(GOOD_REPLY), second, resp(GOOD_MEMORY), purpose="quests")
        assert (row["status"], row["reason"], row["offered_quest_id"]) == ("done", "offer_untagged", None)
        assert len(prompts_of(client)) == 2
        [post] = await npc_posts(db)
        assert post["content"] == prompts.reply_to_html(GOOD_REPLY)
        assert await _offer(db) == (OPEN, None) and len(await _list(db)) == 2

    async def test_a_bad_text_then_an_untagged_one(self, db, ai):
        await _quests(db, "А-дело")
        _c, row = await self._run(db, ai, resp("коротко\n[задание 1]"), resp(GOOD_REPLY), resp(GOOD_MEMORY))
        assert (row["status"], row["reason"]) == ("done", "offer_untagged")
        assert (await npc_posts(db))[0]["content"] == prompts.reply_to_html(GOOD_REPLY)

    async def test_no_valid_text_at_all(self, db, ai):
        await _quests(db, "А-дело")
        _c, row = await self._run(db, ai, resp("коротко\n[задание 1]"), resp("коротко"))
        assert row["status"] == "failed" and await npc_posts(db) == [] and await _offer(db) == (OPEN, None)

    async def test_an_offer_named_in_the_text_but_tagged_zero(self, db, ai):
        [a] = await _quests(db, "Волчья тропа")
        body = GOOD_REPLY + " Зовётся это дело «Волчья тропа»."
        client, row = await self._run(db, ai, resp(body + "\n[задание 0]"), resp(body + "\n[задание 1]"),
                                      resp(GOOD_MEMORY))
        assert row["offered_quest_id"] == a and len(prompts_of(client)) == 2

    async def test_nothing_to_offer_no_line_needed(self, db, ai):
        client, row = await self._run(db, ai, resp(GOOD_REPLY), resp(GOOD_MEMORY), purpose="chat")
        assert (row["status"], row["reason"]) == ("done", None) and len(prompts_of(client)) == 1

    async def test_the_prompt_names_the_current_offer(self, db, ai):
        a, _b = await _quests(db, "А-дело", "Б-дело")
        await _reply(db, quest=a)
        client, _row = await self._run(db, ai, resp(GOOD_REPLY + "\n[задание 0]"), resp(GOOD_MEMORY))
        assert "сейчас ты уже предлагаешь ему [З1] «А-дело»" in prompts_of(client)[0]


class TestRotation:

    async def test_the_ninth_quest_gets_its_turn(self, db, ai):
        ids = await _quests(db, *[f"Дело {i}" for i in range(1, 12)])

        async def _shown():
            return [q.quest_id for q in await npc_ai_context._offerable_quests(db, NPC, CHAR)]
        assert await _shown() == ids[:8]
        for q in ids[:3]:
            await _reply(db, quest=q)
        shown = await _shown()
        assert len(shown) == 8 and set(ids[3:]) - {ids[10]} <= set(shown)  # never offered ones first …
        assert ids[2] in shown  # … and the current offer always stays
        for q in ids[3:10]:
            await _reply(db, quest=q)
        assert ids[10] in await _shown()

    async def test_every_quest_is_offered_within_a_full_round(self, db, ai):
        ids = await _quests(db, *[f"Дело {i}" for i in range(1, 12)])
        offered = []
        for _ in ids:
            shown = [q.quest_id for q in await npc_ai_context._offerable_quests(db, NPC, CHAR)]
            fresh = next((q for q in shown if q not in offered), None)
            assert fresh is not None
            offered.append(fresh)
            await _reply(db, quest=fresh)
        assert sorted(offered) == sorted(ids)

    async def test_numbers_are_dense_and_map_back(self, db, ai):
        a, b = await _quests(db, "А", "Б")
        quests = await npc_ai_context._offerable_quests(db, NPC, CHAR)
        assert [(q.number, q.quest_id) for q in quests] == [(1, a), (2, b)]
