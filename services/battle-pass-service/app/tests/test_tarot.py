"""FEAT-265 — «Карты Таро» daily draw (replaces the daily roulette).

Covers: weighted sampling WITHOUT replacement (6 distinct, weights respected, weight 0 / no rewards never
dealt, fewer than 6 eligible -> 409 RU); the six are fixed for the Kyiv day (reload never reshuffles, a
new Kyiv day deals again); faces never leak before the pick and the five burned cards never; one pick per
day per account; lost races (two tabs dealing / picking); idempotent delivery of all four kinds (item,
marks, donate coins with stable keys; active XP exactly once via `xp_done`); retry after a failure; admin
validation and 403s.
"""
import json
import random
from collections import Counter
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm.attributes import set_committed_value

import activities
import crud
from auth_http import UserRead
from conftest import TEST_USER, Character, CharacterAttributesMirror, ItemMirror
from models import ActTarotCard, ActTarotDraw, ActTarotReward, ActTarotSettings

NOON = datetime(2026, 12, 24, 12, 0, 0)  # 14:00 Kyiv
NAMES = [
    "Шут", "Маг", "Верховная Жрица", "Императрица", "Император", "Иерофант", "Влюблённые",
    "Колесница", "Сила", "Отшельник", "Колесо Фортуны", "Справедливость", "Повешенный", "Смерть",
    "Умеренность", "Дьявол", "Башня", "Звезда", "Луна", "Солнце", "Суд", "Мир",
]
IMG = "https://s3.example/bucket/tarot_images/face_{}.webp"


def _user(**kw):
    data = TEST_USER.dict()
    data.update(kw)
    return UserRead(**data)


@pytest.fixture()
def deliveries(monkeypatch):
    item, marks, coins = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(crud, "_deliver_item", item)
    monkeypatch.setattr(crud, "_deliver_gold_xp", marks)
    monkeypatch.setattr(crud, "_deliver_donate_coins", coins)
    return item, marks, coins


@pytest.fixture()
async def deck(db_session):
    """22 arcana (weight 1, a face image each) each giving marks = id + 1; character 100 with 0 active XP."""
    db_session.add_all([
        Character(id=100, user_id=1, name="Клавдия"),
        Character(id=101, user_id=1, name="Второй"),
        CharacterAttributesMirror(character_id=100, active_experience=0),
        CharacterAttributesMirror(character_id=101, active_experience=0),
        ItemMirror(id=7, name="Зелье здоровья", image="potion.png", item_rarity="common"),
        ActTarotSettings(id=1, back_image_url="https://s3.example/bucket/tarot_images/back.webp"),
    ])
    for i, name in enumerate(NAMES):
        card = ActTarotCard(id=i, name=name, weight=1, image_url=IMG.format(i))
        card.rewards.append(ActTarotReward(sort_order=0, kind="marks", amount=i + 1))
        db_session.add(card)
    await db_session.commit()
    return db_session


async def _set_rewards(db, card_id, rewards, weight=None):
    card = (await db.execute(select(ActTarotCard).where(ActTarotCard.id == card_id))).scalars().first()
    await db.refresh(card, ["rewards"])
    card.rewards.clear()
    await db.flush()
    for i, (kind, item_id, amount) in enumerate(rewards):
        card.rewards.append(ActTarotReward(sort_order=i, kind=kind, item_id=item_id, amount=amount))
    if weight is not None:
        card.weight = weight
    await db.commit()


async def _only_six(db, ids, rewards=None):
    """Make exactly `ids` eligible (others weight 0); optionally give them all the same reward set."""
    for card in (await db.execute(select(ActTarotCard))).scalars().all():
        card.weight = 1 if card.id in ids else 0
    await db.commit()
    if rewards is not None:
        for cid in ids:
            await _set_rewards(db, cid, rewards)


async def _draw(db, day=date(2026, 12, 24), user_id=1):
    return (await db.execute(select(ActTarotDraw).where(
        ActTarotDraw.user_id == user_id, ActTarotDraw.day_key == day))).scalars().first()


async def _active_xp(db, cid=100):
    return (await db.execute(text("SELECT active_experience FROM character_attributes WHERE character_id = :c"),
                             {"c": cid})).scalar()


class _Card:
    def __init__(self, cid, weight):
        self.id, self.weight = cid, weight


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------

