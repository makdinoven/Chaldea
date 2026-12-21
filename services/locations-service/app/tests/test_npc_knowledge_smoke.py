"""FEAT-261 smoke tests (backend developer): the knowledge loader / formatter, acquaintances, and the admin API happy
path on a real aiosqlite database. The full QA suite lives in ``test_npc_knowledge.py``."""
import os
import sys

import httpx
import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import main  # noqa: E402
import models  # noqa: E402
import npc_ai_context  # noqa: E402
import npc_ai_prompts  # noqa: E402
import npc_knowledge  # noqa: E402
from auth_http import UserRead, get_current_user_via_http  # noqa: E402
from database import get_db  # noqa: E402
from npc_ai_helpers import LOC_A, LOC_B, NPC, NPC_DEAD, NPC_FAR, NPC_OFF, build_db, execute, session_factory  # noqa: E402

ADMIN = UserRead(id=1, username="admin", role="admin",
                 permissions=["npc_knowledge:read", "npc_knowledge:update", "npc_knowledge:approve", "npcs:read",
                              "npcs:update"])
EDITOR = UserRead(id=2, username="ed", role="editor", permissions=["npc_knowledge:read", "npc_knowledge:update"])
BASE = "/locations/admin/npc-knowledge"


@pytest.fixture()
def F(tmp_path):
    factory = session_factory(build_db(tmp_path / "k.db"))
    return factory


async def _setup(F, region_name="Шепшир"):
    async with F() as s:
        conn = await s.connection()
        for m in (models.NpcAiPinnedFact, models.NpcKnowledgeTopic, models.NpcKnowledgeCard, models.NpcKnowledgeTag):
            await conn.run_sync(lambda c, m=m: m.__table__.create(c))
        await s.execute(text("CREATE TABLE Countries (id INTEGER PRIMARY KEY, name TEXT, is_hidden INTEGER DEFAULT 0)"))
        await s.execute(text("CREATE TABLE Regions (id INTEGER PRIMARY KEY, name TEXT, country_id INTEGER)"))
        await s.execute(text("CREATE TABLE Districts (id INTEGER PRIMARY KEY, region_id INTEGER)"))
        await s.execute(text("INSERT INTO Countries VALUES (1, 'Империя Мидденгерд', 0)"))
        await s.execute(text("INSERT INTO Regions VALUES (1, :n, 1), (2, 'Геттенхорн', 1)"), {"n": region_name})
        await s.execute(text("UPDATE Locations SET region_id = 1 WHERE id = :a"), {"a": LOC_A})
        await s.execute(text("UPDATE Locations SET region_id = 2 WHERE id = :b"), {"b": LOC_B})
        await s.commit()


async def _card(F, layer, target, title, body, approved=True, sort=0):
    await execute(F, "INSERT INTO npc_knowledge_cards (layer, target_id, title, text, approved, sort_order, created_at, "
                     "updated_at) VALUES (:l, :t, :ti, :x, :a, :s, NOW(), NOW())",
                  {"l": layer, "t": target, "ti": title, "x": body, "a": int(approved), "s": sort})


async def _pin(F, holder, about, fact):
    async with F() as s:
        import npc_fates
        await npc_fates.pin_fact(s, character_id=about, npc_id=holder, fact=fact, source="admin")
        await s.commit()


async def _load(F, npc=NPC, loc=LOC_A, post=""):
    async with F() as s:
        return await npc_knowledge.load(s, {"id": npc}, loc, post)


async def test_nothing_gives_no_block(F):
    await _setup(F)
    k = await _load(F)
    assert npc_knowledge.format_blocks(k) == "" and k.header == "Ты живёшь: край «Шепшир», страна «Империя Мидденгерд»."
    assert npc_knowledge.append_to_static("<контекст>x</контекст>", k) == "<контекст>x</контекст>"


async def test_order_drafts_budget_and_wip(F):
    await _setup(F)
    await _card(F, "world", 0, "Мир", "Мир велик.")
    await _card(F, "country", 1, "Страна", "Империей правит император.")
    await _card(F, "region", 1, "Край", "Шепшир — край холмов.")
    await _card(F, "region", 1, "Черновик", "ЧЕРНОВИК", approved=False)
    await _card(F, "world", 0, "Большой", "я" * 800, sort=1)
    for i in range(5):
        await _card(F, "world", 0, f"Ещё {i}", "ж" * 790, sort=2 + i)
    k = await _load(F)
    block = npc_knowledge.knowledge_block(k)
    assert block.index("Шепшир — край") < block.index("Империей") < block.index("Мир велик")
    assert "ЧЕРНОВИК" not in block
    assert sum(c.chars for c in k.cards if c.included) <= 4000
    assert any(c.reason == npc_knowledge.R_BUDGET for c in k.cards)
    async with F() as s:
        await s.execute(text("UPDATE Regions SET name = 'Элизиум (WORK IN PROGRESS)' WHERE id = 1"))
        await s.commit()
    k = await _load(F)
    assert k.wip_region and k.header == "Ты живёшь: страна «Империя Мидденгерд»."
    assert "Шепшир — край" not in npc_knowledge.knowledge_block(k)


