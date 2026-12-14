"""FEAT-224 task #5 (QA) — personal quests and GM assignments: what `test_quest_assign_routes.py` (task #1) does
not cover yet.

* RBAC over HTTP: every admin route 401 without a token, 403 for a player / editor / a moderator without
  `quests:assign`, 200 for a moderator / admin with it (nothing written on a refusal);
* player offers over HTTP: no token, a stranger, a foreign / unknown / revoked / declined / accepted offer ->
  one identical 404 body (no oracle), ownership 403, body validation;
* a personal quest is never taken by the generic accept (HTTP, with / without a real board), a board / item /
  place / dialogue route (even with stale source data on the row), never listed by NPC / board / discovery
  lists, never announced by the unlock push;
* the moderator identity (user id / username) never appears in any player JSON (offers, active, completed,
  failed) nor in a notification text / ws payload;
* offer lifecycle: revoke state machine, accept-vs-revoke race, deleted / switched-off quest, unique open offer,
  re-offer after decline / revoke, an accept error keeps the offer open, «already taken» offers, busy checks;
* direct mode: busy lock ignored (PM default), ignore_requirements bypasses level / previous quest / completed
  / daily / cooldown / final failure / reputation tier (never «already active»), failed_to_assign audit rows,
  an unexpected accept error, an open offer revoked on success;
* party: redirect, direct to every member with `assignment_id`, skipped members reported, ignore applies to
  members, too few participants, the offer accepted by the leader only, journal GM fields on every party row;
* anchor: personal journal quest anchored at accept (offer accepted elsewhere), gold / reputation region of a
  personal quest (journal vs NPC turn-in);
* admin journal filters / paging / validation, character search (players only, wildcards, limits, ids);
* input validation (50 / 51 ids, message 500 / 501, injection / XSS verbatim, negative / huge ids);
* regression: the NPC quest list golden of FEAT-222 QA with personal quests and an open GM offer around.

Runs on the FEAT-219 real-aiosqlite fixture (+ `users`, `quest_boards`); the RabbitMQ publisher is mocked.
"""

import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import activity_lock  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_assign  # noqa: E402
import quest_notify  # noqa: E402
import quest_sources  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, LOC_A, LOC_B, MOB, NPC, NPC_B, OTHER_CHAR, OTHER_USER, REGION_A, REGION_B, USER, Network,
    completed, db, event_loop, prereq, quest, route_patches, scalar, user,
)
from reputation_sqlite import create_async as create_reputation_tables  # noqa: E402
from test_quest_boards_qa import NPC_LIST_GOLDEN, _api, _normalised, _npc_scenario, _who  # noqa: E402

ADMIN_ID, ADMIN_NAME = 424242, "Модератор Тайновед"
THIRD_CHAR, THIRD_USER = 102, 7
BOARD = 70
HUGE_ID = 10 ** 12
SQLI = "'; DROP TABLE quest_assignments; --"
XSS = "<script>alert('x')</script><img src=x onerror=alert(1)>"

MODERATOR = _who(ADMIN_ID, "moderator", ["quests:assign", "quests:progress", "characters:read"])
ADMIN = _who(ADMIN_ID, "admin", ["quests:assign", "quests:progress", "locations:read"])
MODERATOR_NO_GRANT = _who(ADMIN_ID, "moderator", ["quests:progress", "characters:read", "locations:read"])
EDITOR = _who(3, "editor", ["locations:read", "locations:update"])
PLAYER = _who(USER, "user")
STRANGER = _who(OTHER_USER, "user")


# ═══════════════════════════════════════════════════════════════════════════════ fixtures / helpers

@pytest.fixture()
async def qdb(db):
    await db.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, avatar TEXT)"))
    await db.execute(text("INSERT INTO users (id, username) VALUES (:a, :n), (:u, 'Игрок'), (:o, 'Чужак')"),
                     {"a": ADMIN_ID, "n": ADMIN_NAME, "u": USER, "o": OTHER_USER})
    await db.execute(text("INSERT INTO characters (id, name, user_id, level, current_location_id) "
                          "VALUES (:c, 'Третий', :u, 10, :l)"), {"c": THIRD_CHAR, "u": THIRD_USER, "l": LOC_A})
    await db.execute(text("INSERT INTO character_attributes VALUES (:c, 1000, 0)"), {"c": THIRD_CHAR})
    await db.commit()
    return db


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _personal(db, qid=1, **cols):
    await quest(db, qid, [(qid * 10 + 1, "kill_mob", MOB, 1, False)], npc_id=None, active=False,
                source_type="personal", **cols)


async def _assign(db, qid, ids, mode="offer", ignore=False, message=None, notify=None, accept_fn=None):
    notify = notify or AsyncMock()
    body = schemas.QuestAssignRequest(character_ids=ids, mode=mode, ignore_requirements=ignore, message=message)
    return await quest_assign.assign(db, qid, body, ADMIN_ID, accept_fn or main._accept_and_notify, notify)


async def _offer(db, qid, char=CHAR, **kw):
    out = await _assign(db, qid, [char], **kw)
    res = out["results"][0]
    assert res["status"] in ("offered", "assigned"), res
    return res["assignment_id"]


async def _accept_offer(db, assignment_id, char=CHAR, uid=USER):
    return await main.accept_quest_offer(assignment_id=assignment_id,
                                         body=schemas.QuestOfferActionRequest(character_id=char),
                                         session=db, current_user=user(uid))


async def _decline_offer(db, assignment_id, char=CHAR, uid=USER):
    return await main.decline_quest_offer(assignment_id=assignment_id,
                                          body=schemas.QuestOfferActionRequest(character_id=char),
                                          session=db, current_user=user(uid))


async def _row(db, assignment_id):
    r = (await db.execute(text("SELECT status, character_quest_id, fail_reason, revoked_by_user_id, character_id, "
                               "requested_character_id FROM quest_assignments WHERE id = :i"),
                          {"i": assignment_id})).first()
    return dict(zip(("status", "cq", "reason", "revoked_by", "character_id", "requested"), r))


async def _party(db, leader, *members):
    pid = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES ('Отряд', :l)"),
                            {"l": leader})).lastrowid
    for i, cid in enumerate((leader,) + members):
        await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                              "VALUES (:p, :c, :lead, 'accepted')"), {"p": pid, "c": cid, "lead": int(i == 0)})
    await db.commit()
    return pid


async def _boards(db):
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create, checkfirst=True)
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_A, name="Доска старосты", is_active=True))
    await db.commit()


async def _move(db, char, location):
    await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": location, "c": char})
    await db.commit()


def _locked_jail():
    from datetime import datetime, timedelta

    async def _lock(db, character_id):
        return activity_lock.compute_lock(None, None, jailed_until=datetime.utcnow() + timedelta(hours=1))
    return _lock


async def _complete(db, qid, *, npc_id=None, char=CHAR, uid=USER):
    patches = route_patches(Network())
    for p in patches:
        p.start()
    try:
        return await main.complete_quest(
            quest_id=qid, body=schemas.QuestCompleteRequest(character_id=char, npc_id=npc_id),
            request=MagicMock(), session=db, current_user=user(uid))
    finally:
        for p in reversed(patches):
            p.stop()


# ═══════════════════════════════════════════════════════════════════════════════ RBAC over HTTP

