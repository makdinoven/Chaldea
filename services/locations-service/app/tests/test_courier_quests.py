"""FEAT-229: courier quests — items issued at accept, the failure penalty, stolen parcels.

* ``quests.issue_items`` -> one ``quest_reward_grants`` row per line (``kind = 'issue'``, key ``issue:{cq}:{item}``)
  written with the accept, delivered after the commit exactly once (inventory key ``quest_reward:grant:…``);
* issued items are never taken back; a PENALISING failure claims (once, inside the fail claim) a snapshot —
  reputation ``−N`` (key ``questfail:cq:{id}``), «тень» ``+M`` (key ``infamy:questfail:cq:{id}``) and the stolen map —
  settled after the commit (notification path, abandon route, the sweep step for offline players / lost calls);
* non-penalising failures (world_closed / target_gone / party_left / party_disbanded) never cost anything;
* anti-farm validation (party / world / standard → final / repeatable kinds → ≥ 1440 min or final);
* the player fields (card, journal, failed list, accept response) and migration 074.
"""

import importlib.util
import json
import os
import sys
from contextlib import ExitStack
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import httpx
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_courier  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import CHAR, NPC, OTHER_CHAR, REGION_A, USER, bag, db, event_loop, scalar, user  # noqa: E402,F401
from stage220_helpers import create_quest, edit, obj  # noqa: E402

PARCEL, STOLEN, PLAIN, LETTER = 40, 41, 42, 43
REP_PATH = "/characters/internal/reputation/apply"
INFAMY_PATH = "/characters/internal/infamy/apply"


# ═══════════════════════════════════════════════════════════════════════════════ fakes and fixtures

class Services:
    """inventory-service + character-service stand-in. Statuses may be a value or a list consumed per call."""

    def __init__(self, give=200, take=200, char=200):
        self.status = {"give": give, "take": take, "char": char}
        self.calls = []

    def _next(self, kind):
        value = self.status[kind]
        if isinstance(value, list):
            return value.pop(0) if value else 200
        return value

    async def post(self, url, json=None, headers=None, **kw):
        self.calls.append((url, json, headers))
        if url.endswith("/items/take"):
            kind = "take"
        elif "/inventory/internal/characters/" in url:
            kind = "give"
        else:
            kind = "char"
        code = self._next(kind)
        if isinstance(code, Exception):
            raise code
        resp = MagicMock(status_code=code)
        body = {"shortages": [{"item_id": 0, "required": 1, "held": 0}]} if (kind, code) == ("take", 409) else {}
        resp.json = MagicMock(return_value=body)
        return resp

    async def get(self, url, params=None, headers=None, **kw):
        self.calls.append((url, params, headers))
        resp = MagicMock(status_code=200)
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"multiplier": 1.0})
        return resp

    def factory(self):
        client = MagicMock()
        client.post, client.get = self.post, self.get
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=client)
        cm.__aexit__ = AsyncMock(return_value=False)
        return MagicMock(return_value=cm)

    def gives(self):
        return [b for u, b, _h in self.calls if u.endswith("/items") and "/inventory/internal/" in u]

    def takes(self):
        return [b for u, b, _h in self.calls if u.endswith("/items/take")]

    def reputation(self):
        return [b for u, b, _h in self.calls if u.endswith(REP_PATH)]

    def infamy(self):
        return [b for u, b, _h in self.calls if u.endswith(INFAMY_PATH)]


@pytest_asyncio.fixture()
async def cdb(db, monkeypatch):
    """The FEAT-219 harness + the stolen flag of inventory-service's `items` and four items. The conftest stub of
    the quest reputation region (None) is replaced by the giver's region (the real read is FEAT-197's)."""
    import reputation_read
    monkeypatch.setattr(reputation_read, "quest_reward_region", AsyncMock(return_value=REGION_A))
    await db.execute(text("ALTER TABLE items ADD COLUMN is_stolen INTEGER NOT NULL DEFAULT 0"))
    await db.execute(text(
        "INSERT INTO items (id, name, image, is_stolen) VALUES (:p, 'Посылка', 'parcel.png', 0), "
        "(:s, 'Тюк утвари (краденое)', NULL, 1), (:x, 'Хлеб', NULL, 0), (:l, 'Письмо', NULL, 0)"),
        {"p": PARCEL, "s": STOLEN, "x": PLAIN, "l": LETTER})
    await db.commit()
    yield db


def _patches(stack, net, notify=None):
    stack.enter_context(patch.object(quest_courier.httpx, "AsyncClient", net.factory()))
    stack.enter_context(patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_failures", notify or AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_party_accepted", AsyncMock(return_value=None)))


async def _courier(db, *, issue=None, title="Посылка в Застава", **kw):
    kw.setdefault("fail_is_final", True)
    kw.setdefault("time_limit_minutes", 60)
    kw.setdefault("fail_reputation_penalty", 50)
    kw.setdefault("fail_shadow_penalty", 30)
    lines = issue if issue is not None else [{"item_id": PARCEL, "quantity": 2, "stolen_item_id": STOLEN}]
    return await create_quest(db, None, [obj("kill_mob_any", count=1, description="Доставить")],
                              title=title, issue_items=lines, **kw)


