"""FEAT-219 QA task #9 — admin side of stage A (§3.1–§3.4, §3.7): chains (self-reference, unknown ids, cycles,
None/[] semantics, delete of a link 409), turn-in NPC validation, reward options (0 / 1 / 2–6, diff by id,
bounds), objective params (whitelist per type, location xor region, ranges, existence checks, progress reset on
a params change), admin `warnings`, injection-like strings stored verbatim, and the route guards.
"""

import os
import sys
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import auth_http  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402
from database import get_db  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, DUNGEON, HERB, LOC_A, MOB, NPC, NPC_B, NPC_DEAD, NPC_UNPLACED, OTHER_CHAR, PROFESSION, REGION_A, RING,
    SWORD, db, event_loop, option, prereq, quest, scalar,
)

INJECTION = "x' OR '1'='1'; DROP TABLE quests; --"


def _obj(otype, target=None, params=None, **extra):
    data = {"description": "d", "objective_type": otype, "target_id": target, "params": params}
    data.update(extra)
    return data


def _opt(**kw):
    return schemas.RewardOptionWrite(**kw).dict()


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


# ═══════════════════════════════════════════════════════════════════════════════ schema: params

class TestObjectiveParamsSchema:

    @pytest.mark.parametrize("otype, target, params, expected", [
        ("rp_post", None, None, {"min_chars": 300}),
        ("rp_post", 1, {"min_chars": "500", "intent": "npc_dialogue", "intent_target_id": 9},
         {"min_chars": 500, "intent": "npc_dialogue", "intent_target_id": 9}),
        ("rp_post", None, {"min_chars": 20000}, {"min_chars": 20000}),
        ("rp_post", None, {"intent": None, "intent_target_id": ""}, {"min_chars": 300}),   # empties dropped
        ("craft_item", None, {"profession_id": 2}, {"profession_id": 2}),
        ("craft_item", SWORD, {}, None),
        ("gather_resource", None, {"skill_slug": "herbalism"}, {"skill_slug": "herbalism"}),
        ("complete_dungeon", 3, None, None),
        ("kill_mob", 4, {"location_id": 1}, {"location_id": 1}),
        ("kill_mob_any", None, {"region_id": 501}, {"region_id": 501}),
        ("kill_mob_tier", 2, {"region_id": 501}, {"region_id": 501}),
        ("defeat_npc", None, {"location_id": 2.0}, {"location_id": 2}),
        ("defeat_any", None, None, None),
        ("escort_caravan", None, {"from_region_id": 501, "to_region_id": 502},
         {"from_region_id": 501, "to_region_id": 502}),
        ("deliver_cargo", None, {"to_region_id": 502}, {"to_region_id": 502}),
    ])
    def test_valid(self, otype, target, params, expected):
        obj = schemas.QuestObjectiveCreate(**_obj(otype, target, params))
        assert obj.params == expected

    @pytest.mark.parametrize("otype, target, params, message", [
        ("rp_post", None, {"min_chars": 299}, "min_chars"),
        ("rp_post", None, {"min_chars": 20001}, "min_chars"),
        ("rp_post", None, {"intent": "teleport"}, "Неизвестное намерение"),
        ("rp_post", None, {"intent": INJECTION}, "Неизвестное намерение"),
        ("rp_post", None, {"intent_target_id": 9}, "только вместе с намерением"),
        ("rp_post", None, {"location_id": 1}, "Недопустимые параметры"),
        ("craft_item", None, {"skill_slug": "mining"}, "Недопустимые параметры"),
        ("craft_item", None, {"profession_id": 0}, "profession_id"),
        ("craft_item", None, {"profession_id": True}, "целое число"),
        ("craft_item", None, {"profession_id": "1; DROP TABLE items"}, "целое число"),
        ("gather_resource", None, {"skill_slug": "alchemy"}, "Неизвестная профессия добычи"),
        ("kill_mob_any", None, {"location_id": 1, "region_id": 501}, "либо локацию, либо регион"),
        ("kill_mob_any", None, {"to_region_id": 501}, "Недопустимые параметры"),
        ("escort_caravan", None, {"region_id": 501}, "Недопустимые параметры"),
        ("deliver_cargo", None, {"from_region_id": 501}, "Недопустимые параметры"),
        ("custom", None, {"location_id": 1}, "Недопустимые параметры"),
        ("collect", HERB, {"x": 1}, "Недопустимые параметры"),
        ("escort_caravan", 5, None, "цель не указывается"),
        ("deliver_cargo", 5, None, "цель не указывается"),
    ])
    def test_invalid(self, otype, target, params, message):
        with pytest.raises(ValidationError) as exc:
            schemas.QuestObjectiveCreate(**_obj(otype, target, params))
        assert message in str(exc.value)

    def test_params_must_be_an_object(self):
        with pytest.raises(ValidationError):
            schemas.QuestObjectiveCreate(**_obj("rp_post", None, ["min_chars"]))


