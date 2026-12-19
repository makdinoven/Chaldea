"""FEAT-250 task #7 — the pure parts of the movement feed: the sentence (`movement_text`), the genitive heuristic
(`location_cases`, real pymorphy3 from requirements.txt) and the favourites arrival notices (`movement_notify`:
texts, plurals, batching windows, own characters, announced / appear arrivals)."""

import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import location_cases  # noqa: E402
import movement_notify as mn  # noqa: E402
import movement_text as mt  # noqa: E402
from movement_feed import Arrival  # noqa: E402


def _text(parts):
    return mt.plain_text(parts)


def _row_for_variant(pool, wanted: int) -> int:
    """A row id whose crc32 variant is `wanted`."""
    for row_id in range(1, 10_000):
        if mt.variant_index(row_id, len(pool)) == wanted:
            return row_id
    raise AssertionError("no row id for the variant")


# ═══════════════════════════════════════════════════════════════════════════════ movement_text

class TestPools:

    @pytest.mark.parametrize("pool", [mt.WALK_ARRIVE, mt.WALK_LEAVE, mt.EXOTIC_ARRIVE, mt.EXOTIC_LEAVE])
    def test_every_pool_has_3_or_more_gendered_variants(self, pool):
        assert len(pool) >= 3
        for variant in pool:
            assert set(variant) == {mt.SEX_MALE, mt.SEX_FEMALE, mt.NEUTRAL}
            assert all("{name}" in v for v in variant.values())

    @pytest.mark.parametrize("pool", [mt.WALK_ARRIVE, mt.WALK_LEAVE])
    def test_walk_pools_use_only_the_two_directions(self, pool):
        phrase = "со стороны {loc}" if pool is mt.WALK_ARRIVE else "в сторону {loc}"
        for variant in pool:
            for template in variant.values():
                assert phrase in template.lower()

    def test_exotic_pools_have_no_location(self):
        for pool in (mt.EXOTIC_ARRIVE, mt.EXOTIC_LEAVE):
            assert all("{loc}" not in t for v in pool for t in v.values())


class TestRender:

    def test_male_arrival_first_variant(self):
        row = _row_for_variant(mt.WALK_ARRIVE, 0)
        parts = mt.render_parts(row, "arrive", "walk", "Шрам", "male", "Холм Эха", "Холма Эха")
        assert parts == [{"type": "character", "text": "Шрам"}, {"type": "text", "text": " пришёл со стороны "},
                         {"type": "location", "text": "Холма Эха"}]

    def test_female_and_neutral_forms(self):
        row = _row_for_variant(mt.WALK_LEAVE, 0)
        assert _text(mt.render_parts(row, "leave", "walk", "Ада", "female", "Порт", "Порта")) == \
            "Ада ушла в сторону Порта"
        assert _text(mt.render_parts(row, "leave", "walk", "Оно", "genderless", "Порт", "Порта")) == \
            "Оно уходит в сторону Порта"
        assert _text(mt.render_parts(row, "leave", "walk", "Оно", None, "Порт", "Порта")) == \
            "Оно уходит в сторону Порта"

    def test_variant_is_deterministic_per_row(self):
        a = mt.render_parts(42, "arrive", "walk", "Шрам", "male", "Порт", "Порта")
        b = mt.render_parts(42, "arrive", "walk", "Шрам", "male", "Порт", "Порта")
        assert a == b

    def test_rows_spread_over_variants(self):
        seen = {_text(mt.render_parts(i, "arrive", "walk", "Шрам", "male", "Порт", "Порта")) for i in range(1, 60)}
        assert len(seen) == len(mt.WALK_ARRIVE)

    def test_admin_genitive_wins_over_auto(self):
        with patch.object(location_cases, "genitive", return_value="АВТО") as auto:
            parts = mt.location_slot("Холм Эха", "  Холма Эха  ")
        assert parts == [{"type": "location", "text": "Холма Эха"}]
        auto.assert_not_called()

    def test_auto_genitive_when_no_admin_value(self):
        with patch.object(location_cases, "genitive", return_value="Холма Эха"):
            assert mt.location_slot("Холм Эха", None) == [{"type": "location", "text": "Холма Эха"}]
            assert mt.location_slot("Холм Эха", "   ") == [{"type": "location", "text": "Холма Эха"}]

    def test_case_free_slot_when_unsure(self):
        with patch.object(location_cases, "genitive", return_value=None):
            row = _row_for_variant(mt.WALK_ARRIVE, 0)
            parts = mt.render_parts(row, "arrive", "walk", "Шрам", "male", "Хопфенау", None)
        assert parts == [{"type": "character", "text": "Шрам"},
                         {"type": "text", "text": " пришёл со стороны локации «"},
                         {"type": "location", "text": "Хопфенау"}, {"type": "text", "text": "»"}]

    def test_walk_without_other_location_is_exotic(self):
        row = _row_for_variant(mt.EXOTIC_ARRIVE, 0)
        assert _text(mt.render_parts(row, "arrive", "walk", "Шрам", "male", None, None)) == "Шрам появился"

    @pytest.mark.parametrize("kind", ["teleport", "jail", "flee", "eject", "ashore", "appear", "weird", None])
    def test_exotic_kinds_have_no_direction(self, kind):
        row = _row_for_variant(mt.EXOTIC_LEAVE, 0)
        parts = mt.render_parts(row, "leave", kind, "Ада", "female", "Порт", "Порта")
        assert _text(parts) == "Ада исчезла"
        assert all(p["type"] != "location" for p in parts)

    def test_unknown_kind_normalises_to_appear(self):
        assert mt.normalize_kind("'; DROP TABLE x; --") == "appear"
        assert mt.normalize_kind("walk") == "walk"

    def test_blank_name_falls_back(self):
        row = _row_for_variant(mt.EXOTIC_ARRIVE, 0)
        assert _text(mt.render_parts(row, "arrive", "teleport", "  ", "male")) == "Кто-то появился"

    def test_html_in_name_stays_plain_text(self):
        parts = mt.render_parts(1, "arrive", "teleport", "<script>x</script>", "male")
        assert {"type": "character", "text": "<script>x</script>"} in parts  # rendered as React text, never HTML


