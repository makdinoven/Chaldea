"""FEAT-224 task #1 — focused tests of personal quests and GM assignments: the 5th source `personal` in the admin
rules, the closed generic accept, the unlock push, the requirement bypass, assign (offer / direct / party
redirect / per-character results), the player offers (list / accept / decline), revoke, the admin journal and
search, the journal GM fields without the moderator identity, and the accept-time anchor.

Runs on the FEAT-219 real-aiosqlite fixture (+ a `users` table). The full QA set is
task #5.
"""

import json
import os
import sys
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import auth_http  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_anchor  # noqa: E402
import quest_assign  # noqa: E402
import quest_notify  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, MOB, NPC, OTHER_CHAR, OTHER_USER, USER, completed, db, event_loop, prereq, quest, scalar,
    user,
)

ADMIN_ID, ADMIN_NAME = 77, "Модератор Тайный"
THIRD_CHAR, THIRD_USER = 102, 7


@pytest.fixture()
async def adb(db):
    await db.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, avatar TEXT)"))
    await db.execute(text("INSERT INTO users (id, username) VALUES (:a, :n), (:u, 'Игрок')"),
                     {"a": ADMIN_ID, "n": ADMIN_NAME, "u": USER})
    await db.execute(text("INSERT INTO characters (id, name, user_id, level, current_location_id) "
                          "VALUES (:c, 'Третий_1', :u, 3, :l)"), {"c": THIRD_CHAR, "u": THIRD_USER, "l": LOC_B})
    await db.commit()
    return db


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _personal(db, qid=1, **cols):
    await quest(db, qid, [(qid * 10 + 1, "kill_mob", MOB, 1, False)], npc_id=None, active=False,
                source_type="personal", **cols)


def _admin():
    return user(ADMIN_ID, "moderator", ["quests:assign"])


async def _assign(db, qid, ids, mode="offer", ignore=False, message=None, notify=None):
    notify = notify or AsyncMock()
    body = schemas.QuestAssignRequest(character_ids=ids, mode=mode, ignore_requirements=ignore, message=message)
    return await quest_assign.assign(db, qid, body, ADMIN_ID, main._accept_and_notify, notify), notify


async def _accept_offer(db, assignment_id, char=CHAR, uid=USER):
    return await main.accept_quest_offer(assignment_id=assignment_id,
                                         body=schemas.QuestOfferActionRequest(character_id=char),
                                         session=db, current_user=user(uid))


async def _party(db, leader, *members):
    await db.execute(text("INSERT INTO parties (id, name, leader_character_id) VALUES (1, 'Отряд', :l)"),
                     {"l": leader})
    for cid in (leader,) + members:
        await db.execute(text("INSERT INTO party_members (party_id, character_id, status) VALUES (1, :c, 'accepted')"),
                         {"c": cid})
    await db.commit()


# ═══════════════════════════════════════════════════════════════════════════════ admin source (D1)

class TestPersonalSource:

    async def test_create_forces_other_source_fields_off(self, adb):
        created = await crud.create_quest(adb, {
            "title": "Личное", "objectives": [], "turn_in_mode": "journal", "source_type": "personal",
            "npc_id": NPC, "board_id": 5, "customer_text": "X", "notice_style": "wanted",
            "place_location_id": LOC_A, "discovery_text": "Сцена", "consume_source_item": False,
            "discovery_hidden_until_met": False})
        assert (created.source_type, created.npc_id, created.board_id, created.customer_text, created.notice_style,
                created.place_location_id, created.discovery_text, created.consume_source_item,
                created.discovery_hidden_until_met) == ("personal", None, None, None, None, None, None, True, True)
        listed = await crud.quest_admin_list_view(adb, await crud.get_quests_admin(adb, source="personal"))
        assert [(q["id"], q["source_type"], q["open_offers_count"]) for q in listed] == [(created.id, "personal", 0)]
        assert await crud.get_quests_admin(adb, source="none") == []

    async def test_giverless_rules_apply(self, adb):
        refused = await _refused(crud.create_quest(adb, {
            "title": "Личное", "objectives": [], "turn_in_mode": "npc", "source_type": "personal"}))
        assert refused[0] == 400
        refused = await _refused(crud.create_quest(adb, {
            "title": "Личное", "turn_in_mode": "journal", "source_type": "personal",
            "objectives": [{"description": "Отнести", "objective_type": "deliver", "target_id": 31,
                            "target_count": 1}]}))
        assert refused == (400, crud.MSG_DELIVER_NEEDS_TARGET)

    async def test_schema_accepts_personal_and_update_switches_away_from_item(self, adb):
        assert schemas.QuestCreate(title="X", objectives=[], source_type="personal").source_type == "personal"
        await quest(adb, 3, [], npc_id=None, active=False, source_type="item")
        adb.add(models.QuestSourceItem(quest_id=3, item_id=31))
        await adb.commit()
        updated = await crud.update_quest(adb, 3, {"source_type": "personal"})
        assert updated.source_type == "personal"
        assert await scalar(adb, "SELECT COUNT(*) FROM quest_source_items WHERE quest_id = 3") == 0


