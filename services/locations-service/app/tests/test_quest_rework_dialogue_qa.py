"""FEAT-218 QA task #15 — dialogue-action gaps on top of test_dialogue_actions.py (developer tests).

* every action's downstream failure modes (404 / 409 / 5xx / network) and what is left behind;
* open_shop / give_quest edge cases, inactive tree / unknown node / node without an action;
* once-per-CHARACTER (another character of the same node is a separate claim);
* heal: partial amount, recover failure (no charge), money gone at charge time, exact balance;
* start_battle: battle-service refusal, mob moved away;
* the node-type change probes: start_battle -> gift (not locked out), gift -> battle -> gift (no second
  gift), give_item pending -> give_gold (current behaviour pinned and explained);
* choose: option of another node, next node of another NPC, foreign character;
* deliver: take failures keep the objective open and the replay reuses the key; gate; foreign progress;
* injection-like strings in a tree save are stored verbatim.
"""

import os
import sys
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import econ_ledger  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402

from test_dialogue_actions import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, FAR_LOC, FIREBALL, LOC, NPC, OTHER_NPC, PELT, SWORD, USER, WOLF_TEMPLATE,
    _Downstream, _act, _claims, _deliver, _deliver_quest, _ledger_mocks, _node, _resave, _tree, _user,
    db, event_loop,
)

ALT_CHAR, ALT_USER = 101, 6


class _NetworkDown(_Downstream):
    """Raises a network error for calls whose URL ends with one of `suffixes`."""

    def __init__(self, *suffixes, **statuses):
        super().__init__(**statuses)
        self.suffixes = suffixes

    async def post(self, url, json=None, headers=None):
        if url.endswith(self.suffixes):
            self.calls.append((url, json))
            raise httpx.ConnectError("down")
        return await super().post(url, json=json, headers=headers)


async def _act_as(db, node_id, character_id, user_id, ds=None, extra=()):
    ds = ds or _Downstream()
    patches = [
        patch.object(main.httpx, "AsyncClient", ds.factory()),
        patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)),
        patch.object(main.crud, "check_action_gate", AsyncMock(return_value=True)),
        patch.object(main.reputation_read, "require_npc_tier", AsyncMock(return_value=None)),
        *extra,
    ]
    for p in patches:
        p.start()
    try:
        return await main.run_dialogue_action(
            npc_id=NPC, node_id=node_id, body=schemas.DialogueActionRequest(character_id=character_id),
            session=db, current_user=_user(user_id))
    finally:
        for p in reversed(patches):
            p.stop()


async def _second_character(db):
    await db.execute(text("INSERT INTO characters (id, name, user_id, level, currency_balance, current_location_id) "
                          "VALUES (:c, 'Второй', :u, 5, 100, :l)"), {"c": ALT_CHAR, "u": ALT_USER, "l": LOC})
    await db.execute(text("INSERT INTO character_attributes (character_id, current_health, max_health) "
                          "VALUES (:c, 10, 100)"), {"c": ALT_CHAR})
    await db.commit()


async def _xp(db, character_id=CHAR):
    return (await db.execute(text("SELECT passive_experience FROM character_attributes WHERE character_id = :c"),
                             {"c": character_id})).scalar()


# ═══════════════════════════════════════════════════════════════════════════
# Common checks / simple actions
# ═══════════════════════════════════════════════════════════════════════════

