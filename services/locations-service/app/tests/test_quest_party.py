"""FEAT-221 task #3 — party quests: accept by the leader (skipped members, minimum, race), the board's virtual
`party_leader` requirement, the mirror write on every progress / stage path (engine, internal single,
delivery, custom tick, stage advance, dialogue branch / fail, admin stage move), group-deed dedupe
(`meta.group_ref`), membership drift (left / disbanded / new leader; lazy, engine and sweep), the leader
turn-in paying every participant once, abandon in a party, the journal party block and the admin panel fields.

Real aiosqlite harness (`quest219_sqlite` / `stage220_helpers`); only the network and the notifications are
patched. Characters: CHAR (100, user 5) leads, OTHER_CHAR (101, user 6) is the member, THIRD (102, user 7).
"""

import os
import sys
from contextlib import ExitStack
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import quest_failure  # noqa: E402
import quest_party  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, HERB, NPC, OTHER_CHAR, OTHER_USER, USER, Network, bag, db, event_loop, gold, scalar, status, turn_in,
    user, xp,
)
from feat257_helpers import decide  # noqa: E402
from stage220_helpers import (  # noqa: E402
    amulet_objectives, amulet_stages, batch, choose, create_quest, create_tree, current, effect, kill, obj,
    refused, staged_ids, tick_custom,
)

THIRD, THIRD_USER = 102, 7


# ------------------------------------------------------------------------------------------------- helpers

async def _third(db, level=10):
    await db.execute(text("INSERT INTO characters (id, name, user_id, level, current_location_id) "
                          "VALUES (:c, 'Третий', :u, :lvl, 1)"), {"c": THIRD, "u": THIRD_USER, "lvl": level})
    await db.execute(text("INSERT INTO character_attributes VALUES (:c, 1000, 0)"), {"c": THIRD})
    await db.commit()


async def _party(db, leader=CHAR, *members):
    pid = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES ('Отряд', :l)"),
                            {"l": leader})).lastrowid
    for i, cid in enumerate((leader,) + members):
        await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                              "VALUES (:p, :c, :lead, 'accepted')"), {"p": pid, "c": cid, "lead": int(i == 0)})
    await db.commit()
    return pid


async def _leave(db, pid, cid, new_leader=None):
    await db.execute(text("DELETE FROM party_members WHERE party_id = :p AND character_id = :c"), {"p": pid, "c": cid})
    if new_leader is not None:
        await db.execute(text("UPDATE parties SET leader_character_id = :l WHERE id = :p"), {"l": new_leader, "p": pid})
    await db.commit()


async def _disband(db, pid):
    await db.execute(text("DELETE FROM party_members WHERE party_id = :p"), {"p": pid})
    await db.execute(text("DELETE FROM parties WHERE id = :p"), {"p": pid})
    await db.commit()