async def _accept(db, qid, net, char=CHAR):
    with ExitStack() as stack:
        _patches(stack, net)
        return await main.accept_quest(quest_id=qid, body=schemas.QuestAcceptRequest(character_id=char),
                                       session=db, current_user=user(USER))


async def _cq(db, qid, char=CHAR):
    return int(await scalar(db, "SELECT id FROM character_quests WHERE quest_id = :q AND character_id = :c "
                                "ORDER BY id DESC LIMIT 1", q=qid, c=char))


async def _grants(db, cq):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT kind, item_id, quantity, status, grant_key, source_item_id FROM quest_reward_grants "
        "WHERE character_quest_id = :c ORDER BY id"), {"c": cq})).fetchall()]


async def _penalty(db, cq):
    row = (await db.execute(text("SELECT fail_penalty_state, fail_penalty, status, fail_reason FROM character_quests "
                                 "WHERE id = :c"), {"c": cq})).first()
    return row[0], quest_courier.parse_snapshot(row[1]), row[2], row[3]


async def _time_out(db, cq):
    await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = :c"),
                     {"d": crud._utcnow() - timedelta(minutes=5), "c": cq})
    await db.commit()
    failures = await quest_failure.expire_due(db)
    await db.commit()
    return failures


async def _settle(db, net, cq_ids=None):
    with patch.object(quest_courier.httpx, "AsyncClient", net.factory()):
        return await quest_courier.settle(db, cq_ids)


# ═══════════════════════════════════════════════════════════════════════════════ pure rules

def test_parse_issue_items_drops_bad_lines_and_duplicates():
    raw = json.dumps([{"item_id": 40, "quantity": 2, "stolen_item_id": 41}, {"item_id": 40, "quantity": 9},
                      {"item_id": 0}, "x", {"item_id": 42}, {"item_id": 43, "stolen_item_id": 43}])
    assert quest_courier.parse_issue_items(raw) == [
        {"item_id": 40, "quantity": 2, "stolen_item_id": 41},
        {"item_id": 42, "quantity": 1, "stolen_item_id": None},
        {"item_id": 43, "quantity": 1, "stolen_item_id": None}]
    assert quest_courier.parse_issue_items(None) == [] and quest_courier.normalize_issue_items([]) is None


def test_penalty_snapshot_and_texts():
    snap = quest_courier.penalty_snapshot([{"item_id": 40, "quantity": 1, "stolen_item_id": 41}], 50, 30)
    assert snap == {"reputation": 50, "shadow": 30, "stolen": [{"item_id": 40, "stolen_item_id": 41}]}
    assert quest_courier.penalty_snapshot([{"item_id": 40}], None, 0) is None   # no map, no penalty
    assert quest_courier.penalty_text(50, 30) == "−50 репутации, тень +30"
    assert quest_courier.penalty_text(0, 7) == "тень +7" and quest_courier.penalty_text(0, None) is None
    assert quest_courier.failure_sentence(snap) == "Штраф: −50 репутации, тень +30. Выданное стало краденым."
    assert quest_courier.failure_sentence(json.dumps({"reputation": 10})) == "Штраф: −10 репутации."
    assert quest_courier.failure_sentence(None) is None


@pytest.mark.parametrize("qtype,final,cooldown,party,world,error", [
    ("standard", True, None, False, False, None),
    ("standard", False, None, False, False, quest_courier.MSG_ISSUE_STANDARD_FINAL),
    ("standard", False, 5000, False, False, quest_courier.MSG_ISSUE_STANDARD_FINAL),
    ("daily", False, 1440, False, False, None),
    ("weekly", False, 1439, False, False, quest_courier.MSG_ISSUE_REPEAT_COOLDOWN),
    ("repeatable", False, None, False, False, quest_courier.MSG_ISSUE_REPEAT_COOLDOWN),
    ("repeatable", True, None, False, False, None),
    ("daily", True, None, True, False, quest_courier.MSG_ISSUE_PARTY),
    ("standard", True, None, False, True, quest_courier.MSG_ISSUE_WORLD),
])
def test_courier_rules(qtype, final, cooldown, party, world, error):
    assert quest_courier.courier_rule_error(True, qtype, final, cooldown, party, world) == error
    assert quest_courier.courier_rule_error(False, qtype, False, None, party, world) is None  # no items: no rule


def test_schema_bounds():
    with pytest.raises(ValidationError):
        schemas.QuestIssueItemWrite(item_id=40, stolen_item_id=40)
    for bad in ({"item_id": 0}, {"item_id": 40, "quantity": 0}, {"item_id": 40, "quantity": 1000}):
        with pytest.raises(ValidationError):
            schemas.QuestIssueItemWrite(**bad)
    with pytest.raises(ValidationError):
        schemas.QuestCreate(title="Т", npc_id=1, issue_items=[{"item_id": i} for i in range(1, 12)])
    with pytest.raises(ValidationError):
        schemas.QuestUpdate(issue_items=[{"item_id": 5}, {"item_id": 5}])
    for field in ("fail_reputation_penalty", "fail_shadow_penalty"):
        for model in (schemas.QuestCreate, schemas.QuestUpdate):
            data = {"title": "Т", "npc_id": 1} if model is schemas.QuestCreate else {}
            with pytest.raises(ValidationError):
                model(**data, **{field: -1})
            with pytest.raises(ValidationError):
                model(**data, **{field: 1001})
            assert getattr(model(**data, **{field: 1000}), field) == 1000
    assert "issue_items" not in schemas.QuestUpdate(title="Т").dict(exclude_unset=True)