class TestSampling:
    def test_six_distinct(self):
        rng = random.Random(3)
        cards = [_Card(i, 1) for i in range(22)]
        for _ in range(300):
            hand = activities.sample_without_replacement(cards, 6, rng)
            assert len({c.id for c in hand}) == 6

    def test_weights_respected_statistically(self):
        # one heavy card (weight 50) among 21 light ones: it is in nearly every hand; a light card in ~1/4
        rng = random.Random(7)
        cards = [_Card(0, 50)] + [_Card(i, 1) for i in range(1, 22)]
        counts = Counter()
        trials = 3000
        for _ in range(trials):
            counts.update(c.id for c in activities.sample_without_replacement(cards, 6, rng))
        assert counts[0] / trials > 0.97
        light = sum(counts[i] for i in range(1, 22)) / 21 / trials
        assert 0.2 < light < 0.27  # 5 remaining slots over 21 equal cards = 0.238

    def test_zero_weight_never_drawn(self):
        rng = random.Random(1)
        cards = [_Card(i, 1) for i in range(6)] + [_Card(99, 0)]
        for _ in range(500):
            assert 99 not in {c.id for c in activities.sample_without_replacement(cards, 6, rng)}

    def test_fewer_than_six_positive_is_409(self):
        cards = [_Card(i, 1) for i in range(5)] + [_Card(9, 0)]
        with pytest.raises(activities.ActivityError) as exc:
            activities.sample_without_replacement(cards, 6)
        assert exc.value.status_code == 409 and exc.value.detail == "Карты Таро ещё не настроены"

    def test_roman_numerals(self):
        assert activities.roman(0) == "0" and activities.roman(21) == "XXI" and activities.roman(10) == "X"


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------

class TestTable:
    async def test_six_fixed_for_the_day(self, deck, deliveries):
        await activities.tarot_status(deck, TEST_USER, now=NOON)
        first = (await _draw(deck)).card_ids
        assert len(set(first.split(","))) == 6
        for h in (1, 5, 9):
            await activities.tarot_status(deck, TEST_USER, now=NOON + timedelta(hours=h))
        assert (await _draw(deck)).card_ids == first
        assert len((await deck.execute(select(ActTarotDraw))).scalars().all()) == 1

    async def test_new_kyiv_day_deals_again(self, deck, deliveries):
        await activities.tarot_status(deck, TEST_USER, now=datetime(2026, 12, 24, 21, 59))
        await activities.tarot_status(deck, TEST_USER, now=datetime(2026, 12, 24, 22, 0))  # 00:00 Kyiv
        days = (await deck.execute(select(ActTarotDraw.day_key))).scalars().all()
        assert sorted(days) == [date(2026, 12, 24), date(2026, 12, 25)]

    async def test_cards_without_rewards_are_not_dealt(self, deck, deliveries):
        await _only_six(deck, [0, 1, 2, 3, 4, 5, 6])
        await _set_rewards(deck, 6, [])
        await activities.tarot_status(deck, TEST_USER, now=NOON)
        assert sorted(int(x) for x in (await _draw(deck)).card_ids.split(",")) == [0, 1, 2, 3, 4, 5]

    async def test_not_configured(self, client, deck, deliveries):
        await _only_six(deck, [0, 1, 2, 3, 4])
        data = (await client.get("/battle-pass/activities/tarot")).json()
        assert data["configured"] is False and data["positions"] == 0
        assert data["reason"] == "Карты Таро ещё не настроены"
        resp = await client.post("/battle-pass/activities/tarot/pick", json={"position": 0})
        assert resp.status_code == 409 and resp.json()["detail"] == "Карты Таро ещё не настроены"

    async def test_no_faces_before_the_pick(self, client, deck, deliveries):
        resp = await client.get("/battle-pass/activities/tarot")
        assert resp.status_code == 200
        data = resp.json()
        assert data["positions"] == 6 and data["picked"] is None and data["can_pick"] is True
        assert data["back_image_url"].endswith("back.webp")
        raw = resp.text
        for i, name in enumerate(NAMES):
            assert name not in raw
            assert IMG.format(i) not in raw
        assert "card_ids" not in raw

    async def test_burned_cards_never_revealed(self, client, deck, deliveries):
        await client.get("/battle-pass/activities/tarot")
        hand = [int(x) for x in (await _draw(deck, day=activities.day_key())).card_ids.split(",")]
        resp = await client.post("/battle-pass/activities/tarot/pick", json={"position": 2})
        assert resp.status_code == 200
        card = resp.json()["card"]
        assert card["card_id"] == hand[2] and card["name"] == NAMES[hand[2]]
        assert card["numeral"] == activities.roman(hand[2]) and card["position"] == 2
        for raw in (resp.text, (await client.get("/battle-pass/activities/tarot")).text):
            for burned in hand[:2] + hand[3:]:
                assert IMG.format(burned) not in raw
                assert f'"{NAMES[burned]}"' not in raw

    async def test_no_active_character(self, no_char_client, deck, deliveries):
        resp = await no_char_client.post("/battle-pass/activities/tarot/pick", json={"position": 0})
        assert resp.status_code == 400 and "активного персонажа" in resp.json()["detail"]
        data = (await no_char_client.get("/battle-pass/activities/tarot")).json()
        assert data["can_pick"] is False and "активного персонажа" in data["reason"]

    @pytest.mark.parametrize("position", [-1, 6, 100])
    async def test_bad_position(self, client, deck, deliveries, position):
        resp = await client.post("/battle-pass/activities/tarot/pick", json={"position": position})
        assert resp.status_code == 400

    async def test_lost_race_on_dealing_keeps_the_first_six(self, deck, deliveries, monkeypatch):
        await activities.tarot_status(deck, TEST_USER, now=NOON)
        first = (await _draw(deck)).card_ids
        real = activities._get_draw
        calls = {"n": 0}

        async def stale_first_read(db, user_id, day):
            calls["n"] += 1
            return None if calls["n"] == 1 else await real(db, user_id, day)

        monkeypatch.setattr(activities, "_get_draw", stale_first_read)
        await activities.tarot_status(deck, TEST_USER, now=NOON)
        assert (await _draw(deck)).card_ids == first