# ═══════════════════════════════════════════════════════════════════════════════ location_cases (real pymorphy3)

class TestGenitive:

    @pytest.mark.parametrize("name, expected", [
        ("Холм Эха", "Холма Эха"),
        ("Порт", "Порта"),
        ("Порт Эйдора", "Порта Эйдора"),          # «ПОРТ» as an abbreviation must not win
        ("Старый тракт", "Старого тракта"),
        ("Дом у реки", "Дома у реки"),
        ("Старая мельница", "Старой мельницы"),
        ("Северные врата", "Северных врат"),
        ("Приёмная Гильдии Магов", "Приёмной Гильдии Магов"),   # substantivised adjective head
        ("Тёмный лес", "Тёмного леса"),
        ("Рвы Кейли", "Рвов Кейли"),
    ])
    def test_known_names(self, name, expected):
        assert location_cases.genitive(name) == expected

    @pytest.mark.parametrize("name", [
        "Хопфенау", "Сенкчури",                   # invented, not in the dictionary
        "Архив и библиотека Гильдии",              # a conjunction in the tail
        'Таверна "Кабан"', "Таверна «Кабан»",      # quotes
        "Эхо-Плаза", "Крепость Трон-де-Фэр",       # hyphens
        "Пост 7", "Tavern",                        # digits / Latin
        "", None, "   ",
        "'; DROP TABLE Locations; --",
    ])
    def test_unsure_names_answer_none(self, name):
        assert location_cases.genitive(name) is None

    def test_capitalisation_is_kept(self):
        assert location_cases.genitive("Старая Дорога") == "Старой Дороги"

    def test_missing_pymorphy_is_tolerated(self, monkeypatch):
        monkeypatch.setattr(location_cases, "_morph", None)
        monkeypatch.setattr(location_cases, "_morph_failed", True)
        location_cases._genitive_cached.cache_clear()
        try:
            assert location_cases.genitive("Холм Эха") is None
        finally:
            location_cases._genitive_cached.cache_clear()


# ═══════════════════════════════════════════════════════════════════════════════ movement_notify

A = mn.Arriver(1, 10, "Шрам", "male")
B = mn.Arriver(2, 20, "Ада", "female")
C = mn.Arriver(3, 30, "Оно", "genderless")
D = mn.Arriver(4, 40, "Тень", "male")


class TestTexts:

    @pytest.mark.parametrize("n, expected", [(1, "1 персонаж"), (2, "2 персонажа"), (4, "4 персонажа"),
                                             (5, "5 персонажей"), (11, "11 персонажей"), (12, "12 персонажей"),
                                             (21, "21 персонаж"), (22, "22 персонажа"), (111, "111 персонажей")])
    def test_plurals(self, n, expected):
        assert mn.plural_characters(n) == expected

    def test_single_arrivals_by_gender(self):
        assert mn.message_for("Порт", [A]) == "На локацию «Порт» прибыл Шрам"
        assert mn.message_for("Порт", [B]) == "На локацию «Порт» прибыла Ада"
        assert mn.message_for("Порт", [C]) == "На локацию «Порт» прибыл персонаж Оно"

    def test_many_arrivals(self):
        assert mn.message_for("Порт", [A, B, C]) == "На локацию «Порт» прибыли 3 персонажа"

    def test_nobody(self):
        assert mn.message_for("Порт", []) is None


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _notifier():
    sent, timers, clock = [], [], _Clock()
    n = mn.ArrivalNotifier(sender=lambda uid, msg: sent.append((uid, msg)),
                           scheduler=lambda delay, cb: timers.append((delay, cb)), clock=clock, window=60.0)
    return n, sent, timers, clock


