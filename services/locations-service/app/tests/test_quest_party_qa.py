"""FEAT-221 QA (task #7) — party quests: the gaps left by the developers' `test_quest_party.py`.

* accept: skip reasons for a cooldown / final member, invited (not accepted) members, the leader's own retake
  block, a member busy in another run, the `party_accepted` notification goes to participants only;
* group deeds: long refs (hashed) dedupe per run, refs sharing a prefix stay distinct, a ref counts once per
  RUN (two parties), solo rows ignore `group_ref`, injection-like refs;
* membership drift at every hook: delivery / dialogue / board reads of a leaver, mirror writes skip a dropped
  row (delivery, custom tick), the internal single route of a leaver (pinned), the delivery race of two
  participants (pinned);
* turn-in: leader change rules (old leader / non-leader 403, failed leaver 409), the leader's abandon hands
  the turn-in to any participant, two REAL sessions turning in at once -> one payout per participant, each
  with his own XP-book multiplier, `party_completed` texts, a participant failed at the turn-in drops out;
* security: foreign character, non-leader, injection-like party names / refs.

Real aiosqlite harness (`quest219_sqlite` / `stage220_helpers`); only the network and notifications patched.
Characters: CHAR (100, user 5) leads, OTHER_CHAR (101, user 6), THIRD (102, user 7).
"""

import os
import sys
from contextlib import ExitStack
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import quest_party  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, HERB, NPC, OTHER_CHAR, OTHER_USER, USER, Network, bag, db, event_loop, gold, scalar, status, turn_in,
    user, xp,
)
from stage220_helpers import (  # noqa: E402
    INJECTION, batch, create_quest, create_tree, get_dialogue, kill, obj, refused, texts, tick_custom,
)

THIRD, THIRD_USER = 102, 7


# ------------------------------------------------------------------------------------------------- helpers

async def _third(db, level=10):
    await db.execute(text("INSERT INTO characters (id, name, user_id, level, current_location_id) "
                          "VALUES (:c, 'Третий', :u, :lvl, 1)"), {"c": THIRD, "u": THIRD_USER, "lvl": level})
    await db.execute(text("INSERT INTO character_attributes VALUES (:c, 1000, 0)"), {"c": THIRD})
    await db.commit()


async def _party(db, leader=CHAR, *members, name="Отряд"):
    pid = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES (:n, :l)"),
                            {"n": name, "l": leader})).lastrowid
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


def _patches(stack, notify=None, accepted=None, completed=None):
    stack.enter_context(patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(quest_notify, "notify_failures", notify or AsyncMock(return_value=None)))
    stack.enter_context(patch.object(quest_notify, "notify_party_accepted", accepted or AsyncMock(return_value=None)))
    stack.enter_context(patch.object(quest_notify, "notify_party_completed",
                                     completed or AsyncMock(return_value=None)))
    stack.enter_context(patch.object(quest_notify, "notify_unlocks", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(quest_notify, "notify_transitions", AsyncMock(return_value=None)))


async def _accept(db, qid, char=CHAR, uid=USER, accepted=None):
    with ExitStack() as stack:
        _patches(stack, accepted=accepted)
        return await main.accept_quest(quest_id=qid, body=schemas.QuestAcceptRequest(character_id=char),
                                       session=db, current_user=user(uid))


async def _turn_in(db, qid, char=CHAR, uid=USER, net=None, completed=None, notify=None):
    with ExitStack() as stack:
        _patches(stack, notify=notify, completed=completed)
        return await turn_in(db, qid, char=char, uid=uid, net=net)


async def _party_quest(db, objectives=None, **kw):
    kw.setdefault("title", "Облава")
    kw.setdefault("reward_currency", 50)
    kw.setdefault("reward_exp", 30)
    return await create_quest(db, None, objectives or [obj("kill_mob_any", count=3, description="Облава")],
                              is_party=True, **kw)


async def _rows(db, qid):
    """{character_id: (cq_id, status, fail_reason)} of the quest's newest rows."""
    return {int(r[0]): (int(r[1]), r[2], r[3]) for r in (await db.execute(text(
        "SELECT character_id, id, status, fail_reason FROM character_quests WHERE quest_id = :q ORDER BY id"),
        {"q": qid})).fetchall()}


async def _counts(db, qid):
    return {int(r[0]): int(r[1]) for r in (await db.execute(text(
        "SELECT cq.character_id, cqp.current_count FROM character_quests cq "
        "JOIN character_quest_progress cqp ON cqp.character_quest_id = cq.id "
        "WHERE cq.quest_id = :q ORDER BY cq.id, cqp.objective_id"), {"q": qid})).fetchall()}


async def _taken(db, qid, members=(OTHER_CHAR,)):
    pid = await _party(db, CHAR, *members)
    await _accept(db, qid)
    return pid, {c: v[0] for c, v in (await _rows(db, qid)).items()}


def _kill(char, ref=None):
    event = kill(char)
    if ref is not None:
        event["meta"] = {"group_ref": ref}
    return event


class _BookNetwork(Network):
    """inventory-service stand-in with a per-character XP-book multiplier."""

    def __init__(self, multipliers):
        super().__init__()
        self.multipliers = multipliers

    async def get(self, url, params=None, headers=None):
        self.calls.append(("GET", url, params))
        multiplier = 1.0
        for cid, value in self.multipliers.items():
            if f"/{cid}/xp-multiplier" in url:
                multiplier = value
        resp = MagicMock(status_code=200)
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"multiplier": multiplier})
        return resp