def test_read_schemas_carry_the_fields():
    for model in (schemas.QuestAvailableRead, schemas.ActiveQuestRead):
        for field in ("issued_items", "issued_become_stolen", "fail_reputation_penalty", "fail_shadow_penalty"):
            assert field in model.__fields__
    for field in ("penalty_reputation", "penalty_shadow", "stolen_items"):
        assert field in schemas.FailedQuestRead.__fields__
    assert schemas.RewardGrantRead.__fields__["kind"].default == "reward"
    assert {"issue_items", "fail_reputation_penalty", "fail_shadow_penalty"} <= set(schemas.QuestRead.__fields__)


# ═══════════════════════════════════════════════════════════════════════════════ admin validation

@pytest.mark.asyncio
async def test_create_stores_normalized_fields_and_admin_view(cdb):
    qid = await _courier(cdb)
    row = (await cdb.execute(text("SELECT issue_items, fail_reputation_penalty, fail_shadow_penalty FROM quests "
                                  "WHERE id = :q"), {"q": qid})).first()
    assert quest_courier.parse_issue_items(row[0]) == [{"item_id": PARCEL, "quantity": 2, "stolen_item_id": STOLEN}]
    assert (row[1], row[2]) == (50, 30)
    view = await crud.quest_admin_view(cdb, await crud.get_quest_by_id(cdb, qid))
    assert view["issue_items"] == [{"item_id": PARCEL, "quantity": 2, "stolen_item_id": STOLEN,
                                    "item_name": "Посылка", "stolen_item_name": "Тюк утвари (краденое)"}]
    assert view["fail_reputation_penalty"] == 50
    schemas.QuestRead(**view)  # the response model accepts it


@pytest.mark.asyncio
async def test_warning_for_an_item_without_stolen_version(cdb):
    qid = await _courier(cdb, issue=[{"item_id": LETTER, "quantity": 1}], title="Письмо")
    view = await crud.quest_admin_view(cdb, await crud.get_quest_by_id(cdb, qid))
    assert quest_courier.WARN_ISSUE_NO_STOLEN.format(item="Письмо") in view["warnings"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kw,detail", [
    ({"fail_is_final": False}, quest_courier.MSG_ISSUE_STANDARD_FINAL),
    ({"fail_is_final": False, "quest_type": "daily", "retry_cooldown_minutes": 60},
     quest_courier.MSG_ISSUE_REPEAT_COOLDOWN),
    ({"is_world": True}, quest_courier.MSG_ISSUE_WORLD),
    ({"issue": [{"item_id": 999}]}, quest_courier.MSG_ISSUE_ITEM_NOT_FOUND),
    ({"issue": [{"item_id": PARCEL, "stolen_item_id": PLAIN}]}, quest_courier.MSG_STOLEN_NOT_STOLEN),
    ({"issue": [{"item_id": PARCEL, "stolen_item_id": 998}]}, quest_courier.MSG_STOLEN_NOT_FOUND),
])
async def test_create_refuses_broken_courier_quests(cdb, kw, detail):
    with pytest.raises(HTTPException) as exc:
        await _courier(cdb, **kw)
    assert exc.value.status_code == 422 and str(exc.value.detail).startswith(detail)


@pytest.mark.asyncio
async def test_create_refuses_a_party_courier_quest(cdb):
    with pytest.raises(HTTPException) as exc:
        await _courier(cdb, is_party=True)
    assert exc.value.detail == quest_courier.MSG_ISSUE_PARTY


@pytest.mark.asyncio
async def test_repeatable_kinds_with_a_day_of_cooldown_are_fine(cdb):
    for qtype in ("daily", "weekly", "repeatable"):
        qid = await _courier(cdb, quest_type=qtype, fail_is_final=False, retry_cooldown_minutes=1440,
                             title=f"Курьер {qtype}")
        assert qid


@pytest.mark.asyncio
async def test_update_checks_the_merged_state(cdb):
    qid = await _courier(cdb)
    with pytest.raises(HTTPException) as exc:
        await edit(cdb, qid, fail_is_final=False)                      # standard + items -> must stay final
    assert exc.value.detail == quest_courier.MSG_ISSUE_STANDARD_FINAL
    await edit(cdb, qid, issue_items=[], fail_is_final=False)          # clearing the items lifts the rule
    quest = await crud.get_quest_by_id(cdb, qid)
    assert quest.issue_items is None and not quest.fail_is_final
    with pytest.raises(HTTPException):
        await edit(cdb, qid, issue_items=[{"item_id": PARCEL}])        # adding items back needs the rule again
    await edit(cdb, qid, issue_items=[{"item_id": PARCEL}], fail_is_final=True, fail_shadow_penalty=None)
    quest = await crud.get_quest_by_id(cdb, qid)
    assert quest_courier.parse_issue_items(quest.issue_items)[0]["item_id"] == PARCEL
    assert quest.fail_shadow_penalty is None and quest.fail_reputation_penalty == 50