def _patches(stack, notify=None, accepted=None, completed=None):
    stack.enter_context(patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_failures", notify or AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_party_accepted",
                                     accepted or AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_party_completed",
                                     completed or AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_unlocks", AsyncMock(return_value=None)))


async def _accept(db, qid, char=CHAR, uid=USER, accepted=None):
    with ExitStack() as stack:
        _patches(stack, accepted=accepted)
        return await main.accept_quest(quest_id=qid, body=schemas.QuestAcceptRequest(character_id=char),
                                       session=db, current_user=user(uid))


async def _turn_in(db, qid, char=CHAR, uid=USER, net=None, completed=None, notify=None):
    with ExitStack() as stack:
        _patches(stack, notify=notify, completed=completed)
        return await turn_in(db, qid, char=char, uid=uid, net=net)


async def _journal(db, char=CHAR, notify=None):
    with ExitStack() as stack:
        _patches(stack, notify=notify)
        return {q["quest_id"]: q for q in await main.get_active_quests(character_id=char, session=db,
                                                                         current_user=user())}


async def _party_quest(db, objectives=None, **kw):
    kw.setdefault("title", "Облава")
    kw.setdefault("reward_currency", 50)
    kw.setdefault("reward_exp", 30)
    return await create_quest(db, None, objectives or [obj("kill_mob_any", count=3, description="Облава")],
                              is_party=True, **kw)


async def _rows(db, qid):
    """{character_id: (cq_id, status, fail_reason)} of the quest's rows."""
    return {int(r[0]): (int(r[1]), r[2], r[3]) for r in (await db.execute(text(
        "SELECT character_id, id, status, fail_reason FROM character_quests WHERE quest_id = :q ORDER BY id"),
        {"q": qid})).fetchall()}


async def _counts(db, qid):
    """{character_id: current_count of the first objective}."""
    return {int(r[0]): int(r[1]) for r in (await db.execute(text(
        "SELECT cq.character_id, cqp.current_count FROM character_quests cq "
        "JOIN character_quest_progress cqp ON cqp.character_quest_id = cq.id "
        "WHERE cq.quest_id = :q ORDER BY cqp.objective_id"), {"q": qid})).fetchall()}


async def _run_status(db, qid):
    return await scalar(db, "SELECT status FROM quest_party_runs WHERE quest_id = :q ORDER BY id DESC LIMIT 1", q=qid)


async def _taken(db, qid, members=(OTHER_CHAR,)):
    """A party of CHAR + members, the party quest accepted by CHAR -> (party id, {character_id: cq_id})."""
    pid = await _party(db, CHAR, *members)
    await _accept(db, qid)
    return pid, {c: v[0] for c, v in (await _rows(db, qid)).items()}


def _kill(char, ref=None):
    event = kill(char)
    if ref is not None:
        event["meta"] = {"group_ref": ref}
    return event


# -------------------------------------------------------------------------------------------------- accept

class TestAccept:
    async def test_leader_takes_it_for_the_party(self, db):
        qid = await _party_quest(db, time_limit_minutes=60)
        await _party(db, CHAR, OTHER_CHAR)
        accepted = AsyncMock(return_value=None)
        result = await _accept(db, qid, accepted=accepted)
        rows = await _rows(db, qid)
        assert set(rows) == {CHAR, OTHER_CHAR} and all(v[1] == "active" for v in rows.values())
        party = result["party"]
        assert result["character_quest_id"] == rows[CHAR][0]
        assert sorted(p["character_id"] for p in party["participants"]) == [CHAR, OTHER_CHAR]
        assert party["skipped"] == []
        run_ids = {await scalar(db, "SELECT party_run_id FROM character_quests WHERE id = :c", c=v[0])
                   for v in rows.values()}
        assert run_ids == {party["run_id"]}
        deadlines = {await scalar(db, "SELECT deadline_at FROM character_quests WHERE id = :c", c=v[0])
                     for v in rows.values()}
        assert len(deadlines) == 1 and None not in deadlines  # one deadline for the whole run
        args = accepted.await_args.args
        assert args[0] == "Ашари" and args[2] == "Облава" and list(args[3]) == [OTHER_CHAR]

    async def test_not_a_leader_or_no_party_is_403(self, db):
        qid = await _party_quest(db)
        assert await refused(_accept(db, qid)) == (403, "Групповое задание берёт лидер отряда")  # no party
        await _party(db, OTHER_CHAR, CHAR)
        assert await refused(_accept(db, qid)) == (403, "Групповое задание берёт лидер отряда")
        assert await _rows(db, qid) == {}

    async def test_ineligible_member_is_skipped_with_the_reason(self, db):
        qid = await _party_quest(db, min_level=5)
        await _third(db, level=1)
        await _party(db, CHAR, OTHER_CHAR, THIRD)
        result = await _accept(db, qid)
        assert set(await _rows(db, qid)) == {CHAR, OTHER_CHAR}
        assert result["party"]["skipped"] == [{"character_id": THIRD, "name": "Третий", "reason": "Нужно: уровень 5"}]

    async def test_fewer_than_two_participants_is_400_with_reasons(self, db):
        qid = await _party_quest(db)
        await _party(db, CHAR, OTHER_CHAR)
        # the member holds the quest already (e.g. from an older run) -> skipped -> only the leader is left
        db.add(crud.CharacterQuest(character_id=OTHER_CHAR, quest_id=qid, status="active"))
        await db.commit()
        code, detail = await refused(_accept(db, qid))
        assert code == 400
        assert detail.startswith("Для группового задания нужен отряд хотя бы из двух участников, которым оно доступно")
        assert "Чужой — Квест уже принят" in detail
        assert await scalar(db, "SELECT COUNT(*) FROM quest_party_runs") == 0

    async def test_a_party_of_one_is_400(self, db):
        qid = await _party_quest(db)
        await _party(db, CHAR)
        code, _detail = await refused(_accept(db, qid))
        assert code == 400

    async def test_concurrent_accept_race_is_400_and_creates_nothing(self, db):
        qid = await _party_quest(db)
        await _party(db, CHAR, OTHER_CHAR)
        db.add(crud.CharacterQuest(character_id=OTHER_CHAR, quest_id=qid, status="active"))
        await db.commit()
        # the member's eligibility read happens before his concurrent accept commits -> the insert collides
        with patch.object(crud, "_take_block", AsyncMock(return_value=None)):
            assert await refused(_accept(db, qid)) == (400, "Кто-то из отряда уже взял это задание — попробуйте снова")
        assert await scalar(db, "SELECT COUNT(*) FROM quest_party_runs") == 0
        assert set(await _rows(db, qid)) == {OTHER_CHAR}

    async def test_late_joiner_is_not_added(self, db):
        qid = await _party_quest(db)
        pid, _rows_before = await _taken(db, qid)
        await _third(db)
        await db.execute(text("INSERT INTO party_members (party_id, character_id, status) VALUES (:p, :c, 'accepted')"),
                         {"p": pid, "c": THIRD})
        await db.commit()
        await batch(db, [_kill(CHAR)])
        assert set(await _rows(db, qid)) == {CHAR, OTHER_CHAR}

    async def test_board_shows_the_party_leader_requirement(self, db):
        qid = await _party_quest(db)
        await _party(db, CHAR, OTHER_CHAR)
        leader = {q["id"]: q for q in await crud.get_available_quests_for_npc(db, NPC, CHAR)}[qid]
        member = {q["id"]: q for q in await crud.get_available_quests_for_npc(db, NPC, OTHER_CHAR)}[qid]
        assert {"kind": "party_leader", "text": "лидер отряда (от 2 участников)", "met": True} in leader["requirements"]
        assert leader["locked_reason"] is None and leader["is_party"] is True
        assert member["locked_reason"] == "Нужно: лидер отряда (от 2 участников)"


# ------------------------------------------------------------------------------------------- mirror writes

class TestMirror:
    async def test_engine_kill_of_any_participant_counts_for_all(self, db):
        qid = await _party_quest(db)
        await _taken(db, qid)
        out = await batch(db, [_kill(OTHER_CHAR)])
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 1}
        await batch(db, [_kill(CHAR), _kill(OTHER_CHAR)])  # two individual deeds (no group_ref) -> sum
        assert await _counts(db, qid) == {CHAR: 3, OTHER_CHAR: 3}
        assert out == []  # nothing completed by the first kill

    async def test_shared_battle_counts_once_per_enemy(self, db):
        """Battle with both members vs 3 mobs: 6 events (each winner x each enemy) -> +3."""
        qid = await _party_quest(db, objectives=[obj("kill_mob_any", count=5, description="Облава")])
        await _taken(db, qid)
        events = [_kill(c, f"battle:77:{p}") for p in (1, 2, 3) for c in (CHAR, OTHER_CHAR)]
        await batch(db, events, source_key="battle:77")
        assert await _counts(db, qid) == {CHAR: 3, OTHER_CHAR: 3}
        # another battle (other refs) adds up
        await batch(db, [_kill(OTHER_CHAR, "battle:78:1")], source_key="battle:78")
        assert await _counts(db, qid) == {CHAR: 4, OTHER_CHAR: 4}
        # a group deed seen again (e.g. the member's copy in a separate batch) counts nothing
        await batch(db, [_kill(CHAR, "battle:78:1")])
        assert await _counts(db, qid) == {CHAR: 4, OTHER_CHAR: 4}

    async def test_group_ref_counts_once_for_all_objectives_of_the_event(self, db):
        qid = await _party_quest(db, objectives=[obj("kill_mob_any", count=3, description="Любые"),
                                                 obj("defeat_any", count=3, description="Победы")])
        await _taken(db, qid)
        await batch(db, [_kill(CHAR, "battle:5:1"), _kill(OTHER_CHAR, "battle:5:1")])
        rows = (await db.execute(text(
            "SELECT cqp.current_count FROM character_quest_progress cqp JOIN character_quests cq "
            "ON cq.id = cqp.character_quest_id WHERE cq.quest_id = :q"), {"q": qid})).fetchall()
        assert sorted(int(r[0]) for r in rows) == [1, 1, 1, 1]

    async def test_posts_by_two_members_sum(self, db):
        qid = await _party_quest(db, objectives=[obj("write_posts", count=4, description="Посты")])
        await _taken(db, qid)
        # FEAT-237 stage 1b: a post counts only with the objective selected as a chip
        oid = int((await db.execute(text("SELECT id FROM quest_objectives WHERE quest_id = :q"),
                                    {"q": qid})).scalar())
        sel = {"quest_objective_ids": [oid]}
        await batch(db, [{"character_id": CHAR, "event_type": "write_posts", "meta": sel},
                         {"character_id": OTHER_CHAR, "event_type": "write_posts", "meta": sel}])
        assert await _counts(db, qid) == {CHAR: 2, OTHER_CHAR: 2}
        # posts without the chip count for nobody
        await batch(db, [{"character_id": CHAR, "event_type": "write_posts"},
                         {"character_id": OTHER_CHAR, "event_type": "write_posts"}])
        assert await _counts(db, qid) == {CHAR: 2, OTHER_CHAR: 2}

    async def test_completion_notifies_every_participant(self, db):
        qid = await _party_quest(db, objectives=[obj("kill_mob_any", count=1, description="Облава")])
        _pid, cqs = await _taken(db, qid)
        out = await batch(db, [_kill(OTHER_CHAR)])
        assert sorted(t["character_quest_id"] for t in out if t.get("just_completed")) == sorted(cqs.values())

    async def test_single_event_route_mirrors(self, db):
        qid = await _party_quest(db)
        await _taken(db, qid)
        await crud.auto_progress_quests(db, OTHER_CHAR, "kill_mob", 1, None, {})
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 1}

    async def test_internal_single_update_mirrors(self, db):
        qid = await _party_quest(db)
        await _taken(db, qid)
        oid = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q", q=qid)
        result = await crud.update_quest_progress(db, OTHER_CHAR, qid, oid, 2)
        assert result["current_count"] == 2
        assert await _counts(db, qid) == {CHAR: 2, OTHER_CHAR: 2}

    async def test_delivery_by_any_participant_counts_for_all(self, db):
        qid = await _party_quest(db, objectives=[obj("deliver", target=HERB, count=2, description="Отнести траву")])
        await _taken(db, qid)
        delivery = (await crud.get_npc_deliveries(db, OTHER_CHAR, NPC))[0]
        out = []
        assert await crud.complete_delivery(db, delivery["progress_id"], 2, out)
        assert await _counts(db, qid) == {CHAR: 2, OTHER_CHAR: 2}
        assert [t["character_id"] for t in out if t.get("just_completed")] == [CHAR]  # the mirrored row's push
        assert await crud.get_npc_deliveries(db, CHAR, NPC) == []

    async def test_custom_tick_mirrors(self, db):
        qid = await _party_quest(db, objectives=[obj("custom", count=1, description="Особое")])
        _pid, cqs = await _taken(db, qid)
        oid = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q", q=qid)
        out = []
        await tick_custom(db, cqs[CHAR], oid, out)
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 1}
        assert [t["character_id"] for t in out if t.get("just_completed")] == [OTHER_CHAR]
        pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c", c=cqs[OTHER_CHAR])
        await crud.set_custom_objective_progress(db, pid, False)  # untick goes to the whole run too
        assert await _counts(db, qid) == {CHAR: 0, OTHER_CHAR: 0}

    async def test_stage_advance_and_dialogue_branch_move_the_whole_run(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives(), is_party=True)
        stages, _objs = await staged_ids(db, qid)
        _pid, cqs = await _taken(db, qid)
        await batch(db, [_kill(OTHER_CHAR), _kill(CHAR)])  # «Находка» done -> fork «Развилка» for both
        assert {await current(db, c) for c in cqs.values()} == {stages["Развилка"]}
        root, _ids, options = await create_tree(db, [
            {"npc_text": "Кому амулет?", "is_root": True, "sort_order": 0, "options": [
                {"text": "Продать", "next_node_id": None, "sort_order": 0,
                 "quest_effect": effect(qid, stages["Выгода"], [stages["Развилка"]])}]}])
        node = await decide(db, options["Продать"], char=OTHER_CHAR, uid=OTHER_USER)
        assert node["quest_update"]["stage_title"] == "Выгода"
        assert {await current(db, c) for c in cqs.values()} == {stages["Выгода"]}
        # the leader is late: the run has decided, his post is refused whole
        assert await refused(decide(db, options["Продать"])) == (409, "Выбор уже сделан")

    async def test_admin_stage_move_moves_the_run(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives(), is_party=True)
        stages, _objs = await staged_ids(db, qid)
        _pid, cqs = await _taken(db, qid)
        await crud.admin_move_to_stage(db, cqs[CHAR], stages["Развилка"])
        assert {await current(db, c) for c in cqs.values()} == {stages["Развилка"]}

    async def test_dialogue_quest_fail_fails_the_whole_run(self, db):
        qid = await _party_quest(db)
        _pid, cqs = await _taken(db, qid)
        root, _ids, options = await create_tree(db, [
            {"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
                {"text": "Украсть", "next_node_id": None, "sort_order": 0,
                 "quest_effect": {"type": "quest_fail", "quest_id": qid, "fail_text": "Вы украли амулет"}}]}])
        with patch.object(main.quest_notify, "notify_failures", AsyncMock(return_value=None)):
            node = await decide(db, options["Украсть"], char=OTHER_CHAR, uid=OTHER_USER)
        assert node["quest_update"]["failed"] is True
        assert {v[1:] for v in (await _rows(db, qid)).values()} == {("failed", "dialogue")}
        assert await _run_status(db, qid) == "failed"

    async def test_receipt_key_of_a_long_ref_is_hashed(self):
        assert quest_party.group_receipt_key(7, "battle:1:2") == "qpr:7:battle:1:2"
        key = quest_party.group_receipt_key(7, "x" * 300)
        assert key.startswith("qpr:7:") and len(key) == len("qpr:7:") + 32
        assert quest_party.group_receipt_key(7, "  ") is None and quest_party.group_receipt_key(7, {"a": 1}) is None