# ═══════════════════════════════════════════════════════════════════════════════ schema: quest fields

class TestQuestFieldsSchema:

    def _create(self, **kw):
        return schemas.QuestCreate(npc_id=NPC, title="Т", **kw)

    def test_defaults(self):
        q = self._create()
        assert (q.turn_in_mode, q.turn_in_npc_id, q.prerequisite_quest_ids, q.reward_options) == \
            ("journal", None, None, None)

    def test_prerequisites_dedup_and_bounds(self):
        assert self._create(prerequisite_quest_ids=[3, 3, 4]).prerequisite_quest_ids == [3, 4]
        assert self._create(prerequisite_quest_ids=[]).prerequisite_quest_ids == []
        assert len(self._create(prerequisite_quest_ids=list(range(1, 11))).prerequisite_quest_ids) == 10
        for bad in ([0], [-1], list(range(1, 12))):
            with pytest.raises(ValidationError):
                self._create(prerequisite_quest_ids=bad)

    @pytest.mark.parametrize("count, ok", [(0, True), (1, False), (2, True), (6, True), (7, False)])
    def test_option_count(self, count, ok):
        options = [{"reward_currency": 1}] * count
        if ok:
            assert len(self._create(reward_options=options).reward_options) == count
            assert len(schemas.QuestUpdate(reward_options=options).reward_options) == count
        else:
            with pytest.raises(ValidationError) as exc:
                self._create(reward_options=options)
            assert ("хотя бы два" if count == 1 else "Не больше 6") in str(exc.value)

    @pytest.mark.parametrize("option, message", [
        ({}, "Вариант награды пуст"),
        ({"reward_currency": 0, "reward_exp": 0, "reward_items": None}, "Вариант награды пуст"),
        ({"reward_currency": -1}, ""),
        ({"reward_currency": 1_000_001}, ""),
        ({"reward_exp": 1_000_001}, ""),
        ({"reward_items": [{"item_id": 1, "quantity": 0}]}, ""),
        ({"reward_items": [{"item_id": 1, "quantity": 1001}]}, ""),
        ({"reward_items": [{"item_id": 0}]}, ""),
        ({"reward_items": [{"item_id": i} for i in range(1, 7)]}, ""),
        ({"reward_currency": 1, "title": "x" * 101}, ""),
    ])
    def test_option_bounds(self, option, message):
        with pytest.raises(ValidationError) as exc:
            schemas.RewardOptionWrite(**option)
        assert message in str(exc.value)

    def test_option_title_is_stripped_and_items_default(self):
        opt = schemas.RewardOptionWrite(title="  ", reward_exp=5, reward_items=None)
        assert (opt.title, opt.reward_items) == (None, [])

    def test_turn_in_mode(self):
        with pytest.raises(ValidationError):
            self._create(turn_in_mode="mail")
        with pytest.raises(ValidationError) as exc:
            self._create(turn_in_mode="journal", turn_in_npc_id=NPC_B)
        assert "только при сдаче у НПС" in str(exc.value)
        with pytest.raises(ValidationError):
            schemas.QuestUpdate(turn_in_mode="journal", turn_in_npc_id=NPC_B)
        assert self._create(turn_in_mode="npc", turn_in_npc_id=NPC_B).turn_in_npc_id == NPC_B
        with pytest.raises(ValidationError):
            self._create(turn_in_mode="npc", turn_in_npc_id=0)