class TestRouting:

    async def test_inactive_tree_and_unknown_node_are_404(self, db):
        _t, off_id = await _tree(db, "give_xp", {"amount": 5}, active=False)
        for nid in (off_id, 99999):
            with pytest.raises(HTTPException) as exc:
                await _act(db, nid)
            assert exc.value.status_code == 404
        assert await _claims(db) == []

    async def test_node_without_an_action_is_400(self, db):
        _t, node_id = await _tree(db, None, None)
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id)
        assert exc.value.status_code == 400

    async def test_unknown_character_is_404(self, db):
        _t, node_id = await _tree(db, "give_xp", {"amount": 5})
        with pytest.raises(HTTPException) as exc:
            await main.run_dialogue_action(NPC, node_id, schemas.DialogueActionRequest(character_id=424242),
                                           session=db, current_user=_user())
        assert exc.value.status_code == 404

    async def test_open_shop_has_no_server_effect(self, db):
        _t, node_id = await _tree(db, "open_shop", {})
        ds = _Downstream()
        result = await _act(db, node_id, ds)
        assert result["action_type"] == "open_shop" and result["success"] is True
        assert ds.calls == [] and await _claims(db) == []

    async def test_give_quest_twice_is_400(self, db):
        db.add(models.Quest(id=1, npc_id=NPC, title="Свой", quest_type="standard", min_level=1))
        await db.commit()
        _t, node_id = await _tree(db, "give_quest", {"quest_id": 1})
        gate = AsyncMock(return_value=type("G", (), {"reason": lambda self, *_: None})())
        with patch.object(crud.reputation_read, "quest_gates", gate), \
                patch.object(crud.fame_read, "quest_fame_gates", gate):
            await _act(db, node_id)
            with pytest.raises(HTTPException) as exc:
                await _act(db, node_id)
        assert (exc.value.status_code, exc.value.detail) == (400, "Квест уже принят")

    async def test_give_quest_moved_to_another_npc_is_misconfigured(self, db):
        db.add(models.Quest(id=1, npc_id=NPC, title="Свой", quest_type="standard", min_level=1))
        await db.commit()
        _t, node_id = await _tree(db, "give_quest", {"quest_id": 1})
        await db.execute(text("UPDATE quests SET npc_id = :n"), {"n": OTHER_NPC})
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id)
        assert (exc.value.status_code, exc.value.detail) == (400, main.MSG_ACTION_MISCONFIGURED)
        assert (await db.execute(text("SELECT COUNT(*) FROM character_quests"))).scalar() == 0


# ═══════════════════════════════════════════════════════════════════════════
# Downstream failure modes
# ═══════════════════════════════════════════════════════════════════════════

class TestDownstreamFailures:

    @pytest.mark.parametrize("ds, status", [
        (_Downstream(teleport=500), 502),
        (_Downstream(teleport=404), 400),
        (_NetworkDown("/npc-teleport"), 502),
    ])
    async def test_teleport(self, db, ds, status):
        _t, node_id = await _tree(db, "teleport", {"location_id": FAR_LOC})
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.status_code == status

    @pytest.mark.parametrize("ds, status", [
        (_Downstream(skill=500), 502), (_Downstream(skill=404), 400), (_NetworkDown("/assign_multiple"), 502),
        (_Downstream(skill=409, skill_detail="Навык недоступен"), 409),
    ])
    async def test_train_skill(self, db, ds, status):
        _t, node_id = await _tree(db, "train_skill", {"skill_id": FIREBALL})
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.status_code == status

    async def test_item_gone_is_400_and_the_claim_stays_pending(self, db):
        _t, node_id = await _tree(db, "give_item", {"item_id": SWORD})
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, _Downstream(add=404))
        assert (exc.value.status_code, exc.value.detail) == (400, "Этот предмет больше не существует")
        assert await _claims(db) == [("give_item", "pending", None)]

    async def test_item_network_error_is_502_and_retry_reuses_the_key(self, db):
        _t, node_id = await _tree(db, "give_item", {"item_id": SWORD})
        down = _NetworkDown("/items")
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, down)
        assert exc.value.status_code == 502
        ok = _Downstream()
        await _act(db, node_id, ok)
        assert down.urls("/items")[0]["operation_key"] == ok.urls("/items")[0]["operation_key"]
        assert await _claims(db) == [("give_item", "done", None)]

    async def test_duplicate_ledger_operation_is_409(self, db):
        _t, node_id = await _tree(db, "give_gold", {"amount": 50})
        dup = AsyncMock(side_effect=econ_ledger.DuplicateOperation("dialogue_gift:1"))
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, extra=[patch.object(main.crud, "pay_character", dup)])
        assert (exc.value.status_code, exc.value.detail) == (409, crud.MSG_GIFT_ALREADY_TAKEN)

    async def test_battle_refusal_is_passed_through(self, db):
        _t, node_id = await _tree(db, "start_battle", {"mob_template_id": WOLF_TEMPLATE})
        ds = _Downstream(battle=409, battle_detail="Противник уже в бою")
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert (exc.value.status_code, exc.value.detail) == (409, "Противник уже в бою")

    async def test_spawn_refusal_is_passed_through_and_releases_the_marker(self, db):
        _t, node_id = await _tree(db, "start_battle", {"mob_template_id": WOLF_TEMPLATE})
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, _Downstream(spawn=400, spawn_detail="Локация не подходит"))
        assert (exc.value.status_code, exc.value.detail) == (400, "Локация не подходит")
        assert await _claims(db) == [("start_battle", "active", None)]


