"""
FEAT-223 / FEAT-225 — inventory-service: the item read pages («Прочитать»).

* FEAT-225 replaced `items.read_text TEXT` (migration 039) with
  `items.read_pages JSON` = [{"title": str | None, "text": str}] (migration 040,
  backfill + drop of `read_text`, plain columns, no ENUM touched).
* Public / internal `Item` bodies carry only `has_read_text` — the pages are a
  lore spoiler (`GET /inventory/items` and `GET /inventory/{cid}/items` are
  readable without holding the note).
* `ItemAdminRead` (admin item read, create, update) carries `read_pages`;
  `ItemCreate.read_pages` is normalised (D2: strip, blank pages dropped, ≤50
  pages × 3000 chars, title ≤120, [] → NULL); a partial PUT without the key
  keeps the stored pages.
* `PUT /inventory/admin/items/{id}/read-pages` (`items:update`): 401 / 403 /
  404 / 422, stores pages verbatim (XSS / SQL strings included). The FEAT-223
  `/read-text` route is gone.
* D7 prerequisite (FEAT-223): the internal take checks the `operation_key`
  receipt BEFORE counting the bag — a replay after the item is gone is
  `replayed: true`, never a 409 shortage.

State is always read back from the `items` row (silent-failure guard).
"""

import importlib.util
import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text

import auth_http
import models
import schemas
from auth_http import UserRead, get_current_user_via_http
from main import app

AUTH = {"Authorization": "Bearer fake-token"}
INTERNAL_TOKEN = "test-internal-token"
INTERNAL = {"X-Internal-Token": INTERNAL_TOKEN}

NOTE, PLAIN = 50, 51
CID = 1
MISSING = 99999
SECRET = "Встретимся у старого колодца в полночь. Никому ни слова."
SECRET_PAGES = [{"title": "Записка", "text": SECRET}]

EDITOR = UserRead(id=1, username="editor", role="editor",
                  permissions=["items:read", "items:create", "items:update"])


def _me(uid, role, permissions):
    return {"id": uid, "username": f"u{uid}", "role": role, "permissions": list(permissions)}


def _mock_users_me(user):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = user
    return resp


def _as(user):
    app.dependency_overrides[get_current_user_via_http] = lambda: user


def _page(text, title=None):
    return {"title": title, "text": text}