# ═════════════════════════════════════════════════════════════════════════════════════ crud: create

def _payload(**kw):
    data = schemas.QuestCreate(npc_id=NPC, title=kw.pop("title", "Новый"), **kw).dict()
    data["objectives"] = [o for o in data["objectives"]]
    return data


class TestCreateAndView:

    async def test_round_trip_of_every_new_field(self, db):
        await quest(db, 1, active=False, title="Первый")
        created = await crud.create_quest(db, _payload(
            prerequisite_quest_ids=[1], turn_in_mode="npc", turn_in_npc_id=NPC_B,
            objectives=[_obj("rp_post", LOC_A, {"min_chars": 500, "intent": "npc_dialogue"}),
                        _obj("kill_mob_any", None, {"region_id": REGION_A})],
            reward_options=[{"title": "Кошель", "reward_currency": 120},
                            {"title": "Кольцо", "reward_items": [{"item_id": RING, "quantity": 1}]}]))
        view = schemas.QuestRead(**await crud.quest_admin_view(db, created)).dict()
        assert view["prerequisite_quest_ids"] == [1]
        assert (view["turn_in_mode"], view["turn_in_npc_id"], view["warnings"]) == ("npc", NPC_B, [])
        assert [o["params"] for o in view["objectives"]] == [
            {"min_chars": 500, "intent": "npc_dialogue"}, {"region_id": REGION_A}]
        assert [(o["title"], o["reward_currency"]) for o in view["reward_options"]] == [("Кошель", 120), ("Кольцо", 0)]
        assert view["reward_options"][1]["reward_items"] == [
            {"item_id": RING, "quantity": 1, "item_name": "Кольцо", "item_image": "ring.png"}]

    async def test_unknown_prerequisite_is_422(self, db):
        assert await _refused(crud.create_quest(db, _payload(prerequisite_quest_ids=[999]))) == (
            422, "Предыдущий квест не найден: id 999")
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 0

    @pytest.mark.parametrize("npc_id", [777, OTHER_CHAR])
    async def test_turn_in_npc_must_be_an_existing_npc(self, db, npc_id):
        assert await _refused(crud.create_quest(db, _payload(turn_in_mode="npc", turn_in_npc_id=npc_id))) == (
            422, "НПС для сдачи не найден")

    async def test_option_item_must_exist(self, db):
        assert await _refused(crud.create_quest(db, _payload(reward_options=[
            {"reward_items": [{"item_id": 999}]}, {"reward_currency": 1}]))) == (
            422, "Предмет из варианта награды не найден: id 999")

    @pytest.mark.parametrize("objective, field, message", [
        (_obj("kill_mob_any", None, {"location_id": 999}), "location_id", "Локация не найдена"),
        (_obj("kill_mob_any", None, {"region_id": 999}), "region_id", "Регион не найден"),
        (_obj("escort_caravan", None, {"from_region_id": 999}), "from_region_id", "Регион отправления не найден"),
        (_obj("deliver_cargo", None, {"to_region_id": 999}), "to_region_id", "Регион назначения не найден"),
        (_obj("craft_item", None, {"profession_id": 999}), "profession_id", "Профессия не найдена"),
    ])
    async def test_param_references_must_exist(self, db, objective, field, message):
        status, detail = await _refused(crud.create_quest(db, _payload(objectives=[objective])))
        assert status == 422
        assert detail == [{"loc": ["body", "objectives", 0, "params", field], "msg": message,
                           "type": "value_error"}]

    @pytest.mark.parametrize("objective, message", [
        (_obj("rp_post", 999), "Локация не найдена"),
        (_obj("craft_item", 999), "Предмет не найден"),
        (_obj("gather_resource", 999), "Предмет не найден"),
        (_obj("complete_dungeon", 999), "Подземелье не найдено"),
    ])
    async def test_new_type_targets_must_exist(self, db, objective, message):
        status, detail = await _refused(crud.create_quest(db, _payload(objectives=[objective])))
        assert (status, detail[0]["loc"], detail[0]["msg"]) == (422, ["body", "objectives", 0, "target_id"], message)

    async def test_existing_refs_pass(self, db):
        created = await crud.create_quest(db, _payload(objectives=[
            _obj("complete_dungeon", DUNGEON), _obj("craft_item", SWORD, {"profession_id": PROFESSION}),
            _obj("kill_mob", MOB, {"location_id": LOC_A}),
            # intent_target_id is deliberately not checked (any id of the intent's target space)
            _obj("rp_post", None, {"intent": "combat", "intent_target_id": 123456})]))
        assert len(created.objectives) == 4

    async def test_injection_like_strings_are_stored_verbatim(self, db):
        created = await crud.create_quest(db, _payload(title=INJECTION, objectives=[
            {"description": INJECTION, "objective_type": "custom"}],
            reward_options=[{"title": INJECTION, "reward_currency": 1}, {"title": "<b>x</b>", "reward_exp": 1}]))
        view = await crud.quest_admin_view(db, created)
        assert view["title"] == INJECTION
        assert view["objectives"][0].description == INJECTION
        assert [o["title"] for o in view["reward_options"]] == [INJECTION, "<b>x</b>"]
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 1


