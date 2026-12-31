"""
FEAT-276 — gathering nodes gated by the gathering-skill rank.

Covers:
  * migration 097 chain and the ORM column;
  * admin schemas: `required_skill_rank` optional, 1..5, null clears;
  * the rank lookup helper: reads `current_rank` of the node's skill,
    missing skill = rank 1, HTTP failure -> None (no silent default);
  * crud.start_gathering: rank below -> 400 before stamina is spent, equal ->
    session starts, inventory down + gate -> 503 (fail closed), no gate ->
    no lookup at all and the start goes on as before;
  * the player node payload carries the gate.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

import crud
import models
import schemas
from tests.test_gathering_ingredient import _Client, _Resp, _StartPatches, _start, _start_db

_VERSIONS_DIR = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")


def _node(category="herb", required_skill_rank=None):
    return SimpleNamespace(
        id=31, category=category, is_enabled=True, current_bank=40, restore_at=None,
        allow_concurrent_gather=True, stamina_per_gather=5, result_item_id=4712,
        required_skill_rank=required_skill_rank,
    )


def _skills_payload(herbalism_rank=3):
    return {"character_id": 421, "skills": [
        {"slug": "mining", "current_rank": 5},
        {"slug": "herbalism", "current_rank": herbalism_rank},
    ]}


# ===========================================================================
# 1. Migration + ORM
# ===========================================================================

class TestMigration097:

    def test_chain(self):
        path = os.path.join(_VERSIONS_DIR, "097_gather_node_skill_rank.py")
        spec = importlib.util.spec_from_file_location("mig_097", path)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        assert mig.revision == "097_gather_node_skill_rank"
        assert mig.down_revision == "096_quest_ending_wanted"
        assert len(mig.revision) <= 32
        assert mig.COLUMN == "required_skill_rank"

    def test_orm_column_nullable(self):
        column = models.GatheringNode.__table__.c.required_skill_rank
        assert column.nullable is True


# ===========================================================================
# 2. Schemas
# ===========================================================================

_CREATE = {"node_name": "Лунная поляна", "category": "herb", "result_item_id": 4712,
           "stamina_per_gather": 3, "daily_bank_max": 10}


class TestSchemas:

    def test_default_is_no_gate(self):
        assert schemas.GatheringNodeAdminCreate(**_CREATE).required_skill_rank is None

    @pytest.mark.parametrize("rank", [1, 4, 5])
    def test_valid_ranks(self, rank):
        assert schemas.GatheringNodeAdminCreate(**_CREATE, required_skill_rank=rank).required_skill_rank == rank

    @pytest.mark.parametrize("rank", [0, 6, -1])
    def test_out_of_range_rejected(self, rank):
        with pytest.raises(ValidationError):
            schemas.GatheringNodeAdminCreate(**_CREATE, required_skill_rank=rank)
        with pytest.raises(ValidationError):
            schemas.GatheringNodeAdminUpdate(required_skill_rank=rank)

    def test_update_null_is_sent(self):
        payload = schemas.GatheringNodeAdminUpdate(required_skill_rank=None).dict(exclude_unset=True)
        assert payload == {"required_skill_rank": None}

    def test_read_schemas_expose_it(self):
        assert "required_skill_rank" in schemas.GatheringNodeAdmin.__fields__
        assert "required_skill_rank" in schemas.GatheringNodeClient.__fields__


# ===========================================================================
# 3. Rank lookup helper
# ===========================================================================

class TestRankLookup:

    def test_reads_rank_of_node_skill(self):
        client = _Client(get_response=_Resp(200, _skills_payload(herbalism_rank=4)))
        with patch("crud.httpx.AsyncClient", return_value=client):
            assert asyncio.run(crud._fetch_gathering_skill_rank(421, "herb")) == 4

    def test_skill_never_used_is_rank_1(self):
        client = _Client(get_response=_Resp(200, {"skills": [{"slug": "mining", "current_rank": 5}]}))
        with patch("crud.httpx.AsyncClient", return_value=client):
            assert asyncio.run(crud._fetch_gathering_skill_rank(421, "ingredient")) == 1

    def test_http_error_is_none(self):
        client = _Client(get_response=_Resp(500, {}))
        with patch("crud.httpx.AsyncClient", return_value=client):
            assert asyncio.run(crud._fetch_gathering_skill_rank(421, "herb")) is None

    def test_calls_internal_route_with_token(self):
        """The public route needs a player JWT and answers 401 to a
        service-to-service call — both lookups must use the internal twin."""
        with patch("crud.INTERNAL_SERVICE_TOKEN", "tok"):
            for fn, expected in (
                (crud._fetch_gathering_skill_rank, 4),
                (crud._fetch_rank_bonuses_for_category, None),
            ):
                captured = {}
                client = _Client(get_response=_Resp(200, _skills_payload(herbalism_rank=4)),
                                 captured=captured)
                with patch("crud.httpx.AsyncClient", return_value=client):
                    result = asyncio.run(fn(421, "herb"))
                if expected is not None:
                    assert result == expected
                assert "/inventory/internal/characters/421/gathering-skills" in captured["get_url"]
                assert captured["get_headers"] == {"X-Internal-Token": "tok"}

    def test_unauthorized_is_none(self):
        client = _Client(get_response=_Resp(401, {}))
        with patch("crud.httpx.AsyncClient", return_value=client):
            assert asyncio.run(crud._fetch_gathering_skill_rank(421, "herb")) is None

    def test_network_failure_is_none(self):
        with patch("crud.httpx.AsyncClient", side_effect=RuntimeError("down")):
            assert asyncio.run(crud._fetch_gathering_skill_rank(421, "herb")) is None


# ===========================================================================
# 4. start_gathering
# ===========================================================================

class TestStartGate:

    def _run(self, node, rank):
        db = _start_db()
        with _StartPatches(node) as m, \
             patch("crud._fetch_gathering_skill_rank", new_callable=AsyncMock,
                   return_value=rank) as lookup:
            try:
                return _start(db, tool_inventory_item_id=None), m, lookup, None
            except HTTPException as exc:
                return None, m, lookup, exc

    def test_rank_below_is_400_before_stamina(self):
        result, m, lookup, exc = self._run(_node(required_skill_rank=4), rank=3)
        assert exc is not None and exc.status_code == 400
        assert exc.detail == "Нужен навык «Травничество» не ниже ранга 4 (у вас ранг 3)"
        lookup.assert_awaited_once_with(421, "herb")
        m["spend"].assert_not_awaited()
        m["stamina"].assert_not_awaited()

    def test_rank_equal_starts(self):
        result, m, lookup, exc = self._run(_node(required_skill_rank=4), rank=4)
        assert exc is None
        assert result["session_id"] == 555
        m["spend"].assert_awaited_once()

    def test_rank_above_starts(self):
        result, m, lookup, exc = self._run(_node(category="ore", required_skill_rank=2), rank=5)
        assert exc is None
        lookup.assert_awaited_once_with(421, "ore")

    def test_inventory_down_with_gate_fails_closed(self):
        result, m, lookup, exc = self._run(_node(required_skill_rank=4), rank=None)
        assert exc is not None and exc.status_code == 503
        assert "Травничество" in exc.detail
        m["spend"].assert_not_awaited()

    @pytest.mark.parametrize("gate", [None, 1])
    def test_no_gate_skips_lookup(self, gate):
        result, m, lookup, exc = self._run(_node(required_skill_rank=gate), rank=None)
        assert exc is None
        assert result["session_id"] == 555
        lookup.assert_not_awaited()

    def test_node_without_attribute_behaves_as_before(self):
        node = _node()
        del node.required_skill_rank
        result, m, lookup, exc = self._run(node, rank=None)
        assert exc is None
        lookup.assert_not_awaited()


# ===========================================================================
# 5. Payloads
# ===========================================================================

class TestPayloads:

    def test_client_payload_carries_gate(self):
        nodes = [
            SimpleNamespace(id=1, node_name="Лунная поляна", category="herb", result_item_id=4712,
                            result_quantity_per_gather=1, stamina_per_gather=3,
                            current_bank=10, daily_bank_max=10, allow_concurrent_gather=True,
                            depleted_at=None, restore_at=None, is_enabled=True,
                            required_skill_rank=4),
            SimpleNamespace(id=2, node_name="Луг", category="herb", result_item_id=4713,
                            result_quantity_per_gather=1, stamina_per_gather=3,
                            current_bank=10, daily_bank_max=10, allow_concurrent_gather=True,
                            depleted_at=None, restore_at=None, is_enabled=True,
                            required_skill_rank=None),
        ]
        result = MagicMock()
        result.scalars.return_value.all.return_value = nodes
        session = MagicMock()
        session.execute = AsyncMock(return_value=result)
        with patch("crud._fetch_item_brief", new_callable=AsyncMock, return_value={}), \
             patch("crud._fetch_active_sessions_for_nodes", new_callable=AsyncMock, return_value={}), \
             patch("crud._fetch_character_brief_map", new_callable=AsyncMock, return_value={}):
            payload = asyncio.run(crud.fetch_gathering_nodes_with_active_sessions(session, 542))
        gates = {n["id"]: n["required_skill_rank"] for n in payload}
        assert gates == {1: 4, 2: None}
        for entry in payload:
            schemas.GatheringNodeClient(**entry)

    def test_admin_serializer_carries_gate(self):
        node = SimpleNamespace(
            id=1, location_id=542, node_name="Лунная поляна", category="herb", result_item_id=4712,
            result_quantity_per_gather=1, stamina_per_gather=3, daily_bank_max=10, current_bank=10,
            allow_concurrent_gather=False, depleted_at=None, restore_at=None, is_enabled=True,
            created_at=None, updated_at=None, required_skill_rank=5,
        )
        data = crud._serialize_gathering_node(node)
        assert data["required_skill_rank"] == 5
        assert schemas.GatheringNodeAdmin(**data).required_skill_rank == 5

    def test_admin_update_applies_and_clears(self):
        node = models.GatheringNode(
            id=7, location_id=542, node_name="Поляна", category="herb", result_item_id=4712,
            result_quantity_per_gather=1, stamina_per_gather=3, daily_bank_max=10, current_bank=10,
            allow_concurrent_gather=False, is_enabled=True, required_skill_rank=None,
        )
        result = MagicMock()
        result.scalars.return_value.first.return_value = node
        session = MagicMock()
        session.execute = AsyncMock(return_value=result)
        session.commit = AsyncMock()
        session.refresh = AsyncMock()
        with patch("crud._fetch_item_brief", new_callable=AsyncMock, return_value={}):
            data = asyncio.run(crud.update_gathering_node_admin(
                session, 7, schemas.GatheringNodeAdminUpdate(required_skill_rank=4)))
            assert data["required_skill_rank"] == 4
            data = asyncio.run(crud.update_gathering_node_admin(
                session, 7, schemas.GatheringNodeAdminUpdate(required_skill_rank=None)))
            assert data["required_skill_rank"] is None