# -------------------------------------------------------------------------------------------------- accept

class TestAcceptEligibility:
    async def test_member_on_cooldown_is_skipped_with_the_retake_text(self, db):
        qid = await _party_quest(db, retry_cooldown_minutes=60)
        await _party(db, CHAR, OTHER_CHAR)
        await db.execute(text("INSERT INTO character_quests (character_id, quest_id, status, failed_at, fail_reason) "
                              "VALUES (:c, :q, 'failed', :t, 'timeout')"),
                         {"c": OTHER_CHAR, "q": qid, "t": crud._utcnow() - timedelta(minutes=5)})
        await db.commit()
        code, detail = await refused(_accept(db, qid))
        assert code == 400 and "Чужой — Задание можно взять снова после " in detail

    async def test_member_with_a_final_failure_is_skipped(self, db):
        qid = await _party_quest(db, fail_is_final=True)
        await _third(db)
        await _party(db, CHAR, OTHER_CHAR, THIRD)
        await db.execute(text("INSERT INTO character_quests (character_id, quest_id, status, failed_at, fail_reason) "
                              "VALUES (:c, :q, 'failed', :t, 'dialogue')"),
                         {"c": THIRD, "q": qid, "t": crud._utcnow()})
        await db.commit()
        result = await _accept(db, qid)
        assert result["party"]["skipped"] == [{"character_id": THIRD, "name": "Третий",
                                               "reason": "Задание провалено — взять его снова нельзя"}]
        assert set((await _rows(db, qid))) == {CHAR, OTHER_CHAR, THIRD}  # THIRD only has the old failed row
        assert (await _rows(db, qid))[THIRD][1] == "failed"

    async def test_member_who_left_an_old_run_is_not_penalised(self, db):
        qid = await _party_quest(db, retry_cooldown_minutes=60, fail_is_final=False)
        await _party(db, CHAR, OTHER_CHAR)
        await db.execute(text("INSERT INTO character_quests (character_id, quest_id, status, failed_at, fail_reason) "
                              "VALUES (:c, :q, 'failed', :t, 'party_left')"),
                         {"c": OTHER_CHAR, "q": qid, "t": crud._utcnow()})
        await db.commit()
        result = await _accept(db, qid)
        assert result["party"]["skipped"] == []

    async def test_invited_members_are_not_participants(self, db):
        qid = await _party_quest(db)
        await _third(db)
        pid = await _party(db, CHAR, OTHER_CHAR)
        await db.execute(text("INSERT INTO party_members (party_id, character_id, status) VALUES (:p, :c, 'invited')"),
                         {"p": pid, "c": THIRD})
        await db.commit()
        result = await _accept(db, qid)
        assert sorted(p["character_id"] for p in result["party"]["participants"]) == [CHAR, OTHER_CHAR]
        assert result["party"]["skipped"] == []

    async def test_leader_retake_block_is_his_own_400(self, db):
        qid = await _party_quest(db, retry_cooldown_minutes=60)
        await _party(db, CHAR, OTHER_CHAR)
        await db.execute(text("INSERT INTO character_quests (character_id, quest_id, status, failed_at, fail_reason) "
                              "VALUES (:c, :q, 'failed', :t, 'abandoned')"),
                         {"c": CHAR, "q": qid, "t": crud._utcnow()})
        await db.commit()
        code, detail = await refused(_accept(db, qid))
        assert code == 400 and detail.startswith("Задание можно взять снова после ")
        assert await scalar(db, "SELECT COUNT(*) FROM quest_party_runs") == 0

    async def test_accepted_notification_goes_to_participants_only(self, db):
        qid = await _party_quest(db, min_level=5)
        await _third(db, level=1)
        await _party(db, CHAR, OTHER_CHAR, THIRD)
        accepted = AsyncMock(return_value=None)
        await _accept(db, qid, accepted=accepted)
        args = accepted.await_args.args
        assert args[1] == qid and list(args[3]) == [OTHER_CHAR]

    async def test_member_jailed_meanwhile_still_joins_but_fails_on_his_next_read(self, db):
        """Fail conditions are not an accept gate for members; the lazy pass ends his row afterwards."""
        qid = await _party_quest(db, fail_conditions=[{"kind": "jailed", "not": False}])
        _pid, cqs = await _taken(db, qid)
        await db.execute(text("UPDATE characters SET jailed_until = :t WHERE id = :c"),
                         {"t": crud._utcnow() + timedelta(hours=1), "c": OTHER_CHAR})
        await db.commit()
        failures = await quest_failure.refresh_character(db, OTHER_CHAR)
        assert [f["character_quest_id"] for f in failures] == [cqs[OTHER_CHAR]]
        rows = await _rows(db, qid)
        assert rows[CHAR][1] == "active" and rows[OTHER_CHAR][1:] == ("failed", "condition")  # personal kind

    async def test_foreign_character_accept_is_403(self, db):
        qid = await _party_quest(db)
        await _party(db, CHAR, OTHER_CHAR)
        assert (await refused(_accept(db, qid, char=CHAR, uid=OTHER_USER)))[0] == 403
        assert await _rows(db, qid) == {}