# ═══════════════════════════════════════════════════════════════════════════════ closed takes (D2)

class TestOnlyFromGm:

    @pytest.mark.parametrize("board_id", [None, 70])
    async def test_generic_accept_refused(self, adb, board_id):
        await _personal(adb)
        refused = await _refused(main.accept_quest(
            quest_id=1, body=schemas.QuestAcceptRequest(character_id=CHAR, board_id=board_id), session=adb,
            current_user=user()))
        assert refused == (409, main.MSG_TAKE_PERSONAL)
        assert await scalar(adb, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_npc_list_and_unlock_push_never_show_it(self, adb):
        await quest(adb, 5, [], active=False)
        await _personal(adb, 6)
        await prereq(adb, 6, 5)
        await completed(adb, 90, 5)
        assert await quest_notify.build_unlock_messages(adb, CHAR, 5) == []
        assert [q["id"] for q in await crud.get_available_quests_for_npc(adb, NPC, CHAR)] == [5]

    async def test_npc_quest_accept_unchanged(self, adb):
        await quest(adb, 5, [(51, "kill_mob", MOB, 1, False)], active=False)
        result = await main.accept_quest(quest_id=5, body=schemas.QuestAcceptRequest(character_id=CHAR),
                                         session=adb, current_user=user())
        assert result["detail"] == "Квест принят"
        assert await scalar(adb, "SELECT assignment_id FROM character_quests WHERE id = :i",
                            i=result["character_quest_id"]) is None


# ═══════════════════════════════════════════════════════════════════════════════ bypass (D3)

class TestRequirementBypass:

    async def test_bypass_keeps_only_already_active(self, adb):
        await _personal(adb, min_level=50)
        q = await crud.get_quest_by_id(adb, 1)
        now = crud._utcnow()
        blocked = await crud._take_block(adb, q, CHAR, now)
        assert blocked is not None and blocked.status_code == 403
        assert await crud._take_block(adb, q, CHAR, now, bypass_requirements=True) is None
        adb.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="active"))
        await adb.commit()
        active = await crud._take_block(adb, q, CHAR, now, bypass_requirements=True)
        assert (active.status_code, active.detail) == (400, crud.MSG_QUEST_ALREADY_ACCEPTED)


# ═══════════════════════════════════════════════════════════════════════════════ assign (D5) + offers (D6)