def _admin_routes(aid):
    return [
        ("post", "/locations/admin/quests/1/assign", {"json": {"character_ids": [CHAR]}}),
        ("get", "/locations/admin/quest-assignments", {}),
        ("post", f"/locations/admin/quest-assignments/{aid}/revoke", {}),
        ("get", "/locations/admin/quest-assign/characters", {"params": {"q": "Аш"}}),
        ("get", "/locations/admin/quest-assign/characters", {"params": {"ids": f"{CHAR}"}}),
    ]


class TestAdminRbacHttp:

    async def _seed(self, db):
        await _personal(db)
        return await _offer(db, 1, OTHER_CHAR)

    async def test_no_token_is_401_and_nothing_written(self, qdb):
        aid = await self._seed(qdb)
        async with _api(qdb) as c:
            for method, path, kw in _admin_routes(aid):
                resp = await getattr(c, method)(path, **kw)
                assert resp.status_code == 401, (path, resp.text)
        assert await scalar(qdb, "SELECT COUNT(*) FROM quest_assignments") == 1
        assert (await _row(qdb, aid))["status"] == "offered"

    @pytest.mark.parametrize("who", [PLAYER, EDITOR, MODERATOR_NO_GRANT,
                                     _who(ADMIN_ID, "admin", ["locations:read"])],
                             ids=["player", "editor", "moderator-without-grant", "role-admin-without-grant"])
    async def test_without_quests_assign_is_403(self, qdb, who):
        aid = await self._seed(qdb)
        async with _api(qdb, who) as c:
            for method, path, kw in _admin_routes(aid):
                resp = await getattr(c, method)(path, **kw)
                assert (resp.status_code, resp.json()["detail"]) == (403, "Недостаточно прав"), path
        assert await scalar(qdb, "SELECT COUNT(*) FROM quest_assignments") == 1
        assert (await _row(qdb, aid))["status"] == "offered"
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests") == 0

    @pytest.mark.parametrize("who", [MODERATOR, ADMIN], ids=["moderator", "admin"])
    async def test_with_quests_assign_is_200(self, qdb, who):
        aid = await self._seed(qdb)
        async with _api(qdb, who) as c:
            for method, path, kw in _admin_routes(aid):
                resp = await getattr(c, method)(path, **kw)
                assert resp.status_code == 200, (path, resp.text)
        assert (await _row(qdb, aid))["status"] == "revoked"
        assert await scalar(qdb, "SELECT status FROM quest_assignments WHERE character_id = :c", c=CHAR) == "offered"

    async def test_quest_crud_still_on_admin_role_not_on_the_grant(self, qdb):
        """D13: quest CRUD stays `get_admin_user`; the new grant alone does not open it for a player."""
        async with _api(qdb, _who(USER, "user", ["quests:assign"])) as c:
            resp = await c.post("/locations/admin/quests", json={"title": "Х", "objectives": [],
                                                                 "source_type": "personal"})
        assert resp.status_code == 403
        assert await scalar(qdb, "SELECT COUNT(*) FROM quests") == 0


# ═══════════════════════════════════════════════════════════════════════════════ player offers over HTTP

class TestPlayerOffersHttp:

    async def test_no_token(self, qdb):
        await _personal(qdb)
        aid = await _offer(qdb, 1)
        async with _api(qdb) as c:
            listed = await c.get("/locations/quests/offers", params={"character_id": CHAR})
            accepted = await c.post(f"/locations/quests/offers/{aid}/accept", json={"character_id": CHAR})
            declined = await c.post(f"/locations/quests/offers/{aid}/decline", json={"character_id": CHAR})
        assert listed.status_code == 403  # a guest has no private access
        assert (accepted.status_code, declined.status_code) == (401, 401)
        assert (await _row(qdb, aid))["status"] == "offered"

    async def test_stranger_cannot_list_accept_or_decline(self, qdb):
        await _personal(qdb)
        aid = await _offer(qdb, 1)
        async with _api(qdb, STRANGER) as c:
            listed = await c.get("/locations/quests/offers", params={"character_id": CHAR})
            # the stranger names the victim's character: ownership 403
            acc_victim = await c.post(f"/locations/quests/offers/{aid}/accept", json={"character_id": CHAR})
            dec_victim = await c.post(f"/locations/quests/offers/{aid}/decline", json={"character_id": CHAR})
            # the stranger names their own character: the offer is not theirs -> 404
            acc_own = await c.post(f"/locations/quests/offers/{aid}/accept", json={"character_id": OTHER_CHAR})
            dec_own = await c.post(f"/locations/quests/offers/{aid}/decline", json={"character_id": OTHER_CHAR})
        assert listed.status_code == 403
        assert (acc_victim.status_code, dec_victim.status_code) == (403, 403)
        assert (acc_own.status_code, acc_own.json()) == (404, {"detail": quest_assign.MSG_OFFER_NOT_FOUND})
        assert (dec_own.status_code, dec_own.json()) == (404, {"detail": quest_assign.MSG_OFFER_NOT_FOUND})
        assert (await _row(qdb, aid))["status"] == "offered"
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_one_identical_404_for_every_unreachable_offer(self, qdb):
        for qid in (1, 2, 3, 4, 5):
            await _personal(qdb, qid)
        foreign = await _offer(qdb, 1, OTHER_CHAR)
        revoked = await _offer(qdb, 2)
        await quest_assign.revoke(qdb, revoked, ADMIN_ID)
        declined = await _offer(qdb, 3)
        await _decline_offer(qdb, declined)
        accepted = await _offer(qdb, 4)
        await _accept_offer(qdb, accepted)
        failed = (await _assign(qdb, 5, [CHAR], mode="direct", accept_fn=AsyncMock(
            side_effect=HTTPException(status_code=400, detail="x"))))["results"][0]["assignment_id"]
        assert (await _row(qdb, failed))["status"] == "failed_to_assign"
        bodies = set()
        async with _api(qdb, PLAYER) as c:
            for aid in (foreign, revoked, declined, accepted, failed, 999999, -1, 0, HUGE_ID):
                for action in ("accept", "decline"):
                    resp = await c.post(f"/locations/quests/offers/{aid}/{action}", json={"character_id": CHAR})
                    assert resp.status_code == 404, (aid, action, resp.text)
                    bodies.add(resp.text)
        assert bodies == {json.dumps({"detail": quest_assign.MSG_OFFER_NOT_FOUND}, ensure_ascii=False,
                                     separators=(",", ":"))}
        assert (await _row(qdb, foreign))["status"] == "offered"
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests WHERE character_id = :c", c=OTHER_CHAR) == 0

    @pytest.mark.parametrize("body", [{}, {"character_id": 0}, {"character_id": -3}, {"character_id": "x"}])
    async def test_body_validation(self, qdb, body):
        await _personal(qdb)
        aid = await _offer(qdb, 1)
        async with _api(qdb, PLAYER) as c:
            for action in ("accept", "decline"):
                assert (await c.post(f"/locations/quests/offers/{aid}/{action}", json=body)).status_code == 422
        assert (await _row(qdb, aid))["status"] == "offered"

    async def test_full_cycle_over_http(self, qdb):
        await _personal(qdb, 1)
        await _personal(qdb, 2)
        a1 = await _offer(qdb, 1, message="Ищи у реки")
        a2 = await _offer(qdb, 2)
        async with _api(qdb, PLAYER) as c:
            offers = (await c.get("/locations/quests/offers", params={"character_id": CHAR})).json()["offers"]
            assert [o["assignment_id"] for o in offers] == [a2, a1]  # newest first
            acc = await c.post(f"/locations/quests/offers/{a1}/accept", json={"character_id": CHAR})
            assert acc.status_code == 200 and acc.json()["detail"] == "Квест принят"
            dec = await c.post(f"/locations/quests/offers/{a2}/decline", json={"character_id": CHAR})
            assert (dec.status_code, dec.json()) == (200, {"detail": quest_assign.MSG_DECLINED})
            left = (await c.get("/locations/quests/offers", params={"character_id": CHAR})).json()["offers"]
            active = (await c.get("/locations/quests/active", params={"character_id": CHAR})).json()
        assert left == []
        assert [(q["quest_id"], q["assigned_by_gm"], q["gm_signature"], q["gm_message"]) for q in active] == [
            (1, True, "Летописец", "Ищи у реки")]

    async def test_staff_may_read_offers_of_a_character(self, qdb):
        await _personal(qdb)
        await _offer(qdb, 1)
        async with _api(qdb, _who(1, "admin", ["quests:assign", "characters:read"])) as c:
            resp = await c.get("/locations/quests/offers", params={"character_id": CHAR})
        assert resp.status_code == 200 and len(resp.json()["offers"]) == 1
        # the private-layer rule of every journal read: staff without `characters:read` see nothing
        async with _api(qdb, _who(1, "moderator", ["quests:assign"])) as c:
            resp = await c.get("/locations/quests/offers", params={"character_id": CHAR})
        assert resp.status_code == 403


