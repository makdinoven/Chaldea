"""FEAT-220 QA task #6 — dialogue option conditions (§3.3), extending `test_dialogue_branch_choose.py`.

* every condition kind (8) met / unmet, with and without «НЕ», and its text;
* reputation (region of the dialogue NPC / explicit / region-less NPC = open) and fame;
* faction quests masked in every text; dangling references (quest / stage / item gone, stage of another
  quest, malformed stored params) are unmet whatever «НЕ» says;
* per-character visibility (hidden / locked with every unmet reason, none without a character, `is_end`
  over the visible options, an effect that cannot apply hides even a show-locked option);
* `choose` gate rules: plain answers unchanged (no character, no gate), conditional answers need a
  character, the NPC gate + tier, a server-side re-check (hidden option id -> 403);
* reads are batched (one query per kind for a whole node); private access of the character.
"""

import os
import sys
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import event, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import quest_requirements as qr  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, LOC_A, NPC, NPC_B, NPC_UNPLACED, OTHER_CHAR, REGION_A, REGION_B, RING, SWORD, bag, completed, db,
    event_loop, quest, scalar, user,
)
from feat257_helpers import decide  # noqa: E402
from stage220_helpers import (  # noqa: E402
    INJECTION, accept, batch, choose, cond, create_amulet, create_quest, create_tree, current, dialogue_patches,
    effect, get_dialogue, kill, obj, refused, stage, staged_ids, texts,
)
from test_quest_requirements import fame, reputation  # noqa: E402,F401  (fixtures)

TITLE = "Амулет у дороги"
Q_LABEL = f"задание «{TITLE}»"


async def _eval(db, *conditions, character_id=CHAR, npc_id=NPC):
    ctx = qr.RequirementContext(db, character_id)
    reqs = crud._condition_requirements(list(conditions), npc_id)
    return [(r.text, r.met) for r in await qr.evaluate(ctx, reqs, dialogue=True)]


def _both(kind, **params):
    return [cond(kind, **params), cond(kind, not_=True, **params)]


# ══════════════════════════════════════════════════════════════════════════════ condition kinds × «НЕ»