# ---------------------------------------------------------------------------------------------- group deeds

class TestGroupDeeds:
    async def test_same_long_ref_counts_once(self, db):
        qid = await _party_quest(db)
        await _taken(db, qid)
        ref = "battle:" + "9" * 300
        await batch(db, [_kill(CHAR, ref)])
        await batch(db, [_kill(OTHER_CHAR, ref)])
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 1}

    async def test_long_refs_sharing_a_prefix_stay_distinct(self, db):
        qid = await _party_quest(db)
        await _taken(db, qid)
        prefix = "dungeon:" + "7" * 150
        await batch(db, [_kill(CHAR, prefix + ":a"), _kill(OTHER_CHAR, prefix + ":b")])
        assert await _counts(db, qid) == {CHAR: 2, OTHER_CHAR: 2}
        keys = [r[0] for r in (await db.execute(text(
            "SELECT source_key FROM quest_event_receipts WHERE source_key LIKE 'qpr:%'"))).fetchall()]
        assert len(keys) == 2 and all(len(k) <= 128 for k in keys)

    async def test_a_ref_counts_once_per_run_not_once_globally(self, db):
        """Two parties in the same battle: each run counts the shared deed once."""
        await _third(db)
        await db.execute(text("INSERT INTO characters (id, name, user_id, level, current_location_id) "
                              "VALUES (103, 'Четвёртый', 8, 10, 1)"))
        await db.execute(text("INSERT INTO character_attributes VALUES (103, 1000, 0)"))
        await db.commit()
        qid = await _party_quest(db)
        await _taken(db, qid)
        await _party(db, THIRD, 103)
        await _accept(db, qid, char=THIRD, uid=THIRD_USER)
        await batch(db, [_kill(c, "battle:42:1") for c in (CHAR, OTHER_CHAR, THIRD, 103)])
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 1, THIRD: 1, 103: 1}

    async def test_solo_rows_ignore_group_ref(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any", count=5, description="Соло")], title="Соло")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await batch(db, [_kill(CHAR, "battle:1:1"), _kill(CHAR, "battle:1:1")])
        assert await scalar(db, "SELECT current_count FROM character_quest_progress WHERE character_quest_id = :c",
                            c=cq) == 2

    async def test_injection_like_ref_is_just_a_key(self, db):
        qid = await _party_quest(db)
        await _taken(db, qid)
        await batch(db, [_kill(CHAR, INJECTION), _kill(OTHER_CHAR, INJECTION)])
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 1}
        assert await scalar(db, "SELECT COUNT(*) FROM quest_party_runs") == 1
        assert await scalar(db, "SELECT COUNT(*) FROM quest_event_receipts WHERE source_key = :k",
                            k=quest_party.group_receipt_key(
                                await scalar(db, "SELECT id FROM quest_party_runs"), INJECTION)) == 1

    async def test_a_failed_batch_leaves_no_receipt(self, db):
        """The receipt lives in the batch transaction: a rollback lets the replay count."""
        qid = await _party_quest(db)
        await _taken(db, qid)
        original = crud._advance_stages_of

        async def boom(*args, **kwargs):
            raise RuntimeError("crash after the receipt")

        with patch.object(crud, "_advance_stages_of", boom):
            with pytest.raises(RuntimeError):
                await batch(db, [_kill(CHAR, "battle:3:1")])
        await db.rollback()
        assert await _counts(db, qid) == {CHAR: 0, OTHER_CHAR: 0}
        with patch.object(crud, "_advance_stages_of", original):
            await batch(db, [_kill(CHAR, "battle:3:1")])
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 1}