# ═══════════════════════════════════════════════════════════════════════════════ only from a GM (D2)

class TestEveryOtherTakeIsClosed:

    async def test_generic_accept_http_with_and_without_a_real_board(self, qdb):
        await _boards(qdb)
        await _personal(qdb)
        async with _api(qdb, PLAYER) as c:
            for body in ({"character_id": CHAR}, {"character_id": CHAR, "board_id": BOARD},
                         {"character_id": CHAR, "board_id": HUGE_ID}):
                resp = await c.post("/locations/quests/1/accept", json=body)
                assert (resp.status_code, resp.json()["detail"]) == (409, main.MSG_TAKE_PERSONAL), body
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_stale_board_id_never_lists_or_opens_it(self, qdb):
        await _boards(qdb)
        await _personal(qdb)
        await qdb.execute(text("UPDATE quests SET board_id = :b WHERE id = 1"), {"b": BOARD})
        await qdb.commit()
        await qdb.execute(text("DROP TABLE mob_templates"))  # the board card shows mob posters
        await qdb.execute(text("CREATE TABLE mob_templates (id INTEGER PRIMARY KEY, name TEXT, avatar TEXT, "
                               "tier TEXT)"))
        await qdb.commit()
        with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
            board = await crud.get_board_quests(qdb, BOARD, CHAR)
            refused = await _refused(main.accept_quest(
                quest_id=1, body=schemas.QuestAcceptRequest(character_id=CHAR, board_id=BOARD), session=qdb,
                current_user=user()))
        assert board["quests"] == []
        assert refused == (409, main.MSG_TAKE_PERSONAL)

    async def test_stale_item_link_cannot_take_it(self, qdb):
        await _personal(qdb)
        qdb.add(models.QuestSourceItem(quest_id=1, item_id=HERB))
        await qdb.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, 1)"),
                          {"c": CHAR, "i": HERB})
        await qdb.commit()
        take = AsyncMock(return_value=True)
        with patch.object(main, "_take_items_from_bag", take), \
                patch.object(main, "_give_item_to_bag", AsyncMock(return_value=None)):
            status, _detail = await _refused(main.take_item_quest(
                item_id=HERB, body=schemas.ItemQuestTakeRequest(character_id=CHAR), session=qdb,
                current_user=user()))
            readable = await main.get_readable_items(character_id=CHAR, session=qdb, current_user=user())
        assert status == 404
        take.assert_not_awaited()
        assert HERB not in (readable.get("item_ids") if isinstance(readable, dict) else readable.item_ids)
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_stale_place_data_never_discovered_or_taken(self, qdb):
        await _personal(qdb)
        await qdb.execute(text("UPDATE quests SET place_location_id = :l, discovery_text = 'Следы', "
                               "discovery_hidden_until_met = 0 WHERE id = 1"), {"l": LOC_A})
        await qdb.commit()
        assert (await quest_sources.get_discoveries(qdb, CHAR, LOC_A))["discoveries"] == []
        refused = await _refused(main.take_location_discovery(
            location_id=LOC_A, quest_id=1, body=schemas.DiscoveryActionRequest(character_id=CHAR), session=qdb,
            current_user=user()))
        assert refused == (404, quest_sources.MSG_DISCOVERY_NOT_FOUND)
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_npc_quest_switched_to_personal_leaves_the_npc(self, qdb):
        await quest(qdb, 5, [(51, "kill_mob", MOB, 1)], active=False)
        assert [q["id"] for q in await crud.get_available_quests_for_npc(qdb, NPC, CHAR)] == [5]
        updated = await crud.update_quest(qdb, 5, {"source_type": "personal"})
        assert (updated.source_type, updated.npc_id) == ("personal", None)
        assert await crud.get_available_quests_for_npc(qdb, NPC, CHAR) == []
        assert await _refused(main._action_give_quest(qdb, CHAR, NPC, {"quest_id": 5})) == \
            (400, main.MSG_ACTION_MISCONFIGURED)
        with pytest.raises(HTTPException) as exc:
            await crud.validate_dialogue_action_targets(
                qdb, NPC, [{"action_type": "give_quest", "action_data": {"quest_id": 5}}])
        assert exc.value.status_code == 422
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_unlock_push_skips_personal_but_keeps_npc(self, qdb):
        await quest(qdb, 5, [], active=False)
        await _personal(qdb, 6)
        await quest(qdb, 7, [], active=False, title="Следующий шаг")
        await prereq(qdb, 6, 5)
        await prereq(qdb, 7, 5)
        await completed(qdb, 90, 5)
        messages = await quest_notify.build_unlock_messages(qdb, CHAR, 5)
        payload = json.dumps(messages, default=str, ensure_ascii=False)
        assert "Следующий шаг" in payload and "Квест 6" not in payload


# ═══════════════════════════════════════════════════════════════════════════════ identity never leaks (D10)