@pytest.fixture(autouse=True)
def _internal_token(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", INTERNAL_TOKEN)


@pytest.fixture()
def items(db_session):
    db_session.add(models.Items(
        id=NOTE, name="Окровавленное письмо", item_type="misc", item_rarity="common",
        item_level=0, max_stack_size=1, is_unique=False,
        description="Смятый листок.", read_pages=SECRET_PAGES,
    ))
    db_session.add(models.Items(
        id=PLAIN, name="Камень", item_type="resource", item_rarity="common",
        item_level=0, max_stack_size=99, is_unique=False,
    ))
    db_session.commit()
    yield db_session
    app.dependency_overrides.pop(get_current_user_via_http, None)


def _row(db, item_id):
    db.expire_all()
    return db.query(models.Items).filter(models.Items.id == item_id).one()


def _set(client, item_id, body, **kw):
    return client.put(f"/inventory/admin/items/{item_id}/read-pages", json=body, **kw)


def _keys(body):
    """Every dict key anywhere in a JSON body."""
    if isinstance(body, dict):
        out = set(body)
        for value in body.values():
            out |= _keys(value)
        return out
    if isinstance(body, list):
        out = set()
        for value in body:
            out |= _keys(value)
        return out
    return set()


def _assert_no_text(body):
    assert SECRET not in str(body)
    assert "read_pages" not in _keys(body)
    assert "read_text" not in _keys(body)


# ===========================================================================
# Model / schema
# ===========================================================================

class TestModelAndSchema:

    def test_column_is_nullable_json(self):
        assert "read_text" not in models.Items.__table__.columns
        col = models.Items.__table__.columns["read_pages"]
        assert col.nullable is True
        assert type(col.type).__name__ == "JSON"
        assert col.type.none_as_null is True

    @pytest.mark.parametrize("value, expected", [
        (None, False), ([], False), ([_page("   \n ")], False), ("junk", False),
        ([{"title": "x"}], False), ([_page("", "Глава")], False),
        ([_page("x")], True), (SECRET_PAGES, True), ([_page(" "), _page("y")], True),
    ])
    def test_has_read_text_property(self, value, expected):
        assert models.Items(read_pages=value).has_read_text is expected

    def test_public_item_schema_has_flag_but_no_pages(self):
        assert "has_read_text" in schemas.Item.__fields__
        for field in ("read_pages", "read_text"):
            assert field not in schemas.Item.__fields__
            assert field not in schemas.ItemBase.__fields__
        assert "read_pages" in schemas.ItemAdminRead.__fields__
        assert "read_text" not in schemas.ItemAdminRead.__fields__

    @pytest.mark.parametrize("raw, stored", [
        (None, None),
        ([], None),
        ([_page("  текст  ")], [_page("текст")]),
        ([_page("  текст  ", "  Глава I  ")], [_page("текст", "Глава I")]),
        ([_page("текст", "   ")], [_page("текст")]),
        ([_page("   "), _page("а"), _page("", "  ")], [_page("а")]),
        ([_page(" ", None)], None),
    ])
    def test_normalize(self, raw, stored):
        assert schemas.normalize_read_pages(raw) == stored

    def test_normalize_limits(self):
        text_max, title_max = schemas.READ_PAGE_TEXT_MAX, schemas.READ_PAGE_TITLE_MAX
        pages = [_page("а" * text_max, "т" * title_max)] * schemas.READ_PAGES_MAX
        assert schemas.normalize_read_pages(pages) == pages
        # surrounding whitespace does not count
        assert schemas.normalize_read_pages([_page("  " + "а" * text_max + "  ")]) == \
            [_page("а" * text_max)]

    @pytest.mark.parametrize("pages, message", [
        ([_page("а")] * 51, "Не больше 50 страниц"),
        ([_page("а"), _page("а" * 3001)], "Страница 2: текст длиннее 3000 символов"),
        ([_page("а", "т" * 121)], "Страница 1: заголовок длиннее 120 символов"),
        ([_page("а"), _page("а"), _page("  ", "Глава")], "Страница 3: нет текста"),
    ])
    def test_normalize_errors_are_russian(self, pages, message):
        with pytest.raises(ValueError) as exc:
            schemas.normalize_read_pages(pages)
        assert str(exc.value) == message


# ===========================================================================
# No leak in public / internal bodies
# ===========================================================================

class TestNoLeak:

    def test_public_list_has_flag_only(self, items, client):
        r = client.get("/inventory/items")
        assert r.status_code == 200, r.text
        rows = {row["id"]: row for row in r.json()}
        assert rows[NOTE]["has_read_text"] is True
        assert rows[PLAIN]["has_read_text"] is False
        for row in rows.values():
            assert "read_pages" not in row
        _assert_no_text(r.json())

    def test_public_card_has_no_text(self, items, client):
        r = client.get(f"/inventory/items/{NOTE}")
        assert r.status_code == 200, r.text
        _assert_no_text(r.json())

    def test_bulk_cards_have_no_text(self, items, client):
        r = client.get(f"/inventory/items/bulk?ids={NOTE},{PLAIN}")
        assert r.status_code == 200, r.text
        _assert_no_text(r.json())

    def test_internal_item_has_flag_only(self, items, client):
        r = client.get(f"/inventory/internal/items/{NOTE}", headers=INTERNAL)
        assert r.status_code == 200, r.text
        assert r.json()["has_read_text"] is True
        _assert_no_text(r.json())

    def test_character_bag_has_flag_only(self, items, client, private_viewer):
        private_viewer(character_id=CID, user_id=1)
        items.add(models.CharacterInventory(character_id=CID, item_id=NOTE, quantity=1))
        items.add(models.CharacterInventory(character_id=CID, item_id=PLAIN, quantity=3))
        items.commit()
        r = client.get(f"/inventory/{CID}/items")
        assert r.status_code == 200, r.text
        by_item = {row["item"]["id"]: row["item"] for row in r.json()}
        assert by_item[NOTE]["has_read_text"] is True
        assert by_item[PLAIN]["has_read_text"] is False
        _assert_no_text(r.json())

    def test_internal_character_bag_has_flag_only(self, items, client):
        items.add(models.CharacterInventory(character_id=CID, item_id=NOTE, quantity=1))
        items.commit()
        r = client.get(f"/inventory/internal/characters/{CID}/items", headers=INTERNAL)
        assert r.status_code == 200, r.text
        assert r.json()[0]["item"]["has_read_text"] is True
        _assert_no_text(r.json())


# ===========================================================================
# Admin read / create / update carry the pages
# ===========================================================================

def _item_body(**extra):
    body = {"name": "Записка", "item_type": "misc", "item_rarity": "common",
            "item_level": 0, "max_stack_size": 1, "is_unique": False}
    body.update(extra)
    return body


def _put_item(client, item_id, body):
    with patch("main.apply_modifiers_in_attributes_service", new_callable=AsyncMock), \
         patch("main._reconcile_perks_async", new_callable=AsyncMock):
        return client.put(f"/inventory/items/{item_id}", json=body)


class TestAdminItemForm:

    def test_admin_read_has_pages(self, items, client):
        _as(EDITOR)
        r = client.get(f"/inventory/admin/items/{NOTE}")
        assert r.status_code == 200, r.text
        assert r.json()["read_pages"] == SECRET_PAGES
        assert r.json()["has_read_text"] is True

    def test_admin_read_without_pages_is_null(self, items, client):
        _as(EDITOR)
        r = client.get(f"/inventory/admin/items/{PLAIN}")
        assert r.status_code == 200, r.text
        assert r.json()["read_pages"] is None and r.json()["has_read_text"] is False

    def test_create_with_pages_strips(self, items, client):
        _as(EDITOR)
        r = client.post("/inventory/items", json=_item_body(read_pages=[
            _page("  Привет из прошлого  ", " Глава I "), _page("  "), _page("Конец"),
        ]))
        assert r.status_code == 201, r.text
        expected = [_page("Привет из прошлого", "Глава I"), _page("Конец")]
        assert r.json()["read_pages"] == expected
        assert r.json()["has_read_text"] is True
        assert _row(items, r.json()["id"]).read_pages == expected

    @pytest.mark.parametrize("pages", [[], [_page("   ")], None])
    def test_create_blank_pages_is_null(self, items, client, pages):
        _as(EDITOR)
        r = client.post("/inventory/items", json=_item_body(read_pages=pages))
        assert r.status_code == 201, r.text
        assert r.json()["read_pages"] is None and r.json()["has_read_text"] is False
        assert _row(items, r.json()["id"]).read_pages is None

    @pytest.mark.parametrize("pages, message", [
        ([_page("а")] * 51, "Не больше 50 страниц"),
        ([_page("а" * 3001)], "Страница 1: текст длиннее 3000 символов"),
        ([_page("а"), _page("а", "т" * 121)], "Страница 2: заголовок длиннее 120 символов"),
        ([{"title": "Глава"}], "Страница 1: нет текста"),
    ])
    def test_create_bad_pages_is_422(self, items, client, pages, message):
        _as(EDITOR)
        r = client.post("/inventory/items", json=_item_body(read_pages=pages))
        assert r.status_code == 422, r.text
        assert message in r.text
        assert items.query(models.Items).filter(models.Items.name == "Записка").count() == 0

    def test_old_read_text_key_is_ignored(self, items, client):
        """The FEAT-223 key is no field any more — it never reaches the row."""
        _as(EDITOR)
        r = client.post("/inventory/items", json=_item_body(read_text="Старый ключ"))
        assert r.status_code == 201, r.text
        assert r.json()["read_pages"] is None
        assert "read_text" not in r.json()

    def test_old_form_put_without_key_keeps_pages(self, items, client):
        _as(EDITOR)
        r = _put_item(client, NOTE, _item_body(name="Окровавленное письмо",
                                                description="Новое описание"))
        assert r.status_code == 200, r.text
        assert r.json()["read_pages"] == SECRET_PAGES
        row = _row(items, NOTE)
        assert row.read_pages == SECRET_PAGES and row.description == "Новое описание"

    def test_put_with_pages_updates(self, items, client):
        _as(EDITOR)
        pages = [_page("Раз"), _page("Два", "II")]
        r = _put_item(client, NOTE, _item_body(name="Окровавленное письмо", read_pages=pages))
        assert r.status_code == 200, r.text
        assert _row(items, NOTE).read_pages == pages

    @pytest.mark.parametrize("pages", [None, []])
    def test_put_with_null_or_empty_clears(self, items, client, pages):
        _as(EDITOR)
        r = _put_item(client, NOTE, _item_body(name="Окровавленное письмо", read_pages=pages))
        assert r.status_code == 200, r.text
        assert r.json()["has_read_text"] is False
        assert _row(items, NOTE).read_pages is None

    def test_cleared_column_is_sql_null(self, items, client):
        """none_as_null: a cleared book is SQL NULL, not the JSON literal 'null'."""
        _as(EDITOR)
        assert _set(client, NOTE, {"read_pages": None}).status_code == 200
        items.expire_all()
        is_null = items.execute(
            text("SELECT read_pages IS NULL FROM items WHERE id = :id"), {"id": NOTE}).scalar()
        assert is_null == 1


# ===========================================================================
# PUT /inventory/admin/items/{id}/read-pages — auth (real auth path)
# ===========================================================================

HACK = {"read_pages": [_page("взлом")]}


class TestReadPagesAuth:

    def test_guest_is_401(self, items, client):
        r = _set(client, NOTE, HACK)
        assert r.status_code == 401, r.text
        assert _row(items, NOTE).read_pages == SECRET_PAGES

    @patch("auth_http.requests.get")
    def test_forged_token_is_401(self, mock_get, items, client):
        rejected = MagicMock(status_code=401)
        rejected.json.return_value = {}
        mock_get.return_value = rejected
        assert _set(client, NOTE, HACK, headers=AUTH).status_code == 401
        assert _row(items, NOTE).read_pages == SECRET_PAGES

    @pytest.mark.parametrize("user", [
        _me(4, "user", []),
        _me(5, "moderator", ["mobs:manage"]),
        _me(6, "editor", ["items:read", "items:create"]),
    ])
    @patch("auth_http.requests.get")
    def test_without_items_update_is_403(self, mock_get, items, client, user):
        mock_get.return_value = _mock_users_me(user)
        r = _set(client, NOTE, HACK, headers=AUTH)
        assert r.status_code == 403, r.text
        assert r.json()["detail"] == "Недостаточно прав"
        assert _row(items, NOTE).read_pages == SECRET_PAGES

    @pytest.mark.parametrize("user", [
        _me(1, "admin", ["items:update"]),
        _me(2, "editor", ["items:update"]),
    ])
    @patch("auth_http.requests.get")
    def test_with_items_update_is_200(self, mock_get, items, client, user):
        mock_get.return_value = _mock_users_me(user)
        r = _set(client, PLAIN, {"read_pages": [_page("Надпись на камне")]}, headers=AUTH)
        assert r.status_code == 200, r.text
        assert _row(items, PLAIN).read_pages == [_page("Надпись на камне")]


# ===========================================================================
# PUT /inventory/admin/items/{id}/read-pages — behaviour
# ===========================================================================

class TestReadPagesRoute:

    def test_set_returns_and_stores(self, items, client):
        _as(EDITOR)
        r = _set(client, PLAIN, {"read_pages": [
            _page("  Высечено: «Иди на север»  ", "  Камень  "), _page("Ниже — стёрто."),
        ]})
        assert r.status_code == 200, r.text
        expected = [_page("Высечено: «Иди на север»", "Камень"), _page("Ниже — стёрто.")]
        assert r.json() == {"item_id": PLAIN, "read_pages": expected, "has_read_text": True}
        assert _row(items, PLAIN).read_pages == expected

    def test_page_order_kept(self, items, client):
        _as(EDITOR)
        pages = [_page(f"Страница {i}", f"Глава {i}") for i in range(1, 6)]
        assert _set(client, PLAIN, {"read_pages": list(reversed(pages))}).status_code == 200
        assert _row(items, PLAIN).read_pages == list(reversed(pages))

    @pytest.mark.parametrize("body", [
        {"read_pages": None}, {"read_pages": []}, {"read_pages": [_page("  ")]}, {},
    ])
    def test_blank_or_null_clears(self, items, client, body):
        _as(EDITOR)
        r = _set(client, NOTE, body)
        assert r.status_code == 200, r.text
        assert r.json()["read_pages"] is None and r.json()["has_read_text"] is False
        assert _row(items, NOTE).read_pages is None

    @pytest.mark.parametrize("payload", [
        "<script>alert('xss')</script>",
        "<img src=x onerror=alert(1)>",
        "'; DROP TABLE items; --",
        "Robert'); DELETE FROM character_inventory WHERE ('1'='1",
    ])
    def test_hostile_text_stored_verbatim(self, items, client, payload):
        _as(EDITOR)
        pages = [_page(payload, payload[:120])]
        r = _set(client, PLAIN, {"read_pages": pages})
        assert r.status_code == 200, r.text
        assert r.json()["read_pages"] == pages
        assert _row(items, PLAIN).read_pages == pages
        # nothing else was harmed
        assert items.query(models.Items).count() == 2
        admin = client.get(f"/inventory/admin/items/{PLAIN}")
        assert admin.json()["read_pages"] == pages

    def test_multiline_text_kept(self, items, client):
        _as(EDITOR)
        text = "Первая строка\n\n  вторая с отступом\nтретья"
        r = _set(client, PLAIN, {"read_pages": [_page(text)]})
        assert r.status_code == 200, r.text
        assert _row(items, PLAIN).read_pages == [_page(text)]

    def test_limits(self, items, client):
        _as(EDITOR)
        full = [_page("я" * schemas.READ_PAGE_TEXT_MAX, "т" * schemas.READ_PAGE_TITLE_MAX)] \
            * schemas.READ_PAGES_MAX
        assert _set(client, PLAIN, {"read_pages": full}).status_code == 200
        for body, message in [
            ({"read_pages": full + [_page("я")]}, "Не больше 50 страниц"),
            ({"read_pages": [_page("я" * 3001)]}, "Страница 1: текст длиннее 3000 символов"),
            ({"read_pages": [_page("я", "т" * 121)]}, "Страница 1: заголовок длиннее 120 символов"),
            ({"read_pages": [_page("я"), _page("", "Глава")]}, "Страница 2: нет текста"),
        ]:
            r = _set(client, PLAIN, body)
            assert r.status_code == 422, r.text
            assert message in r.text
        assert _row(items, PLAIN).read_pages == full

    def test_missing_item_is_404_in_russian(self, items, client):
        _as(EDITOR)
        r = _set(client, MISSING, {"read_pages": [_page("x")]})
        assert r.status_code == 404
        assert r.json()["detail"] == "Предмет не найден"

    @pytest.mark.parametrize("body", [
        {"read_pages": [_page("x")], "name": "Переименовать"},
        {"read_text": "x"},
        {"read_pages": "x"},
        {"read_pages": [["a"]]},
    ])
    def test_bad_body_is_422(self, items, client, body):
        _as(EDITOR)
        r = _set(client, NOTE, body)
        assert r.status_code == 422, r.text
        row = _row(items, NOTE)
        assert row.read_pages == SECRET_PAGES and row.name == "Окровавленное письмо"

    def test_non_int_id_is_422(self, items, client):
        _as(EDITOR)
        assert _set(client, "abc", {"read_pages": [_page("x")]}).status_code == 422

    def test_touches_only_read_pages(self, items, client):
        _as(EDITOR)
        before = _row(items, NOTE)
        snapshot = (before.name, before.description, before.item_type, before.admin_ready)
        assert _set(client, NOTE, {"read_pages": [_page("Новый текст")]}).status_code == 200
        after = _row(items, NOTE)
        assert (after.name, after.description, after.item_type, after.admin_ready) == snapshot

    def test_db_error_rolls_back_with_russian_500(self, items, client):
        _as(EDITOR)
        with patch.object(items, "commit", side_effect=RuntimeError("boom")):
            r = _set(client, NOTE, {"read_pages": [_page("Новый текст")]})
        assert r.status_code == 500
        assert r.json()["detail"] == "Внутренняя ошибка сервера"
        assert "boom" not in r.text
        assert _row(items, NOTE).read_pages == SECRET_PAGES

    def test_route_renamed(self):
        paths = [getattr(r, "path", "") for r in app.routes]
        assert "/inventory/admin/items/{item_id}/read-pages" in paths
        assert "/inventory/admin/items/{item_id}/read-text" not in paths


# ===========================================================================
# D7 prerequisite: the take checks the operation key before the quantity
# ===========================================================================

class TestTakeChecksKeyBeforeQuantity:

    def _take(self, client, key, qty=1):
        return client.post(
            f"/inventory/internal/characters/{CID}/items/take",
            json={"operation_key": key, "items": [{"item_id": NOTE, "quantity": qty}]},
            headers=INTERNAL,
        )

    def _bag(self, db):
        db.expire_all()
        return sum(r.quantity for r in db.query(models.CharacterInventory)
                   .filter_by(character_id=CID, item_id=NOTE))

    def test_replay_after_the_item_is_gone_is_replayed_not_shortage(self, items, client):
        items.add(models.CharacterInventory(character_id=CID, item_id=NOTE, quantity=1))
        items.commit()
        key = "quest_item_take:0b7c1d2e-0000-4000-8000-000000000001"

        first = self._take(client, key)
        assert first.status_code == 200, first.text
        assert first.json()["replayed"] is False
        assert self._bag(items) == 0

        # The bag is empty now — a quantity-first check would answer 409.
        again = self._take(client, key)
        assert again.status_code == 200, again.text
        assert again.json() == {"taken": [{"item_id": NOTE, "quantity": 1}], "replayed": True}
        assert self._bag(items) == 0

    def test_never_taken_key_on_empty_bag_is_shortage(self, items, client):
        key = "quest_item_take:0b7c1d2e-0000-4000-8000-000000000002"
        r = self._take(client, key)
        assert r.status_code == 409, r.text
        assert r.json()["shortages"] == [{"item_id": NOTE, "required": 1, "held": 0}]
        # no receipt: the same key takes the note once it is in the bag
        items.add(models.CharacterInventory(character_id=CID, item_id=NOTE, quantity=1))
        items.commit()
        r = self._take(client, key)
        assert r.status_code == 200 and r.json()["replayed"] is False
        assert self._bag(items) == 0

    def test_refund_key_gives_back_exactly_once(self, items, client):
        """take → refund (grant with its own key) → refund retry adds nothing."""
        items.add(models.CharacterInventory(character_id=CID, item_id=NOTE, quantity=1))
        items.commit()
        assert self._take(client, "quest_item_take:op-3").status_code == 200
        refund = {"item_id": NOTE, "quantity": 1, "operation_key": "quest_item_refund:op-3"}
        for _ in range(2):
            r = client.post(f"/inventory/internal/characters/{CID}/items",
                            json=refund, headers=INTERNAL)
            assert r.status_code == 200, r.text
        assert self._bag(items) == 1


# ===========================================================================
# Migration 039
# ===========================================================================

_VERSIONS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "alembic", "versions")
_MIGRATION = "039_item_read_text.py"