@pytest.mark.asyncio
async def test_penalty_or_items_make_abandon_a_failure(cdb):
    qid = await _courier(cdb)
    assert await crud.quest_has_fail_rules(cdb, qid)
    plain = await create_quest(cdb, None, [obj("kill_mob_any", count=1, description="Шаг")], title="Только штраф",
                               fail_shadow_penalty=5)
    assert await crud.quest_has_fail_rules(cdb, plain)
    nothing = await create_quest(cdb, None, [obj("kill_mob_any", count=1, description="Шаг")], title="Пусто")
    assert not await crud.quest_has_fail_rules(cdb, nothing)


# ═══════════════════════════════════════════════════════════════════════════════ issue at accept

@pytest.mark.asyncio
async def test_accept_issues_the_items_once(cdb):
    qid = await _courier(cdb)
    net = Services()
    result = await _accept(cdb, qid, net)
    cq = await _cq(cdb, qid)
    assert result["issued_items"] == [{"item_id": PARCEL, "quantity": 2, "item_name": "Посылка"}]
    assert result["issued_pending"] is False
    assert net.gives() == [{"item_id": PARCEL, "quantity": 2,
                            "operation_key": f"quest_reward:grant:issue:{cq}:{PARCEL}",
                            "check_copies": False}]  # FEAT-277: an issued prop is not a limited copy
    assert await _grants(cdb, cq) == [("issue", PARCEL, 2, "granted", f"issue:{cq}:{PARCEL}", None)]
    # a repeated delivery (journal retry, a second call) gives nothing again
    again = Services()
    with patch.object(quest_courier.httpx, "AsyncClient", again.factory()):
        repeat = await quest_courier.deliver_issue(cdb, CHAR, cq)
    assert again.gives() == [] and repeat["issued_items"][0]["quantity"] == 2


@pytest.mark.asyncio
async def test_failed_delivery_stays_retryable_with_the_same_key(cdb):
    qid = await _courier(cdb)
    net = Services(give=503)
    result = await _accept(cdb, qid, net)
    cq = await _cq(cdb, qid)
    assert result["issued_items"] == [] and result["issued_pending"] is True
    assert quest_courier.issued_message(result) == "Часть выданного не дошла — повторите выдачу в журнале заданий"
    pending = await crud.list_reward_grants(cdb, CHAR)
    assert [(g["kind"], g["status"]) for g in pending] == [("issue", "failed")]
    retry = Services()
    with ExitStack() as stack:
        stack.enter_context(patch.object(main.httpx, "AsyncClient", retry.factory()))
        stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
        out = await main.retry_quest_rewards(body=schemas.RewardRetryRequest(character_id=CHAR), session=cdb,
                                             current_user=user(USER))
    assert out["still_pending"] == []
    assert [g["operation_key"] for g in retry.gives()] == [f"quest_reward:grant:issue:{cq}:{PARCEL}"]


@pytest.mark.asyncio
async def test_quest_without_items_issues_nothing(cdb):
    plain = await create_quest(cdb, None, [obj("kill_mob_any", count=1, description="Шаг")], title="Простое")
    net = Services()
    result = await _accept(cdb, plain, net)
    assert result["issued_items"] == [] and result["issued_pending"] is False and net.gives() == []


class ClaimServices(Services):
    """FEAT-277 follow-up: `claim` = the answer of inventory `claim-copies` (a status, or an Exception)."""

    def __init__(self, claim=200, **kw):
        super().__init__(**kw)
        self.claim = claim

    async def post(self, url, json=None, headers=None, **kw):
        if not url.endswith("/claim-copies"):
            return await super().post(url, json=json, headers=headers, **kw)
        self.calls.append((url, json, headers))
        if isinstance(self.claim, Exception):
            raise self.claim
        resp = MagicMock(status_code=self.claim)
        body = ({"detail": "x", "code": "copies_exhausted", "item_id": PARCEL, "item_name": "Посылка", "price": 10}
                if self.claim == 409 else {"item_id": PARCEL, "limited": False})
        resp.json = MagicMock(return_value=body)
        return resp

    def claims(self):
        return [(u, b) for u, b, _h in self.calls if u.endswith("/claim-copies")]


@pytest.mark.asyncio
async def test_accept_reserves_the_issued_copies_first(cdb):
    qid = await _courier(cdb)
    net = ClaimServices()
    await _accept(cdb, qid, net)
    assert [(u.split("/inventory/", 1)[1], b) for u, b in net.claims()] == [
        (f"internal/items/{PARCEL}/claim-copies", {"quantity": 2})]
    urls = [u for u, _b, _h in net.calls]
    claim_at = next(i for i, u in enumerate(urls) if u.endswith("/claim-copies"))
    give_at = next(i for i, u in enumerate(urls) if u.endswith("/items") and "/inventory/internal/" in u)
    assert claim_at < give_at  # reserved before the accept is written and the parcel delivered


@pytest.mark.asyncio
async def test_accept_is_refused_when_the_issued_item_is_gone(cdb):
    qid = await _courier(cdb)
    net = ClaimServices(claim=409)
    with pytest.raises(HTTPException) as exc:
        await _accept(cdb, qid, net)
    assert exc.value.status_code == 409
    assert exc.value.detail == ("Для этого задания нужен предмет «Посылка», но он уже разошёлся по миру — "
                                "взять задание нельзя")
    assert await scalar(cdb, "SELECT COUNT(*) FROM character_quests WHERE quest_id = :q", q=qid) == 0
    assert await scalar(cdb, "SELECT COUNT(*) FROM quest_reward_grants WHERE quest_id = :q", q=qid) == 0
    assert net.gives() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", [httpx.ConnectError("down"), 503])
