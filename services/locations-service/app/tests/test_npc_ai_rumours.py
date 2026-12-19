"""FEAT-249 stage 2 — rumours in the AI reply pipeline (``npc_ai.handle_post``), on the FEAT-246 fake-LLM harness
(tests/npc_ai_helpers.py: a SQLite file, ``npc_ai.get_client`` patched — NO real API call is possible).

The rumour list itself (``quest_leads.rumour_candidates``) and the lead write (``quest_leads.record_rumour``) are
covered on the real quest schema in test_quest_leads_rumours.py; here they are stubbed at the module boundary to
check the wiring: the ``<слухи>`` block in the prompt, ``[зацепка N]`` validated against THIS reply's list,
stripped from the published post, the lead write + the batched «Зацепки» notification, best-effort failures.
"""

import os
import sys
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import npc_ai_context  # noqa: E402
import quest_leads  # noqa: E402
import reputation_read  # noqa: E402
from npc_ai_helpers import CHAR, GOOD_REPLY, NPC, resp  # noqa: E402
from test_npc_ai_pipeline import _npc_posts, _replies, _run, _source, _user_text, env  # noqa: E402,F401

RUMOUR = quest_leads.Rumour(1047, 77, "Ричард ан Аталлэ", 2, "Брод", quest_leads.DIST_NEIGHBOUR,
                            "Разогнать волков у брода.")
OTHER = quest_leads.Rumour(2001, 78, "Марта", 1, "Река", quest_leads.DIST_HERE, "")


@pytest.fixture()
def rumours(env, monkeypatch):
    env.load = AsyncMock(return_value=[RUMOUR, OTHER])
    env.record = AsyncMock(return_value=1)
    monkeypatch.setattr(npc_ai_context, "load_rumours", env.load)
    monkeypatch.setattr(quest_leads, "record_rumour", env.record)
    return env


async def _published(st):
    [post] = await _npc_posts(st)
    return post["content"]


class TestRumourTag:

    @pytest.mark.asyncio
    async def test_valid_tag_writes_a_heard_lead_and_notifies(self, rumours, request):
        client = rumours.use(resp(GOOD_REPLY + "\n[зацепка 1047]"), resp("Заметка: рассказала про Ричарда."))
        await _run(rumours, await _source(rumours))
        [row] = await _replies(rumours)
        assert row["status"] == "done"
        assert "зацепка" not in await _published(rumours) and "1047" not in await _published(rumours)
        rumours.record.assert_awaited_once()
        _session, character_id, rumour, teller = rumours.record.await_args.args
        assert (character_id, rumour, teller) == (CHAR, RUMOUR, NPC)
        assert request.node.lead_notify_scheduled == [CHAR]
        # the prompt carried the block: who, where, the gist, the tag number
        user = _user_text(client.messages.create.await_args_list[0])
        assert "<слухи>" in user and ("[зацепка 1047] Ричард ан Аталлэ — Брод (по соседству) ищет помощи. "
                                      "Суть, своими словами: Разогнать волков") in user
        assert "[зацепка 2001] Марта — Река (здесь же) ищет помощи." in user

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tag", ["[зацепка 9999]", "[зацепка 501]", "[зацепка 0]"])
    async def test_foreign_or_unknown_id_is_ignored_and_stripped(self, rumours, request, tag):
        rumours.use(resp(GOOD_REPLY + "\n" + tag), resp("Заметка."))
        await _run(rumours, await _source(rumours))
        [row] = await _replies(rumours)
        assert row["status"] == "done"
        assert "зацепка" not in await _published(rumours)
        rumours.record.assert_not_awaited()
        assert request.node.lead_notify_scheduled == []

    @pytest.mark.asyncio
    async def test_no_tag_no_lead(self, rumours, request):
        rumours.use(resp(GOOD_REPLY), resp("Заметка."))
        await _run(rumours, await _source(rumours))
        rumours.record.assert_not_awaited()
        assert request.node.lead_notify_scheduled == []

    @pytest.mark.asyncio
    async def test_both_tags_quest_offer_and_rumour(self, rumours):
        rumours.use(resp(GOOD_REPLY + "\n[задание 1]\n[зацепка 2001]"), resp("Заметка."))
        await _run(rumours, await _source(rumours))
        [row] = await _replies(rumours)
        assert row["offered_quest_id"] == 501  # the NPC's own offer still works
        assert rumours.record.await_args.args[2] == OTHER
        assert "[" not in await _published(rumours)

    @pytest.mark.asyncio
    async def test_existing_lead_row_written_nothing_no_notification(self, rumours, request):
        rumours.record.return_value = 0  # already heard / known: upsert changed nothing
        rumours.use(resp(GOOD_REPLY + "\n[зацепка 1047]"), resp("Заметка."))
        await _run(rumours, await _source(rumours))
        rumours.record.assert_awaited_once()
        assert request.node.lead_notify_scheduled == []

    @pytest.mark.asyncio
    async def test_lead_write_failure_keeps_the_reply(self, rumours, request):
        rumours.record.side_effect = RuntimeError("db down")
        rumours.use(resp(GOOD_REPLY + "\n[зацепка 1047]"), resp("Заметка."))
        await _run(rumours, await _source(rumours))
        [row] = await _replies(rumours)
        assert row["status"] == "done" and len(await _npc_posts(rumours)) == 1
        assert request.node.lead_notify_scheduled == []

    @pytest.mark.asyncio
    async def test_refused_npc_gets_no_rumours_and_its_tag_is_ignored(self, rumours, monkeypatch):
        monkeypatch.setattr(reputation_read, "npc_gate_failure", AsyncMock(return_value="Нужна репутация"))
        client = rumours.use(resp(GOOD_REPLY + "\n[зацепка 1047]"), resp("Заметка."))
        await _run(rumours, await _source(rumours))
        rumours.load.assert_not_awaited()
        rumours.record.assert_not_awaited()
        assert "[зацепка 1047]" not in _user_text(client.messages.create.await_args_list[0])


class TestRumourContext:

    @pytest.mark.asyncio
    async def test_no_rumours_block_forbids_inventing(self, rumours):
        rumours.load.return_value = []
        client = rumours.use(resp(GOOD_REPLY), resp("Заметка."))
        await _run(rumours, await _source(rumours))
        user = _user_text(client.messages.create.await_args_list[0])
        assert "<слухи>\nо чужой работе ты ничего не слышал" in user

    @pytest.mark.asyncio
    async def test_rumour_read_failure_means_no_rumours(self, env, monkeypatch):
        monkeypatch.setattr(quest_leads, "rumour_candidates", AsyncMock(side_effect=RuntimeError("boom")))
        client = env.use(resp(GOOD_REPLY), resp("Заметка."))
        await _run(env, await _source(env))
        [row] = await _replies(env)
        assert row["status"] == "done"
        assert "о чужой работе ты ничего не слышал" in _user_text(client.messages.create.await_args_list[0])

    @pytest.mark.asyncio
    async def test_rules_block_is_first_and_carries_the_rumour_rule(self, rumours):
        client = rumours.use(resp(GOOD_REPLY), resp("Заметка."))
        await _run(rumours, await _source(rumours))
        system = client.messages.create.await_args_list[0].kwargs["system"]
        assert "[зацепка N]" in system[0]["text"] and "<слухи>" in system[0]["text"]
