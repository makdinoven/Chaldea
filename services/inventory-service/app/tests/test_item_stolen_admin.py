"""FEAT-229: «Краденое» in the item editor — `items.is_stolen` + `items.bale_group` editable by admins.

A stolen item is sold only to a fence (locations-service), which buys it by its goods group, so:

- a stolen item needs one of the 12 economy goods groups (422 in Russian otherwise);
- a non-stolen item keeps no group;
- an omitted (or null) `is_stolen` on PUT leaves the stored marks alone (old clients keep working);
- the admin read, the admin list rows and the public list filter `?is_stolen=` carry the marks.
"""

from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

import auth_http
import models
import schemas

HEADERS = {"Authorization": "Bearer admin-token"}
ADMIN = {"id": 1, "username": "admin", "role": "admin",
         "permissions": ["items:create", "items:update", "items:read"]}
TOKEN = "test-internal-token"


def _auth_ok():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = ADMIN
    return resp


def _body(**overrides):
    body = {"name": "Ящик посылок (краденое)", "item_level": 0, "item_type": "resource",
            "item_rarity": "common", "max_stack_size": 99, "is_unique": False, "price": 40}
    body.update(overrides)
    return body


def _post(client, body):
    with patch("auth_http.requests.get", return_value=_auth_ok()):
        return client.post("/inventory/items", json=body, headers=HEADERS)


def _put(client, item_id, body):
    with patch("auth_http.requests.get", return_value=_auth_ok()):
        return client.put(f"/inventory/items/{item_id}", json=body, headers=HEADERS)


def _admin_get(client, item_id):
    with patch("auth_http.requests.get", return_value=_auth_ok()):
        return client.get(f"/inventory/admin/items/{item_id}", headers=HEADERS)


def _admin_list(client):
    with patch("auth_http.requests.get", return_value=_auth_ok()):
        return client.get("/inventory/admin/items", headers=HEADERS)


def _stored(db, item_id):
    db.expire_all()
    item = db.query(models.Items).get(item_id)
    return bool(item.is_stolen), item.bale_group


@pytest.fixture(autouse=True)
def _internal_token(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)


class TestSchema:

    def test_groups_mirror_the_economy(self):
        assert len(schemas.STOLEN_GOODS_GROUPS) == 12
        assert {"food", "magic", "household", "hides_textiles"} <= set(schemas.STOLEN_GOODS_GROUPS)

    def test_fields_are_optional(self):
        item = schemas.ItemCreate(**_body())
        assert item.is_stolen is None and item.bale_group is None
        assert "is_stolen" not in item.dict(exclude_unset=True)

    @pytest.mark.parametrize("raw,expected", [("magic", "magic"), ("  food ", "food"), ("", None), (None, None)])
    def test_group_normalised(self, raw, expected):
        assert schemas.ItemCreate(**_body(bale_group=raw)).bale_group == expected

    @pytest.mark.parametrize("bad", ["gold", "MAGIC", "food; DROP TABLE items;--", "<script>"])
    def test_unknown_group_rejected(self, bad):
        with pytest.raises(ValidationError) as exc:
            schemas.ItemCreate(**_body(bale_group=bad))
        assert schemas.MSG_BALE_GROUP_UNKNOWN in str(exc.value)

    def test_marks_problem(self):
        assert schemas.stolen_marks_problem(False, None) is None
        assert schemas.stolen_marks_problem(True, "wood") is None
        assert schemas.stolen_marks_problem(True, None) == schemas.MSG_STOLEN_NEEDS_GROUP
        assert schemas.stolen_marks_problem(True, "gold") == schemas.MSG_BALE_GROUP_UNKNOWN

    def test_admin_list_row_has_the_marks(self):
        assert {"is_stolen", "bale_group"} <= set(schemas.ItemAdminListRow.__fields__)