def _load_039():
    path = os.path.join(_VERSIONS_DIR, _MIGRATION)
    spec = importlib.util.spec_from_file_location("mig_039_item_read_text", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestMigration039:

    def test_revision_chain(self):
        m = _load_039()
        assert m.revision == "039_item_read_text"
        assert m.down_revision == "038_item_op_receipts"
        assert len(m.revision) <= 32
        assert os.path.exists(os.path.join(_VERSIONS_DIR, "038_item_op_receipts.py"))

    def test_040_is_the_only_head(self):
        revisions, downs = set(), set()
        for name in os.listdir(_VERSIONS_DIR):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(_VERSIONS_DIR, name), encoding="utf-8") as f:
                src = f.read()
            for line in src.splitlines():
                if line.startswith("revision = "):
                    revisions.add(line.split("=", 1)[1].strip().strip("'\""))
                if line.startswith("down_revision = "):
                    downs.add(line.split("=", 1)[1].strip().strip("'\""))
        assert revisions - downs == {"046_choice_chest"}  # FEAT-278 moved the head

    def test_upgrade_adds_nullable_text_idempotently(self):
        m = _load_039()
        added = []
        with patch.object(m, "_has_column", return_value=False), \
             patch.object(m.op, "add_column", side_effect=lambda t, c: added.append((t, c))):
            m.upgrade()
        assert [(t, c.name) for t, c in added] == [("items", "read_text")]
        col = added[0][1]
        assert col.nullable is True
        assert type(col.type).__name__ == "Text"

        added.clear()
        with patch.object(m, "_has_column", return_value=True), \
             patch.object(m.op, "add_column", side_effect=lambda t, c: added.append((t, c))):
            m.upgrade()
        assert added == []

    def test_downgrade_drops_the_column(self):
        m = _load_039()
        dropped = []
        with patch.object(m, "_has_column", return_value=True), \
             patch.object(m.op, "drop_column", side_effect=lambda t, c: dropped.append((t, c))):
            m.downgrade()
        assert dropped == [("items", "read_text")]
        dropped.clear()
        with patch.object(m, "_has_column", return_value=False), \
             patch.object(m.op, "drop_column", side_effect=lambda t, c: dropped.append((t, c))):
            m.downgrade()
        assert dropped == []

    def test_no_enum_or_item_type_touched(self):
        with open(os.path.join(_VERSIONS_DIR, _MIGRATION), encoding="utf-8") as f:
            src = f.read()
        code = src.split('"""', 2)[2]
        assert "Enum" not in code and "alter_column" not in code and "item_type" not in code