class TestIdentityNeverLeaks:

    async def test_player_json_and_notifications_carry_only_the_signature(self, qdb):
        await _personal(qdb, 1)                                    # offer, open
        await quest(qdb, 2, [(21, "kill_mob", MOB, 1)], active=False)  # NPC quest given directly
        await _personal(qdb, 3)                                    # direct -> completed
        await _personal(qdb, 4)                                    # direct -> failed
        await _personal(qdb, 5)                                    # offer -> revoked (revoked_by set)
        await quest(qdb, 6, [(61, "kill_mob", MOB, 1)], active=False)  # NPC quest taken normally
        publish = AsyncMock()
        with patch.object(quest_notify.rabbitmq_publisher, "publish_notification", publish):
            async with _api(qdb, MODERATOR) as c:
                for qid, mode in ((1, "offer"), (2, "direct"), (3, "direct"), (4, "direct"), (5, "offer")):
                    resp = await c.post(f"/locations/admin/quests/{qid}/assign",
                                        json={"character_ids": [CHAR], "mode": mode, "message": f"Слово {qid}"})
                    assert resp.status_code == 200 and resp.json()["results"][0]["status"] != "failed", resp.text
                revoke_id = await scalar(qdb, "SELECT id FROM quest_assignments WHERE quest_id = 5")
                assert (await c.post(f"/locations/admin/quest-assignments/{revoke_id}/revoke")).status_code == 200
        await main.accept_quest(quest_id=6, body=schemas.QuestAcceptRequest(character_id=CHAR), session=qdb,
                                current_user=user())
        await qdb.execute(text("UPDATE character_quests SET status = 'completed', completed_at = '2026-12-10' "
                               "WHERE quest_id = 3"))
        await qdb.execute(text("UPDATE character_quests SET status = 'failed', failed_at = '2026-12-11', "
                               "fail_reason = 'admin', fail_text = 'Провал' WHERE quest_id = 4"))
        await qdb.commit()
        async with _api(qdb, PLAYER) as c:
            replies = {name: await c.get(f"/locations/quests/{name}", params={"character_id": CHAR})
                       for name in ("offers", "active", "completed", "failed")}
        assert all(r.status_code == 200 for r in replies.values()), {k: r.text for k, r in replies.items()}
        bodies = {k: r.json() for k, r in replies.items()}
        player_json = json.dumps(bodies, ensure_ascii=False)
        for needle in (ADMIN_NAME, str(ADMIN_ID), "assigned_by_user", "revoked_by", "assigned_by\"",
                       "requested_character"):
            assert needle not in player_json, needle
        # the GM fields: every GM-given row, whatever the source; never on a normal take
        active = {q["quest_id"]: q for q in bodies["active"]}
        assert (active[2]["assigned_by_gm"], active[2]["gm_signature"], active[2]["gm_message"]) == (
            True, "Летописец", "Слово 2")
        assert (active[6]["assigned_by_gm"], active[6]["gm_signature"], active[6]["gm_message"]) == (
            False, None, None)
        [done] = bodies["completed"]["items"]
        [fail] = bodies["failed"]["items"]
        assert (done["quest_id"], done["assigned_by_gm"], done["gm_message"]) == (3, True, "Слово 3")
        assert (fail["quest_id"], fail["assigned_by_gm"], fail["gm_signature"], fail["gm_message"]) == (
            4, True, "Летописец", "Слово 4")
        [offer] = bodies["offers"]["offers"]
        assert (offer["quest_id"], offer["signature"], offer["message"]) == (1, "Летописец", "Слово 1")
        # notifications: 5 pushes (2 offers + 3 direct), only the signature, the payload keys fixed
        sent = json.dumps([[list(call.args), call.kwargs] for call in publish.await_args_list], default=str,
                          ensure_ascii=False)
        assert publish.await_count == 5
        assert ADMIN_NAME not in sent and str(ADMIN_ID) not in sent
        for call in publish.await_args_list:
            assert call.args[0] == USER and call.args[1].startswith("Летописец ")
            assert set(call.kwargs["ws_data"]) == {"character_id", "quest_id", "kind", "assignment_id"}
        kinds = [call.kwargs["ws_data"]["kind"] for call in publish.await_args_list]
        assert kinds == ["offered", "assigned", "assigned", "assigned", "offered"]

    async def test_admin_side_does_show_the_moderator(self, qdb):
        await _personal(qdb)
        await _offer(qdb, 1)
        async with _api(qdb, MODERATOR) as c:
            page = (await c.get("/locations/admin/quest-assignments")).json()
        assert page["items"][0]["assigned_by"] == {"user_id": ADMIN_ID, "username": ADMIN_NAME}


# ═══════════════════════════════════════════════════════════════════════════════ offer lifecycle