# ═══════════════════════════════════════════════════════════════════════════
# Once per character, heal, start_battle
# ═══════════════════════════════════════════════════════════════════════════

class TestOncePerCharacter:

    async def test_each_character_has_its_own_claim(self, db):
        await _second_character(db)
        _t, node_id = await _tree(db, "give_xp", {"amount": 7})
        await _act(db, node_id)
        await _act_as(db, node_id, ALT_CHAR, ALT_USER)
        assert (await _xp(db), await _xp(db, ALT_CHAR)) == (7, 7)
        for char, user in ((CHAR, USER), (ALT_CHAR, ALT_USER)):
            with pytest.raises(HTTPException) as exc:
                await _act_as(db, node_id, char, user)
            assert exc.value.status_code == 409

    async def test_another_users_character_is_403(self, db):
        await _second_character(db)
        _t, node_id = await _tree(db, "give_xp", {"amount": 7})
        with pytest.raises(HTTPException) as exc:
            await _act_as(db, node_id, ALT_CHAR, USER)
        assert exc.value.status_code == 403
        assert await _claims(db) == []

    async def test_resave_with_a_new_amount_is_still_the_same_gift(self, db):
        tree_id, node_id = await _tree(db, "give_xp", {"amount": 5})
        await _act(db, node_id)
        saved = await _resave(db, tree_id, [_node("Т", "give_xp", {"amount": 500}, node_id=node_id)])
        with pytest.raises(HTTPException) as exc:
            await _act(db, saved.nodes[0].id)
        assert exc.value.status_code == 409
        assert await _xp(db) == 5


class TestHeal:

    async def test_amount_above_the_missing_hp_reports_what_was_healed(self, db):
        _t, node_id = await _tree(db, "heal", {"price": 0, "amount": 500})
        ds = _Downstream()
        result = await _act(db, node_id, ds)
        assert ds.urls("/recover") == [{"health_recovery": 500}]
        assert result["healed"] == 60 and result["price_paid"] == 0

    @pytest.mark.parametrize("ds", [_Downstream(recover=500), _NetworkDown("/recover")])
    async def test_failed_heal_charges_nothing(self, db, ds):
        _t, node_id = await _tree(db, "heal", {"price": 30})
        _pay, charge, ledger = _ledger_mocks()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds, extra=ledger)
        assert exc.value.status_code == 502
        charge.assert_not_awaited()

    async def test_money_gone_at_charge_time_is_a_free_heal_not_an_error(self, db):
        _t, node_id = await _tree(db, "heal", {"price": 30})
        charge = AsyncMock(return_value=None)
        result = await _act(db, node_id, extra=[patch.object(main.crud, "charge_character", charge)])
        assert result["price_paid"] == 0 and result["new_balance"] is None
        assert charge.await_count == 1

    async def test_price_equal_to_the_balance_is_allowed(self, db):
        _t, node_id = await _tree(db, "heal", {"price": 500})
        _pay, charge, ledger = _ledger_mocks(balance=0)
        result = await _act(db, node_id, extra=ledger)
        assert result["price_paid"] == 500 and result["new_balance"] == 0
        assert charge.await_args.args[2] == 500 or charge.await_args.kwargs.get("amount") == 500

    async def test_heal_is_not_once_per_character(self, db):
        _t, node_id = await _tree(db, "heal", {})
        ds = _Downstream()
        await _act(db, node_id, ds)
        await _act(db, node_id, ds)
        assert len(ds.urls("/recover")) == 2
        assert await _claims(db) == []