# ===========================================================================
# Migration 040 — read_text → read_pages
# ===========================================================================

def _load_040():
    path = os.path.join(_VERSIONS_DIR, "040_item_read_pages.py")
    spec = importlib.util.spec_from_file_location("mig_040_item_read_pages", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Bind:
    """Records the backfill SQL of a migration and serves canned SELECT rows."""

    def __init__(self, rows):
        self.rows, self.updates = rows, []

    def execute(self, clause, params=None):
        sql = str(clause)
        if sql.lstrip().upper().startswith("SELECT"):
            result = MagicMock()
            result.fetchall.return_value = self.rows
            return result
        self.updates.append((sql, params))
        return MagicMock()


class TestMigration040:

    def test_revision_chain(self):
        m = _load_040()
        assert m.revision == "040_item_read_pages"
        assert m.down_revision == "039_item_read_text"
        assert len(m.revision) <= 32

    @pytest.mark.parametrize("text, pages", [
        (None, []), ("", []), ("   \n ", []),
        ("  коротко  ", ["коротко"]),
        ("а" * 3000, ["а" * 3000]),
    ])
    def test_split_short(self, text, pages):
        assert _load_040().split_read_text(text) == pages

    def test_split_prefers_blank_line_then_line_then_space(self):
        m = _load_040()
        para = "слово " * 300                     # 1800 chars
        text = para + "\n\n" + para + "\n" + para
        pages = m.split_read_text(text)
        assert all(len(p) <= 3000 for p in pages)
        assert pages[0] == para.strip()          # cut at the blank line
        assert "".join(pages).replace(" ", "").replace("\n", "") == \
            text.replace(" ", "").replace("\n", "")

        one_line = ("слово " * 1000).strip()       # only spaces
        pages = m.split_read_text(one_line)
        assert all(len(p) <= 3000 for p in pages) and len(pages) == 2
        assert all(p == p.strip() for p in pages)
        assert " ".join(pages) == one_line

    def test_split_hard_cut_without_separators(self):
        pages = _load_040().split_read_text("я" * 7001)
        assert [len(p) for p in pages] == [3000, 3000, 1001]

    def test_text_to_pages_and_back(self):
        m = _load_040()
        assert m.text_to_pages("  ") is None
        assert m.text_to_pages("Сожги это письмо.") == [_page("Сожги это письмо.")]
        pages = [_page("Раз", "Глава I"), _page("Два"), _page("  ", "  ")]
        assert m.pages_to_text(pages) == "Глава I\n\nРаз\n\nДва"
        assert m.pages_to_text(json.dumps(pages, ensure_ascii=False)) == "Глава I\n\nРаз\n\nДва"
        assert m.pages_to_text([_page("я" * 3000)] * 3) == ("я" * 3000 + "\n\n" + "я" * 3000)[:5000]
        for junk in (None, "not json", 5, [], ["x"], [_page("  ")]):
            assert m.pages_to_text(junk) is None

    def test_upgrade_backfills_then_drops(self):
        m = _load_040()
        bind = _Bind([(7, "Сожги это письмо."), (8, "   ")])
        added, dropped = [], []
        with patch.object(m, "_has_column", side_effect=lambda t, c: c == "read_text"), \
             patch.object(m.op, "get_bind", return_value=bind), \
             patch.object(m.op, "add_column", side_effect=lambda t, c: added.append((t, c))), \
             patch.object(m.op, "drop_column", side_effect=lambda t, c: dropped.append((t, c))):
            m.upgrade()
        assert [(t, c.name) for t, c in added] == [("items", "read_pages")]
        assert type(added[0][1].type).__name__ == "JSON" and added[0][1].nullable is True
        assert len(bind.updates) == 1
        sql, params = bind.updates[0]
        assert "read_pages" in sql and params["id"] == 7
        assert json.loads(params["pages"]) == [_page("Сожги это письмо.")]
        assert dropped == [("items", "read_text")]

    def test_upgrade_is_idempotent(self):
        m = _load_040()
        added, dropped = [], []
        with patch.object(m, "_has_column", side_effect=lambda t, c: c == "read_pages"), \
             patch.object(m.op, "add_column", side_effect=lambda t, c: added.append((t, c))), \
             patch.object(m.op, "drop_column", side_effect=lambda t, c: dropped.append((t, c))):
            m.upgrade()
        assert added == [] and dropped == []

    def test_downgrade_restores_text_then_drops(self):
        m = _load_040()
        stored = json.dumps([_page("Раз", "Глава I"), _page("Два")], ensure_ascii=False)
        bind = _Bind([(7, stored), (8, "[]")])
        added, dropped = [], []
        with patch.object(m, "_has_column", side_effect=lambda t, c: c == "read_pages"), \
             patch.object(m.op, "get_bind", return_value=bind), \
             patch.object(m.op, "add_column", side_effect=lambda t, c: added.append((t, c))), \
             patch.object(m.op, "drop_column", side_effect=lambda t, c: dropped.append((t, c))):
            m.downgrade()
        assert [(t, c.name) for t, c in added] == [("items", "read_text")]
        assert type(added[0][1].type).__name__ == "Text"
        assert bind.updates == [(bind.updates[0][0], {"text": "Глава I\n\nРаз\n\nДва", "id": 7})]
        assert dropped == [("items", "read_pages")]

    def test_no_enum_or_item_type_touched(self):
        with open(os.path.join(_VERSIONS_DIR, "040_item_read_pages.py"), encoding="utf-8") as f:
            src = f.read()
        code = src.split('"""', 2)[2]
        assert "Enum" not in code and "alter_column" not in code and "item_type" not in code