class TestRoutes:

    def test_create_stolen_and_read_back(self, client, db_session):
        resp = _post(client, _body(is_stolen=True, bale_group="household"))
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert (data["is_stolen"], data["bale_group"]) == (True, "household")
        assert _stored(db_session, data["id"]) == (True, "household")
        admin = _admin_get(client, data["id"]).json()
        assert (admin["is_stolen"], admin["bale_group"]) == (True, "household")

    def test_create_stolen_without_group_is_422_and_writes_nothing(self, client, db_session):
        before = db_session.query(models.Items).count()
        resp = _post(client, _body(is_stolen=True))
        assert resp.status_code == 422
        assert resp.json()["detail"] == schemas.MSG_STOLEN_NEEDS_GROUP
        db_session.expire_all()
        assert db_session.query(models.Items).count() == before

    def test_create_plain_item_drops_a_group(self, client, db_session):
        data = _post(client, _body(name="Ящик", bale_group="wood")).json()
        assert (data["is_stolen"], data["bale_group"]) == (False, None)

    def test_mark_an_existing_item_stolen_then_clear(self, client, db_session):
        item_id = _post(client, _body(name="Посылка")).json()["id"]
        resp = _put(client, item_id, _body(name="Посылка", is_stolen=True, bale_group="magic"))
        assert resp.status_code == 200, resp.text
        assert _stored(db_session, item_id) == (True, "magic")
        resp = _put(client, item_id, _body(name="Посылка", is_stolen=False))
        assert resp.status_code == 200, resp.text
        assert _stored(db_session, item_id) == (False, None)

    def test_partial_put_keeps_the_marks(self, client, db_session):
        item_id = _post(client, _body(is_stolen=True, bale_group="tools")).json()["id"]
        assert _put(client, item_id, _body(description="Ворованное")).status_code == 200
        assert _stored(db_session, item_id) == (True, "tools")
        assert _put(client, item_id, _body(is_stolen=None)).status_code == 200  # null = unchanged
        assert _stored(db_session, item_id) == (True, "tools")

    def test_put_stolen_without_group_is_422_and_keeps_the_row(self, client, db_session):
        item_id = _post(client, _body(name="Письмо")).json()["id"]
        resp = _put(client, item_id, _body(name="Письмо", is_stolen=True))
        assert resp.status_code == 422
        assert resp.json()["detail"] == schemas.MSG_STOLEN_NEEDS_GROUP
        assert _stored(db_session, item_id) == (False, None)

    def test_put_clearing_the_group_of_a_stolen_item_is_422(self, client, db_session):
        item_id = _post(client, _body(is_stolen=True, bale_group="food")).json()["id"]
        resp = _put(client, item_id, _body(bale_group=""))
        assert resp.status_code == 422
        assert _stored(db_session, item_id) == (True, "food")

    def test_put_unknown_group_is_422(self, client, db_session):
        item_id = _post(client, _body(is_stolen=True, bale_group="food")).json()["id"]
        assert _put(client, item_id, _body(bale_group="gold")).status_code == 422
        assert _stored(db_session, item_id) == (True, "food")

    def test_admin_list_and_public_filter(self, client, db_session):
        stolen = _post(client, _body(is_stolen=True, bale_group="armor")).json()["id"]
        plain = _post(client, _body(name="Обычный ящик")).json()["id"]
        rows = {r["id"]: r for r in _admin_list(client).json()}
        assert (rows[stolen]["is_stolen"], rows[stolen]["bale_group"]) == (True, "armor")
        assert (rows[plain]["is_stolen"], rows[plain]["bale_group"]) == (False, None)
        only = [i["id"] for i in client.get("/inventory/items", params={"is_stolen": "true", "page_size": 500}).json()]
        assert stolen in only and plain not in only
        none = [i["id"] for i in client.get("/inventory/items", params={"is_stolen": "false", "page_size": 500}).json()]
        assert plain in none and stolen not in none

    def test_update_needs_permission(self, client, db_session):
        item_id = _post(client, _body(name="Чужое")).json()["id"]
        user = {"id": 2, "username": "u", "role": "user", "permissions": []}
        resp = MagicMock(status_code=200)
        resp.json.return_value = user
        with patch("auth_http.requests.get", return_value=resp):
            r = client.put(f"/inventory/items/{item_id}", json=_body(name="Чужое", is_stolen=True, bale_group="food"),
                           headers=HEADERS)
        assert r.status_code == 403
        assert _stored(db_session, item_id) == (False, None)