async def test_claim_outage_fails_open(cdb, claim):
    qid = await _courier(cdb)
    net = ClaimServices(claim=claim)
    result = await _accept(cdb, qid, net)
    assert result["issued_items"] == [{"item_id": PARCEL, "quantity": 2, "item_name": "Посылка"}]


def test_issued_message():
    assert quest_courier.issued_message({"issued_items": [{"item_id": 40, "quantity": 2, "item_name": "Посылка"}],
                                         "issued_pending": False}) == "Получено: Посылка ×2"
    assert quest_courier.issued_message({"issued_items": [], "issued_pending": False}) is None


# ═══════════════════════════════════════════════════════════════════════════════ player fields

@pytest.mark.asyncio
async def test_card_and_journal_fields(cdb):
    qid = await _courier(cdb)
    plain = await create_quest(cdb, None, [obj("kill_mob_any", count=1, description="Шаг")], title="Простое")
    cards = {c["id"]: c for c in await crud.get_available_quests_for_npc(cdb, NPC, CHAR)}
    assert cards[qid]["issued_items"] == [{"item_id": PARCEL, "quantity": 2, "item_name": "Посылка",
                                           "item_image": "parcel.png"}]
    assert cards[qid]["issued_become_stolen"] is True
    assert (cards[qid]["fail_reputation_penalty"], cards[qid]["fail_shadow_penalty"]) == (50, 30)
    assert cards[plain]["issued_items"] == [] and cards[plain]["fail_reputation_penalty"] == 0
    assert cards[plain]["issued_become_stolen"] is False
    await _accept(cdb, qid, Services())
    active = {a["quest_id"]: a for a in await crud.get_active_quests(cdb, CHAR)}
    assert active[qid]["issued_items"][0]["item_id"] == PARCEL
    assert (active[qid]["fail_reputation_penalty"], active[qid]["fail_shadow_penalty"]) == (50, 30)
    schemas.ActiveQuestRead(**active[qid])


# ═══════════════════════════════════════════════════════════════════════════════ failure: claim + settle

@pytest.mark.asyncio
async def test_timeout_claims_once_and_settles_once_without_takeback(cdb):
    qid = await _courier(cdb, issue=[{"item_id": LETTER, "quantity": 1}], title="Письмо без кражи")
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    failures = await _time_out(cdb, cq)
    assert [f["character_quest_id"] for f in failures] == [cq]
    assert failures[0]["penalty"] == {"reputation": 50, "shadow": 30, "stolen": []}
    state, snap, status, reason = await _penalty(cdb, cq)
    assert (state, status, reason) == ("pending", "failed", "timeout") and snap["reputation"] == 50
    net = Services()
    assert await _settle(cdb, net, [cq]) == 1
    assert net.reputation() == [{"character_id": CHAR, "region_id": REGION_A, "action": "quest_complete",
                                 "idempotency_key": f"questfail:cq:{cq}", "delta": -50,
                                 "reason": "Провал задания «Письмо без кражи»"}]
    assert net.infamy() == [{"character_id": CHAR, "points": 30, "idempotency_key": f"infamy:questfail:cq:{cq}",
                             "ref_id": cq}]
    assert net.takes() == []                                      # no takeback — the letter stays in the bag
    assert (await _penalty(cdb, cq))[0] == "done"
    assert await _grants(cdb, cq) == [("issue", LETTER, 1, "granted", f"issue:{cq}:{LETTER}", None)]
    # a second settle (sweep, replay) does nothing — the row is done; a second claim cannot happen
    net2 = Services()
    assert await _settle(cdb, net2) == 0 and net2.calls == []
    assert await quest_failure.fail_rows(cdb, [cq], quest_failure.REASON_ADMIN) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", list(quest_failure.PENALISING_REASONS))
async def test_every_penalising_reason_claims(cdb, reason):
    qid = await _courier(cdb, issue=[{"item_id": LETTER}], title=f"Курьер {reason}")
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    failures = await quest_failure.fail_rows(cdb, [cq], reason, "Провал")
    await cdb.commit()
    assert failures[0]["penalty"]["shadow"] == 30
    assert (await _penalty(cdb, cq))[0] == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", [r for r in quest_failure.FAIL_REASONS if r not in quest_failure.PENALISING_REASONS])
async def test_non_penalising_reasons_cost_nothing(cdb, reason):
    qid = await _courier(cdb, issue=[{"item_id": LETTER}], title=f"Без штрафа {reason}")
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    failures = await quest_failure.fail_rows(cdb, [cq], reason, "Провал")
    await cdb.commit()
    assert "penalty" not in failures[0]
    assert (await _penalty(cdb, cq))[0] is None
    net = Services()
    assert await _settle(cdb, net) == 0 and net.calls == []
    page = await crud.get_failed_quests(cdb, CHAR)
    entry = [i for i in page["items"] if i["character_quest_id"] == cq][0]
    assert (entry["penalty_reputation"], entry["penalty_shadow"], entry["stolen_items"]) == (0, 0, [])