class TestKinds:

    async def test_quest_completed(self, db):
        qid = await create_amulet(db)
        assert await _eval(db, *_both("quest_completed", quest_id=qid)) == [
            (f"{Q_LABEL} выполнено", False), (f"{Q_LABEL} ещё не выполнено", True)]
        await completed(db, 90, qid)
        assert await _eval(db, *_both("quest_completed", quest_id=qid)) == [
            (f"{Q_LABEL} выполнено", True), (f"{Q_LABEL} ещё не выполнено", False)]

    async def test_quest_active(self, db):
        qid = await create_amulet(db)
        assert await _eval(db, *_both("quest_active", quest_id=qid)) == [
            (f"взято {Q_LABEL}", False), (f"{Q_LABEL} не взято", True)]
        await accept(db, qid)
        assert [m for _t, m in await _eval(db, *_both("quest_active", quest_id=qid))] == [True, False]

    async def test_quest_stage(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        both = _both("quest_stage", quest_id=qid, stage_id=sids["Развилка"])
        assert await _eval(db, *both) == [(f"{Q_LABEL}: этап «Развилка»", False),
                                          (f"{Q_LABEL} не на этапе «Развилка»", True)]  # not taken
        await accept(db, qid)
        assert [m for _t, m in await _eval(db, *both)] == [False, True]  # on Находка
        await batch(db, [kill(), kill()])
        assert [m for _t, m in await _eval(db, *both)] == [True, False]

    async def test_quest_ending(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        both = _both("quest_ending", quest_id=qid, stage_id=sids["Выгода"])
        assert await _eval(db, *both) == [(f"{Q_LABEL} завершено: «Амулет продан скупщику»", False),
                                          (f"{Q_LABEL} не завершено так: «Амулет продан скупщику»", True)]
        await completed(db, 90, qid)  # completed on the other ending
        await db.execute(text("UPDATE character_quests SET ending_stage_id = :s WHERE id = 90"),
                         {"s": sids["Верность"]})
        await db.commit()
        assert [m for _t, m in await _eval(db, *both)] == [False, True]
        await completed(db, 91, qid, completed_at="2026-12-02 10:00:00")  # a repeat run ends on Выгода
        await db.execute(text("UPDATE character_quests SET ending_stage_id = :s WHERE id = 91"), {"s": sids["Выгода"]})
        await db.commit()
        assert [m for _t, m in await _eval(db, *both)] == [True, False]

    async def test_ending_condition_without_ending_title_uses_the_stage_title(self, db):
        qid = await create_quest(db, [stage("Тихий финал", True)], [obj("custom", 0)], title=TITLE)
        sids, _ = await staged_ids(db, qid)
        assert await _eval(db, cond("quest_ending", quest_id=qid, stage_id=sids["Тихий финал"])) == [
            (f"{Q_LABEL} завершено: «Тихий финал»", False)]

    async def test_has_item_bag_only_and_quantity(self, db):
        await bag(db, SWORD, 1)
        await bag(db, SWORD, 1)  # two stacks are summed
        await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, 5)"),
                         {"c": OTHER_CHAR, "i": RING})  # somebody else's bag does not count
        await db.commit()
        assert await _eval(db, *_both("has_item", item_id=SWORD, quantity=2), *_both("has_item", item_id=RING)) == [
            ("предмет «Меч» ×2", True), ("предмета «Меч» меньше 2", False),
            ("предмет «Кольцо»", False), ("нет предмета «Кольцо»", True)]

    async def test_min_level(self, db):
        assert await _eval(db, *_both("min_level", level=10), *_both("min_level", level=11)) == [
            ("уровень 10", True), ("уровень ниже 10", False), ("уровень 11", False), ("уровень ниже 11", True)]

    async def test_min_level_one(self, db):
        # «уровень 1» is not a requirement (always met, not listed); «ниже 1» can never be met
        assert await _eval(db, *_both("min_level", level=1)) == [("уровень ниже 1", False)]

    async def test_reputation_in_the_dialogue_npcs_region(self, db, reputation):
        reputation[REGION_A] = 150   # NPC stands in region A
        reputation[REGION_B] = -500
        assert await _eval(db, *_both("reputation_tier", tier="familiar")) == [
            ("репутация в крае: Знакомое лицо", True), ("репутация в крае ниже: Знакомое лицо", False)]
        assert await _eval(db, *_both("reputation_tier", tier="familiar"), npc_id=NPC_B) == [
            ("репутация в крае: Знакомое лицо", False), ("репутация в крае ниже: Знакомое лицо", True)]

    async def test_reputation_with_an_explicit_region(self, db, reputation):
        reputation[REGION_B] = 350
        assert [m for _t, m in await _eval(db, *_both("reputation_tier", tier="trusted", region_id=REGION_B))] == [
            True, False]

    async def test_reputation_without_a_region_is_open_even_negated(self, db, reputation):
        assert await _eval(db, *_both("reputation_tier", tier="legend"), npc_id=NPC_UNPLACED) == []
        assert await _eval(db, *_both("reputation_tier", tier="no_such_tier")) == []

    async def test_fame(self, db, fame):
        fame["value"] = 60
        assert await _eval(db, *_both("fame_tier", tier="familiar"), *_both("fame_tier", tier="known")) == [
            ("слава: Знакомое имя", True), ("слава ниже: Знакомое имя", False),
            ("слава: Известный", False), ("слава ниже: Известный", True)]

    async def test_all_of_and_locked_reason(self, db):
        qid = await create_amulet(db)
        results = await qr.evaluate(qr.RequirementContext(db, CHAR), crud._condition_requirements([
            cond("min_level", level=5), cond("min_level", level=50), cond("quest_active", quest_id=qid),
            cond("has_item", item_id=SWORD)], NPC), dialogue=True)
        assert qr.locked_reason(results) == f"Нужно: уровень 50; взято {Q_LABEL}; предмет «Меч»"