# ═════════════════════════════════════════════════════════════════════════════════════ crud: update

class TestChains:

    async def _chain(self, db):
        for qid in (1, 2, 3):
            await quest(db, qid, active=False, title=f"Звено {qid}")

    async def test_self_reference(self, db):
        await self._chain(db)
        assert await _refused(crud.update_quest(db, 1, {"prerequisite_quest_ids": [1]})) == (
            422, "Квест не может требовать сам себя")

    async def test_two_step_cycle(self, db):
        await self._chain(db)
        await prereq(db, 2, 1)                                     # 2 needs 1
        assert await _refused(crud.update_quest(db, 1, {"prerequisite_quest_ids": [2]})) == (
            422, crud.MSG_PREREQ_CYCLE)
        assert await scalar(db, "SELECT COUNT(*) FROM quest_prerequisites WHERE quest_id = 1") == 0

    async def test_three_step_cycle(self, db):
        await self._chain(db)
        await prereq(db, 2, 1)
        await prereq(db, 3, 2)
        assert (await _refused(crud.update_quest(db, 1, {"prerequisite_quest_ids": [3]})))[0] == 422

    async def test_diamond_is_not_a_cycle(self, db):
        await self._chain(db)
        await quest(db, 4, active=False)
        await prereq(db, 2, 1)
        await prereq(db, 3, 1)
        await crud.update_quest(db, 4, {"prerequisite_quest_ids": [2, 3]})
        assert (await crud.quest_prerequisite_map(db, [4]))[4] == [2, 3]

    async def test_none_keeps_and_empty_clears(self, db):
        await self._chain(db)
        await crud.update_quest(db, 3, {"prerequisite_quest_ids": [1, 2]})
        await crud.update_quest(db, 3, {"title": "Новое имя"})
        assert (await crud.quest_prerequisite_map(db, [3]))[3] == [1, 2]
        await crud.update_quest(db, 3, {"prerequisite_quest_ids": [2]})
        assert (await crud.quest_prerequisite_map(db, [3]))[3] == [2]
        await crud.update_quest(db, 3, {"prerequisite_quest_ids": []})
        assert await crud.quest_prerequisite_map(db, [3]) == {}

    async def test_delete_of_a_link_is_409(self, db):
        await self._chain(db)
        await prereq(db, 2, 1)
        await prereq(db, 3, 1)
        assert await _refused(crud.delete_quest(db, 1)) == (409, "Квест нужен для цепочки: «Звено 2», «Звено 3»")
        assert await scalar(db, "SELECT COUNT(*) FROM quests WHERE id = 1") == 1
        # the dependent quest may go (its own links cascade), then the former link too
        assert await crud.delete_quest(db, 2) is True
        await db.execute(text("DELETE FROM quest_prerequisites WHERE quest_id = 2"))  # SQLite: no FK cascade
        await db.commit()
        await crud.delete_quest(db, 3)
        await db.execute(text("DELETE FROM quest_prerequisites WHERE quest_id = 3"))
        await db.commit()
        assert await crud.delete_quest(db, 1) is True