class TestBatching:

    def test_first_arrival_is_sent_at_once_and_opens_a_window(self):
        n, sent, timers, _ = _notifier()
        assert n.add(7, "Порт", [99], [A]) == 1
        assert sent == [(99, "На локацию «Порт» прибыл Шрам")]
        assert len(timers) == 1 and timers[0][0] == 60.0

    def test_arrivals_inside_the_window_are_merged(self):
        n, sent, timers, clock = _notifier()
        n.add(7, "Порт", [99], [A])
        clock.now = 10
        assert n.add(7, "Порт", [99], [B]) == 0
        n.add(7, "Порт", [99], [C, D])
        assert len(sent) == 1
        clock.now = 60
        timers[0][1]()                                   # the window closes
        assert sent[1] == (99, "На локацию «Порт» прибыли 3 персонажа")
        assert len(timers) == 2                          # the burst goes on: the next window opens

    def test_an_empty_window_ends_the_burst(self):
        n, sent, timers, clock = _notifier()
        n.add(7, "Порт", [99], [A])
        clock.now = 60
        timers[0][1]()
        assert len(sent) == 1 and len(timers) == 1 and 7 not in n.windows
        clock.now = 61
        assert n.add(7, "Порт", [99], [B]) == 1          # quiet again → at once

    def test_windows_are_per_location(self):
        n, sent, _, _ = _notifier()
        n.add(7, "Порт", [99], [A])
        n.add(8, "Холм", [99], [B])
        assert len(sent) == 2

    def test_same_character_twice_counts_once(self):
        n, sent, timers, clock = _notifier()
        n.add(7, "Порт", [99], [A])
        n.add(7, "Порт", [99], [B])
        n.add(7, "Порт", [99], [B])
        clock.now = 60
        timers[0][1]()
        assert sent[1] == (99, "На локацию «Порт» прибыла Ада")

    def test_own_characters_are_not_reported(self):
        n, sent, timers, clock = _notifier()
        n.add(7, "Порт", [10, 99], [A])                  # user 10 owns A
        assert sent == [(99, "На локацию «Порт» прибыл Шрам")]
        n.add(7, "Порт", [10, 99], [B])
        clock.now = 60
        timers[0][1]()
        assert (10, "На локацию «Порт» прибыла Ада") in sent and (99, "На локацию «Порт» прибыла Ада") in sent

    def test_a_stale_timer_does_not_close_a_newer_window(self):
        n, sent, timers, clock = _notifier()
        n.add(7, "Порт", [99], [A])
        clock.now = 61                                   # expired, the timer has not fired yet
        n.add(7, "Порт", [99], [B])                      # sent at once, new window
        timers[0][1]()                                   # the old timer fires late
        assert 7 in n.windows                            # the new window survives
        assert len(sent) == 2

    def test_expired_window_pending_is_not_lost(self):
        n, sent, timers, clock = _notifier()
        n.add(7, "Порт", [99], [A])
        clock.now = 30
        n.add(7, "Порт", [99], [B])                      # queued
        clock.now = 61                                   # the timer is late
        n.add(7, "Порт", [99], [C])
        assert sent[-1] == (99, "На локацию «Порт» прибыли 2 персонажа")

    def test_a_failing_sender_never_raises(self):
        def boom(uid, msg):
            raise RuntimeError("rabbit down")
        n = mn.ArrivalNotifier(sender=boom, scheduler=lambda d, cb: None, clock=_Clock())
        assert n.add(7, "Порт", [99], [A]) == 0

    def test_no_scheduler_means_no_window(self):
        def no_loop(delay, cb):
            raise RuntimeError("no running event loop")
        sent = []
        n = mn.ArrivalNotifier(sender=lambda u, m: sent.append(m), scheduler=no_loop, clock=_Clock())
        n.add(7, "Порт", [99], [A])
        n.add(7, "Порт", [99], [B])
        assert len(sent) == 2


class TestNotifiable:

    def test_appear_and_announced_are_skipped(self):
        arrivals = [Arrival(1, 1, "walk", False), Arrival(1, 2, "walk", True), Arrival(1, 3, "appear", False),
                    Arrival(1, 4, "teleport", False), Arrival(1, 5, "jail", False), Arrival(1, 6, "ashore", False)]
        assert [a.character_id for a in mn.notifiable(arrivals)] == [1, 4, 5, 6]