class TestAssignAndOffers:

    async def test_offer_refused_without_ignore_offered_with_it(self, adb):
        await _personal(adb, min_level=50)
        out, notify = await _assign(adb, 1, [CHAR])
        assert out["results"][0]["status"] == "failed" and out["results"][0]["reason"].startswith("Нужно")
        assert await scalar(adb, "SELECT status FROM quest_assignments") == "failed_to_assign"
        notify.assert_not_awaited()
        out, notify = await _assign(adb, 1, [CHAR], ignore=True, message="Ищи у реки")
        res = out["results"][0]
        assert (res["status"], res["reason"], res["delivered_to"]) == ("offered", None, None)
        notify.assert_awaited_once_with(USER, CHAR, 1, res["assignment_id"], "offered", "Квест 1", "Ищи у реки")
        dup, _ = await _assign(adb, 1, [CHAR], ignore=True)
        assert dup["results"][0]["reason"] == quest_assign.MSG_ALREADY_OFFERED

    async def test_offer_accept_flow_and_no_identity_leak(self, adb):
        await _personal(adb, min_level=50)
        out, _ = await _assign(adb, 1, [CHAR], ignore=True, message="Ищи у реки")
        aid = out["results"][0]["assignment_id"]
        view = await main.get_quest_offers(character_id=CHAR, session=adb, current_user=user())
        offer = view["offers"][0]
        assert (offer["assignment_id"], offer["available"], offer["signature"], offer["message"]) == (
            aid, True, "Летописец", "Ищи у реки")
        assert offer["quest"]["locked_reason"] is None and offer["quest"]["source_type"] == "personal"
        # a stranger: list 403, accept / decline 404 one text
        assert (await _refused(main.get_quest_offers(character_id=CHAR, session=adb,
                                                     current_user=user(OTHER_USER))))[0] == 403
        assert await _refused(_accept_offer(adb, aid, OTHER_CHAR, OTHER_USER)) == (
            404, quest_assign.MSG_OFFER_NOT_FOUND)
        result = await _accept_offer(adb, aid)
        cq_id = result["character_quest_id"]
        assert await scalar(adb, "SELECT assignment_id FROM character_quests WHERE id = :i", i=cq_id) == aid
        assert await scalar(adb, "SELECT status FROM quest_assignments WHERE id = :i", i=aid) == "accepted"
        assert await scalar(adb, "SELECT character_quest_id FROM quest_assignments WHERE id = :i", i=aid) == cq_id
        assert (await main.get_quest_offers(character_id=CHAR, session=adb, current_user=user()))["offers"] == []
        active = await crud.get_active_quests(adb, CHAR)
        assert (active[0]["assigned_by_gm"], active[0]["gm_signature"], active[0]["gm_message"]) == (
            True, "Летописец", "Ищи у реки")
        payload = json.dumps([view, active], default=str, ensure_ascii=False)
        assert ADMIN_NAME not in payload and "assigned_by_user" not in payload and "revoked_by" not in payload
        assert await _refused(_accept_offer(adb, aid)) == (404, quest_assign.MSG_OFFER_NOT_FOUND)

    async def test_ignore_reopens_a_completed_quest(self, adb):
        await _personal(adb)
        await completed(adb, 90, 1)
        refused, _ = await _assign(adb, 1, [CHAR])
        assert refused["results"][0]["reason"] == crud.MSG_QUEST_ALREADY_DONE
        out, _ = await _assign(adb, 1, [CHAR], ignore=True)
        offer = (await quest_assign.list_offers(adb, CHAR))["offers"][0]
        assert offer["available"] and offer["quest"]["player_status"] == "available"
        result = await _accept_offer(adb, out["results"][0]["assignment_id"])
        assert result["detail"] == "Квест принят"

    async def test_direct_assign_and_already_active(self, adb):
        await _personal(adb)
        out, notify = await _assign(adb, 1, [CHAR, CHAR, 999], mode="direct", message="Срочно")
        assert [(r["character_id"], r["status"]) for r in out["results"]] == [(CHAR, "assigned"), (999, "failed")]
        assert out["results"][1]["reason"] == quest_assign.MSG_CHARACTER_NOT_FOUND
        aid = out["results"][0]["assignment_id"]
        row = (await adb.execute(text("SELECT status, character_quest_id, mode FROM quest_assignments WHERE id = :i"),
                                 {"i": aid})).first()
        assert row[0] == "accepted" and row[2] == "direct"
        assert await scalar(adb, "SELECT assignment_id FROM character_quests WHERE id = :i", i=row[1]) == aid
        assert notify.await_args.args[4] == "assigned"
        again, _ = await _assign(adb, 1, [CHAR], mode="direct", ignore=True)
        assert again["results"][0]["reason"] == crud.MSG_QUEST_ALREADY_ACCEPTED
        assert await scalar(adb, "SELECT status FROM quest_assignments WHERE id = :i",
                            i=again["results"][0]["assignment_id"]) == "failed_to_assign"
        assert await scalar(adb, "SELECT COUNT(*) FROM quest_assignments") == 2  # no row for an unknown character

    async def test_inactive_and_unknown_quest(self, adb):
        await _personal(adb, is_active=False)
        assert await _refused(_assign(adb, 1, [CHAR])) == (400, quest_assign.MSG_QUEST_INACTIVE)
        assert await _refused(_assign(adb, 42, [CHAR])) == (404, quest_assign.MSG_QUEST_NOT_FOUND)

    async def test_party_quest_goes_to_the_leader(self, adb):
        await _personal(adb, is_party=True)
        await _party(adb, OTHER_CHAR, CHAR)
        out, notify = await _assign(adb, 1, [CHAR, OTHER_CHAR, THIRD_CHAR])
        by_char = {r["character_id"]: r for r in out["results"]}
        assert by_char[CHAR]["status"] == "offered"
        assert by_char[CHAR]["delivered_to"] == {"character_id": OTHER_CHAR, "name": "Чужой"}
        assert by_char[OTHER_CHAR]["reason"] == quest_assign.MSG_LEADER_ALREADY
        assert by_char[THIRD_CHAR]["reason"] == quest_assign.MSG_NOT_IN_PARTY
        row = (await adb.execute(text("SELECT character_id, requested_character_id FROM quest_assignments "
                                      "WHERE status = 'offered'"))).first()
        assert tuple(row) == (OTHER_CHAR, CHAR)
        assert notify.await_args.args[:2] == (OTHER_USER, OTHER_CHAR)

    async def test_decline_revoke_and_deleted_quest(self, adb):
        await _personal(adb)
        await _personal(adb, 2)
        first, _ = await _assign(adb, 1, [CHAR])
        second, _ = await _assign(adb, 2, [CHAR])
        a1, a2 = first["results"][0]["assignment_id"], second["results"][0]["assignment_id"]
        # revoke: only an open offer
        revoked = await main.revoke_quest_assignment_admin(assignment_id=a1, session=adb, admin=_admin())
        assert revoked["status"] == "revoked" and revoked["revoked_by"]["username"] == ADMIN_NAME
        assert await _refused(quest_assign.revoke(adb, a1, ADMIN_ID)) == (409, quest_assign.MSG_REVOKE_ONLY_OFFERED)
        assert await _refused(quest_assign.revoke(adb, 999, ADMIN_ID)) == (404, quest_assign.MSG_ASSIGNMENT_NOT_FOUND)
        assert await _refused(_accept_offer(adb, a1)) == (404, quest_assign.MSG_OFFER_NOT_FOUND)
        # accept beats a concurrent revoke
        await quest_assign.mark_accepted(adb, a1, 555)
        assert await scalar(adb, "SELECT status FROM quest_assignments WHERE id = :i", i=a1) == "accepted"
        # the quest deleted: offer unavailable (snapshot title), accept 409, decline OK
        await adb.execute(text("UPDATE quest_assignments SET quest_id = NULL WHERE id = :i"), {"i": a2})
        await adb.commit()
        offer = (await quest_assign.list_offers(adb, CHAR))["offers"][0]
        assert (offer["available"], offer["unavailable_reason"], offer["quest_title"], offer["quest"]) == (
            False, quest_assign.MSG_OFFER_UNAVAILABLE, "Квест 2", None)
        assert await _refused(_accept_offer(adb, a2)) == (409, quest_assign.MSG_OFFER_UNAVAILABLE)
        assert await _refused(main.decline_quest_offer(
            assignment_id=a2, body=schemas.QuestOfferActionRequest(character_id=OTHER_CHAR), session=adb,
            current_user=user(OTHER_USER))) == (404, quest_assign.MSG_OFFER_NOT_FOUND)
        declined = await main.decline_quest_offer(
            assignment_id=a2, body=schemas.QuestOfferActionRequest(character_id=CHAR), session=adb,
            current_user=user())
        assert declined == {"detail": quest_assign.MSG_DECLINED}
        assert (await quest_assign.list_offers(adb, CHAR))["offers"] == []

    async def test_deleted_character_offer_vanishes(self, adb):
        await _personal(adb)
        await _assign(adb, 1, [THIRD_CHAR])
        assert len((await quest_assign.list_offers(adb, THIRD_CHAR))["offers"]) == 1
        await adb.execute(text("DELETE FROM characters WHERE id = :c"), {"c": THIRD_CHAR})
        await adb.commit()
        assert (await quest_assign.list_offers(adb, THIRD_CHAR))["offers"] == []
        page = await quest_assign.admin_list(adb, quest_id=1, character_id=None, status=None, page=1, page_size=20)
        assert page["total"] == 1 and page["items"][0]["character_name"] is None

    async def test_npc_quest_given_by_gm_shows_signature_in_history(self, adb):
        await quest(adb, 5, [], active=False)
        out, _ = await _assign(adb, 5, [CHAR], mode="direct", message="Вернул после сбоя")
        cq_id = await scalar(adb, "SELECT character_quest_id FROM quest_assignments WHERE id = :i",
                             i=out["results"][0]["assignment_id"])
        await adb.execute(text("UPDATE character_quests SET status = 'completed', completed_at = '2026-12-10' "
                               "WHERE id = :i"), {"i": cq_id})
        await adb.commit()
        item = (await crud.get_completed_quests(adb, CHAR))["items"][0]
        assert (item["source_type"], item["assigned_by_gm"], item["gm_signature"], item["gm_message"]) == (
            "npc", True, "Летописец", "Вернул после сбоя")


