"""FEAT-226: per-character daily cap on guild-order payouts (``guild_marks_daily_cap``, counter
``econ_guild_xp_days.marks``, UTC day = from 03:00 MSK).

Reuses the guild world of ``test_econ_guild_api`` (WOOD pays 12 marks a piece at guild NPC 60; ALPHA user 7, GAMMA
user 9, both @100). Its ``world`` fixture sets the cap to 0 (no limit); every test here sets the cap it needs.
"""

from datetime import datetime, timedelta

import econ_guild
import econ_sim
import economy_guild_crud as guild_crud
from tests.test_econ_guild_api import (  # noqa: F401  (fixtures)
    ALPHA, GAMMA, WOOD, _as_user, _inv, _ops, _q, _rows, _wallet, client, factory, give, post, set_params, view,
    world,
)

PRICE = 12          # WOOD: floor(10 x 1 x 1.2)


def _marks_day(f, cid=ALPHA):
    return int(_q(f, "SELECT COALESCE(SUM(marks), 0) FROM econ_guild_xp_days WHERE character_id = :c", c=cid))


def _bag(f, cid=ALPHA):
    return sum(q for _id, q in _inv(f, WOOD, cid))


# --------------------------------------------------------------------------------------------- pure functions

def test_default_cap_is_40_and_missing_key_falls_back_to_it():
    assert econ_sim.SimParams().guild_marks_daily_cap == 40
    assert econ_sim.SimParams.from_mapping({}).guild_marks_daily_cap == 40


def test_marks_left_and_pieces_by_cap():
    assert econ_guild.marks_left(0, 500) is None                     # 0 = no limit
    assert econ_guild.marks_left(40, 0) == 40
    assert econ_guild.marks_left(40, 36) == 4
    assert econ_guild.marks_left(40, 99) == 0
    assert econ_guild.pieces_by_cap(12, None) is None
    assert econ_guild.pieces_by_cap(12, 40) == 3
    assert econ_guild.pieces_by_cap(12, 11) == 0
    assert econ_guild.pieces_by_cap(0, 40) == 0


def test_accept_is_bounded_by_the_cap_and_reports_it():
    acc = econ_guild.accept(10, 100, 1, 12, 10_000, 0, False, cap_left=40)
    assert (acc.accepted, acc.total, acc.limited_by) == (3, 36, econ_guild.LIMIT_DAILY_CAP)
    no_cap = econ_guild.accept(10, 100, 1, 12, 10_000, 0, False)
    assert (no_cap.accepted, no_cap.total, no_cap.limited_by) == (10, 120, None)
    # money binds before the cap -> still «money»
    poor = econ_guild.accept(10, 100, 1, 12, 24, 0, False, cap_left=40)
    assert (poor.accepted, poor.limited_by) == (2, econ_guild.LIMIT_MONEY)
    assert econ_guild.max_accept(10, 100, 1, 12, 10_000, 0, False, 40) == 3
    assert econ_guild.max_accept(10, 100, 1, 12, 10_000, 0, False, None) == 10


# --------------------------------------------------------------------------------------------- API

def test_under_the_cap_pays_in_full_and_counts(client, world):
    set_params(world, guild_marks_daily_cap=40)
    give(world, ALPHA, WOOD, 10)
    r = post(client, quantity=2)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["quantity"], body["total"], body["partial"]) == (2, 24, False)
    assert _marks_day(world) == 24 and _wallet(world) == 24
    payout = body["view"]["payout"]
    assert payout == {"daily_cap": 40, "used_today": 24, "left_today": 16}
    offer = next(o for o in body["view"]["offers"] if o["item_id"] == WOOD)
    assert offer["max_accept"] == 1                                   # 16 // 12


def test_crossing_the_cap_accepts_only_paid_pieces(client, world):
    set_params(world, guild_marks_daily_cap=40)
    give(world, ALPHA, WOOD, 10)
    r = post(client, quantity=5)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["quantity"], body["requested"], body["total"], body["partial"]) == (3, 5, 36, True)
    assert body["message"].startswith("Принято 3 из 5 шт. — дневной лимит выплат гильдии (40 марок) исчерпан "
                                      "до 03:00 МСК, остальное осталось у вас. Получено 36 марок")
    assert _bag(world) == 7 and _wallet(world) == 36 and _marks_day(world) == 36
    meta_rows = _ops(world)
    assert len(meta_rows) == 1


