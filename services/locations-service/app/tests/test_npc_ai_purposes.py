"""FEAT-246 Q2 — «цель обращения» on both create paths and the feed marks.

On a real aiosqlite session (tests/npc_ai_helpers.py); only character-service / movement HTTP is patched.

* ``POST /locations/posts/`` and ``POST /locations/{dest}/move_and_post``: ``npc_purposes`` stored in
  ``post_npc_purposes`` with the post, returned as ``npc_purposes`` marks; unknown key → 422 (schema, Russian message),
  duplicate NPC → 400, NPC not among the ``npc_dialogue`` targets (or no such gate) → 400 and NO post; a purpose the
  NPC does not offer right now is accepted (advisory); max 10 / npc_id ≥ 1; the edit request has no such field;
  ``npc_ai.handle_post`` scheduled LAST with the right arguments only for a post with an ``npc_dialogue`` gate.
* feed: ``npc_purpose_marks_for_posts`` (with ``npc_name``) and ``ai_reply_marks_for_posts`` (only ``done`` rows,
  offered quest title, buttons snapshot, no cost / token fields) — one query per mark type, best effort on errors;
  both feed builders (location ``client/details`` and homepage latest posts) carry them.
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import npc_ai  # noqa: E402
import schemas  # noqa: E402
from auth_http import get_current_user_via_http  # noqa: E402
from database import get_db  # noqa: E402
from npc_ai_helpers import (  # noqa: E402
    BANDIT, CHAR, LOC_A, LOC_B, MINOR, NPC, NPC_FAR, NPC_OFF, USER, add_post, build_db, execute, rows, scalar,
    session_factory,
)

TEXT = "ж" * 1500
DIALOGUE = [{"action_type": "npc_dialogue", "targets": [NPC, BANDIT]}]


@pytest.fixture()
def F(tmp_path):
    return session_factory(build_db(tmp_path / "purposes.db"))


async def _create(F, purposes=None, gates=DIALOGUE, content=TEXT, authorization="Bearer tok"):
    body = {"character_id": CHAR, "location_id": LOC_A, "content": content, "gates": gates,
            "npc_purposes": purposes or []}
    bg = BackgroundTasks()
    user = SimpleNamespace(id=USER, role="user")
    async with F() as s:
        with patch("main.check_not_locked_for_post", new_callable=AsyncMock), \
             patch("main.check_not_in_battle", new_callable=AsyncMock), \
             patch("main.check_not_gathering", new_callable=AsyncMock):
            result = await main.create_new_post(schemas.PostCreate(**body), bg, session=s, current_user=user,
                                                authorization=authorization)
    return result, bg


async def _move(F, purposes=None, gates=None, dest=LOC_B):
    bg = BackgroundTasks()
    user = SimpleNamespace(id=USER, role="user")
    profile = MagicMock(status_code=200)
    profile.json.return_value = {"current_location_id": LOC_A, "travel_cooldown_until": None}
    ok = MagicMock(status_code=200)
    ok.json.return_value = {"current_stamina": 100}
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.__aexit__.return_value = False
    client.get.return_value = ok
    client.post.return_value = ok
    body = schemas.MovementPostRequest(character_id=CHAR, content=TEXT, npc_purposes=purposes or [],
                                       gates=gates if gates is not None
                                       else [{"action_type": "npc_dialogue", "targets": [NPC_FAR]}])
    async with F() as s:
        with patch("main.check_not_locked_for_post", new=AsyncMock(return_value=main.POST_FREE)), \
             patch("main.check_not_in_battle", new_callable=AsyncMock), \
             patch("main.check_not_gathering", new_callable=AsyncMock), \
             patch("main._get_character_profile", new=AsyncMock(return_value=profile)), \
             patch("main._refuse_sea_zone_destination", new_callable=AsyncMock), \
             patch("main.faction_read.location_access", new=AsyncMock(return_value=None)), \
             patch("main.httpx.AsyncClient", return_value=client), \
             patch("main._update_character_location", new=AsyncMock(return_value=main.NO_LAW_ARRIVAL)), \
             patch("main.crud.archive_draft_on_post", new_callable=AsyncMock), \
             patch("main.crud.get_favorite_user_ids", new=AsyncMock(return_value=[])), \
             patch("main.crud.expire_action_gates", new_callable=AsyncMock), \
             patch("main.crud.expire_gate_requests", new_callable=AsyncMock), \
             patch("main._count_unique_locations", new=AsyncMock(return_value=0)):
            result = await main.move_and_post(dest, body, bg, session=s, current_user=user,
                                              authorization="Bearer mv")
    return result, bg


def _ai_task(bg):
    tasks = [t for t in bg.tasks if t.func is npc_ai.handle_post]
    return tasks[0] if tasks else None


async def _expect(coro, status, detail=None):
    with pytest.raises(HTTPException) as e:
        await coro
    assert e.value.status_code == status, e.value.detail
    if detail is not None:
        assert e.value.detail == detail


# ------------------------------------------------------------------------------------------------ create path

class TestCreatePost:

    @pytest.mark.asyncio
    async def test_purposes_stored_returned_and_task_scheduled_last(self, F):
        result, bg = await _create(F, [{"npc_id": NPC, "purpose": "trade"}, {"npc_id": BANDIT, "purpose": "fence"}])
        pid = result["id"]
        assert result["npc_purposes"] == [{"npc_id": NPC, "purpose": "trade", "label": "Торговля"},
                                          {"npc_id": BANDIT, "purpose": "fence", "label": "Скупщик"}]
        dumped = schemas.PostResponse(**result).dict()
        assert dumped["ai_reply"] is None and [m["purpose"] for m in dumped["npc_purposes"]] == ["trade", "fence"]
        stored = await rows(F, "SELECT post_id, character_id, npc_id, purpose FROM post_npc_purposes ORDER BY id")
        assert stored == [{"post_id": pid, "character_id": CHAR, "npc_id": NPC, "purpose": "trade"},
                          {"post_id": pid, "character_id": CHAR, "npc_id": BANDIT, "purpose": "fence"}]
        assert await scalar(F, "SELECT COUNT(*) FROM action_gates WHERE post_id = :p", {"p": pid}) == 2
        assert bg.tasks[-1].func is npc_ai.handle_post
        assert bg.tasks[-1].kwargs == {"post_id": pid, "character_id": CHAR, "user_id": USER, "location_id": LOC_A,
                                       "npc_ids": [NPC, BANDIT], "purposes": {NPC: "trade", BANDIT: "fence"},
                                       "authorization": "Bearer tok"}

    @pytest.mark.asyncio
    async def test_targets_without_purpose(self, F):
        result, bg = await _create(F, [])
        data = result if isinstance(result, dict) else schemas.PostResponse.from_orm(result).dict()
        assert data["npc_purposes"] == [] and data["ai_reply"] is None
        assert await scalar(F, "SELECT COUNT(*) FROM post_npc_purposes") == 0
        task = _ai_task(bg)
        assert task.kwargs["npc_ids"] == [NPC, BANDIT] and task.kwargs["purposes"] == {}

    @pytest.mark.asyncio
    async def test_unoffered_purpose_is_advisory(self, F):
        result, _bg = await _create(F, [{"npc_id": NPC, "purpose": "bank"}])     # a merchant, not a banker
        assert result["npc_purposes"][0]["purpose"] == "bank"
        assert await scalar(F, "SELECT purpose FROM post_npc_purposes") == "bank"

    @pytest.mark.asyncio
    async def test_no_dialogue_gate_no_task(self, F):
        _result, bg = await _create(F, gates=[], content="ж" * 400)
        assert _ai_task(bg) is None

    @pytest.mark.asyncio
    async def test_duplicate_400_and_no_post(self, F):
        await _expect(_create(F, [{"npc_id": NPC, "purpose": "trade"}, {"npc_id": NPC, "purpose": "chat"}]),
                      400, "Цель обращения к жителю указана дважды")
        assert await scalar(F, "SELECT COUNT(*) FROM posts") == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("gates", [DIALOGUE, []])
    async def test_not_a_target_400_and_no_post(self, F, gates):
        await _expect(_create(F, [{"npc_id": NPC_OFF, "purpose": "chat"}], gates=gates),
                      400, "Цель обращения указана для жителя, к которому пост не обращён")
        assert await scalar(F, "SELECT COUNT(*) FROM posts") == 0
        assert await scalar(F, "SELECT COUNT(*) FROM post_npc_purposes") == 0


# ------------------------------------------------------------------------------------------------ move path

class TestMoveAndPost:

    @pytest.mark.asyncio
    async def test_purposes_on_destination(self, F):
        result, bg = await _move(F, [{"npc_id": NPC_FAR, "purpose": "chat"}])
        pid = result["id"]
        assert result["npc_purposes"] == [{"npc_id": NPC_FAR, "purpose": "chat", "label": "Просто поговорить"}]
        assert await rows(F, "SELECT post_id, npc_id, purpose FROM post_npc_purposes") == \
            [{"post_id": pid, "npc_id": NPC_FAR, "purpose": "chat"}]
        assert await scalar(F, "SELECT location_id FROM posts WHERE id = :p", {"p": pid}) == LOC_B
        assert bg.tasks[-1].func is npc_ai.handle_post
        assert bg.tasks[-1].kwargs == {"post_id": pid, "character_id": CHAR, "user_id": USER, "location_id": LOC_B,
                                       "npc_ids": [NPC_FAR], "purposes": {NPC_FAR: "chat"},
                                       "authorization": "Bearer mv"}

    @pytest.mark.asyncio
    async def test_not_a_target_400(self, F):
        await _expect(_move(F, [{"npc_id": NPC, "purpose": "chat"}]), 400,
                      "Цель обращения указана для жителя, к которому пост не обращён")
        assert await scalar(F, "SELECT COUNT(*) FROM posts") == 0

    @pytest.mark.asyncio
    async def test_duplicate_400(self, F):
        await _expect(_move(F, [{"npc_id": NPC_FAR, "purpose": "chat"}, {"npc_id": NPC_FAR, "purpose": "quests"}]),
                      400, "Цель обращения к жителю указана дважды")

    @pytest.mark.asyncio
    async def test_plain_move_no_task(self, F):
        _result, bg = await _move(F, gates=[])
        assert _ai_task(bg) is None


# ------------------------------------------------------------------------------------------------ schemas / HTTP 422

class TestSchemas:

    @pytest.mark.parametrize("bad", [
        [{"npc_id": NPC, "purpose": "steal"}], [{"npc_id": NPC, "purpose": ""}], [{"npc_id": 0, "purpose": "chat"}],
        [{"npc_id": NPC, "purpose": "chat' OR 1=1 --"}], [{"npc_id": "x", "purpose": "chat"}],
        [{"npc_id": i, "purpose": "chat"} for i in range(1, 12)],
    ])
    def test_rejected(self, bad):
        with pytest.raises(ValidationError):
            schemas.PostCreate(character_id=1, location_id=1, content="x", npc_purposes=bad)
        with pytest.raises(ValidationError):
            schemas.MovementPostRequest(character_id=1, content="x", npc_purposes=bad)

    def test_defaults_and_max(self):
        assert schemas.PostCreate(character_id=1, location_id=1, content="x").npc_purposes == []
        ten = [{"npc_id": i, "purpose": "chat"} for i in range(1, 11)]
        assert len(schemas.MovementPostRequest(character_id=1, content="x", npc_purposes=ten).npc_purposes) == 10

    def test_edit_request_ignores_purposes(self):
        body = schemas.PostEditRequest(content="x", npc_purposes=[{"npc_id": NPC, "purpose": "trade"}])
        assert not hasattr(body, "npc_purposes")

    def test_http_422_russian_message(self, client):
        client.app.dependency_overrides[get_current_user_via_http] = lambda: SimpleNamespace(id=USER, role="user")
        r = client.post("/locations/posts/", json={"character_id": CHAR, "location_id": LOC_A, "content": TEXT,
                                                    "npc_purposes": [{"npc_id": NPC, "purpose": "steal"}]})
        assert r.status_code == 422
        assert "Неизвестная цель обращения к жителю" in r.text


# ------------------------------------------------------------------------------------------------ feed marks

async def _seed_feed(F):
    src = await add_post(F, CHAR, LOC_A, "<p>Пост скитальца</p>")
    reply = await add_post(F, NPC, LOC_A, "<p>Ответ жителя</p>")
    failed_src = await add_post(F, MINOR, LOC_A, "<p>Другой пост</p>")
    stale = await add_post(F, BANDIT, LOC_A, "<p>Обычный пост НПС</p>")
    await execute(F, "INSERT INTO quests (id, npc_id, title) VALUES (501, :n, 'Волчья тропа')", {"n": NPC})
    await execute(F, "INSERT INTO post_npc_purposes (post_id, character_id, npc_id, purpose) VALUES "
                     "(:s, :c, :n, 'quests'), (:s, :c, :b, 'fence')", {"s": src, "c": CHAR, "n": NPC, "b": BANDIT})
    await execute(F, "INSERT INTO npc_ai_replies (source_post_id, npc_id, character_id, location_id, purpose, status, "
                     "reply_post_id, offered_quest_id, actions, cost_usd, input_tokens) VALUES "
                     "(:s, :n, :c, 1, 'quests', 'done', :r, 501, :a, 0.0003, 1000)",
                  {"s": src, "n": NPC, "c": CHAR, "r": reply,
                   "a": '[{"key": "quests", "label": "Запрос на задания"}, {"key": "trade", "label": "Торговля"}]'})
    # a failed row pointing at a post (must not mark it)
    await execute(F, "INSERT INTO npc_ai_replies (source_post_id, npc_id, character_id, location_id, purpose, status, "
                     "reply_post_id) VALUES (:s, :b, :c, 1, 'chat', 'failed', :r)",
                  {"s": failed_src, "b": BANDIT, "c": MINOR, "r": stale})
    return src, reply, failed_src, stale


EXPECTED_PURPOSES = [{"npc_id": NPC, "purpose": "quests", "label": "Запрос на задания", "npc_name": "Гретхен"},
                     {"npc_id": BANDIT, "purpose": "fence", "label": "Скупщик", "npc_name": "Шрам"}]
EXPECTED_REPLY = {"source_post_id": None, "character_id": CHAR, "purpose": "quests",
                  "purpose_label": "Запрос на задания",
                  "actions": [{"key": "quests", "label": "Запрос на задания"}, {"key": "trade", "label": "Торговля"}],
                  "offered_quest": {"quest_id": 501, "title": "Волчья тропа"}}


class _Counting:
    def __init__(self, session):
        self.session, self.statements = session, []

    async def execute(self, statement, *a, **kw):
        self.statements.append(str(statement))
        return await self.session.execute(statement, *a, **kw)


class TestFeedMarks:

    @pytest.mark.asyncio
    async def test_batch_readers(self, F):
        src, reply, failed_src, stale = await _seed_feed(F)
        async with F() as s:
            counting = _Counting(s)
            purposes = await crud.npc_purpose_marks_for_posts(counting, [src, reply, failed_src, stale])
            assert len(counting.statements) == 1
            counting.statements.clear()
            marks = await crud.ai_reply_marks_for_posts(counting, [src, reply, failed_src, stale])
            assert len(counting.statements) == 2      # replies + offered quest titles
            assert await crud.npc_purpose_marks_for_posts(s, []) == {} and await crud.ai_reply_marks_for_posts(s, []) == {}
        assert purposes == {src: EXPECTED_PURPOSES}
        assert marks == {reply: {**EXPECTED_REPLY, "source_post_id": src}}
        assert "cost_usd" not in marks[reply] and "input_tokens" not in marks[reply]

    @pytest.mark.asyncio
    async def test_missing_quest_title_and_bad_actions(self, F):
        reply = await add_post(F, NPC, LOC_A, "<p>Ответ</p>")
        await execute(F, "INSERT INTO npc_ai_replies (source_post_id, npc_id, character_id, location_id, purpose, "
                         "status, reply_post_id, offered_quest_id, actions) VALUES "
                         "(1, :n, :c, 1, 'chat', 'done', :r, 999, :a)",
                      {"n": NPC, "c": CHAR, "r": reply, "a": '[{"key": "trade"}, {"label": "без ключа"}, 5]'})
        async with F() as s:
            marks = await crud.ai_reply_marks_for_posts(s, [reply])
        assert marks[reply]["offered_quest"] is None
        assert marks[reply]["actions"] == [{"key": "trade", "label": "Торговля"}]

    @pytest.mark.asyncio
    async def test_readers_are_best_effort(self):
        broken = MagicMock()
        broken.execute = AsyncMock(side_effect=RuntimeError("no table"))
        assert await crud.npc_purpose_marks_for_posts(broken, [1]) == {}
        assert await crud.ai_reply_marks_for_posts(broken, [1]) == {}

    @pytest.mark.asyncio
    async def test_latest_posts_feed(self, F, monkeypatch):
        src, reply, _f, stale = await _seed_feed(F)
        monkeypatch.setattr(crud, "get_post_details", AsyncMock(side_effect=_details))
        for name in ("get_likes_for_posts", "pending_gates_for_posts", "quest_marks_for_posts"):
            monkeypatch.setattr(crud, name, AsyncMock(return_value={}))
        monkeypatch.setattr(crud.post_skills, "skill_marks_for_posts", AsyncMock(return_value={}))
        async with F() as s:
            items = await crud.get_latest_posts_details(s, limit=10)
        by_id = {i["post_id"]: i for i in items}
        assert by_id[src]["npc_purposes"] == EXPECTED_PURPOSES and by_id[src]["ai_reply"] is None
        assert by_id[reply]["ai_reply"] == {**EXPECTED_REPLY, "source_post_id": src}
        assert by_id[stale]["ai_reply"] is None and by_id[stale]["npc_purposes"] == []
        for item in items:
            schemas.LatestPostResponse(**item)

    @pytest.mark.asyncio
    async def test_location_feed(self, F, monkeypatch):
        src, reply, _f, stale = await _seed_feed(F)
        await add_post(F, CHAR, LOC_B, "<p>Чужая локация</p>")
        for name, value in (("get_post_details", AsyncMock(side_effect=_details)),
                            ("get_players_in_location", AsyncMock(return_value=[])),
                            ("get_npcs_in_location", AsyncMock(return_value=[])),
                            ("get_likes_for_posts", AsyncMock(return_value={})),
                            ("gates_for_posts", AsyncMock(return_value={})),
                            ("pending_gates_for_posts", AsyncMock(return_value={})),
                            ("quest_marks_for_posts", AsyncMock(return_value={})),
                            ("get_location_loot", AsyncMock(return_value=[])),
                            ("is_favorited", AsyncMock(return_value=False)),
                            ("lazy_restore_depleted_nodes", AsyncMock()),
                            ("fetch_gathering_nodes_with_active_sessions", AsyncMock(return_value=[])),
                            ("client_location_boards", AsyncMock(return_value=[]))):
            monkeypatch.setattr(crud, name, value)
        monkeypatch.setattr(crud.sea_read, "passages_for",
                            AsyncMock(return_value=SimpleNamespace(disembark=[], board=[], ship_id=None, docked_ships=[],
                                                                 sea_unrest=None)))
        monkeypatch.setattr(crud.faction_read, "access_marks", AsyncMock(return_value={}))
        monkeypatch.setattr(crud.post_skills, "skill_marks_for_posts", AsyncMock(return_value={}))
        async with F() as s:
            details = await crud.get_client_location_details(s, LOC_A)
        by_id = {p["post_id"]: p for p in details["posts"]}
        assert set(by_id) == {src, reply, _f, stale}
        assert by_id[src]["npc_purposes"] == EXPECTED_PURPOSES
        assert by_id[reply]["ai_reply"] == {**EXPECTED_REPLY, "source_post_id": src}
        assert by_id[stale]["ai_reply"] is None
        for post in details["posts"]:
            schemas.ClientPost(**post)


async def _details(post):
    return {"post_id": post.id, "character_id": post.character_id, "character_photo": "", "character_title": "",
            "character_name": "", "user_id": None, "user_nickname": "", "content": post.content,
            "length": len(post.content), "created_at": post.created_at}