class TestOfferLifecycle:

    async def test_revoke_only_an_open_offer(self, qdb):
        for qid in (1, 2, 3):
            await _personal(qdb, qid)
        accepted = await _offer(qdb, 1)
        await _accept_offer(qdb, accepted)
        declined = await _offer(qdb, 2)
        await _decline_offer(qdb, declined)
        failed = (await _assign(qdb, 3, [CHAR], ignore=False, mode="direct", accept_fn=AsyncMock(
            side_effect=HTTPException(status_code=403, detail="Нужно: уровень 99"))))["results"][0]["assignment_id"]
        async with _api(qdb, MODERATOR) as c:
            for aid in (accepted, declined, failed):
                resp = await c.post(f"/locations/admin/quest-assignments/{aid}/revoke")
                assert (resp.status_code, resp.json()["detail"]) == (409, quest_assign.MSG_REVOKE_ONLY_OFFERED)
            for aid in (999999, HUGE_ID, -1):
                resp = await c.post(f"/locations/admin/quest-assignments/{aid}/revoke")
                assert (resp.status_code, resp.json()["detail"]) == (404, quest_assign.MSG_ASSIGNMENT_NOT_FOUND)
        assert [(await _row(qdb, a))["status"] for a in (accepted, declined, failed)] == [
            "accepted", "declined", "failed_to_assign"]

    async def test_revoke_over_http_returns_the_row_and_hides_the_offer(self, qdb):
        await _personal(qdb)
        aid = await _offer(qdb, 1)
        async with _api(qdb, MODERATOR) as c:
            resp = await c.post(f"/locations/admin/quest-assignments/{aid}/revoke")
        row = resp.json()
        assert resp.status_code == 200
        assert (row["status"], row["revoked_by"], row["revoked_at"] is not None) == (
            "revoked", {"user_id": ADMIN_ID, "username": ADMIN_NAME}, True)
        assert (await quest_assign.list_offers(qdb, CHAR))["offers"] == []
        assert await _refused(_decline_offer(qdb, aid)) == (404, quest_assign.MSG_OFFER_NOT_FOUND)

    async def test_revoke_during_the_accept_loses(self, qdb):
        """The GM revokes while the player's accept is running: the accept wins (D6), the quest is taken once."""
        await _personal(qdb)
        aid = await _offer(qdb, 1)
        original = main._accept_and_notify

        async def _racing(session, *args, **kwargs):
            await quest_assign.revoke(session, aid, ADMIN_ID)  # lands between the offer check and the take
            return await original(session, *args, **kwargs)

        with patch.object(main, "_accept_and_notify", _racing):
            result = await _accept_offer(qdb, aid)
        row = await _row(qdb, aid)
        assert (row["status"], row["cq"]) == ("accepted", result["character_quest_id"])
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests WHERE quest_id = 1") == 1

    async def test_deleted_quest_row_keeps_the_audit(self, qdb):
        await _personal(qdb, 1, title="Тайное поручение")
        aid = await _offer(qdb, 1)
        await qdb.execute(text("DELETE FROM quest_objectives WHERE quest_id = 1"))
        await qdb.execute(text("DELETE FROM quests WHERE id = 1"))
        await qdb.commit()
        [offer] = (await quest_assign.list_offers(qdb, CHAR))["offers"]
        assert (offer["available"], offer["unavailable_reason"], offer["quest_title"], offer["quest"]) == (
            False, quest_assign.MSG_OFFER_UNAVAILABLE, "Тайное поручение", None)
        assert await _refused(_accept_offer(qdb, aid)) == (409, quest_assign.MSG_OFFER_UNAVAILABLE)
        page = await quest_assign.admin_list(qdb, quest_id=None, character_id=CHAR, status=None, page=1,
                                             page_size=20)
        assert page["items"][0]["quest_title"] == "Тайное поручение"
        await _decline_offer(qdb, aid)
        assert (await _row(qdb, aid))["status"] == "declined"

    async def test_switched_off_quest_unavailable_then_back(self, qdb):
        await _personal(qdb)
        aid = await _offer(qdb, 1)
        await qdb.execute(text("UPDATE quests SET is_active = 0 WHERE id = 1"))
        await qdb.commit()
        [offer] = (await quest_assign.list_offers(qdb, CHAR))["offers"]
        assert (offer["available"], offer["unavailable_reason"], offer["quest"]) == (
            False, quest_assign.MSG_OFFER_UNAVAILABLE, None)
        assert await _refused(_accept_offer(qdb, aid)) == (409, quest_assign.MSG_OFFER_UNAVAILABLE)
        assert (await _row(qdb, aid))["status"] == "offered"  # the GM may switch it back on
        await qdb.execute(text("UPDATE quests SET is_active = 1 WHERE id = 1"))
        await qdb.commit()
        [offer] = (await quest_assign.list_offers(qdb, CHAR))["offers"]
        assert offer["available"] is True
        assert (await _accept_offer(qdb, aid))["detail"] == "Квест принят"

    async def test_one_open_offer_per_character_and_quest_in_the_schema(self, qdb):
        await _personal(qdb)
        base = dict(quest_id=1, quest_title="Квест 1", character_id=CHAR, assigned_by_user_id=ADMIN_ID,
                    created_at=crud._utcnow())
        for st in ("declined", "declined", "revoked", "accepted", "failed_to_assign", "offered"):
            qdb.add(models.QuestAssignment(status=st, **base))
        await qdb.commit()
        qdb.add(models.QuestAssignment(status="offered", **base))
        with pytest.raises(IntegrityError):
            await qdb.commit()
        await qdb.rollback()
        qdb.add(models.QuestAssignment(status="offered", **{**base, "character_id": OTHER_CHAR}))
        await qdb.commit()
        assert await scalar(qdb, "SELECT COUNT(*) FROM quest_assignments WHERE status = 'offered'") == 2

    async def test_re_offer_after_decline_and_after_revoke(self, qdb):
        await _personal(qdb)
        first = await _offer(qdb, 1)
        await _decline_offer(qdb, first)
        second = await _offer(qdb, 1)
        await quest_assign.revoke(qdb, second, ADMIN_ID)
        third = await _offer(qdb, 1, message="Третий раз")
        assert len({first, second, third}) == 3
        [offer] = (await quest_assign.list_offers(qdb, CHAR))["offers"]
        assert (offer["assignment_id"], offer["message"]) == (third, "Третий раз")

    async def test_accept_error_keeps_the_offer_open(self, qdb):
        await _personal(qdb)
        aid = await _offer(qdb, 1)  # requirements met at the offer time
        await qdb.execute(text("UPDATE quests SET min_level = 50 WHERE id = 1"))
        await qdb.commit()
        status, detail = await _refused(_accept_offer(qdb, aid))
        assert status == 403 and detail.startswith("Нужно")
        assert (await _row(qdb, aid))["status"] == "offered"
        [offer] = (await quest_assign.list_offers(qdb, CHAR))["offers"]
        assert offer["available"] is True and offer["quest"]["locked_reason"]  # shown locked, not hidden

    async def test_ignore_offer_accepted_despite_a_later_requirement(self, qdb):
        await _personal(qdb)
        aid = await _offer(qdb, 1, ignore=True)
        await qdb.execute(text("UPDATE quests SET min_level = 50 WHERE id = 1"))
        await qdb.commit()
        assert (await _accept_offer(qdb, aid))["detail"] == "Квест принят"

    async def test_offer_of_a_quest_taken_elsewhere(self, qdb):
        await quest(qdb, 5, [(51, "kill_mob", MOB, 1)], active=False)
        aid = await _offer(qdb, 5)
        await main.accept_quest(quest_id=5, body=schemas.QuestAcceptRequest(character_id=CHAR), session=qdb,
                                current_user=user())
        [offer] = (await quest_assign.list_offers(qdb, CHAR))["offers"]
        assert (offer["available"], offer["unavailable_reason"]) == (False, quest_assign.MSG_OFFER_TAKEN)
        assert await _refused(_accept_offer(qdb, aid)) == (400, crud.MSG_QUEST_ALREADY_ACCEPTED)
        assert (await _row(qdb, aid))["status"] == "offered"
        await _decline_offer(qdb, aid)  # clears the stale offer
        assert (await quest_assign.list_offers(qdb, CHAR))["offers"] == []

    async def test_busy_player_cannot_accept_but_may_decline(self, qdb, monkeypatch):
        await _personal(qdb, 1)
        await _personal(qdb, 2)
        a1, a2 = await _offer(qdb, 1), await _offer(qdb, 2)
        monkeypatch.setattr(activity_lock, "get_activity_lock", _locked_jail())
        status, detail = await _refused(_accept_offer(qdb, a1))
        assert status == activity_lock.LOCK_STATUS_CODE and "тюрьме" in detail
        assert (await _row(qdb, a1))["status"] == "offered"
        assert await _decline_offer(qdb, a2) == {"detail": quest_assign.MSG_DECLINED}

    async def test_deleted_character_offer_cannot_be_acted_on(self, qdb):
        await _personal(qdb)
        aid = await _offer(qdb, 1, char=THIRD_CHAR)
        await qdb.execute(text("DELETE FROM characters WHERE id = :c"), {"c": THIRD_CHAR})
        await qdb.commit()
        assert (await _refused(_accept_offer(qdb, aid, THIRD_CHAR, THIRD_USER)))[0] == 404
        assert (await _refused(_decline_offer(qdb, aid, THIRD_CHAR, THIRD_USER)))[0] == 404


# ═══════════════════════════════════════════════════════════════════════════════ direct mode (D5)

