"""FEAT-249 task #7 — the source-1 post hook (`main._record_seen_lead`): a player post calls it once, inline, after
the post's commits; the post still answers when the hook raises or hangs (capped at LEAD_HOOK_TIMEOUT_S); NPC
posts and AI replies never create leads.

Runs on the FEAT-237 post fixture (`test_post_quest_objectives`); the real hook is enabled with
`@pytest.mark.real_quest_leads` (the conftest turns it off by default — it opens its own MySQL session).
"""

import asyncio
import inspect
import os
import sys
import time
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import npc_ai  # noqa: E402
import quest_leads  # noqa: E402
from test_post_quest_objectives import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, _create_post, db, event_loop,
)
from test_post_quest_objectives import TestMoveAndPost as _MovePost  # noqa: E402  (a helper, not collected here)

pytestmark = pytest.mark.real_quest_leads


class TestPostHook:

    async def test_a_post_records_what_the_character_sees(self, db):
        seen = AsyncMock(return_value=[1])
        with patch.object(quest_leads, "record_seen", seen):
            result, _bg = await _create_post(db)
        assert result.id
        seen.assert_awaited_once_with(CHAR, LOC_A)

    async def test_post_survives_a_failing_hook(self, db):
        with patch.object(quest_leads, "record_seen", AsyncMock(side_effect=RuntimeError("db down"))):
            result, _bg = await _create_post(db)
        assert result.id and result.character_id == CHAR

    async def test_post_is_not_held_by_a_slow_hook(self, db, monkeypatch):
        async def _hang(*_a):
            await asyncio.sleep(30)

        monkeypatch.setattr(quest_leads, "LEAD_HOOK_TIMEOUT_S", 0.2)
        with patch.object(quest_leads, "record_seen", _hang):
            started = time.monotonic()
            result, _bg = await _create_post(db)
        assert result.id
        assert time.monotonic() - started < 5

    async def test_move_and_post_records_too(self, db):
        """The location page writes every post (in place or with a move) through `move_and_post`."""
        seen = AsyncMock(return_value=[])
        with patch.object(quest_leads, "record_seen", seen):
            result, _bg = await _MovePost()._move(db, [])
        assert result.id
        seen.assert_awaited_once_with(CHAR, LOC_B)

    async def test_move_and_post_survives_a_failing_hook(self, db):
        with patch.object(quest_leads, "record_seen", AsyncMock(side_effect=RuntimeError("db down"))):
            result, _bg = await _MovePost()._move(db, [])
        assert result.id

    def test_designed_cap(self):
        assert quest_leads.LEAD_HOOK_TIMEOUT_S == 1.5

    def test_hook_is_not_a_background_task(self):
        """Inline (the frontend refetches the markers right after the post response)."""
        for route in (main.create_new_post, main.move_and_post):
            src = inspect.getsource(route)
            assert "await _record_seen_lead(" in src
            assert "add_task(_record_seen_lead" not in src

    def test_npc_posts_and_ai_replies_create_no_leads(self):
        assert "_record_seen_lead" not in inspect.getsource(main.create_post_as_npc)
        assert "record_seen" not in inspect.getsource(crud.create_post)
        # FEAT-249 stage 2: an AI reply writes only the rumour lead (`heard`), never a «seen» / «knows» one
        src = inspect.getsource(npc_ai)
        assert "record_seen" not in src and "record_hints" not in src and "record_notified" not in src
        assert [m for m in __import__("re").findall(r"quest_leads\.(\w+)\(", src)] == ["record_rumour"]