# ---------------------------------------------------------------------------
# The pick and the delivery
# ---------------------------------------------------------------------------

class TestPick:
    async def test_one_pick_per_day_per_account(self, deck, deliveries):
        _, marks, _ = deliveries
        out = await activities.tarot_pick(deck, TEST_USER, 0, now=NOON)
        assert out["card"]["character_name"] == "Клавдия"
        for pos in (0, 3):
            with pytest.raises(activities.ActivityError) as exc:
                await activities.tarot_pick(deck, TEST_USER, pos, now=NOON + timedelta(hours=1))
            assert exc.value.status_code == 409
        # per account, not per character
        with pytest.raises(activities.ActivityError):
            await activities.tarot_pick(deck, _user(current_character_id=101), 1, now=NOON)
        assert marks.await_count == 1
        st = await activities.tarot_status(deck, TEST_USER, now=NOON)
        assert st["can_pick"] is False and "Возвращайтесь завтра" in st["reason"]
        assert st["picked"]["card_id"] == out["card"]["card_id"]

    async def test_all_four_kinds_with_stable_keys(self, deck, deliveries):
        item, marks, coins = deliveries
        reward_set = [("item", 7, 2), ("active_xp", None, 40), ("marks", None, 15), ("donate_coins", None, 3)]
        await _only_six(deck, [0, 1, 2, 3, 4, 5], rewards=reward_set)
        out = await activities.tarot_pick(deck, TEST_USER, 4, now=NOON)
        kinds = [r["kind"] for r in out["card"]["rewards"]]
        assert kinds == ["item", "active_xp", "marks", "donate_coins"]
        assert out["card"]["rewards"][0]["item_name"] == "Зелье здоровья"
        base = "activity_tarot:u:1:d:2026-12-24"
        item.assert_awaited_once_with(100, 7, 2, operation_key=f"{base}:r:0:item")
        marks.assert_awaited_once_with(100, xp=0, gold=15, idempotency_key=f"{base}:r:2:marks")
        coins.assert_awaited_once_with(1, 3, f"{base}:r:3:donate_coins", reason="tarot_reward")
        assert await _active_xp(deck) == 40
        row = await _draw(deck)
        assert row.status == "granted" and row.xp_done is True

    async def test_failure_then_retry_grants_each_part_once(self, deck, deliveries):
        item, marks, coins = deliveries
        reward_set = [("active_xp", None, 25), ("item", 7, 1), ("donate_coins", None, 5)]
        await _only_six(deck, [0, 1, 2, 3, 4, 5], rewards=reward_set)
        coins.side_effect = RuntimeError("user-service down")
        with pytest.raises(activities.ActivityError) as exc:
            await activities.tarot_pick(deck, TEST_USER, 1, now=NOON)
        assert exc.value.status_code == 502
        row = await _draw(deck)
        assert row.status == "pending" and "user-service down" in row.last_error
        assert await _active_xp(deck) == 0  # XP goes last, only after the HTTP parts succeeded
        st = await activities.tarot_status(deck, TEST_USER, now=NOON)
        assert st["can_pick"] is True and st["picked"]["pending"] is True

        coins.side_effect = None
        out = await activities.tarot_pick(deck, TEST_USER, 5, now=NOON)  # another position: same card
        assert out["retried"] is True and out["card"]["position"] == 1
        assert [c.kwargs["operation_key"] for c in item.await_args_list] == [
            "activity_tarot:u:1:d:2026-12-24:r:1:item"] * 2
        assert [c.args[2] for c in coins.await_args_list] == [
            "activity_tarot:u:1:d:2026-12-24:r:2:donate_coins"] * 2
        assert await _active_xp(deck) == 25
        # a further retry of a granted draw is refused, XP is not added again
        with pytest.raises(activities.ActivityError):
            await activities.tarot_pick(deck, TEST_USER, 1, now=NOON)
        assert await _active_xp(deck) == 25

    async def test_active_xp_not_added_twice_when_redelivered(self, deck, deliveries):
        await _only_six(deck, [0, 1, 2, 3, 4, 5], rewards=[("active_xp", None, 10)])
        await activities.tarot_pick(deck, TEST_USER, 0, now=NOON)
        row = await _draw(deck)
        row.status = "pending"  # simulate a crash after the XP commit but before the response
        await deck.commit()
        assert await activities._deliver_tarot(deck, row) is True
        assert await _active_xp(deck) == 10

    async def test_active_xp_never_touches_level_experience(self, deck, deliveries):
        """Active XP is a separate pool: the level is driven by passive XP, which the Tarot never changes."""
        _, marks, _ = deliveries
        await deck.execute(text("UPDATE character_attributes SET passive_experience = 427 WHERE character_id = 100"))
        await deck.commit()
        await _only_six(deck, [0, 1, 2, 3, 4, 5], rewards=[("active_xp", None, 50), ("marks", None, 5)])
        await activities.tarot_pick(deck, TEST_USER, 2, now=NOON)
        assert await _active_xp(deck) == 50
        passive = (await deck.execute(text(
            "SELECT passive_experience FROM character_attributes WHERE character_id = 100"))).scalar()
        assert passive == 427
        # the marks go through the economy route with zero XP, so no passive XP sneaks in there either
        assert marks.await_args_list[-1].kwargs["xp"] == 0

    async def test_reward_is_a_snapshot_at_pick_time(self, deck, deliveries):
        _, marks, coins = deliveries
        await _only_six(deck, [0, 1, 2, 3, 4, 5], rewards=[("marks", None, 7)])
        coins.side_effect = None
        marks.side_effect = RuntimeError("down")
        with pytest.raises(activities.ActivityError):
            await activities.tarot_pick(deck, TEST_USER, 0, now=NOON)
        card_id = (await _draw(deck)).picked_card_id
        await _set_rewards(deck, card_id, [("marks", None, 999)])  # admin edits the card meanwhile
        marks.side_effect = None
        out = await activities.tarot_pick(deck, TEST_USER, 0, now=NOON)
        assert out["card"]["rewards"][0]["amount"] == 7
        assert marks.await_args_list[-1].kwargs["gold"] == 7

    async def test_lost_race_on_the_pick(self, deck, deliveries, monkeypatch):
        """Two tabs pick different cards at once: one card is granted, the other request gets it too."""
        _, marks, _ = deliveries
        await activities.tarot_status(deck, TEST_USER, now=NOON)
        row = await _draw(deck)
        # the other tab won: the row is already picked at position 3
        hand = [int(x) for x in row.card_ids.split(",")]
        await deck.execute(text(
            "UPDATE act_tarot_draws SET status='pending', picked_position=3, picked_card_id=:c, "
            "character_id=100, rewards_json=:r WHERE id=:id"),
            {"c": hand[3], "r": json.dumps([{"kind": "marks", "item_id": None, "amount": 4}]), "id": row.id})
        await deck.commit()
        deck.expire_all()
        real = activities._ensure_draw

        async def stale(db, user_id, day):
            r = await real(db, user_id, day)
            set_committed_value(r, "status", "drawn")  # this request still saw the row unpicked
            return r

        monkeypatch.setattr(activities, "_ensure_draw", stale)
        out = await activities.tarot_pick(deck, TEST_USER, 0, now=NOON)
        assert out["card"]["position"] == 3 and out["retried"] is True
        assert marks.await_count == 1 and marks.await_args.kwargs["gold"] == 4

    async def test_yesterdays_pending_draw_is_retried(self, deck, deliveries):
        _, marks, _ = deliveries
        marks.side_effect = RuntimeError("down")
        with pytest.raises(activities.ActivityError):
            await activities.tarot_pick(deck, TEST_USER, 0, now=NOON)
        marks.side_effect = None
        await activities.tarot_pick(deck, TEST_USER, 0, now=NOON + timedelta(days=1))
        assert {r.status for r in (await deck.execute(select(ActTarotDraw))).scalars().all()} == {"granted"}

    async def test_pick_via_http(self, client, deck, deliveries):
        resp = await client.post("/battle-pass/activities/tarot/pick", json={"position": 5})
        assert resp.status_code == 200 and resp.json()["card"]["position"] == 5
        assert (await client.post("/battle-pass/activities/tarot/pick", json={"position": 1})).status_code == 409


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