class TestDirectMode:

    async def test_busy_lock_ignored_by_the_gm(self, qdb, monkeypatch):
        await _personal(qdb)
        monkeypatch.setattr(activity_lock, "get_activity_lock", _locked_jail())
        out = await _assign(qdb, 1, [CHAR], mode="direct")
        assert out["results"][0]["status"] == "assigned"
        assert await scalar(qdb, "SELECT status FROM character_quests WHERE quest_id = 1") == "active"

    @pytest.mark.parametrize("case", ["level", "previous", "completed", "daily", "cooldown", "final"])
    async def test_ignore_bypasses_every_requirement(self, qdb, case):
        cols = {}
        if case == "level":
            cols["min_level"] = 50
        elif case == "daily":
            cols["quest_type"] = "daily"
        elif case == "cooldown":
            cols["retry_cooldown_minutes"] = 600
        elif case == "final":
            cols["fail_is_final"] = True
        await _personal(qdb, **cols)
        if case == "previous":
            await quest(qdb, 9, [], active=False)
            await prereq(qdb, 1, 9)
        elif case in ("completed", "daily"):
            now = crud._utcnow().strftime("%Y-%m-%d %H:%M:%S")
            await completed(qdb, 90, 1, completed_at=now)
        elif case in ("cooldown", "final"):
            now = crud._utcnow().strftime("%Y-%m-%d %H:%M:%S")
            await qdb.execute(text(
                "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, failed_at, "
                "fail_reason, fail_text) VALUES (90, :c, 1, 'failed', :t, :t, 'condition', 'П')"),
                {"c": CHAR, "t": now})
            await qdb.commit()
        refused = (await _assign(qdb, 1, [CHAR], mode="direct"))["results"][0]
        assert refused["status"] == "failed" and refused["reason"], case
        assert (await _row(qdb, refused["assignment_id"]))["status"] == "failed_to_assign"
        assert (await _row(qdb, refused["assignment_id"]))["reason"] == refused["reason"]
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests WHERE status = 'active'") == 0
        given = (await _assign(qdb, 1, [CHAR], mode="direct", ignore=True))["results"][0]
        assert given["status"] == "assigned", (case, given)
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests WHERE status = 'active'") == 1

    @pytest.mark.real_reputation
    async def test_ignore_bypasses_the_reputation_tier(self, qdb):
        await create_reputation_tables(qdb)
        await qdb.execute(text("INSERT INTO character_reputation (character_id, region_id, value) "
                               "VALUES (:c, :r, 0)"), {"c": CHAR, "r": REGION_A})
        await qdb.commit()
        await quest(qdb, 5, [(51, "kill_mob", MOB, 1)], active=False, min_reputation_tier="trusted")
        refused = (await _assign(qdb, 5, [CHAR], mode="direct"))["results"][0]
        assert refused["status"] == "failed" and "Свой человек" in refused["reason"]
        assert (await _assign(qdb, 5, [CHAR], mode="direct", ignore=True))["results"][0]["status"] == "assigned"

    async def test_open_offer_revoked_by_a_direct_success(self, qdb):
        await _personal(qdb)
        offered = await _offer(qdb, 1, message="Предложение")
        out = await _assign(qdb, 1, [CHAR], mode="direct")
        direct = out["results"][0]["assignment_id"]
        assert ((await _row(qdb, offered))["status"], (await _row(qdb, offered))["revoked_by"]) == (
            "revoked", ADMIN_ID)
        assert (await _row(qdb, direct))["status"] == "accepted"
        assert (await quest_assign.list_offers(qdb, CHAR))["offers"] == []
        assert await scalar(qdb, "SELECT assignment_id FROM character_quests WHERE quest_id = 1") == direct

    async def test_failed_direct_keeps_the_offer(self, qdb):
        await _personal(qdb, min_level=50)
        offered = await _offer(qdb, 1, ignore=True)
        refused = (await _assign(qdb, 1, [CHAR], mode="direct"))["results"][0]
        assert refused["status"] == "failed"
        assert (await _row(qdb, offered))["status"] == "offered"

    async def test_unexpected_error_is_a_failed_row_and_the_batch_goes_on(self, qdb):
        await _personal(qdb)
        original = main._accept_and_notify

        async def _flaky(session, quest_id, character_id, **kwargs):
            if character_id == CHAR:
                raise RuntimeError("boom")
            return await original(session, quest_id, character_id, **kwargs)

        out = await _assign(qdb, 1, [CHAR, OTHER_CHAR], mode="direct", accept_fn=_flaky)
        assert [(r["character_id"], r["status"], r["reason"]) for r in out["results"]] == [
            (CHAR, "failed", quest_assign.MSG_ASSIGN_FAILED), (OTHER_CHAR, "assigned", None)]
        assert (await _row(qdb, out["results"][0]["assignment_id"]))["status"] == "failed_to_assign"
        assert "boom" not in json.dumps(out, ensure_ascii=False)

    async def test_mixed_batch_over_http_keeps_order_and_dedups(self, qdb):
        await _personal(qdb)
        await qdb.execute(text("INSERT INTO character_quests (character_id, quest_id, status) "
                               "VALUES (:c, 1, 'active')"), {"c": OTHER_CHAR})
        await qdb.commit()
        notify = AsyncMock()
        with patch.object(quest_notify, "notify_assignment", notify):
            async with _api(qdb, MODERATOR) as c:
                resp = await c.post("/locations/admin/quests/1/assign", json={
                    "character_ids": [THIRD_CHAR, NPC, CHAR, 999, OTHER_CHAR, CHAR, HUGE_ID], "mode": "direct",
                    "ignore_requirements": True})
        assert resp.status_code == 200, resp.text
        got = [(r["character_id"], r["status"], r["reason"]) for r in resp.json()["results"]]
        assert got == [
            (THIRD_CHAR, "assigned", None),
            (NPC, "failed", quest_assign.MSG_CHARACTER_NOT_FOUND),
            (CHAR, "assigned", None),
            (999, "failed", quest_assign.MSG_CHARACTER_NOT_FOUND),
            (OTHER_CHAR, "failed", crud.MSG_QUEST_ALREADY_ACCEPTED),
            (HUGE_ID, "failed", quest_assign.MSG_CHARACTER_NOT_FOUND),
        ]
        assert notify.await_count == 2
        # audit: rows only for real players (2 accepted + 1 refused)
        assert sorted(tuple(r) for r in (await qdb.execute(text(
            "SELECT character_id, status FROM quest_assignments"))).fetchall()) == [
            (CHAR, "accepted"), (OTHER_CHAR, "failed_to_assign"), (THIRD_CHAR, "accepted")]


# ═══════════════════════════════════════════════════════════════════════════════ party quests

