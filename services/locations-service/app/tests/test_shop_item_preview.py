"""Shop item preview: `GET /locations/npcs/{npc_id}/shop/{shop_item_id}/item`.

A good openly on sale shows its catalogue template stats (the public item card hides
them, FEAT-171). The route reads the full template from inventory-service's internal
twin with the service token and returns only the buyer-facing whitelist.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

NPC_ID = 5
SHOP_ITEM_ID = 11
ITEM_ID = 3
PATH = f"/locations/npcs/{NPC_ID}/shop/{SHOP_ITEM_ID}/item"


def _row(npc_id=NPC_ID, is_active=True):
    return SimpleNamespace(id=SHOP_ITEM_ID, npc_id=npc_id, item_id=ITEM_ID, is_active=is_active)


def _template():
    """What inventory-service's internal twin answers — including fields the preview must drop."""
    return {
        "id": ITEM_ID,
        "name": "Меч стражника",
        "description": "Простой надёжный клинок",
        "image": "https://img/sword.png",
        "full_image": None,
        "item_type": "weapon",
        "item_rarity": "common",
        "item_level": 5,
        "weapon_subclass": "sword",
        "armor_subclass": None,
        "max_durability": 100,
        "socket_count": 1,
        "strength_modifier": 3,
        "res_physical_modifier": 1.5,
        "health_recovery": 10,
        "effects": [{"id": 1, "target_side": "enemy", "effect_name": "Bleeding", "chance": 20,
                     "duration": 2, "magnitude": 3.0, "secondary_magnitude": None, "attribute_key": None}],
        "damage_entries": [{"id": 2, "damage_type": "physical", "amount": 4.0, "weapon_slot": "main_weapon",
                            "target_side": "enemy", "chance": 100, "aoe_shape": "single",
                            "aoe_falloff": 50, "aoe_max_targets": 3}],
        "xp_buffs": [],
        # must never leave the service
        "price": 999,
        "is_stolen": True,
        "bale_group": "weapons",
        "blueprint_recipe_id": 77,
        "has_read_text": True,
    }


def _http_client(response=None, error=None):
    """httpx.AsyncClient double recording the GET."""
    client = MagicMock()
    if error is not None:
        client.get = AsyncMock(side_effect=error)
    else:
        client.get = AsyncMock(return_value=response)
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=client)
    ctx.__aexit__ = AsyncMock(return_value=False)
    return ctx, client


def _response(status, body=None):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body
    return resp