class TestStartBattle:

    async def test_live_mob_that_moved_away_is_replaced(self, db):
        _t, node_id = await _tree(db, "start_battle", {"mob_template_id": WOLF_TEMPLATE})
        ds = _Downstream()
        await _act(db, node_id, ds)
        await db.execute(text("INSERT INTO active_mobs (character_id, location_id, status) VALUES (901, :l, 'alive')"),
                         {"l": FAR_LOC})
        await db.commit()
        await _act(db, node_id, ds)
        assert len(ds.urls("/mobs/spawn")) == 2
        assert ds.urls("/dialogue-battle")[1]["mob_character_id"] == 902


# ═══════════════════════════════════════════════════════════════════════════
# Node type changed by the admin — the requested edge probe
# ═══════════════════════════════════════════════════════════════════════════

class TestNodeTypeChange:

    async def _battle_first(self, db):
        tree_id, node_id = await _tree(db, "start_battle", {"mob_template_id": WOLF_TEMPLATE})
        await _act(db, node_id, _Downstream())
        assert await _claims(db) == [("start_battle", "active", 901)]
        return tree_id, node_id

    async def test_battle_then_gold_gift_is_not_locked_out(self, db):
        tree_id, node_id = await self._battle_first(db)
        saved = await _resave(db, tree_id, [_node("Награда", "give_gold", {"amount": 50}, node_id=node_id)])
        new_id = saved.nodes[0].id
        pay, _charge, ledger = _ledger_mocks()
        result = await _act(db, new_id, extra=ledger)
        assert result["gold"] == 50 and pay.await_count == 1
        assert await _claims(db) == [("give_gold", "done", 901)], "the battle row is reused as the gift claim"
        with pytest.raises(HTTPException) as exc:
            await _act(db, new_id, extra=_ledger_mocks()[2])
        assert exc.value.status_code == 409

    async def test_battle_then_xp_gift(self, db):
        tree_id, node_id = await self._battle_first(db)
        saved = await _resave(db, tree_id, [_node("Награда", "give_xp", {"amount": 9}, node_id=node_id)])
        await _act(db, saved.nodes[0].id)
        assert await _xp(db) == 9
        with pytest.raises(HTTPException):
            await _act(db, saved.nodes[0].id)
        assert await _xp(db) == 9

    async def test_battle_then_item_gift_with_a_failed_first_grant(self, db):
        tree_id, node_id = await self._battle_first(db)
        saved = await _resave(db, tree_id, [_node("Награда", "give_item", {"item_id": SWORD}, node_id=node_id)])
        with pytest.raises(HTTPException):
            await _act(db, saved.nodes[0].id, _Downstream(add=500))
        assert await _claims(db) == [("give_item", "pending", 901)]
        await _act(db, saved.nodes[0].id, _Downstream())
        assert await _claims(db) == [("give_item", "done", 901)]

    async def test_gift_then_battle_then_gift_gives_nothing_twice(self, db):
        tree_id, node_id = await _tree(db, "give_xp", {"amount": 9})
        await _act(db, node_id)
        saved = await _resave(db, tree_id, [_node("Бой", "start_battle", {"mob_template_id": WOLF_TEMPLATE},
                                                  node_id=node_id)])
        battle = await _act(db, saved.nodes[0].id, _Downstream())
        assert battle["battle_id"] == 77
        saved = await _resave(db, tree_id, [_node("Снова", "give_xp", {"amount": 9}, node_id=saved.nodes[0].id)])
        with pytest.raises(HTTPException) as exc:
            await _act(db, saved.nodes[0].id)
        assert exc.value.status_code == 409
        assert await _xp(db) == 9

    async def test_pending_item_then_gold_is_refused(self, db):
        """Current behaviour, pinned on purpose: an item grant that failed (claim still `pending`) and a
        node then switched to gold -> 409. Arguably a lockout, but the pending item may in fact have been
        delivered (lost response; inventory holds the receipt for `dialogue_gift:{claim}`), so paying gold
        on top could double-reward. Reported to PM as an observation, not a bug."""
        tree_id, node_id = await _tree(db, "give_item", {"item_id": SWORD})
        with pytest.raises(HTTPException):
            await _act(db, node_id, _Downstream(add=500))
        saved = await _resave(db, tree_id, [_node("Т", "give_gold", {"amount": 50}, node_id=node_id)])
        pay, _c, ledger = _ledger_mocks()
        with pytest.raises(HTTPException) as exc:
            await _act(db, saved.nodes[0].id, extra=ledger)
        assert exc.value.status_code == 409
        pay.assert_not_awaited()