class TestPartyAssign:

    @pytest.fixture(autouse=True)
    def _no_party_push(self):
        with patch.object(quest_notify, "notify_party_accepted", AsyncMock(return_value=None)):
            yield

    async def test_direct_to_a_member_gives_every_member_with_the_assignment(self, qdb):
        await _personal(qdb, is_party=True)
        await _party(qdb, CHAR, OTHER_CHAR)
        out = await _assign(qdb, 1, [OTHER_CHAR], mode="direct", message="Вдвоём")
        res = out["results"][0]
        assert (res["status"], res["delivered_to"]) == ("assigned", {"character_id": CHAR, "name": "Ашари"})
        rows = (await qdb.execute(text("SELECT character_id, assignment_id FROM character_quests "
                                       "WHERE quest_id = 1 ORDER BY character_id"))).fetchall()
        assert [tuple(r) for r in rows] == [(CHAR, res["assignment_id"]), (OTHER_CHAR, res["assignment_id"])]
        row = await _row(qdb, res["assignment_id"])
        assert (row["character_id"], row["requested"]) == (CHAR, OTHER_CHAR)
        for cid in (CHAR, OTHER_CHAR):
            [q] = await crud.get_active_quests(qdb, cid)
            assert (q["assigned_by_gm"], q["gm_signature"], q["gm_message"]) == (True, "Летописец", "Вдвоём")
        page = await quest_assign.admin_list(qdb, quest_id=None, character_id=OTHER_CHAR, status=None, page=1,
                                             page_size=20)
        assert page["total"] == 1  # the journal finds the row by the picked character too

    async def test_skipped_members_reported(self, qdb):
        await _personal(qdb, is_party=True)
        await completed(qdb, 90, 1, char=OTHER_CHAR)
        await _party(qdb, CHAR, OTHER_CHAR, THIRD_CHAR)
        res = (await _assign(qdb, 1, [CHAR], mode="direct"))["results"][0]
        assert res["status"] == "assigned"
        assert res["reason"].startswith("Пропущены: ") and "Чужой" in res["reason"]
        assert sorted(r[0] for r in (await qdb.execute(text(
            "SELECT character_id FROM character_quests WHERE quest_id = 1 AND status = 'active'"))).fetchall()) == [
            CHAR, THIRD_CHAR]

    async def test_ignore_applies_to_members_and_too_few_otherwise(self, qdb):
        await _personal(qdb, is_party=True, min_level=20)
        await qdb.execute(text("UPDATE characters SET level = 30 WHERE id = :c"), {"c": CHAR})
        await qdb.commit()
        await _party(qdb, CHAR, OTHER_CHAR)  # OTHER_CHAR is level 10
        refused = (await _assign(qdb, 1, [CHAR], mode="direct"))["results"][0]
        assert refused["status"] == "failed" and refused["reason"].startswith(crud.MSG_PARTY_TOO_FEW)
        assert "Чужой" in refused["reason"]  # the skipped member and why
        assert (await _row(qdb, refused["assignment_id"]))["status"] == "failed_to_assign"
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests") == 0
        given = (await _assign(qdb, 1, [CHAR], mode="direct", ignore=True))["results"][0]
        assert (given["status"], given["reason"]) == ("assigned", None)
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests WHERE assignment_id = :a",
                            a=given["assignment_id"]) == 2

    async def test_offer_goes_to_the_leader_and_only_the_leader_accepts(self, qdb):
        await _personal(qdb, is_party=True)
        await _party(qdb, CHAR, OTHER_CHAR)
        aid = (await _assign(qdb, 1, [OTHER_CHAR], message="Отряду"))["results"][0]["assignment_id"]
        assert (await quest_assign.list_offers(qdb, OTHER_CHAR))["offers"] == []
        assert len((await quest_assign.list_offers(qdb, CHAR))["offers"]) == 1
        assert await _refused(_accept_offer(qdb, aid, OTHER_CHAR, OTHER_USER)) == (
            404, quest_assign.MSG_OFFER_NOT_FOUND)
        result = await _accept_offer(qdb, aid)
        assert sorted(p["character_id"] for p in result["party"]["participants"]) == [CHAR, OTHER_CHAR]
        assert await scalar(qdb, "SELECT COUNT(*) FROM character_quests WHERE assignment_id = :a", a=aid) == 2
        [q] = await crud.get_active_quests(qdb, OTHER_CHAR)
        assert (q["assigned_by_gm"], q["gm_message"]) == (True, "Отряду")

    async def test_leader_left_after_the_offer_is_refused_normally(self, qdb):
        await _personal(qdb, is_party=True)
        await _party(qdb, CHAR, OTHER_CHAR)
        aid = await _offer(qdb, 1)
        await qdb.execute(text("DELETE FROM party_members WHERE character_id = :c"), {"c": OTHER_CHAR})
        await qdb.commit()
        status, _ = await _refused(_accept_offer(qdb, aid))
        assert status == 400  # too few participants — the leader rule is never bypassed
        assert (await _row(qdb, aid))["status"] == "offered"


# ═══════════════════════════════════════════════════════════════════════════════ anchor / rewards (D11)