class TestTurnInUpdate:

    async def test_switch_to_journal_drops_the_npc(self, db):
        await quest(db, 1, active=False, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        updated = await crud.update_quest(db, 1, {"turn_in_mode": "journal"})
        assert (updated.turn_in_mode, updated.turn_in_npc_id) == ("journal", None)

    async def test_title_edit_keeps_the_npc(self, db):
        await quest(db, 1, active=False, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        updated = await crud.update_quest(db, 1, {"title": "Другое"})
        assert (updated.turn_in_mode, updated.turn_in_npc_id) == ("npc", NPC_B)

    async def test_npc_id_on_a_journal_quest_is_422(self, db):
        await quest(db, 1, active=False)
        assert await _refused(crud.update_quest(db, 1, {"turn_in_npc_id": NPC_B})) == (
            422, "НПС для сдачи указывается только при сдаче у НПС")

    async def test_unknown_npc_on_update_is_422(self, db):
        await quest(db, 1, active=False)
        assert await _refused(crud.update_quest(db, 1, {"turn_in_mode": "npc", "turn_in_npc_id": 777})) == (
            422, "НПС для сдачи не найден")


class TestOptionsDiff:

    async def test_update_insert_delete_by_id(self, db):
        await quest(db, 1, active=False)
        await quest(db, 2, active=False)
        await option(db, 7, 1, title="А", currency=1)
        await option(db, 8, 1, title="Б", currency=2)
        await option(db, 9, 2, title="Чужой", currency=3)
        await crud.update_quest(db, 1, {"reward_options": [
            _opt(id=8, title="Б2", reward_exp=5), _opt(id=9, title="Новый из чужого id", reward_currency=4),
            _opt(title="Новый", reward_items=[{"item_id": HERB, "quantity": 3}])]})
        rows = (await db.execute(text("SELECT id, quest_id, title, reward_currency, reward_exp FROM "
                                      "quest_reward_options ORDER BY id"))).fetchall()
        by_title = {r[2]: tuple(r) for r in rows}
        assert by_title["Б2"] == (8, 1, "Б2", 0, 5), "matched by id -> updated in place"
        assert "А" not in by_title, "missing -> deleted"
        assert by_title["Чужой"] == (9, 2, "Чужой", 3, 0), "another quest's option untouched"
        assert by_title["Новый из чужого id"][0] not in (7, 8, 9)
        assert by_title["Новый"][1] == 1

    async def test_none_keeps_and_empty_clears(self, db):
        await quest(db, 1, active=False)
        await option(db, 7, 1, currency=1)
        await option(db, 8, 1, currency=2)
        await crud.update_quest(db, 1, {"title": "x"})
        assert await scalar(db, "SELECT COUNT(*) FROM quest_reward_options") == 2
        await crud.update_quest(db, 1, {"reward_options": []})
        assert await scalar(db, "SELECT COUNT(*) FROM quest_reward_options") == 0


class TestParamsChangeResetsProgress:

    async def _seed(self, db):
        await quest(db, 1, [(11, "kill_mob_any", None, 5, False), (12, "rp_post", None, 2, False)])
        await db.execute(text("UPDATE quest_objectives SET params = :p WHERE id = 11"), {"p": '{"region_id": 501}'})
        await db.execute(text("UPDATE quest_objectives SET params = :p WHERE id = 12"), {"p": '{"min_chars": 300}'})
        await db.execute(text("UPDATE character_quest_progress SET current_count = 3"))
        await db.commit()

    def _payload(self, region, chars=300):
        return [{"id": 11, "description": "Цель 11", "objective_type": "kill_mob_any", "target_count": 5,
                 "params": {"region_id": region}},
                {"id": 12, "description": "Цель 12", "objective_type": "rp_post", "target_count": 2,
                 "params": {"min_chars": chars}}]

    async def _counts(self, db):
        return dict((await db.execute(text(
            "SELECT objective_id, current_count FROM character_quest_progress"))).fetchall())

    async def test_unchanged_params_keep_progress(self, db):
        await self._seed(db)
        await crud.update_quest(db, 1, {"objectives": self._payload(501)})
        assert await self._counts(db) == {11: 3, 12: 3}

    async def test_changed_params_reset_only_that_objective(self, db):
        await self._seed(db)
        await crud.update_quest(db, 1, {"objectives": self._payload(502)})
        assert await self._counts(db) == {11: 0, 12: 3}

    async def test_rp_post_new_min_chars_resets(self, db):
        await self._seed(db)
        await crud.update_quest(db, 1, {"objectives": self._payload(501, chars=900)})
        assert await self._counts(db) == {11: 3, 12: 0}


class TestWarnings:

    @pytest.mark.parametrize("npc_id, setup, warning", [
        (NPC_DEAD, None, "НПС для сдачи мёртв — игроки сдают из журнала"),
        (NPC_UNPLACED, None, "НПС для сдачи не стоит ни в одной локации"),
        (NPC_B, "DELETE FROM characters WHERE id = 10", "НПС для сдачи удалён"),
        (NPC_B, None, None),
    ])
    async def test_turn_in_npc(self, db, npc_id, setup, warning):
        await quest(db, 1, active=False, turn_in_mode="npc", turn_in_npc_id=npc_id)
        if setup:
            await db.execute(text(setup))
            await db.commit()
        view = await crud.quest_admin_view(db, await crud.get_quest_by_id(db, 1))
        assert view["warnings"] == ([warning] if warning else [])
        listed = await crud.quest_admin_list_view(db, await crud.get_quests_admin(db))
        assert listed[0]["warnings"] == view["warnings"]

    async def test_giver_as_turn_in_npc_dead(self, db):
        await quest(db, 1, active=False, npc_id=NPC_DEAD, turn_in_mode="npc")
        view = await crud.quest_admin_view(db, await crud.get_quest_by_id(db, 1))
        assert view["warnings"] == ["НПС для сдачи мёртв — игроки сдают из журнала"]

    async def test_inactive_previous_quest(self, db):
        await quest(db, 1, active=False, title="Старый", is_active=False)
        await quest(db, 2, active=False)
        await prereq(db, 2, 1)
        view = await crud.quest_admin_view(db, await crud.get_quest_by_id(db, 2))
        assert view["warnings"] == ["Предыдущий квест «Старый» выключен — цепочка недоступна"]

    async def test_journal_quest_has_no_warnings(self, db):
        await quest(db, 1, active=False)
        assert (await crud.quest_admin_view(db, await crud.get_quest_by_id(db, 1)))["warnings"] == []


# ══════════════════════════════════════════════════════════════════════════════════════ route guards

@pytest.fixture()
def http():
    async def _fake_db():
        yield SimpleNamespace()
    main.app.dependency_overrides[get_db] = _fake_db
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.clear()


class TestAdminRouteGuards:

    ROUTES = [("post", "/locations/admin/quests", {"npc_id": NPC, "title": "x"}),
              ("put", "/locations/admin/quests/1", {"title": "x"}),
              ("delete", "/locations/admin/quests/1", None),
              ("get", "/locations/admin/quests/1", None),
              ("get", "/locations/admin/quests", None)]

    @pytest.mark.parametrize("method, url, body", ROUTES)
    def test_no_token_is_401(self, http, method, url, body):
        kwargs = {"json": body} if body is not None else {}
        assert getattr(http, method)(url, **kwargs).status_code == 401

    @pytest.mark.parametrize("method, url, body", ROUTES)
    def test_player_is_403(self, http, method, url, body):
        main.app.dependency_overrides[auth_http.get_current_user_via_http] = \
            lambda: auth_http.UserRead(id=5, username="p", role="user", permissions=[])
        kwargs = {"json": body} if body is not None else {}
        assert getattr(http, method)(url, **kwargs).status_code == 403

    async def test_regions_lookup(self, db):
        assert await main.regions_lookup(session=db) == [
            {"id": REGION_A, "name": "Долина", "country_id": 1},
            {"id": 502, "name": "Предгорья", "country_id": 1}]  # FEAT-279 added country_id