@pytest.mark.asyncio
async def test_quest_without_penalty_or_map_claims_nothing(cdb):
    qid = await create_quest(cdb, None, [obj("kill_mob_any", count=1, description="Шаг")], title="Таймер",
                             time_limit_minutes=30)
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    failures = await _time_out(cdb, cq)
    assert failures and "penalty" not in failures[0] and (await _penalty(cdb, cq))[0] is None


@pytest.mark.asyncio
async def test_lost_calls_stay_pending_and_retry_with_the_same_keys(cdb):
    qid = await _courier(cdb, issue=[{"item_id": LETTER}], title="Сбой связи")
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    await _time_out(cdb, cq)
    down = Services(char=[503, 503, 200, 200])         # reputation: 2 × 503; infamy: ok
    assert await _settle(cdb, down, [cq]) == 0
    assert (await _penalty(cdb, cq))[0] == "pending"
    up = Services()
    assert await _settle(cdb, up) == 1                 # sweep-style call (no ids) picks it up
    assert {c["idempotency_key"] for c in down.reputation() + up.reputation()} == {f"questfail:cq:{cq}"}
    assert {c["idempotency_key"] for c in down.infamy() + up.infamy()} == {f"infamy:questfail:cq:{cq}"}
    assert (await _penalty(cdb, cq))[0] == "done"


@pytest.mark.asyncio
async def test_a_final_4xx_refusal_does_not_loop(cdb):
    qid = await _courier(cdb, issue=[{"item_id": LETTER}], title="Отказ")
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    await _time_out(cdb, cq)
    assert await _settle(cdb, Services(char=404), [cq]) == 1
    assert (await _penalty(cdb, cq))[0] == "done"


@pytest.mark.asyncio
async def test_sweep_settles_offline_players(cdb):
    """The background pass: expiry claims the penalty, the «fail consequences» step settles it (the notification
    path is muted here, so only the sweep step can have done it)."""
    qid = await _courier(cdb, issue=[{"item_id": LETTER}], title="Ночной курьер")
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    await cdb.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = :c"),
                      {"d": crud._utcnow() - timedelta(minutes=5), "c": cq})
    await cdb.commit()
    net = Services()
    with patch.object(quest_courier.httpx, "AsyncClient", net.factory()), \
            patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)) as notify:
        failures = await quest_failure.sweep_once(session_factory=cdb.info["sessionmaker"])
    assert [f["character_quest_id"] for f in failures] == [cq]
    notify.assert_awaited()
    assert (await _penalty(cdb, cq))[0] == "done"
    assert len(net.reputation()) == 1 and len(net.infamy()) == 1


@pytest.mark.asyncio
async def test_notify_failures_settles_and_tells_the_penalty(cdb):
    qid = await _courier(cdb, issue=[{"item_id": LETTER}], title="Письмо")
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    failures = await _time_out(cdb, cq)
    messages = await quest_notify.build_failure_messages(cdb, failures)
    assert messages[0]["message"] == ("Задание «Письмо» провалено: Время вышло. Задание закрыто навсегда. "
                                      "Штраф: −50 репутации, тень +30.")
    net = Services()
    with patch.object(quest_courier.httpx, "AsyncClient", net.factory()), \
            patch.object(quest_notify, "async_session", cdb.info["sessionmaker"]), \
            patch.object(quest_notify, "_publish", AsyncMock(return_value=None)) as publish:
        await quest_notify.notify_failures(failures)
    publish.assert_awaited_once()
    assert (await _penalty(cdb, cq))[0] == "done" and len(net.infamy()) == 1


# ═══════════════════════════════════════════════════════════════════════════════ stolen parcels

@pytest.mark.asyncio
async def test_parcel_in_the_bag_turns_stolen(cdb):
    qid = await _courier(cdb)
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    await bag(cdb, PARCEL, 2)                      # the fake inventory does not write the bag — seed what it gave
    failures = await _time_out(cdb, cq)
    assert failures[0]["penalty"]["stolen"] == [{"item_id": PARCEL, "stolen_item_id": STOLEN}]
    net = Services()
    assert await _settle(cdb, net, [cq]) == 1
    assert net.takes() == [{"operation_key": f"quest_stolen_take:{cq}:{PARCEL}",
                            "items": [{"item_id": PARCEL, "quantity": 2}]}]
    assert net.gives() == [{"item_id": STOLEN, "quantity": 2,
                            "operation_key": f"quest_reward:grant:stolen:{cq}:{PARCEL}",
                            "check_copies": False}]  # FEAT-277: a stolen parcel is not a new copy
    assert ("stolen", STOLEN, 2, "granted", f"stolen:{cq}:{PARCEL}", PARCEL) in await _grants(cdb, cq)
    page = await crud.get_failed_quests(cdb, CHAR)
    entry = [i for i in page["items"] if i["character_quest_id"] == cq][0]
    assert (entry["penalty_reputation"], entry["penalty_shadow"]) == (50, 30)
    assert entry["stolen_items"] == [{"item_id": STOLEN, "quantity": 2, "item_name": "Тюк утвари (краденое)"}]
    schemas.FailedQuestRead(**entry)