class TestMaskingAndDangling:

    async def test_faction_quest_is_secret_in_every_kind(self, db):
        qid = await create_amulet(db, title="Тайный приказ")
        await db.execute(text("UPDATE quests SET faction_id = 3 WHERE id = :q"), {"q": qid})
        await db.commit()
        sids, _ = await staged_ids(db, qid)
        results = await _eval(db, *_both("quest_completed", quest_id=qid), *_both("quest_active", quest_id=qid),
                              *_both("quest_stage", quest_id=qid, stage_id=sids["Развилка"]),
                              *_both("quest_ending", quest_id=qid, stage_id=sids["Выгода"]))
        assert [t for t, _m in results] == [
            "секретное задание выполнено", "секретное задание ещё не выполнено",
            "взято секретное задание", "секретное задание не взято",
            "секретное задание: нужный этап", "секретное задание не на нужном этапе",
            "секретное задание завершено нужным образом", "секретное задание завершено не так"]
        assert not any("Тайный" in t or "Развилка" in t or "Амулет" in t for t, _m in results)

    async def test_dangling_references_are_unmet_both_ways(self, db):
        qid = await create_amulet(db)
        other = await create_amulet(db, title="Другой")
        foreign_stage = (await staged_ids(db, other))[0]["Выгода"]
        sids, _ = await staged_ids(db, qid)
        conditions = [*_both("quest_completed", quest_id=99999), *_both("quest_active", quest_id=99999),
                      *_both("quest_stage", quest_id=qid, stage_id=99999),
                      *_both("quest_stage", quest_id=qid, stage_id=foreign_stage),
                      *_both("quest_ending", quest_id=99999, stage_id=sids["Выгода"]),
                      *_both("has_item", item_id=99999)]
        results = await _eval(db, *conditions)
        assert results == [(qr.TEXT_UNAVAILABLE, False)] * len(conditions)

    @pytest.mark.parametrize("raw", [
        {"kind": "quest_active", "quest_id": INJECTION},
        {"kind": "quest_stage", "quest_id": "1 OR 1=1", "stage_id": 1},
        {"kind": "has_item", "item_id": "31; DELETE FROM items", "not": True},
        {"kind": "quest_ending"},
        {"kind": "quest_active", "quest_id": -5, "not": True},
    ])
    async def test_malformed_stored_params_are_unmet(self, db, raw):
        await bag(db, HERB, 3)
        assert await _eval(db, raw) == [(qr.TEXT_UNAVAILABLE, False)]
        assert await scalar(db, "SELECT COUNT(*) FROM items") == 3

    async def test_injection_like_tier_is_open_and_harmless(self, db, reputation, fame):
        # the admin save rejects it (422); a stored legacy value is an unknown tier = open (FEAT-219 rule)
        assert await _eval(db, {"kind": "reputation_tier", "tier": INJECTION},
                           {"kind": "fame_tier", "tier": INJECTION, "not": True}) == []

    async def test_unknown_kind_is_ignored(self, db):
        assert await _eval(db, {"kind": "no_such", "quest_id": 1}, {"kind": "min_level", "level": 5}) == [
            ("уровень 5", True)]


# ═══════════════════════════════════════════════════════════════════════════════════════ visibility

async def _tree(db, qid, sids):
    return await create_tree(db, [
        {"npc_text": "Что скажешь?", "is_root": True, "options": [
            {"text": "Привет", "next_node_index": 1},
            {"text": "Секрет", "show_locked": True,
             "conditions": [cond("min_level", level=50), cond("has_item", item_id=SWORD, quantity=2),
                            cond("quest_active", quest_id=qid, not_=True)]},
            {"text": "Скрытое", "conditions": [cond("min_level", level=50)]},
            {"text": "Ветка с замком", "show_locked": True,
             "quest_effect": effect(qid, sids["Выгода"], [sids["Развилка"]])},
            {"text": "Для своих", "next_node_index": 1, "conditions": [cond("quest_active", quest_id=qid)]},
        ]},
        {"npc_text": "Дальше", "options": [
            {"text": "Только с мечом", "next_node_index": 0, "conditions": [cond("has_item", item_id=SWORD)]},
            {"text": "Пока"},
        ]},
    ])