# ═══════════════════════════════════════════════════════════════════════════════ admin journal / search / RBAC

class TestAdminTools:

    async def test_list_filters_and_paging(self, adb):
        await _personal(adb)
        await _personal(adb, 2)
        await _assign(adb, 1, [CHAR, OTHER_CHAR])
        await _assign(adb, 2, [CHAR])
        page = await main.list_quest_assignments_admin(quest_id=None, character_id=CHAR, status="offered", page=1,
                                                       page_size=1, session=adb, admin=_admin())
        assert page["total"] == 2 and len(page["items"]) == 1
        assert page["items"][0]["assigned_by"] == {"user_id": ADMIN_ID, "username": ADMIN_NAME}
        assert (await quest_assign.admin_list(adb, quest_id=1, character_id=None, status=None, page=1,
                                              page_size=20))["total"] == 2
        view = schemas.QuestRead(**await crud.quest_admin_view(adb, await crud.get_quest_by_id(adb, 1)))
        assert (view.open_offers_count, view.assignments_count) == (2, 2)

    async def test_search_players_only_with_escaped_wildcards(self, adb):
        assert [c["id"] for c in await quest_assign.search_characters(adb, "%", None)] == []
        assert [c["id"] for c in await quest_assign.search_characters(adb, "_", None)] == [THIRD_CHAR]
        found = await quest_assign.search_characters(adb, str(CHAR), None)
        assert found[0]["id"] == CHAR and found[0]["location_name"] == "Застава"
        assert await quest_assign.search_characters(adb, "Наставник", None) == []  # NPCs excluded
        assert [c["id"] for c in await quest_assign.search_characters(adb, None, [OTHER_CHAR, NPC])] == [OTHER_CHAR]

    async def test_permission_required(self):
        checker = auth_http.require_permission("quests:assign")
        with pytest.raises(HTTPException) as exc:
            checker(user(1, "moderator", ["quests:progress"]))
        assert exc.value.status_code == 403
        assert checker(_admin()).id == ADMIN_ID

    def test_request_validation(self):
        with pytest.raises(Exception):
            schemas.QuestAssignRequest(character_ids=list(range(1, 52)))
        with pytest.raises(Exception):
            schemas.QuestAssignRequest(character_ids=[1], mode="force")
        assert schemas.QuestAssignRequest(character_ids=[1], message="   ").message is None