# ═══════════════════════════════════════════════════════════════════════════
# choose hardening
# ═══════════════════════════════════════════════════════════════════════════

async def _two_node_tree(db, npc=NPC):
    tree = await crud.create_dialogue_tree(db, {"npc_id": npc, "title": "Т", "is_active": True, "nodes": [
        _node("Корень"), _node("Дальше", is_root=False)]})
    root = [n for n in tree.nodes if n.is_root][0]
    leaf = [n for n in tree.nodes if not n.is_root][0]
    return root, leaf


async def _option(db, node_id, next_node_id):
    await db.execute(text("INSERT INTO dialogue_options (node_id, text, next_node_id, sort_order) "
                          "VALUES (:n, 'Вариант', :x, 0)"), {"n": node_id, "x": next_node_id})
    await db.commit()
    return (await db.execute(text("SELECT MAX(id) FROM dialogue_options"))).scalar()


class TestChooseHardening:

    async def test_option_of_another_node_is_400(self, db):
        root, leaf = await _two_node_tree(db)
        opt = await _option(db, leaf.id, None)
        db.expunge_all()
        with pytest.raises(HTTPException) as exc:
            await main.choose_dialogue_option(NPC, root.id, schemas.DialogueChooseRequest(option_id=opt),
                                              session=db, current_user=_user())
        assert exc.value.status_code == 400

    async def test_option_leading_into_another_npcs_tree_is_404(self, db):
        root, _leaf = await _two_node_tree(db)
        foreign_root, _ = await _two_node_tree(db, npc=OTHER_NPC)
        opt = await _option(db, root.id, foreign_root.id)
        db.expunge_all()
        with pytest.raises(HTTPException) as exc:
            await main.choose_dialogue_option(NPC, root.id, schemas.DialogueChooseRequest(option_id=opt),
                                              session=db, current_user=_user())
        assert exc.value.status_code == 404

    async def test_valid_navigation_and_end(self, db):
        root, leaf = await _two_node_tree(db)
        nxt = await _option(db, root.id, leaf.id)
        end = await _option(db, leaf.id, None)
        db.expunge_all()
        step = await main.choose_dialogue_option(NPC, root.id, schemas.DialogueChooseRequest(option_id=nxt),
                                                 session=db, current_user=_user())
        assert step["id"] == leaf.id
        last = await main.choose_dialogue_option(NPC, leaf.id, schemas.DialogueChooseRequest(option_id=end),
                                                 session=db, current_user=_user())
        assert last["is_end"] is True

    async def test_foreign_character_id_is_403(self, db):
        root, leaf = await _two_node_tree(db)
        nxt = await _option(db, root.id, leaf.id)
        db.expunge_all()
        with pytest.raises(HTTPException) as exc:
            await main.choose_dialogue_option(
                NPC, root.id, schemas.DialogueChooseRequest(option_id=nxt, character_id=CHAR),
                session=db, current_user=_user(USER + 1))
        assert exc.value.status_code == 403