class TestVisibility:

    async def test_locked_lists_every_unmet_reason_and_hidden_stays_hidden(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        await accept(db, qid)
        await _tree(db, qid, sids)
        node = await get_dialogue(db)
        assert texts(node) == ["Привет", "Секрет", "Для своих"]
        secret = node["options"][1]
        assert secret["locked"] is True
        assert secret["locked_reason"] == f"Нужно: уровень 50; предмет «Меч» ×2; {Q_LABEL} не взято"
        assert node["options"][0]["locked"] is False and node["options"][0]["locked_reason"] is None
        schemas.DialogueNodeResponse(**node)

    async def test_effect_that_cannot_apply_hides_even_a_locked_option(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        await _tree(db, qid, sids)
        assert "Ветка с замком" not in texts(await get_dialogue(db))  # quest not taken
        await accept(db, qid)
        assert "Ветка с замком" not in texts(await get_dialogue(db))  # not on the fork
        await batch(db, [kill(), kill()])
        assert "Ветка с замком" in texts(await get_dialogue(db))
        await db.execute(text("DELETE FROM quest_stages WHERE id = :s"), {"s": sids["Выгода"]})
        await db.commit()
        assert "Ветка с замком" not in texts(await get_dialogue(db))  # the target stage is gone

    async def test_without_a_character_only_plain_options(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        await _tree(db, qid, sids)
        node = await main.get_npc_dialogue(NPC, character_id=None, session=db, current_user=None)
        assert texts(node) == ["Привет"]
        assert node["is_end"] is False

    async def test_is_end_over_visible_options(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        _tree_id, ids, opts = await _tree(db, qid, sids)
        nxt = await choose(db, ids[0], opts["Привет"])
        assert texts(nxt) == ["Пока"] and nxt["is_end"] is True  # «Только с мечом» (the way back) is hidden
        await bag(db, SWORD, 1)
        nxt = await choose(db, ids[0], opts["Привет"])
        assert texts(nxt) == ["Только с мечом", "Пока"] and nxt["is_end"] is False

    async def test_plain_choose_without_a_character_hides_conditional_options_of_the_next_node(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        _tree_id, ids, opts = await _tree(db, qid, sids)
        await bag(db, SWORD, 1)
        nxt = await choose(db, ids[0], opts["Привет"], character_id=None)
        assert texts(nxt) == ["Пока"]

    async def test_options_of_another_npc_are_not_reachable(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        _tree_id, ids, opts = await _tree(db, qid, sids)
        assert await refused(choose(db, ids[0], opts["Привет"], npc_id=NPC_B)) == (404, "Узел диалога не найден")

    async def test_one_query_per_kind_for_a_whole_node(self, db):
        quests = [await create_amulet(db, title=f"Задание {i}") for i in range(3)]
        options = []
        for i, qid in enumerate(quests):
            sids, _ = await staged_ids(db, qid)
            options += [
                {"text": f"a{i}", "conditions": [cond("quest_active", quest_id=qid), cond("has_item", item_id=RING)]},
                {"text": f"b{i}", "show_locked": True,
                 "conditions": [cond("quest_stage", quest_id=qid, stage_id=sids["Развилка"]),
                                cond("quest_ending", quest_id=qid, stage_id=sids["Выгода"]),
                                cond("quest_completed", quest_id=qid), cond("has_item", item_id=SWORD)]},
            ]
        await create_tree(db, [{"npc_text": "?", "is_root": True, "options": options}])
        node = await crud.get_active_dialogue_for_npc(db, NPC)
        statements = []

        def _count(conn, cursor, statement, *args):
            statements.append(statement)

        engine = db.bind
        event.listen(engine.sync_engine, "before_cursor_execute", _count)
        try:
            await crud.filter_dialogue_options(db, node, CHAR, NPC)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _count)
        tables = [s.split(" FROM ")[1].split()[0] for s in statements if " FROM " in s]
        assert len(statements) <= 7, statements
        assert tables.count("quests") <= 1 and tables.count("quest_stages") <= 1
        assert tables.count("character_inventory") <= 1 and tables.count("items") <= 1


# ═══════════════════════════════════════════════════════════════════════════════════ choose gate rules

class TestChooseGate:

    async def _setup(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        await accept(db, qid)
        return await _tree(db, qid, sids)

    async def test_plain_answer_needs_no_character_and_no_gate(self, db):
        _t, ids, opts = await self._setup(db)
        result = await choose(db, ids[0], opts["Привет"], character_id=None, gate=False)
        assert result["npc_text"] == "Дальше" and result["quest_update"] is None

    async def test_plain_answer_with_a_character_still_has_no_gate(self, db):
        _t, ids, opts = await self._setup(db)
        result = await choose(db, ids[0], opts["Привет"], gate=False)
        assert result["npc_text"] == "Дальше"

    async def test_conditional_answer_without_a_character_is_400(self, db):
        _t, ids, opts = await self._setup(db)
        assert await refused(choose(db, ids[0], opts["Для своих"], character_id=None)) == (400, "Выберите персонажа")

    async def test_conditional_answer_needs_the_gate(self, db):
        _t, ids, opts = await self._setup(db)
        status, detail = await refused(choose(db, ids[0], opts["Для своих"], gate=False))
        assert status == 403 and "Диалог с НПС" in detail

    async def test_conditional_answer_checks_the_npc_tier(self, db):
        _t, ids, opts = await self._setup(db)
        tier = AsyncMock(side_effect=HTTPException(status_code=403, detail="Нужна репутация: Знакомое лицо"))
        with ExitStack() as stack:
            dialogue_patches(stack, tier=tier)
            with pytest.raises(HTTPException) as exc:
                await main.choose_dialogue_option(
                    NPC, ids[0], schemas.DialogueChooseRequest(option_id=opts["Для своих"], character_id=CHAR),
                    session=db, current_user=user())
        assert (exc.value.status_code, exc.value.detail) == (403, "Нужна репутация: Знакомое лицо")

    async def test_met_conditional_answer_navigates(self, db):
        _t, ids, opts = await self._setup(db)
        result = await choose(db, ids[0], opts["Для своих"])
        assert result["npc_text"] == "Дальше" and result["quest_update"] is None

    @pytest.mark.parametrize("option, detail", [
        ("Скрытое", "Этот ответ сейчас недоступен"),
        ("Секрет", "Этот ответ сейчас недоступен — Нужно: уровень 50; предмет «Меч» ×2; "
                   f"{Q_LABEL} не взято"),
    ])
    async def test_hidden_or_locked_option_id_is_403(self, db, option, detail):
        _t, ids, opts = await self._setup(db)
        assert await refused(choose(db, ids[0], opts[option])) == (403, detail)

    async def test_branch_not_applicable_is_409_not_silently_ignored(self, db):
        _t, ids, opts = await self._setup(db)  # on Находка, the branch is from Развилка
        assert await refused(decide(db, opts["Ветка с замком"])) == (409, "Выбор уже сделан")

    async def test_activity_lock_applies_to_every_answer_with_a_character(self, db):
        _t, ids, opts = await self._setup(db)
        lock = AsyncMock(side_effect=HTTPException(status_code=409, detail="Персонаж занят"))
        with ExitStack() as stack:
            dialogue_patches(stack)
            stack.enter_context(patch.object(main, "check_not_locked_for_quest", lock))  # FEAT-248
            with pytest.raises(HTTPException) as exc:
                await main.choose_dialogue_option(
                    NPC, ids[0], schemas.DialogueChooseRequest(option_id=opts["Привет"], character_id=CHAR),
                    session=db, current_user=user())
        assert exc.value.status_code == 409

    async def test_foreign_character_is_403_even_for_a_plain_answer(self, db):
        _t, ids, opts = await self._setup(db)
        status, _detail = await refused(choose(db, ids[0], opts["Привет"], character_id=OTHER_CHAR))
        assert status == 403

    async def test_get_with_a_foreign_character_is_private(self, db):
        await self._setup(db)
        with pytest.raises(HTTPException) as exc:
            await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=user(6))
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException) as exc:
            await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=None)
        assert exc.value.status_code in (401, 403)

    async def test_get_needs_the_npc_gate_with_a_character(self, db):
        await self._setup(db)
        with ExitStack() as stack:
            dialogue_patches(stack, gate=False)
            with pytest.raises(HTTPException) as exc:
                await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=user())
        assert exc.value.status_code == 403