# ═══════════════════════════════════════════════════════════════════════════════ notifications (D9) + anchor (D11)

class TestNotifyAndAnchor:

    async def test_notification_text_and_payload(self):
        publish = AsyncMock()
        with patch.object(quest_notify.rabbitmq_publisher, "publish_notification", publish):
            await quest_notify.notify_assignment(USER, CHAR, 1, 9, quest_notify.KIND_OFFERED, "Тайна", "Иди")
            await quest_notify.notify_assignment(None, CHAR, 1, 9, quest_notify.KIND_ASSIGNED, "Тайна", None)
        publish.assert_awaited_once()
        args, kwargs = publish.await_args
        assert args == (USER, "Летописец предлагает вам задание «Тайна»: «Иди»")
        assert kwargs["ws_data"] == {"character_id": CHAR, "quest_id": 1, "kind": "offered", "assignment_id": 9}
        assert quest_notify.assignment_message("assigned", "Тайна", None) == "Летописец выдал вам задание «Тайна»"

    async def test_personal_journal_quest_anchored_at_accept(self, adb):
        await _personal(adb)
        out, _ = await _assign(adb, 1, [CHAR], mode="direct")
        cq_id = await scalar(adb, "SELECT character_quest_id FROM quest_assignments WHERE id = :i",
                             i=out["results"][0]["assignment_id"])
        assert await scalar(adb, "SELECT anchor_location_id FROM character_quests WHERE id = :i", i=cq_id) == LOC_A
        q = await crud.get_quest_by_id(adb, 1)
        assert await crud.row_anchor_location(adb, cq_id, q) == LOC_A
        ref = quest_anchor.anchor_ref(q, row_anchor_location_id=LOC_A)
        assert quest_anchor.is_sourceless_anchor(ref) and await quest_anchor.anchor_location(adb, ref) == LOC_A
        assert quest_anchor.ref_from_params(quest_anchor.ref_params(ref)).source_type == "personal"