# ═══════════════════════════════════════════════════════════════════════════
# Deliver gaps
# ═══════════════════════════════════════════════════════════════════════════

async def _deliver_row(db):
    row = (await db.execute(text("SELECT current_count, is_completed FROM character_quest_progress WHERE id = 50"))).first()
    return int(row[0]), bool(row[1])


class TestDeliverGaps:

    @pytest.mark.parametrize("ds", [_Downstream(take=500), _NetworkDown("/items/take")])
    async def test_take_failure_is_502_and_a_retry_reuses_the_key(self, db, ds):
        await _deliver_quest(db)
        with pytest.raises(HTTPException) as exc:
            await _deliver(db, ds)
        assert exc.value.status_code == 502
        assert await _deliver_row(db) == (0, False)
        ok = _Downstream()
        await _deliver(db, ok)
        key = ok.urls("/items/take")[0]["operation_key"]
        assert ds.urls("/items/take")[0]["operation_key"] == key
        assert key.startswith(f"quest_deliver:{CHAR}:50:")
        assert await _deliver_row(db) == (3, True)

    async def test_gate_refused_is_403_and_takes_nothing(self, db):
        await _deliver_quest(db)
        ds = _Downstream()
        with patch.object(main.httpx, "AsyncClient", ds.factory()), \
                patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)), \
                patch.object(main.crud, "check_action_gate", AsyncMock(return_value=False)):
            with pytest.raises(HTTPException) as exc:
                await main.deliver_to_npc(NPC, schemas.DeliverRequest(character_id=CHAR, progress_id=50),
                                          session=db, current_user=_user())
        assert exc.value.status_code == 403
        assert ds.calls == []

    async def test_progress_of_another_character_is_404(self, db):
        await _second_character(db)
        await _deliver_quest(db)
        ds = _Downstream()
        with patch.object(main.httpx, "AsyncClient", ds.factory()), \
                patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)), \
                patch.object(main.crud, "check_action_gate", AsyncMock(return_value=True)), \
                patch.object(main.reputation_read, "require_npc_tier", AsyncMock(return_value=None)):
            with pytest.raises(HTTPException) as exc:
                await main.deliver_to_npc(NPC, schemas.DeliverRequest(character_id=ALT_CHAR, progress_id=50),
                                          session=db, current_user=_user(ALT_USER))
        assert exc.value.status_code == 404
        assert ds.calls == []

    async def test_non_deliver_objective_is_404(self, db):
        await _deliver_quest(db)
        await db.execute(text("UPDATE quest_objectives SET objective_type = 'collect'"))
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await _deliver(db, _Downstream())
        assert exc.value.status_code == 404

    async def test_completed_deliveries_are_not_offered(self, db):
        await _deliver_quest(db, done=True)
        assert await crud.get_npc_deliveries(db, CHAR, NPC) == []


# ═══════════════════════════════════════════════════════════════════════════
# Injection-like content in a tree save
# ═══════════════════════════════════════════════════════════════════════════

class TestTreeContent:

    async def test_injection_and_markup_are_stored_verbatim(self, db):
        text_in = "'); DROP TABLE dialogue_nodes; -- <script>alert(1)</script>"
        tree = await crud.create_dialogue_tree(db, {"npc_id": NPC, "title": text_in, "is_active": True,
                                                   "nodes": [_node(text_in)]})
        stored = (await db.execute(text("SELECT npc_text FROM dialogue_nodes WHERE id = :i"),
                                   {"i": tree.nodes[0].id})).scalar()
        assert stored == text_in
        assert (await db.execute(text("SELECT COUNT(*) FROM dialogue_nodes"))).scalar() == 1

    @pytest.mark.parametrize("data", [
        {"item_id": "31; DROP TABLE items"}, {"item_id": 31, "quantity": "1 OR 1=1"},
    ])
    def test_injection_like_action_data_is_rejected(self, data):
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            _node(action_type="give_item", action_data=data)