@pytest.mark.real_reputation
class TestAnchorRewards:

    async def _rep(self, db):
        await create_reputation_tables(db)
        await db.commit()

    async def test_offer_accepted_elsewhere_anchors_at_the_accept(self, qdb):
        await _personal(qdb)
        aid = await _offer(qdb, 1)
        await _move(qdb, CHAR, LOC_B)
        cq_id = (await _accept_offer(qdb, aid))["character_quest_id"]
        assert await scalar(qdb, "SELECT anchor_location_id FROM character_quests WHERE id = :i", i=cq_id) == LOC_B

    async def test_personal_journal_pays_where_it_was_taken(self, qdb):
        await self._rep(qdb)
        await _personal(qdb, reward_currency=40, reputation_reward=15)
        await _assign(qdb, 1, [CHAR], mode="direct")  # CHAR stands in LOC_A
        await qdb.execute(text("UPDATE character_quest_progress SET current_count = 1, is_completed = 1"))
        await qdb.commit()
        await _move(qdb, CHAR, LOC_B)
        pay, rep = AsyncMock(return_value=40), AsyncMock(return_value=True)
        with patch.object(crud, "pay_character", pay), patch.object(main, "_apply_quest_reputation", rep):
            await _complete(qdb, 1)
        assert pay.await_args.kwargs["location_id"] == LOC_A
        assert rep.await_args.args[:2] == (CHAR, REGION_A)

    async def test_personal_npc_turn_in_pays_at_the_npc(self, qdb):
        await self._rep(qdb)
        await _personal(qdb, reward_currency=40, reputation_reward=15, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        await _assign(qdb, 1, [CHAR], mode="direct")  # taken in LOC_A, NPC_B stands in LOC_B
        await qdb.execute(text("UPDATE character_quest_progress SET current_count = 1, is_completed = 1"))
        await qdb.commit()
        await _move(qdb, CHAR, LOC_B)
        pay, rep = AsyncMock(return_value=40), AsyncMock(return_value=True)
        with patch.object(crud, "pay_character", pay), patch.object(main, "_apply_quest_reputation", rep):
            await _complete(qdb, 1, npc_id=NPC_B)
        assert pay.await_args.kwargs["location_id"] == LOC_B
        assert rep.await_args.args[:2] == (CHAR, REGION_B)
        assert await scalar(qdb, "SELECT status FROM character_quests WHERE quest_id = 1") == "completed"

    async def test_npc_quest_given_by_gm_keeps_the_giver_anchor(self, qdb):
        await self._rep(qdb)
        await quest(qdb, 5, [(51, "kill_mob", MOB, 1)], active=False, npc_id=NPC_B, reward_currency=40,
                    reputation_reward=15)
        await _assign(qdb, 5, [CHAR], mode="direct")
        assert await scalar(qdb, "SELECT anchor_location_id FROM character_quests WHERE quest_id = 5") is None
        await qdb.execute(text("UPDATE character_quest_progress SET current_count = 1, is_completed = 1"))
        await qdb.commit()
        pay, rep = AsyncMock(return_value=40), AsyncMock(return_value=True)
        with patch.object(crud, "pay_character", pay), patch.object(main, "_apply_quest_reputation", rep):
            await _complete(qdb, 5)
        assert pay.await_args.kwargs["location_id"] == LOC_B
        assert rep.await_args.args[:2] == (CHAR, REGION_B)


# ═══════════════════════════════════════════════════════════════════════════════ admin journal / search

class TestAdminJournalAndSearchHttp:

    async def test_filters_paging_and_order(self, qdb):
        for qid in (1, 2):
            await _personal(qdb, qid)
        a = await _offer(qdb, 1)
        b = await _offer(qdb, 1, char=OTHER_CHAR)
        await _decline_offer(qdb, b, OTHER_CHAR, OTHER_USER)
        c_ = await _offer(qdb, 2)
        await quest_assign.revoke(qdb, c_, ADMIN_ID)
        d = await _offer(qdb, 2, char=THIRD_CHAR)
        async with _api(qdb, MODERATOR) as c:
            async def ids(**params):
                resp = await c.get("/locations/admin/quest-assignments", params=params)
                assert resp.status_code == 200, resp.text
                body = resp.json()
                return body["total"], [i["id"] for i in body["items"]]
            assert await ids() == (4, [d, c_, b, a])
            assert await ids(quest_id=1) == (2, [b, a])
            assert await ids(character_id=CHAR) == (2, [c_, a])
            for st, expected in (("offered", [d, a]), ("declined", [b]), ("revoked", [c_]), ("accepted", []),
                                 ("failed_to_assign", [])):
                assert (await ids(status=st))[1] == expected, st
            assert await ids(page_size=3, page=2) == (4, [a])
            assert await ids(page=9) == (4, [])
            for bad in ({"status": "open"}, {"status": "' OR 1=1 --"}, {"page_size": 51}, {"page_size": 0},
                        {"page": 0}, {"quest_id": 0}, {"character_id": -1}, {"quest_id": "x"}):
                assert (await c.get("/locations/admin/quest-assignments", params=bad)).status_code == 422, bad

    async def test_search_limits_and_escaping(self, qdb):
        for i in range(25):
            await qdb.execute(text("INSERT INTO characters (id, name, user_id, level) VALUES (:i, :n, 50, 1)"),
                              {"i": 200 + i, "n": f"Пилигрим {i:02d}"})
        await qdb.execute(text("INSERT INTO characters (id, name, user_id, level) VALUES (300, 'Сто%_!проц', 51, 1)"))
        await qdb.execute(text("INSERT INTO characters (id, name, is_npc) VALUES (301, 'Пилигрим-НПС', 1)"))
        await qdb.commit()
        async with _api(qdb, MODERATOR) as c:
            async def search(**params):
                resp = await c.get("/locations/admin/quest-assign/characters", params=params)
                return resp.status_code, resp.json()
            st, found = await search(q="Пилигрим")
            assert st == 200 and len(found) == 20 and 301 not in [f["id"] for f in found]
            for term in ("%", "_", "!", "%_!"):
                st, found = await search(q=term)
                assert st == 200 and [f["id"] for f in found] == [300], term
            st, found = await search(q=SQLI)
            assert (st, found) == (200, [])
            st, found = await search(q=XSS)
            assert (st, found) == (200, [])
            assert await search() == (200, [])
            assert await search(q="   ") == (200, [])
            assert (await search(q="я" * 101))[0] == 422
            ids_100 = ",".join(str(200 + (i % 25)) for i in range(100))
            st, found = await search(ids=ids_100)
            assert st == 200 and len(found) == 25  # dedup
            assert (await search(ids=",".join(["1"] * 101)))[0] == 422
            for bad in ("1,x", "0", "-5", "1;DROP TABLE characters"):
                assert (await search(ids=bad))[0] == 422, bad
            st, found = await search(ids=f"{NPC},{CHAR},{HUGE_ID}")
            assert (st, [f["id"] for f in found]) == (200, [CHAR])
        assert await scalar(qdb, "SELECT COUNT(*) FROM characters") > 25


# ═══════════════════════════════════════════════════════════════════════════════ input validation over HTTP

class TestAssignInputHttp:

    async def test_bounds(self, qdb):
        await _personal(qdb)
        async with _api(qdb, MODERATOR) as c:
            async def post(body, qid=1):
                return await c.post(f"/locations/admin/quests/{qid}/assign", json=body)
            for bad in ({"character_ids": list(range(1, 52))}, {"character_ids": []}, {},
                        {"character_ids": [0]}, {"character_ids": [-5]}, {"character_ids": ["x"]},
                        {"character_ids": [CHAR], "mode": "force"}, {"character_ids": [CHAR], "mode": ""},
                        {"character_ids": [CHAR], "message": "я" * 501}):
                assert (await post(bad)).status_code == 422, bad
            assert await scalar(qdb, "SELECT COUNT(*) FROM quest_assignments") == 0
            fifty = list(range(1000, 1049)) + [CHAR]
            resp = await post({"character_ids": fifty, "message": "я" * 500})
            assert resp.status_code == 200
            results = resp.json()["results"]
            assert len(results) == 50 and [r["status"] for r in results].count("offered") == 1
            assert await scalar(qdb, "SELECT message FROM quest_assignments") == "я" * 500
            for qid in (999, HUGE_ID, -1):
                resp = await post({"character_ids": [CHAR]}, qid)
                assert (resp.status_code, resp.json()["detail"]) == (404, quest_assign.MSG_QUEST_NOT_FOUND)

    async def test_injection_and_xss_verbatim(self, qdb):
        await _personal(qdb, title=XSS)
        message = f"{SQLI}\n{XSS}"
        publish = AsyncMock()
        with patch.object(quest_notify.rabbitmq_publisher, "publish_notification", publish):
            async with _api(qdb, MODERATOR) as c:
                resp = await c.post("/locations/admin/quests/1/assign",
                                    json={"character_ids": [CHAR], "message": f"  {message}  "})
                assert resp.status_code == 200 and resp.json()["results"][0]["status"] == "offered"
                admin_row = (await c.get("/locations/admin/quest-assignments")).json()["items"][0]
        async with _api(qdb, PLAYER) as c:
            [offer] = (await c.get("/locations/quests/offers", params={"character_id": CHAR})).json()["offers"]
        assert offer["message"] == message and offer["quest_title"] == XSS
        assert admin_row["message"] == message and admin_row["quest_title"] == XSS
        assert publish.await_args.args[1] == f"Летописец предлагает вам задание «{XSS}»: «{message}»"
        assert await scalar(qdb, "SELECT COUNT(*) FROM quest_assignments") == 1


# ═══════════════════════════════════════════════════════════════════════════════ regression

class TestRegression:

    async def test_npc_list_golden_with_personal_quests_and_a_gm_offer_around(self, qdb):
        await _npc_scenario(qdb)
        await _personal(qdb, 20)
        await _personal(qdb, 21, min_level=99, is_party=True)
        await _assign(qdb, 20, [CHAR])
        await _assign(qdb, 1, [CHAR])  # an open GM offer of the NPC's own quest changes nothing at the NPC
        assert _normalised(await crud.get_available_quests_for_npc(qdb, NPC, CHAR)) == NPC_LIST_GOLDEN

    async def test_npc_accept_http_unchanged_and_no_assignment(self, qdb):
        await quest(qdb, 1, [(11, "kill_mob", MOB, 1)], active=False)
        async with _api(qdb, PLAYER) as c:
            resp = await c.post("/locations/quests/1/accept", json={"character_id": CHAR})
        assert (resp.status_code, resp.json()) == (200, {"detail": "Квест принят", "character_quest_id": 1,
                                                         "party": None, "issued_items": [], "issued_pending": False})
        assert await scalar(qdb, "SELECT assignment_id FROM character_quests WHERE id = 1") is None
        assert await scalar(qdb, "SELECT COUNT(*) FROM quest_assignments") == 0

    async def test_admin_list_source_personal_over_http(self, qdb):
        await _personal(qdb, 1)
        await quest(qdb, 2, [], active=False)
        async with _api(qdb, _who(1, "admin", ["locations:read"])) as c:
            personal = await c.get("/locations/admin/quests", params={"source": "personal"})
            npc = await c.get("/locations/admin/quests", params={"source": "npc"})
            none = await c.get("/locations/admin/quests", params={"source": "none"})
            bad = await c.get("/locations/admin/quests", params={"source": "gm"})

        def ids(resp):
            body = resp.json()
            return [q["id"] for q in (body["items"] if isinstance(body, dict) else body)]
        assert (ids(personal), ids(npc), ids(none), bad.status_code) == ([1], [2], [], 422)