async def test_acquaintances_dead_nearby_and_mob(F):
    await _setup(F)
    await _pin(F, NPC, NPC_OFF, "Ульрих сторожит мост")
    await _pin(F, NPC, NPC_FAR, "Дальний — мой учитель")
    await _pin(F, NPC, NPC_DEAD, "Павший был моим братом")
    await _pin(F, NPC, 100, "строка об игроке")             # a player row is not an acquaintance
    k = await _load(F)
    block = npc_knowledge.acquaintance_block(k)
    assert "строка об игроке" not in block
    assert "Ульрих (стражник), обычно: «Река» — сейчас рядом." in block
    assert "Дальний (мудрец), обычно: «Брод», Геттенхорн." in block
    assert "Павший (охотник) — умер." in block
    assert k.nearby_ids == {NPC_OFF}


async def test_build_puts_blocks_into_static_and_dedupes_nearby(F, monkeypatch):
    await _setup(F)
    await _card(F, "world", 0, "Мир", "Мир велик.")
    await _pin(F, NPC, NPC_OFF, "Ульрих сторожит мост")
    async with F() as s:
        npc = await npc_ai_context.load_npc(s, NPC)
        k = await npc_knowledge.load(s, npc, LOC_A, "")
        static = npc_ai_context.format_static(npc, {"name": "Река", "description": ""}, [], [], [], "x")
        expected = npc_knowledge.append_to_static(static, k)
    assert expected.endswith("</знакомые>") and "<знания>" in expected
    assert "Chaldea" not in npc_ai_prompts.RULES and "Fall of Gods" in npc_ai_prompts.RULES
    assert "Chaldea" not in npc_ai_prompts.MEMORY_RULES


async def _api(F, user=ADMIN):
    async def _session():
        async with F() as s:
            yield s
    main.app.dependency_overrides[get_db] = _session
    main.app.dependency_overrides[get_current_user_via_http] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")


async def test_admin_api_flow(F):
    await _setup(F)
    try:
        async with await _api(F, EDITOR) as c:
            r = await c.post(f"{BASE}/topics", json={"kind": "craft", "name": "маг"})
            assert r.status_code == 201, r.text
            craft = r.json()["id"]
            assert (await c.post(f"{BASE}/topics", json={"kind": "craft", "name": "маг"})).status_code == 409
            r = await c.post(f"{BASE}/cards", json={"layer": "craft", "target_id": craft, "title": "Маги",
                                                    "text": "Магия требует учёбы."})
            assert r.status_code == 201 and r.json()["approved"] is False
            card = r.json()["id"]
            assert (await c.put(f"{BASE}/cards/{card}/approve", json={"approved": True})).status_code == 403
            assert (await c.put(f"{BASE}/npcs/{NPC}/tags", json={"craft_topic_id": craft})).status_code == 200
            assert (await c.post(f"{BASE}/cards", json={"layer": "region", "target_id": 99, "title": "x",
                                                        "text": "y"})).status_code == 404
        async with await _api(F) as c:
            assert (await c.put(f"{BASE}/cards/{card}/approve", json={"approved": True})).json()["approved"] is True
            p = (await c.get(f"{BASE}/npcs/{NPC}/preview")).json()
            assert "Магия требует учёбы." in p["text"] and p["craft_name"] == "маг"
            r = await c.put(f"{BASE}/cards/{card}", json={"text": "Новый текст"})
            assert r.json()["approved"] is False
            assert (await c.delete(f"{BASE}/topics/{craft}")).status_code == 409
            r = await c.post(f"{BASE}/bulk", json={"dry_run": False, "cards": [
                {"layer": "region", "target_name": "Шепшир", "title": "Край", "text": "Холмы."},
                {"layer": "region", "target_name": "Нет такого", "title": "Край", "text": "x"}]})
            assert r.json()["written"] is False and len(r.json()["errors"]) == 1
            r = await c.post(f"{BASE}/bulk", json={"dry_run": False, "cards": [
                {"layer": "region", "target_name": "Шепшир", "title": "Край", "text": "Холмы."}]})
            assert r.json()["written"] is True and r.json()["created"] == 1
            r = await c.post("/locations/admin/npc-ai/pinned", json={
                "npc_id": NPC, "character_id": NPC_OFF, "fact": "Ульрих — сосед", "mutual": True,
                "mutual_fact": "Гретхен торгует рядом"})
            assert r.status_code == 201, r.text
            assert r.json()["counterpart_is_npc"] and r.json()["mutual"] and not r.json()["counterpart_dead"]
            listed = (await c.get("/locations/admin/npc-ai/pinned", params={"npc_id": NPC_OFF})).json()
            assert [x["fact"] for x in listed] == ["Гретхен торгует рядом"]
    finally:
        main.app.dependency_overrides.pop(get_db, None)
        main.app.dependency_overrides.pop(get_current_user_via_http, None)