# ------------------------------------------------------------------------------------------ membership drift

class TestDriftAtEveryHook:
    async def test_leaver_delivery_is_refused_and_counts_nothing(self, db):
        qid = await _party_quest(db, objectives=[obj("deliver", target=HERB, count=1, description="Трава")])
        pid, cqs = await _taken(db, qid)
        pid_progress = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c",
                                    c=cqs[OTHER_CHAR])
        await _leave(db, pid, OTHER_CHAR)
        net = Network()
        with ExitStack() as stack:
            _patches(stack)
            stack.enter_context(patch.object(main, "_require_npc_gate", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(main, "check_not_in_battle", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(main, "_take_items_from_bag", AsyncMock(return_value=None)))
            code, _ = await refused(main.deliver_to_npc(
                NPC, schemas.DeliverRequest(character_id=OTHER_CHAR, progress_id=pid_progress), session=db,
                current_user=user(OTHER_USER)))
        assert code == 404
        assert (await _rows(db, qid))[OTHER_CHAR][1:] == ("failed", "party_left")
        assert await _counts(db, qid) == {CHAR: 0, OTHER_CHAR: 0}
        assert net.takes() == []

    async def test_leaver_dialogue_read_fails_his_row(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await create_tree(db, [{"npc_text": "?", "is_root": True, "sort_order": 0,
                                "options": [{"text": "Пока", "next_node_id": None, "sort_order": 0}]}])
        await _leave(db, pid, OTHER_CHAR)
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            await get_dialogue(db, character_id=OTHER_CHAR, uid=OTHER_USER)
        assert (await _rows(db, qid))[OTHER_CHAR][1:] == ("failed", "party_left")

    async def test_board_read_of_the_leader_syncs_his_runs(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await db.execute(text("DELETE FROM party_members WHERE party_id = :p"), {"p": pid})
        await db.execute(text("DELETE FROM parties WHERE id = :p"), {"p": pid})
        await db.commit()
        with ExitStack() as stack:
            _patches(stack)
            await main.get_npc_quests(NPC, character_id=CHAR, session=db, current_user=user())
        assert {v[1:] for v in (await _rows(db, qid)).values()} == {("failed", "party_disbanded")}

    async def test_mirror_writes_skip_a_dropped_row(self, db):
        qid = await _party_quest(db, objectives=[obj("custom", count=1, description="Особое"),
                                                 obj("deliver", target=HERB, count=1, description="Трава")])
        pid, cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        await quest_failure.refresh_character(db, OTHER_CHAR)
        custom = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q AND objective_type = 'custom'",
                              q=qid)
        await tick_custom(db, cqs[CHAR], custom)
        delivery = (await crud.get_npc_deliveries(db, CHAR, NPC))[0]
        assert await crud.complete_delivery(db, delivery["progress_id"], 1)
        dropped = (await db.execute(text("SELECT current_count FROM character_quest_progress "
                                         "WHERE character_quest_id = :c"), {"c": cqs[OTHER_CHAR]})).fetchall()
        assert [int(r[0]) for r in dropped] == [0, 0]

    async def test_internal_single_update_of_a_leaver_counts_nothing(self, db):
        """Fixed after QA #7: the internal single route syncs the run before mirroring."""
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        oid = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q", q=qid)
        failures = []
        assert await crud.update_quest_progress(db, OTHER_CHAR, qid, oid, 1, failures_out=failures) is None
        assert (await _counts(db, qid))[CHAR] == 0
        assert (await _rows(db, qid))[OTHER_CHAR][1:] == ("failed", "party_left")
        assert [f["reason"] for f in failures] == ["party_left"]

    async def test_internal_single_route_notifies_the_leaver(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        oid = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q", q=qid)
        notify = AsyncMock(return_value=None)
        body = schemas.QuestProgressUpdateRequest(character_id=OTHER_CHAR, quest_id=qid, objective_id=oid,
                                                  increment=1)
        with patch.object(quest_notify, "notify_failures", notify):
            assert await refused(main.update_quest_progress(body, session=db)) == (404, "Прогресс квеста не найден")
        assert [f["reason"] for f in notify.await_args.args[0]] == ["party_left"]

    async def test_concurrent_deliveries_never_lose_items(self, db):
        """Fixed after QA #7: the claim is re-checked before the take; a mirror completion that still lands
        during the take (a path without the claim) refunds the items as a reward grant."""
        qid = await _party_quest(db, objectives=[obj("deliver", target=HERB, count=1, description="Трава")])
        _pid, cqs = await _taken(db, qid)
        Session = db.info["sessionmaker"]
        mine = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c", c=cqs[CHAR])
        theirs = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c",
                              c=cqs[OTHER_CHAR])
        takes = []

        async def take(session, character_id, key, items, **_kw):
            takes.append(character_id)
            if character_id == OTHER_CHAR:  # the leader's hand-over lands between his check and his completion
                async with Session() as other:
                    assert await crud.complete_delivery(other, mine, 1)

        sent = []

        async def deliver_grants(session, character_id, grants):
            sent.extend((character_id, g["item_id"], g["quantity"]) for g in grants)
            return [g["grant_id"] for g in grants]

        with ExitStack() as stack:
            _patches(stack)
            stack.enter_context(patch.object(main, "_require_npc_gate", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(main, "check_not_in_battle", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(main, "_take_items_from_bag", take))
            stack.enter_context(patch.object(main, "_deliver_reward_grants", deliver_grants))
            try:
                await main.deliver_to_npc(NPC, schemas.DeliverRequest(character_id=OTHER_CHAR, progress_id=theirs),
                                          session=db, current_user=user(OTHER_USER))
                refused_ = None
            except HTTPException as exc:
                refused_ = (exc.status_code, exc.detail)
        # either the member's hand-over counted, or nothing was taken from him
        assert not (refused_ == (409, "Предмет уже передан") and takes == [OTHER_CHAR])
        assert refused_ == (409, main.MSG_DELIVERY_REFUNDED)
        assert sent == [(OTHER_CHAR, HERB, 1)]
        assert await scalar(db, "SELECT COUNT(*) FROM quest_reward_grants WHERE character_quest_id = :c",
                            c=cqs[OTHER_CHAR]) == 1
        # the hand-in claim is released
        assert await scalar(db, "SELECT COUNT(*) FROM quest_event_receipts WHERE source_key LIKE "
                                "'quest_deliver_claim:%'") == 0

    async def _deliver_patches(self, stack, take):
        _patches(stack)
        stack.enter_context(patch.object(main, "_require_npc_gate", AsyncMock(return_value=None)))
        stack.enter_context(patch.object(main, "check_not_in_battle", AsyncMock(return_value=None)))
        stack.enter_context(patch.object(main, "_take_items_from_bag", take))

    async def test_second_participant_is_refused_before_the_take_while_the_claim_is_held(self, db):
        qid = await _party_quest(db, objectives=[obj("deliver", target=HERB, count=1, description="Трава")])
        _pid, cqs = await _taken(db, qid)
        run_id = await scalar(db, "SELECT party_run_id FROM character_quests WHERE id = :c", c=cqs[CHAR])
        oid = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q", q=qid)
        assert await crud.claim_party_delivery(db, run_id, oid) is not None  # the leader's hand-in in flight
        theirs = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c",
                              c=cqs[OTHER_CHAR])
        take = AsyncMock(return_value=False)
        with ExitStack() as stack:
            await self._deliver_patches(stack, take)
            assert await refused(main.deliver_to_npc(
                NPC, schemas.DeliverRequest(character_id=OTHER_CHAR, progress_id=theirs),
                session=db, current_user=user(OTHER_USER))) == (409, main.MSG_DELIVERY_BUSY)
        take.assert_not_awaited()

    async def test_stale_claim_is_taken_over_and_released(self, db):
        qid = await _party_quest(db, objectives=[obj("deliver", target=HERB, count=1, description="Трава")])
        _pid, cqs = await _taken(db, qid)
        run_id = await scalar(db, "SELECT party_run_id FROM character_quests WHERE id = :c", c=cqs[CHAR])
        oid = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q", q=qid)
        key = crud.party_delivery_claim_key(run_id, oid)
        await db.execute(text("INSERT INTO quest_event_receipts (source_key, created_at) VALUES (:k, :t)"),
                         {"k": key, "t": crud._utcnow() - timedelta(
                             seconds=crud.PARTY_DELIVERY_CLAIM_STALE_SECONDS + 5)})
        await db.commit()
        theirs = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c",
                              c=cqs[OTHER_CHAR])
        take = AsyncMock(return_value=False)
        with ExitStack() as stack:
            await self._deliver_patches(stack, take)
            out = await main.deliver_to_npc(NPC, schemas.DeliverRequest(character_id=OTHER_CHAR, progress_id=theirs),
                                            session=db, current_user=user(OTHER_USER))
        assert out["is_completed"] and take.await_count == 1
        assert await _counts(db, qid) == {CHAR: 1, OTHER_CHAR: 1}
        assert await scalar(db, "SELECT COUNT(*) FROM quest_event_receipts WHERE source_key = :k", k=key) == 0

    async def test_completed_under_the_claim_is_refused_before_the_take(self, db):
        """The objective finished between the first read and the claim -> 409 «Предмет уже передан», no take."""
        qid = await _party_quest(db, objectives=[obj("deliver", target=HERB, count=1, description="Трава")])
        _pid, cqs = await _taken(db, qid)
        mine = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c", c=cqs[CHAR])
        theirs = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c",
                              c=cqs[OTHER_CHAR])
        Session = db.info["sessionmaker"]
        real_claim = crud.claim_party_delivery

        async def claim_after_the_leader(session, run_id, objective_id):
            async with Session() as other:
                assert await crud.complete_delivery(other, mine, 1)
            return await real_claim(session, run_id, objective_id)

        take = AsyncMock(return_value=False)
        with ExitStack() as stack:
            await self._deliver_patches(stack, take)
            stack.enter_context(patch.object(crud, "claim_party_delivery", claim_after_the_leader))
            assert await refused(main.deliver_to_npc(
                NPC, schemas.DeliverRequest(character_id=OTHER_CHAR, progress_id=theirs),
                session=db, current_user=user(OTHER_USER))) == (409, main.MSG_DELIVERY_DONE)
        take.assert_not_awaited()
        assert await scalar(db, "SELECT COUNT(*) FROM quest_event_receipts WHERE source_key LIKE "
                                "'quest_deliver_claim:%'") == 0


# ---------------------------------------------------------------------------------------------- turn-in

class TestTurnInRules:
    async def _ready(self, db, members=(OTHER_CHAR,), **kw):
        qid = await _party_quest(db, objectives=[obj("kill_mob_any", count=1, description="Облава")], **kw)
        pid, cqs = await _taken(db, qid, members)
        await batch(db, [_kill(CHAR)])
        return qid, pid, cqs

    async def test_old_leader_who_left_gets_409_with_the_reason(self, db):
        qid, pid, _cqs = await self._ready(db)
        await _leave(db, pid, CHAR, new_leader=OTHER_CHAR)
        assert await refused(_turn_in(db, qid)) == (409, "Задание провалено: Вы покинули отряд")

    async def test_non_leader_participant_is_403_after_a_leader_change(self, db):
        await _third(db)
        qid, pid, _cqs = await self._ready(db, members=(OTHER_CHAR, THIRD))
        await _leave(db, pid, CHAR, new_leader=THIRD)
        assert await refused(_turn_in(db, qid, char=OTHER_CHAR, uid=OTHER_USER)) == (
            403, "Групповое задание сдаёт лидер отряда")
        result = await _turn_in(db, qid, char=THIRD, uid=THIRD_USER)
        assert sorted(r["character_id"] for r in result["party_rewards"]) == [OTHER_CHAR, THIRD]

    async def test_demoted_leader_still_in_the_party_is_403(self, db):
        qid, pid, _cqs = await self._ready(db)
        await db.execute(text("UPDATE parties SET leader_character_id = :l WHERE id = :p"), {"l": OTHER_CHAR, "p": pid})
        await db.commit()
        assert await refused(_turn_in(db, qid)) == (403, "Групповое задание сдаёт лидер отряда")

    async def test_leader_abandon_hands_the_turn_in_to_any_participant(self, db):
        qid, _pid, cqs = await self._ready(db)
        with ExitStack() as stack:
            _patches(stack)
            out = await main.abandon_quest(quest_id=qid, body=schemas.QuestAbandonRequest(character_id=CHAR),
                                           session=db, current_user=user())
        assert out == {"detail": "Вы вышли из группового задания", "failed": True}
        leader_gold = await gold(db)
        result = await _turn_in(db, qid, char=OTHER_CHAR, uid=OTHER_USER)
        assert [r["character_id"] for r in result["party_rewards"]] == [OTHER_CHAR]
        assert await gold(db) == leader_gold  # the one who walked away gets nothing

    async def test_participant_failed_at_turn_in_drops_out(self, db):
        """A personal fail condition met by a member at the turn-in moment: he is not paid, the rest are."""
        qid, _pid, cqs = await self._ready(db, fail_conditions=[{"kind": "jailed", "not": False}])
        await db.execute(text("UPDATE characters SET jailed_until = :t WHERE id = :c"),
                         {"t": crud._utcnow() + timedelta(hours=1), "c": OTHER_CHAR})
        await db.commit()
        member_gold = await gold(db, OTHER_CHAR)
        result = await _turn_in(db, qid)
        assert [r["character_id"] for r in result["party_rewards"]] == [CHAR]
        assert await gold(db, OTHER_CHAR) == member_gold
        assert (await _rows(db, qid))[OTHER_CHAR][1:] == ("failed", "condition")

    async def test_each_participant_gets_his_own_xp_multiplier(self, db):
        qid, _pid, _cqs = await self._ready(db)
        xp0, member_xp0 = await xp(db), await xp(db, OTHER_CHAR)
        completed = AsyncMock(return_value=None)
        result = await _turn_in(db, qid, net=_BookNetwork({CHAR: 1.0, OTHER_CHAR: 1.5}), completed=completed)
        rewards = {r["character_id"]: r["reward_exp"] for r in result["party_rewards"]}
        assert rewards == {CHAR: 30, OTHER_CHAR: 45}
        assert (await xp(db) - xp0, await xp(db, OTHER_CHAR) - member_xp0) == (30, 45)
        assert result["reward_exp"] == 30
        snap = await scalar(db, "SELECT reward_snapshot FROM character_quests WHERE character_id = :c AND quest_id = :q",
                            c=OTHER_CHAR, q=qid)
        assert "45" in str(snap)
        notified = completed.await_args.args[2]
        assert notified == [{"character_id": OTHER_CHAR, "name": "Чужой", "reward_currency": 50, "reward_exp": 45}]

    async def test_party_completed_message(self):
        assert quest_notify.party_completed_message("Облава", 50, 45) == "Отряд сдал задание «Облава»: +50 марок, +45 опыта"
        assert quest_notify.party_completed_message("Облава", 0, 0) == "Отряд сдал задание «Облава»"

    async def test_two_sessions_turning_in_at_once_pay_each_participant_once(self, db):
        await _third(db)
        qid, pid, cqs = await self._ready(db)
        # THIRD becomes the (non-participant) leader -> any participant may turn in (decision 14)
        await db.execute(text("INSERT INTO party_members (party_id, character_id, status) VALUES (:p, :c, 'accepted')"),
                         {"p": pid, "c": THIRD})
        await db.execute(text("UPDATE parties SET leader_character_id = :c WHERE id = :p"), {"c": THIRD, "p": pid})
        await db.commit()
        Session = db.info["sessionmaker"]
        gold0, member_gold0 = await gold(db), await gold(db, OTHER_CHAR)
        original, other_result, fired = main._finish_party_turn_in, {}, []

        async def finish_after_the_other(session, character_id, *args, **kwargs):
            if not fired:  # the member's turn-in (own session) runs to the end between our checks and our claim
                fired.append(True)
                async with Session() as other:
                    other_result["value"] = await turn_in(other, qid, char=OTHER_CHAR, uid=OTHER_USER)
            return await original(session, character_id, *args, **kwargs)

        with ExitStack() as stack:
            _patches(stack)
            stack.enter_context(patch.object(main, "_finish_party_turn_in", finish_after_the_other))
            assert await refused(turn_in(db, qid)) == (409, "Задание уже сдано")
        assert sorted(r["character_id"] for r in other_result["value"]["party_rewards"]) == [CHAR, OTHER_CHAR]
        assert (await gold(db) - gold0, await gold(db, OTHER_CHAR) - member_gold0) == (50, 50)
        ops = await scalar(db, "SELECT COUNT(*) FROM econ_operations WHERE idempotency_key LIKE 'quest_reward:cq:%'")
        assert ops == 2
        assert await scalar(db, "SELECT COUNT(*) FROM quest_party_runs WHERE status = 'completed'") == 1

    async def test_same_leader_double_click_pays_once(self, db):
        qid, _pid, _cqs = await self._ready(db)
        Session = db.info["sessionmaker"]
        gold0, member_gold0 = await gold(db), await gold(db, OTHER_CHAR)
        original, fired = main._finish_party_turn_in, []

        async def finish_after_the_other(session, character_id, *args, **kwargs):
            if not fired:
                fired.append(True)
                async with Session() as other:
                    await turn_in(other, qid)
            return await original(session, character_id, *args, **kwargs)

        with ExitStack() as stack:
            _patches(stack)
            stack.enter_context(patch.object(main, "_finish_party_turn_in", finish_after_the_other))
            assert await refused(turn_in(db, qid)) == (409, "Задание уже сдано")
        assert (await gold(db) - gold0, await gold(db, OTHER_CHAR) - member_gold0) == (50, 50)

    async def test_turn_in_of_a_foreign_character_is_403(self, db):
        qid, _pid, _cqs = await self._ready(db)
        assert (await refused(_turn_in(db, qid, char=CHAR, uid=OTHER_USER)))[0] == 403
        assert await scalar(db, "SELECT status FROM quest_party_runs") == "active"


# -------------------------------------------------------------------------------------------- views

class TestViewsAndSecurity:
    async def test_journal_shows_only_the_runs_participants(self, db):
        """A party member who is not a participant (joined later) is never exposed in the block."""
        await _third(db)
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await db.execute(text("INSERT INTO party_members (party_id, character_id, status) VALUES (:p, :c, 'accepted')"),
                         {"p": pid, "c": THIRD})
        await db.commit()
        with ExitStack() as stack:
            _patches(stack)
            journal = {q["quest_id"]: q for q in await main.get_active_quests(character_id=CHAR, session=db,
                                                                               current_user=user())}
        ids = [p["character_id"] for p in journal[qid]["party"]["participants"]]
        assert ids == [CHAR, OTHER_CHAR]

    async def test_leaver_is_shown_inactive_to_the_others(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        with ExitStack() as stack:
            _patches(stack)
            journal = {q["quest_id"]: q for q in await main.get_active_quests(character_id=CHAR, session=db,
                                                                               current_user=user())}
        block = journal[qid]["party"]
        assert [(p["character_id"], p["active"]) for p in block["participants"]] == [(CHAR, True), (OTHER_CHAR, False)]
        assert block["can_turn_in"] is True

    async def test_injection_like_party_name_does_not_matter(self, db):
        qid = await _party_quest(db)
        await _party(db, CHAR, OTHER_CHAR, name=INJECTION)
        result = await _accept(db, qid)
        assert len(result["party"]["participants"]) == 2
        assert await scalar(db, "SELECT COUNT(*) FROM quest_party_runs") == 1

    async def test_failed_history_marks_party_rows(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await _leave(db, pid, OTHER_CHAR)
        await quest_failure.refresh_character(db, OTHER_CHAR)
        item = (await crud.get_failed_quests(db, OTHER_CHAR))["items"][0]
        assert (item["party"], item["fail_reason"], item["fail_text"]) == (True, "party_left", "Вы покинули отряд")

    async def test_dialogue_option_of_a_party_quest_hidden_after_the_run_failed(self, db):
        qid = await _party_quest(db)
        pid, _cqs = await _taken(db, qid)
        await create_tree(db, [{"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
            {"text": "Украсть", "next_node_id": None, "sort_order": 0,
             "quest_effect": {"type": "quest_fail", "quest_id": qid}},
            {"text": "Пока", "next_node_id": None, "sort_order": 1}]}])
        assert "Украсть" in texts(await get_dialogue(db))
        await db.execute(text("DELETE FROM party_members WHERE party_id = :p"), {"p": pid})
        await db.execute(text("DELETE FROM parties WHERE id = :p"), {"p": pid})
        await db.commit()
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            assert "Украсть" not in texts(await get_dialogue(db))
