"""FEAT-234 — one active dialogue tree per NPC.

The admin create / update of a dialogue tree refuses a second ACTIVE tree for the same NPC (409, Russian message
with the id of the tree already active); the player-facing pick is deterministic (the oldest active tree) even if
legacy data still has two.
"""
import os
import sys

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
from quest219_sqlite import NPC, NPC_B, db, event_loop  # noqa: E402,F401  (db / event_loop are fixtures)
from stage220_helpers import create_tree, refused  # noqa: E402


def _nodes(npc_text="Привет, путник."):
    return [{"npc_text": npc_text, "is_root": True, "sort_order": 0, "options": []}]


def _msg(tree_id):
    return (f"У этого НПС уже есть активное дерево диалога (id {tree_id}). "
            "Выключите его или добавьте варианты в него.")


async def _active(db, tree_id):
    return bool((await db.execute(text("SELECT is_active FROM dialogue_trees WHERE id = :t"), {"t": tree_id})).scalar())


class TestCreate:
    async def test_second_active_tree_is_refused(self, db):
        first, _, _ = await create_tree(db, _nodes())
        assert await refused(create_tree(db, _nodes("Второе"), title="Второе")) == (409, _msg(first))
        count = (await db.execute(text("SELECT COUNT(*) FROM dialogue_trees WHERE npc_id = :n"), {"n": NPC})).scalar()
        assert count == 1

    async def test_second_inactive_tree_is_allowed(self, db):
        await create_tree(db, _nodes())
        second, _, _ = await create_tree(db, _nodes("Черновик"), title="Черновик", is_active=False)
        assert await _active(db, second) is False

    async def test_other_npc_is_not_affected(self, db):
        await create_tree(db, _nodes())
        other, _, _ = await create_tree(db, _nodes("Другой НПС"), npc_id=NPC_B)
        assert await _active(db, other) is True

    async def test_inactive_trees_do_not_block(self, db):
        await create_tree(db, _nodes(), is_active=False)
        tree, _, _ = await create_tree(db, _nodes("Новое"), title="Новое")
        assert await _active(db, tree) is True


class TestUpdate:
    async def test_switching_on_a_second_tree_is_refused(self, db):
        first, _, _ = await create_tree(db, _nodes())
        second, _, _ = await create_tree(db, _nodes("Черновик"), title="Черновик", is_active=False)
        assert await refused(crud.update_dialogue_tree(db, second, {"is_active": True})) == (409, _msg(first))
        db.expunge_all()
        assert await _active(db, second) is False

    async def test_deactivate_then_activate_works(self, db):
        first, _, _ = await create_tree(db, _nodes())
        second, _, _ = await create_tree(db, _nodes("Черновик"), title="Черновик", is_active=False)
        await crud.update_dialogue_tree(db, first, {"is_active": False})
        await crud.update_dialogue_tree(db, second, {"is_active": True})
        db.expunge_all()
        assert (await _active(db, first), await _active(db, second)) == (False, True)
        dialogue = await crud.get_active_dialogue_for_npc(db, NPC)
        assert dialogue["npc_text"] == "Черновик"

    async def test_resaving_the_active_tree_is_not_refused(self, db):
        first, _, _ = await create_tree(db, _nodes())
        tree = await crud.update_dialogue_tree(db, first, {"title": "Новое имя", "is_active": True, "nodes": _nodes("Новый текст")})
        assert tree is not None and tree.is_active

    async def test_title_only_update_of_an_inactive_tree_passes(self, db):
        await create_tree(db, _nodes())
        second, _, _ = await create_tree(db, _nodes("Черновик"), title="Черновик", is_active=False)
        tree = await crud.update_dialogue_tree(db, second, {"title": "Черновик 2", "is_active": False})
        assert tree.title == "Черновик 2" and not tree.is_active


class TestDeterministicPick:
    async def test_legacy_two_active_trees_pick_the_oldest(self, db):
        first, _, _ = await create_tree(db, _nodes("Старое"), title="Старое")
        second, _, _ = await create_tree(db, _nodes("Новое"), title="Новое", is_active=False)
        # legacy data: both active (written around the app check)
        await db.execute(text("UPDATE dialogue_trees SET is_active = 1 WHERE id = :t"), {"t": second})
        await db.commit()
        for _ in range(3):
            assert (await crud.get_active_dialogue_for_npc(db, NPC))["npc_text"] == "Старое"
        # and the legacy pair still cannot get a third active tree
        assert await refused(create_tree(db, _nodes("Третье"), title="Третье")) == (409, _msg(first))


class TestRoute:
    async def test_admin_create_route_returns_409(self, db):
        import main
        import schemas

        first, _, _ = await create_tree(db, _nodes())
        body = schemas.DialogueTreeCreate(npc_id=NPC, title="Второе", is_active=True, nodes=_nodes("Второе"))
        assert await refused(main.create_dialogue_tree(body, session=db, admin=None)) == (409, _msg(first))