# --------------------------------------------------------------------------------------- membership drift

class TestMembership:
    async def test_member_leaves_only_his_row_fails(self, db):
        qid = await _party_quest(db)
        pid, cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        notify = AsyncMock(return_value=None)
        journal = await _journal(db, OTHER_CHAR, notify)  # the leaver's own read fails his row
        assert qid not in journal
        rows = await _rows(db, qid)
        assert rows[OTHER_CHAR][1:] == ("failed", "party_left") and rows[CHAR][1] == "active"
        assert [f["character_quest_id"] for f in notify.await_args.args[0]] == [cqs[OTHER_CHAR]]
        assert await _run_status(db, qid) == "active"
        # no cooldown from leaving (decision 9)
        assert await quest_failure.last_failures(db, OTHER_CHAR, [qid]) == {}
        # the leader still progresses alone; the leaver's events no longer count
        await batch(db, [_kill(OTHER_CHAR)])
        assert await _counts(db, qid) == {CHAR: 0, OTHER_CHAR: 0}
        await batch(db, [_kill(CHAR)])
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 0}

    async def test_engine_syncs_the_run_before_counting(self, db):
        qid = await _party_quest(db)
        pid, cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        out = await batch(db, [_kill(OTHER_CHAR)])  # nobody read anything yet
        assert (await _rows(db, qid))[OTHER_CHAR][1:] == ("failed", "party_left")
        assert [t["character_quest_id"] for t in out if t.get("kind") == "failed"] == [cqs[OTHER_CHAR]]
        assert await _counts(db, qid) == {CHAR: 0, OTHER_CHAR: 0}

    async def test_disband_fails_everyone_and_the_run(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await _disband(db, pid)
        await _journal(db, CHAR)
        assert {v[1:] for v in (await _rows(db, qid)).values()} == {("failed", "party_disbanded")}
        assert await _run_status(db, qid) == "failed"

    async def test_sweep_syncs_runs_of_offline_players(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        with patch("quest_notify.notify_failures", AsyncMock(return_value=None)):
            failures = await quest_failure.sweep_once(db.info["sessionmaker"])
        assert [(f["character_id"], f["reason"]) for f in failures] == [(OTHER_CHAR, "party_left")]
        assert await scalar(db, "SELECT checked_at FROM quest_party_runs") is not None

    async def test_abandon_in_a_party_drops_only_the_participant(self, db):
        qid = await _party_quest(db, retry_cooldown_minutes=30)
        _pid, _cqs = await _taken(db, qid)
        with ExitStack() as stack:
            _patches(stack)
            result = await main.abandon_quest(quest_id=qid, body=schemas.QuestAbandonRequest(character_id=OTHER_CHAR),
                                              session=db, current_user=user(OTHER_USER))
            assert result == {"detail": "Вы вышли из группового задания", "failed": True}
            assert (await _rows(db, qid))[OTHER_CHAR][1:] == ("failed", "party_left")
            assert await _run_status(db, qid) == "active"
            assert await quest_failure.last_failures(db, OTHER_CHAR, [qid]) == {}  # no cooldown
            await main.abandon_quest(quest_id=qid, body=schemas.QuestAbandonRequest(character_id=CHAR),
                                     session=db, current_user=user())
        assert await _run_status(db, qid) == "failed"  # no active row left

    async def test_timeout_fails_the_whole_run(self, db):
        qid = await _party_quest(db, time_limit_minutes=5)
        _pid, _cqs = await _taken(db, qid)
        await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE quest_id = :q"),
                         {"d": crud._utcnow() - timedelta(minutes=1), "q": qid})
        await db.commit()
        await quest_failure.expire_due(db)
        await db.commit()
        assert {v[1:] for v in (await _rows(db, qid)).values()} == {("failed", "timeout")}
        assert await _run_status(db, qid) == "failed"


# ------------------------------------------------------------------------------------------------- turn-in

class TestTurnIn:
    async def _ready(self, db, **kw):
        qid = await _party_quest(db, objectives=[obj("kill_mob_any", count=1, description="Облава")], **kw)
        pid, cqs = await _taken(db, qid)
        await batch(db, [_kill(OTHER_CHAR)])
        return qid, pid, cqs

    async def test_leader_turn_in_pays_every_participant_once(self, db):
        qid, _pid, cqs = await self._ready(db)
        gold0, xp0, member_gold0, member_xp0 = await gold(db), await xp(db), await gold(db, OTHER_CHAR), await xp(db, OTHER_CHAR)
        completed = AsyncMock(return_value=None)
        result = await _turn_in(db, qid, completed=completed)
        assert result["success"] and result["reward_currency"] == 50 and result["reward_exp"] == 30
        assert sorted((r["character_id"], r["reward_currency"], r["reward_exp"]) for r in result["party_rewards"]) == [
            (CHAR, 50, 30), (OTHER_CHAR, 50, 30)]
        assert (await gold(db) - gold0, await xp(db) - xp0) == (50, 30)
        assert (await gold(db, OTHER_CHAR) - member_gold0, await xp(db, OTHER_CHAR) - member_xp0) == (50, 30)
        assert {v[1] for v in (await _rows(db, qid)).values()} == {"completed"}
        assert await _run_status(db, qid) == "completed"
        snapshots = await scalar(db, "SELECT COUNT(*) FROM character_quests WHERE quest_id = :q "
                                     "AND reward_snapshot IS NOT NULL", q=qid)
        assert snapshots == 2
        # one ledger operation per participant row, keyed by his own character quest
        keys = {r[0] for r in (await db.execute(text("SELECT idempotency_key FROM econ_operations"))).fetchall()}
        assert {f"quest_reward:cq:{cqs[CHAR]}", f"quest_reward:cq:{cqs[OTHER_CHAR]}"} <= keys
        assert [r["character_id"] for r in completed.await_args.args[2]] == [OTHER_CHAR]
        # a second turn-in (anyone) pays nothing
        assert (await refused(_turn_in(db, qid)))[0] == 404
        assert (await refused(_turn_in(db, qid, char=OTHER_CHAR, uid=OTHER_USER)))[0] == 404
        assert await gold(db, OTHER_CHAR) - member_gold0 == 50

    async def test_member_may_not_turn_in(self, db):
        qid, _pid, _cqs = await self._ready(db)
        assert await refused(_turn_in(db, qid, char=OTHER_CHAR, uid=OTHER_USER)) == (
            403, "Групповое задание сдаёт лидер отряда")

    async def test_run_already_claimed_is_409(self, db):
        qid, _pid, _cqs = await self._ready(db)
        await db.execute(text("UPDATE quest_party_runs SET status = 'completed'"))
        await db.commit()
        assert await refused(_turn_in(db, qid)) == (409, "Задание уже сдано")
        assert {v[1] for v in (await _rows(db, qid)).values()} == {"active"}

    async def test_lost_run_claim_pays_nothing(self, db):
        """The run claim is THE claim: a concurrent turn-in that won it first -> 409, nothing paid here."""
        qid, _pid, _cqs = await self._ready(db)
        member_gold0 = await gold(db, OTHER_CHAR)
        original = main._prepare_party_turn_in

        async def _prepare_then_lose(*args, **kwargs):
            prepared = await original(*args, **kwargs)
            await db.execute(text("UPDATE quest_party_runs SET status = 'completed'"))  # the other turn-in won
            await db.commit()
            return prepared

        with patch.object(main, "_prepare_party_turn_in", _prepare_then_lose):
            assert await refused(_turn_in(db, qid)) == (409, "Задание уже сдано")
        assert await gold(db, OTHER_CHAR) == member_gold0
        assert {v[1] for v in (await _rows(db, qid)).values()} == {"active"}

    async def test_leader_left_new_leader_turns_in(self, db):
        qid, pid, _cqs = await self._ready(db)
        await _leave(db, pid, CHAR, new_leader=OTHER_CHAR)
        result = await _turn_in(db, qid, char=OTHER_CHAR, uid=OTHER_USER)
        assert [r["character_id"] for r in result["party_rewards"]] == [OTHER_CHAR]
        rows = await _rows(db, qid)
        assert rows[CHAR][1:] == ("failed", "party_left") and rows[OTHER_CHAR][1] == "completed"

    async def test_any_participant_when_the_leader_is_not_one(self, db):
        qid = await _party_quest(db, objectives=[obj("kill_mob_any", count=1, description="Облава")])
        await _third(db)
        pid, _cqs = await _taken(db, qid, members=(OTHER_CHAR,))
        await batch(db, [_kill(CHAR)])
        # THIRD joins later and becomes the leader (not a participant) -> any participant may turn in
        await db.execute(text("INSERT INTO party_members (party_id, character_id, status) VALUES (:p, :c, 'accepted')"),
                         {"p": pid, "c": THIRD})
        await db.execute(text("UPDATE parties SET leader_character_id = :c WHERE id = :p"), {"c": THIRD, "p": pid})
        await db.commit()
        journal = await _journal(db, OTHER_CHAR)
        assert journal[qid]["party"]["can_turn_in"] is True and journal[qid]["party"]["leader_character_id"] == THIRD
        result = await _turn_in(db, qid, char=OTHER_CHAR, uid=OTHER_USER)
        assert sorted(r["character_id"] for r in result["party_rewards"]) == [CHAR, OTHER_CHAR]

    async def test_reservation_covers_the_run(self, db):
        qid, _pid, cqs = await self._ready(db, time_limit_minutes=5)
        assert await crud.reserve_turn_in(db, cqs[CHAR])
        await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE quest_id = :q"),
                         {"d": crud._utcnow() - timedelta(minutes=1), "q": qid})
        await db.commit()
        assert await quest_failure.expire_due(db) == []  # no row of the run expires while it is reserved
        result = await _turn_in(db, qid)
        assert sorted(r["character_id"] for r in result["party_rewards"]) == [CHAR, OTHER_CHAR]