def test_at_the_cap_refuses_and_leaves_the_bag(client, world):
    set_params(world, guild_marks_daily_cap=36)
    give(world, ALPHA, WOOD, 10)
    assert post(client, quantity=3).json()["total"] == 36
    r = post(client, quantity=1)
    assert r.status_code == 409
    assert r.json()["detail"] == ("Гильдия сегодня больше не платит вам: дневной лимит 36 марок исчерпан. "
                                  "Новые сутки — в 03:00 МСК.")
    assert _bag(world) == 7 and _wallet(world) == 36 and len(_ops(world)) == 1
    assert view(client).json()["payout"] == {"daily_cap": 36, "used_today": 36, "left_today": 0}


def test_remainder_below_one_piece_refuses_with_the_amount(client, world):
    set_params(world, guild_marks_daily_cap=40)
    give(world, ALPHA, WOOD, 10)
    post(client, quantity=3)                                          # 36, 4 left
    r = post(client, quantity=1)
    assert r.status_code == 409
    assert r.json()["detail"] == ("Гильдия сегодня может заплатить вам ещё только 4 марки — этого не хватит даже "
                                  "на 1 шт. (цена 12 марок). Новые сутки — в 03:00 МСК.")
    assert _bag(world) == 7 and _marks_day(world) == 36


def test_new_game_day_at_03_msk_resets_the_cap(client, world, monkeypatch):
    set_params(world, guild_marks_daily_cap=24)
    give(world, ALPHA, WOOD, 10)
    late = datetime(2026, 11, 1, 23, 50)                              # 02:50 MSK
    monkeypatch.setattr(guild_crud, "now_utc", lambda: late)
    assert post(client, quantity=5).json()["quantity"] == 2
    assert post(client, quantity=1).status_code == 409
    monkeypatch.setattr(guild_crud, "now_utc", lambda: late + timedelta(minutes=20))   # 03:10 MSK, next day
    r = post(client, quantity=5).json()
    assert (r["quantity"], r["total"]) == (2, 24)
    assert _rows(world, "SELECT day, marks FROM econ_guild_xp_days WHERE character_id = :c ORDER BY day",
                 c=ALPHA) == [("2026-11-01", 24), ("2026-11-02", 24)]
    assert _wallet(world) == 48


def test_setting_change_applies_immediately(client, world):
    set_params(world, guild_marks_daily_cap=12)
    give(world, ALPHA, WOOD, 20)
    assert post(client, quantity=5).json()["quantity"] == 1
    assert post(client, quantity=1).status_code == 409
    set_params(world, guild_marks_daily_cap=60)                        # raised: 48 more today
    assert post(client, quantity=10).json()["quantity"] == 4
    set_params(world, guild_marks_daily_cap=0)                         # 0 = no limit
    r = post(client, quantity=5).json()
    assert (r["quantity"], r["partial"]) == (5, False)
    assert r["view"]["payout"] == {"daily_cap": 0, "used_today": 120, "left_today": None}
    assert _marks_day(world) == 120


def test_cap_is_per_character(client, world):
    set_params(world, guild_marks_daily_cap=24)
    give(world, ALPHA, WOOD, 5)
    give(world, GAMMA, WOOD, 5)
    assert post(client, quantity=5).json()["quantity"] == 2
    _as_user(9)
    r = post(client, character_id=GAMMA, quantity=5)
    assert r.status_code == 200, r.text
    assert r.json()["quantity"] == 2
    assert (_marks_day(world, ALPHA), _marks_day(world, GAMMA)) == (24, 24)


def test_view_shows_full_allowance_before_any_delivery(client, world):
    set_params(world, guild_marks_daily_cap=40)
    give(world, ALPHA, WOOD, 10)
    data = view(client).json()
    assert data["payout"] == {"daily_cap": 40, "used_today": 0, "left_today": 40}
    assert next(o for o in data["offers"] if o["item_id"] == WOOD)["max_accept"] == 3


def test_ledger_metadata_records_the_cap(client, world):
    set_params(world, guild_marks_daily_cap=40)
    give(world, ALPHA, WOOD, 5)
    post(client, quantity=1)
    post(client, quantity=1)
    import json
    raw = _ops(world)[-1][5]
    meta = json.loads(raw) if isinstance(raw, str) else raw
    assert (meta["marks_daily_cap"], meta["marks_used_before"]) == (40, 12)