def _card_body(**kw):
    body = {"name": "Шут", "weight": 3, "image_url": IMG.format(0),
            "rewards": [{"kind": "item", "item_id": 7, "amount": 2}, {"kind": "active_xp", "amount": 50},
                        {"kind": "marks", "amount": 10}, {"kind": "donate_coins", "amount": 1}]}
    body.update(kw)
    return body


class TestTarotAdmin:
    async def test_list(self, admin_client, deck):
        data = (await admin_client.get("/battle-pass/admin/activities/tarot")).json()
        assert len(data["cards"]) == 22 and data["eligible_count"] == 22 and data["hand_size"] == 6
        assert data["cards"][21]["numeral"] == "XXI" and data["cards"][21]["name"] == "Мир"

    async def test_update_card(self, admin_client, deck):
        resp = await admin_client.put("/battle-pass/admin/activities/tarot/cards/0", json=_card_body(name="Странник"))
        assert resp.status_code == 200
        card = resp.json()
        assert card["name"] == "Странник" and card["weight"] == 3
        assert [r["kind"] for r in card["rewards"]] == ["item", "active_xp", "marks", "donate_coins"]
        assert card["rewards"][0]["item_name"] == "Зелье здоровья"
        resp = await admin_client.put("/battle-pass/admin/activities/tarot/cards/0",
                                      json=_card_body(rewards=[], weight=0, image_url=None))
        assert resp.json()["rewards"] == [] and resp.json()["image_url"] is None
        data = (await admin_client.get("/battle-pass/admin/activities/tarot")).json()
        assert data["eligible_count"] == 21

    async def test_unknown_card_and_item(self, admin_client, deck):
        assert (await admin_client.put("/battle-pass/admin/activities/tarot/cards/22",
                                       json=_card_body())).status_code == 404
        body = _card_body(rewards=[{"kind": "item", "item_id": 999, "amount": 1}])
        assert (await admin_client.put("/battle-pass/admin/activities/tarot/cards/1", json=body)).status_code == 400

    @pytest.mark.parametrize("override", [
        {"name": ""}, {"name": "x" * 65}, {"weight": -1}, {"weight": 1_000_001},
        {"image_url": "https://evil.example/x.webp"}, {"image_url": "javascript:alert(1)"},
        {"rewards": [{"kind": "coins", "amount": 1}]},
        {"rewards": [{"kind": "item", "amount": 1}]},
        {"rewards": [{"kind": "item", "item_id": 7, "amount": 100}]},
        {"rewards": [{"kind": "marks", "amount": 0}]},
        {"rewards": [{"kind": "donate_coins", "amount": 10_001}]},
        {"rewards": [{"kind": "active_xp", "amount": 100_001}]},
        {"rewards": [{"kind": "marks", "amount": 1}] * 11},
    ])
    async def test_validation(self, admin_client, deck, override):
        resp = await admin_client.put("/battle-pass/admin/activities/tarot/cards/1", json=_card_body(**override))
        assert resp.status_code == 422

    async def test_back_image(self, admin_client, deck):
        url = "https://s3.example/bucket/tarot_images/back2.webp"
        resp = await admin_client.put("/battle-pass/admin/activities/tarot/back", json={"image_url": url})
        assert resp.status_code == 200 and resp.json()["back_image_url"] == url
        bad = await admin_client.put("/battle-pass/admin/activities/tarot/back", json={"image_url": "https://x/y.png"})
        assert bad.status_code == 422