@pytest.mark.asyncio
async def test_only_what_is_left_of_the_issued_amount_is_converted(cdb):
    qid = await _courier(cdb)
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    await bag(cdb, PARCEL, 1)                      # one parcel sold already
    await _time_out(cdb, cq)
    net = Services()
    await _settle(cdb, net, [cq])
    assert net.takes()[0]["items"] == [{"item_id": PARCEL, "quantity": 1}]
    assert net.gives()[0]["quantity"] == 1


@pytest.mark.asyncio
async def test_nothing_left_nothing_converted(cdb):
    qid = await _courier(cdb)
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    await _time_out(cdb, cq)
    net = Services()
    assert await _settle(cdb, net, [cq]) == 1
    assert net.takes() == [] and net.gives() == []
    assert len(net.reputation()) == 1 and len(net.infamy()) == 1
    assert [g[0] for g in await _grants(cdb, cq)] == ["issue"]


@pytest.mark.asyncio
async def test_shortage_on_take_settles_without_a_stolen_item(cdb):
    qid = await _courier(cdb)
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    await bag(cdb, PARCEL, 2)
    await _time_out(cdb, cq)
    net = Services(take=409)
    assert await _settle(cdb, net, [cq]) == 1
    assert net.gives() == []
    assert ("stolen", STOLEN, 2, "not_taken", f"stolen:{cq}:{PARCEL}", PARCEL) in await _grants(cdb, cq)
    assert await crud.list_reward_grants(cdb, CHAR) == []       # never shown in the journal banner


@pytest.mark.asyncio
async def test_take_outage_retries_with_the_same_take_key(cdb):
    qid = await _courier(cdb)
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    await bag(cdb, PARCEL, 2)
    await _time_out(cdb, cq)
    down = Services(take=503)
    assert await _settle(cdb, down, [cq]) == 0
    up = Services()
    assert await _settle(cdb, up, [cq]) == 1
    keys = {t["operation_key"] for t in down.takes() + up.takes()}
    assert keys == {f"quest_stolen_take:{cq}:{PARCEL}"}
    assert len([g for g in await _grants(cdb, cq) if g[0] == "stolen"]) == 1   # one stolen row, ever


@pytest.mark.asyncio
async def test_undelivered_parcel_becomes_the_stolen_version(cdb):
    qid = await _courier(cdb)
    await _accept(cdb, qid, Services(give=503))          # the parcel never reached the bag
    cq = await _cq(cdb, qid)
    await _time_out(cdb, cq)
    net = Services()
    await _settle(cdb, net, [cq])
    grants = await _grants(cdb, cq)
    assert grants == [("stolen", STOLEN, 2, "failed", f"issue:{cq}:{PARCEL}", PARCEL)]
    assert net.takes() == []
    # the journal retry now delivers the stolen version (same row, same key)
    pending = await crud.list_reward_grants(cdb, CHAR)
    assert [(g["item_id"], g["kind"]) for g in pending] == [(STOLEN, "stolen")]


# ═══════════════════════════════════════════════════════════════════════════════ abandon / party

@pytest.mark.asyncio
async def test_abandon_is_a_penalised_failure(cdb):
    qid = await _courier(cdb, issue=[{"item_id": LETTER}], title="Брошенное письмо")
    await _accept(cdb, qid, Services())
    cq = await _cq(cdb, qid)
    net = Services()
    real = quest_courier.settle_failures

    async def _settle_with_test_db(failures):
        await real(failures, cdb.info["sessionmaker"])

    with ExitStack() as stack:
        _patches(stack, net)
        stack.enter_context(patch.object(main.quest_courier, "settle_failures",
                                         AsyncMock(side_effect=_settle_with_test_db)))
        out = await main.abandon_quest(quest_id=qid, body=schemas.QuestAbandonRequest(character_id=CHAR),
                                       session=cdb, current_user=user(USER))
    assert out["failed"] is True
    assert out["detail"] == ("Задание провалено (вы отказались). Штраф: −50 репутации, тень +30.")
    state, _snap, status, reason = await _penalty(cdb, cq)
    assert (state, status, reason) == ("done", "failed", "abandoned")
    assert len(net.reputation()) == 1 and net.takes() == []


@pytest.mark.asyncio
async def test_party_quest_penalty_hits_every_participant_once(cdb):
    from test_quest_party import _party, _rows  # helpers only
    qid = await create_quest(cdb, None, [obj("kill_mob_any", count=3, description="Облава")], title="Облава",
                             is_party=True, time_limit_minutes=30, fail_shadow_penalty=20)
    await _party(cdb, CHAR, OTHER_CHAR)
    net = Services()
    result = await _accept(cdb, qid, net)
    assert result["party"] and result["issued_items"] == [] and net.gives() == []
    rows = await _rows(cdb, qid)
    cq_leader = rows[CHAR][0]
    failures = await _time_out(cdb, cq_leader)                   # the run's deadline fails every row
    assert sorted(f["character_id"] for f in failures) == [CHAR, OTHER_CHAR]
    settle_net = Services()
    assert await _settle(cdb, settle_net) == 2
    assert sorted((c["character_id"], c["points"]) for c in settle_net.infamy()) == [(CHAR, 20), (OTHER_CHAR, 20)]
    assert settle_net.reputation() == []