@patch("crud.get_shop_item_by_id", new_callable=AsyncMock)
class TestShopItemPreview:
    def test_happy_path_returns_whitelisted_template(self, mock_row, client):
        mock_row.return_value = _row()
        ctx, http = _http_client(_response(200, _template()))
        with patch("main.httpx.AsyncClient", return_value=ctx):
            resp = client.get(PATH)

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["shop_item_id"] == SHOP_ITEM_ID
        assert body["npc_id"] == NPC_ID
        assert body["item_id"] == ITEM_ID
        assert body["name"] == "Меч стражника"
        assert body["weapon_subclass"] == "sword"
        assert body["strength_modifier"] == 3
        assert body["res_physical_modifier"] == 1.5
        assert body["health_recovery"] == 10
        assert body["max_durability"] == 100
        assert body["socket_count"] == 1
        assert body["effects"][0]["effect_name"] == "Bleeding"
        assert body["damage_entries"][0]["amount"] == 4.0
        for hidden in ("price", "is_stolen", "bale_group", "blueprint_recipe_id", "has_read_text", "id"):
            assert hidden not in body, hidden

        url = http.get.call_args.args[0]
        assert url.endswith(f"/inventory/internal/items/{ITEM_ID}"), url
        headers = http.get.call_args.kwargs["headers"]
        assert "X-Internal-Token" in headers

    def test_preview_carries_damage_type_and_drink_flag(self, mock_row, client):
        """FEAT-273: «Тип урона» of a weapon; FEAT-272: a drink reads «Напиток»."""
        mock_row.return_value = _row()
        template = {**_template(), "primary_damage_type": "catting", "is_food": True, "is_drink": True}
        ctx, _ = _http_client(_response(200, template))
        with patch("main.httpx.AsyncClient", return_value=ctx):
            body = client.get(PATH).json()
        assert body["primary_damage_type"] == "catting"
        assert body["is_drink"] is True
        ctx, _ = _http_client(_response(200, _template()))
        with patch("main.httpx.AsyncClient", return_value=ctx):
            body = client.get(PATH).json()
        assert body["primary_damage_type"] is None and body["is_drink"] is False

    def test_wrong_npc_is_404(self, mock_row, client):
        mock_row.return_value = _row(npc_id=NPC_ID + 1)
        with patch("main.httpx.AsyncClient") as http_cls:
            resp = client.get(PATH)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Товар в магазине не найден"
        http_cls.assert_not_called()

    def test_inactive_row_is_404(self, mock_row, client):
        mock_row.return_value = _row(is_active=False)
        with patch("main.httpx.AsyncClient") as http_cls:
            resp = client.get(PATH)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Товар в магазине не найден"
        http_cls.assert_not_called()

    def test_missing_row_is_404(self, mock_row, client):
        mock_row.return_value = None
        resp = client.get(PATH)
        assert resp.status_code == 404

    def test_inventory_down_is_clean_502(self, mock_row, client):
        mock_row.return_value = _row()
        ctx, _ = _http_client(error=httpx.ConnectError("boom"))
        with patch("main.httpx.AsyncClient", return_value=ctx):
            resp = client.get(PATH)
        assert resp.status_code == 502
        assert resp.json()["detail"] == "Не удалось загрузить характеристики предмета"
        assert "boom" not in resp.text

    def test_inventory_5xx_is_clean_502(self, mock_row, client):
        mock_row.return_value = _row()
        ctx, _ = _http_client(_response(500, {"detail": "Traceback secret"}))
        with patch("main.httpx.AsyncClient", return_value=ctx):
            resp = client.get(PATH)
        assert resp.status_code == 502
        assert "secret" not in resp.text

    def test_deleted_item_is_404(self, mock_row, client):
        mock_row.return_value = _row()
        ctx, _ = _http_client(_response(404, {"detail": "Предмет не найден"}))
        with patch("main.httpx.AsyncClient", return_value=ctx):
            resp = client.get(PATH)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Предмет не найден"

    @pytest.mark.parametrize("bad_id", ["abc", "1;DROP TABLE items"])
    def test_non_numeric_ids_are_422(self, mock_row, client, bad_id):
        resp = client.get(f"/locations/npcs/{NPC_ID}/shop/{bad_id}/item")
        assert resp.status_code == 422
        mock_row.assert_not_called()


# ---------------------------------------------------------------------------
# The shop list carries the item subclasses (class/subclass warning without a preview)
# ---------------------------------------------------------------------------
def _list_row(**extra):
    row = {
        "id": SHOP_ITEM_ID, "npc_id": NPC_ID, "item_id": ITEM_ID, "buy_price": 20, "sell_price": 10,
        "base_buy_price": 20, "base_sell_price": 10, "stock": None, "in_stock": True, "market": False,
        "price_level": "normal", "living": False, "is_active": True, "created_at": None,
        "item_name": "Меч", "item_image": None, "item_rarity": "common", "item_type": "weapon",
    }
    row.update(extra)
    return row


@patch("crud.get_npc_shop_items_player", new_callable=AsyncMock)
class TestShopListSubclasses:
    def test_public_list_has_subclass_fields(self, mock_items, client):
        mock_items.return_value = [_list_row(weapon_subclass="sword", armor_subclass=None)]
        resp = client.get(f"/locations/npcs/{NPC_ID}/shop")
        assert resp.status_code == 200, resp.text
        body = resp.json()[0]
        assert body["item_type"] == "weapon"
        assert body["weapon_subclass"] == "sword"
        assert body["armor_subclass"] is None
        assert "discounted_buy_price" not in body          # still the guest view

    def test_weapon_row_carries_damage_type(self, mock_items, client):
        """FEAT-273: «Тип урона» on the shop card."""
        mock_items.return_value = [_list_row(weapon_subclass="sword", primary_damage_type="piercing")]
        body = client.get(f"/locations/npcs/{NPC_ID}/shop").json()[0]
        assert body["primary_damage_type"] == "piercing"

    def test_rows_without_subclass_keys_stay_valid(self, mock_items, client):
        """Backward compatible: a row (or test double) without the new keys gives nulls."""
        obj = MagicMock()
        for key, value in _list_row(item_type="body").items():
            setattr(obj, key, value)
        mock_items.return_value = [_list_row(item_type="ring"), obj]
        resp = client.get(f"/locations/npcs/{NPC_ID}/shop")
        assert resp.status_code == 200, resp.text
        for body in resp.json():
            assert body["weapon_subclass"] is None
            assert body["armor_subclass"] is None
            assert body["primary_damage_type"] is None