# ---------------------------------------------------------------------------------------- journal / admin

class TestViews:
    async def test_journal_party_block(self, db):
        qid = await _party_quest(db)
        await _taken(db, qid)
        await db.execute(text("UPDATE characters SET avatar = 'a.png' WHERE id = :c"), {"c": OTHER_CHAR})
        await db.commit()
        leader = (await _journal(db, CHAR))[qid]["party"]
        member = (await _journal(db, OTHER_CHAR))[qid]["party"]
        assert leader["is_leader"] and leader["can_turn_in"] and leader["leader_character_id"] == CHAR
        assert not member["is_leader"] and not member["can_turn_in"]
        assert [(p["character_id"], p["name"], p["avatar"], p["active"]) for p in leader["participants"]] == [
            (CHAR, "Ашари", None, True), (OTHER_CHAR, "Чужой", "a.png", True)]
        schemas.QuestPartyRead(**leader)

    async def test_solo_journal_has_no_party(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], title="Соло")
        await crud.accept_quest(db, qid, CHAR)
        assert (await _journal(db, CHAR))[qid]["party"] is None

    async def test_admin_progress_lists_participants(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        await _journal(db, OTHER_CHAR)
        page = await crud.get_quest_progress_holders(db, qid, None, 1, 20)
        holder = page["items"][0]
        assert holder["party_leader_character_id"] == CHAR
        assert [(p["character_id"], p["status"]) for p in holder["party_participants"]] == [
            (CHAR, "active"), (OTHER_CHAR, "failed")]
        schemas.AdminQuestProgressPage(**page)

    async def test_admin_fail_scope(self, db):
        qid = await _party_quest(db)
        _pid, cqs = await _taken(db, qid)
        await crud.admin_fail_character_quest(db, cqs[OTHER_CHAR], None, "character")
        rows = await _rows(db, qid)
        assert rows[OTHER_CHAR][1] == "failed" and rows[CHAR][1] == "active"
        await crud.admin_fail_character_quest(db, cqs[CHAR], "Стоп", "party")
        assert await _run_status(db, qid) == "failed"