@pytest.mark.asyncio
async def test_party_member_leaving_pays_nothing(cdb):
    from test_quest_party import _party, _rows
    qid = await create_quest(cdb, None, [obj("kill_mob_any", count=3, description="Облава")], title="Облава 2",
                             is_party=True, time_limit_minutes=30, fail_shadow_penalty=20)
    await _party(cdb, CHAR, OTHER_CHAR)
    await _accept(cdb, qid, Services())
    cq_other = (await _rows(cdb, qid))[OTHER_CHAR][0]
    failures = await quest_failure.fail_rows(cdb, [cq_other], quest_failure.REASON_PARTY_LEFT, "Вы покинули отряд")
    await cdb.commit()
    assert "penalty" not in failures[0] and (await _penalty(cdb, cq_other))[0] is None


@pytest.mark.asyncio
async def test_gm_direct_assignment_tells_what_was_issued(cdb):
    import quest_assign
    await cdb.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, avatar TEXT)"))
    await cdb.execute(text("INSERT INTO users (id, username) VALUES (1, 'ГМ'), (:u, 'Игрок')"), {"u": USER})
    await cdb.commit()
    qid = await _courier(cdb, issue=[{"item_id": LETTER}], title="Письмо от ГМа")
    notify = AsyncMock()
    body = schemas.QuestAssignRequest(character_ids=[CHAR], mode="direct", ignore_requirements=True)
    with ExitStack() as stack:
        _patches(stack, Services())
        out = await quest_assign.assign(cdb, qid, body, 1, main._accept_and_notify, notify)
    assert out["results"][0]["status"] == "assigned", out
    assert notify.await_args.kwargs == {"issued": "Получено: Письмо ×1"}


@pytest.mark.asyncio
async def test_assignment_push_appends_the_issued_sentence():
    with patch.object(quest_notify, "_publish", AsyncMock()) as publish:
        await quest_notify.notify_assignment(USER, CHAR, 1, 7, quest_notify.KIND_ASSIGNED, "Письмо", None,
                                             issued="Получено: Письмо ×1")
        await quest_notify.notify_assignment(USER, CHAR, 1, 8, quest_notify.KIND_ASSIGNED, "Письмо", None)
    texts = [c.args[1] for c in publish.await_args_list]
    assert texts[0].endswith("выдал вам задание «Письмо». Получено: Письмо ×1")
    assert texts[1].endswith("выдал вам задание «Письмо»")


# ═══════════════════════════════════════════════════════════════════════════════ migration 074

def _load_074():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "074_courier_quests.py")
    spec = importlib.util.spec_from_file_location("mig074", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_074_chain():
    mod = _load_074()
    assert mod.revision == "074_courier_quests" and len(mod.revision) <= 32
    assert mod.down_revision == "073_quest_shadow"


def test_migration_074_upgrade_downgrade_upgrade(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _load_074()
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    cols = lambda conn, t: {c["name"]: c for c in inspect(conn).get_columns(t)}  # noqa: E731
    idx = lambda conn, t: {i["name"] for i in inspect(conn).get_indexes(t)}  # noqa: E731
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE quests (id INTEGER PRIMARY KEY, title TEXT)"))
        conn.execute(text("CREATE TABLE character_quests (id INTEGER PRIMARY KEY, status TEXT)"))
        conn.execute(text("CREATE TABLE quest_reward_grants (id INTEGER PRIMARY KEY, item_id INTEGER)"))
        conn.execute(text("INSERT INTO quest_reward_grants (id, item_id) VALUES (1, 5)"))
        for _ in range(2):  # the second run is a no-op (schema checked first)
            with Operations.context(MigrationContext.configure(conn)):
                mod.upgrade()
        assert {"issue_items", "fail_reputation_penalty", "fail_shadow_penalty"} <= set(cols(conn, "quests"))
        assert {"fail_penalty_state", "fail_penalty"} <= set(cols(conn, "character_quests"))
        assert "ix_cq_fail_penalty_state" in idx(conn, "character_quests")
        assert conn.execute(text("SELECT kind FROM quest_reward_grants WHERE id = 1")).scalar() == "reward"
        with Operations.context(MigrationContext.configure(conn)):
            mod.downgrade()
        assert set(cols(conn, "quests")) == {"id", "title"}
        assert set(cols(conn, "character_quests")) == {"id", "status"}
        assert set(cols(conn, "quest_reward_grants")) == {"id", "item_id"}
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
        assert "kind" in cols(conn, "quest_reward_grants")
    engine.dispose()


def test_models_carry_the_columns():
    assert models.Quest.__table__.c.issue_items.nullable
    assert models.CharacterQuest.__table__.c.fail_penalty_state.nullable
    assert not models.QuestRewardGrant.__table__.c.kind.nullable
    assert "ix_cq_fail_penalty_state" in {i.name for i in models.CharacterQuest.__table__.indexes}


def test_single_alembic_head():
    versions = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")
    revisions, downs = set(), set()
    for name in os.listdir(versions):
        if not name.endswith(".py"):
            continue
        spec = importlib.util.spec_from_file_location(f"m229_{name[:-3]}", os.path.join(versions, name))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        revisions.add(mod.revision)
        down = mod.down_revision
        downs.update(down if isinstance(down, (tuple, list)) else [down])
    assert revisions - downs == {"097_gather_node_skill_rank"}  # FEAT-276 moved the head
