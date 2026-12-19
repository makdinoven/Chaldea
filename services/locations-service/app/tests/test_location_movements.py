"""FEAT-250 task #7 — the movement feed on a real aiosqlite database: the internal batch write (auth, shape, rows,
retention), the public feed (24 h window, order, limit, rendering, deleted locations), `posts/last-id`, the
favourites arrival notices fed by the batch, the `name_genitive` admin field (set / clear / rename clears) and
migration 087 (revision, index before FK, the anchored auto-post cleanup)."""

import asyncio
import contextlib
import importlib.util
import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import BigInteger, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import movement_feed  # noqa: E402
import movement_notify  # noqa: E402
import movement_text as mt  # noqa: E402
import schemas  # noqa: E402
from database import get_db  # noqa: E402

VERSIONS = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")
TOKEN = "feat250-token"
HEADERS = {"X-Internal-Token": TOKEN}
HILL, PORT, OTHER = 1, 2, 3
SCAR, ADA, ONO, NPC = 10, 11, 12, 13
SQLI = "'; DROP TABLE location_movements; --"


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


_DDL = (
    "CREATE TABLE Locations (id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_genitive TEXT)",
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT, avatar TEXT, sex TEXT, user_id INTEGER, "
    "is_npc INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE location_favorites (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, location_id INTEGER)",
    "CREATE TABLE posts (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER, location_id INTEGER, "
    "content TEXT)",
)


@pytest.fixture()
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'feat250.db'}", poolclass=NullPool)
    async with engine.begin() as conn:
        for ddl in _DDL:
            await conn.execute(text(ddl))
        await conn.run_sync(models.LocationMovement.__table__.create)
        await conn.execute(text("INSERT INTO Locations (id, name, name_genitive) VALUES "
                                "(1, 'Холм Эха', NULL), (2, 'Порт', 'Порта'), (3, 'Хопфенау', NULL)"))
        await conn.execute(text(
            "INSERT INTO characters (id, name, avatar, sex, user_id, is_npc) VALUES "
            "(10, 'Шрам', 'a.png', 'male', 100, 0), (11, 'Ада', NULL, 'female', 101, 0), "
            "(12, 'Оно', NULL, 'genderless', NULL, 0), (13, 'Стражник', NULL, 'male', NULL, 1)"))
    maker = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", TOKEN)


@pytest.fixture()
def sent(monkeypatch):
    """The favourites notices the batch would send (a fresh notifier, no timers, no RabbitMQ)."""
    out = []
    notifier = movement_notify.ArrivalNotifier(sender=lambda uid, msg: out.append((uid, msg)),
                                               scheduler=lambda delay, cb: None)
    monkeypatch.setattr(movement_notify, "notifier", notifier)
    return out


@contextlib.asynccontextmanager
async def _api(db):
    async def _session():
        yield db

    main.app.dependency_overrides[get_db] = _session
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as c:
            yield c
    finally:
        main.app.dependency_overrides.pop(get_db, None)


def _move(cid, src, dst, kind="walk", announced=False):
    return {"character_id": cid, "from_location_id": src, "to_location_id": dst, "kind": kind,
            "announced": announced}


async def _rows(db):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT location_id, character_id, direction, kind, other_location_id FROM location_movements "
        "ORDER BY id"))).fetchall()]


async def _batch(db, moves, headers=HEADERS):
    async with _api(db) as c:
        return await c.post("/locations/internal/movements/batch", json={"moves": moves}, headers=headers)


# ═══════════════════════════════════════════════════════════════════════════════ batch write

class TestBatchAuthAndShape:

    async def test_no_token_401(self, db):
        r = await _batch(db, [_move(SCAR, HILL, PORT)], headers={})
        assert r.status_code == 401
        assert await _rows(db) == []

    async def test_wrong_token_401(self, db):
        r = await _batch(db, [_move(SCAR, HILL, PORT)], headers={"X-Internal-Token": "nope"})
        assert r.status_code == 401

    async def test_unconfigured_token_503(self, db, monkeypatch):
        monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "")
        r = await _batch(db, [_move(SCAR, HILL, PORT)])
        assert r.status_code == 503

    @pytest.mark.parametrize("moves", [
        [],
        [_move(SCAR, HILL, PORT)] * 501,
        [_move(0, HILL, PORT)],
        [_move(SCAR, 0, PORT)],
        [_move(SCAR, HILL, PORT, kind="x" * 17)],
    ])
    async def test_bad_shape_422(self, db, moves):
        assert (await _batch(db, moves)).status_code == 422


class TestBatchRows:

    async def test_walk_writes_leave_and_arrive_with_the_other_location(self, db, sent):
        r = await _batch(db, [_move(SCAR, HILL, PORT)])
        assert r.status_code == 200 and r.json() == {"written": 2}
        assert await _rows(db) == [(HILL, SCAR, "leave", "walk", PORT), (PORT, SCAR, "arrive", "walk", HILL)]

    async def test_exotic_has_no_other_location(self, db, sent):
        await _batch(db, [_move(SCAR, HILL, PORT, kind="teleport")])
        assert await _rows(db) == [(HILL, SCAR, "leave", "teleport", None), (PORT, SCAR, "arrive", "teleport", None)]

    async def test_unknown_kind_is_stored_as_appear(self, db, sent):
        await _batch(db, [_move(SCAR, HILL, PORT, kind=SQLI[:16])])
        assert {r[3] for r in await _rows(db)} == {"appear"}

    async def test_missing_location_is_dropped(self, db, sent):
        r = await _batch(db, [_move(SCAR, 999, PORT)])
        assert r.json() == {"written": 1}
        assert await _rows(db) == [(PORT, SCAR, "arrive", "walk", 999)]

    async def test_first_placement_only_arrives(self, db, sent):
        await _batch(db, [_move(SCAR, None, HILL, kind="appear")])
        assert await _rows(db) == [(HILL, SCAR, "arrive", "appear", None)]

    async def test_same_location_writes_nothing(self, db, sent):
        r = await _batch(db, [_move(SCAR, HILL, HILL)])
        assert r.json() == {"written": 0} and await _rows(db) == []

    async def test_retention_deletes_only_old_rows(self, db):
        now = datetime(2026, 12, 19, 12, 0, 0)
        old = now - timedelta(days=movement_feed.RETENTION_DAYS, seconds=1)
        young = now - timedelta(days=movement_feed.RETENTION_DAYS - 1)
        for at in (old, young):
            await db.execute(text(
                "INSERT INTO location_movements (location_id, character_id, direction, kind, created_at) "
                "VALUES (1, 10, 'arrive', 'appear', :at)"), {"at": at})
        await db.commit()
        moves = [schemas.MovementBatchItem(**_move(ADA, HILL, PORT))]
        written, _ = await movement_feed.record_batch(db, moves, now=now)
        left = [r[0] for r in (await db.execute(text("SELECT created_at FROM location_movements"))).fetchall()]
        assert written == 2 and len(left) == 3
        assert not any(str(v).startswith(str(old)[:19]) for v in left)


# ═══════════════════════════════════════════════════════════════════════════════ public feed

async def _insert(db, loc, cid, direction="arrive", kind="walk", other=None, at=None):
    await db.execute(text(
        "INSERT INTO location_movements (location_id, character_id, direction, kind, other_location_id, created_at) "
        "VALUES (:l, :c, :d, :k, :o, :at)"),
        {"l": loc, "c": cid, "d": direction, "k": kind, "o": other, "at": at or datetime.utcnow()})
    await db.commit()


class TestFeed:

    async def test_newest_first_with_rendered_parts(self, db):
        await _insert(db, PORT, SCAR, other=HILL)
        await _insert(db, PORT, ADA, direction="leave", other=HILL)
        async with _api(db) as c:
            r = await c.get(f"/locations/{PORT}/movements")
        assert r.status_code == 200
        items = r.json()["items"]
        assert [i["character_name"] for i in items] == ["Ада", "Шрам"]
        scar = items[1]
        assert scar["user_id"] == 100 and scar["character_avatar"] == "a.png"
        assert scar["other_location_id"] == HILL and scar["other_location_name"] == "Холм Эха"
        assert {"type": "location", "text": "Холма Эха"} in scar["parts"]   # pymorphy
        assert any(p["type"] == "character" for p in scar["parts"])
        assert "в сторону" in mt.plain_text(items[0]["parts"])

    async def test_admin_genitive_is_used(self, db):
        await _insert(db, HILL, SCAR, other=PORT)
        async with _api(db) as c:
            item = (await c.get(f"/locations/{HILL}/movements")).json()["items"][0]
        assert {"type": "location", "text": "Порта"} in item["parts"]

    async def test_unknown_name_gets_the_case_free_slot(self, db):
        await _insert(db, HILL, SCAR, other=OTHER)
        async with _api(db) as c:
            item = (await c.get(f"/locations/{HILL}/movements")).json()["items"][0]
        assert "локации «Хопфенау»" in mt.plain_text(item["parts"])

    async def test_deleted_other_location_renders_exotic(self, db):
        await _insert(db, HILL, SCAR, other=777)
        async with _api(db) as c:
            item = (await c.get(f"/locations/{HILL}/movements")).json()["items"][0]
        assert item["other_location_id"] is None and item["other_location_name"] is None
        assert all(p["type"] != "location" for p in item["parts"])

    async def test_genders(self, db):
        for cid in (SCAR, ADA, ONO):
            await _insert(db, HILL, cid, kind="teleport")
        async with _api(db) as c:
            items = (await c.get(f"/locations/{HILL}/movements")).json()["items"]
        texts = {i["character_name"]: mt.plain_text(i["parts"]) for i in items}
        assert any(w in texts["Ада"] for w in ("появилась", "показалась"))
        assert any(w in texts["Шрам"] for w in ("появился", "показался"))
        assert any(w in texts["Оно"] for w in ("появляется", "показывается"))
        assert next(i for i in items if i["character_name"] == "Оно")["user_id"] is None  # no account: plain name

    async def test_older_than_24h_hidden(self, db):
        await _insert(db, HILL, SCAR, at=datetime.utcnow() - timedelta(hours=25))
        await _insert(db, HILL, ADA)
        async with _api(db) as c:
            items = (await c.get(f"/locations/{HILL}/movements")).json()["items"]
        assert [i["character_name"] for i in items] == ["Ада"]

    async def test_limit(self, db):
        for _ in range(5):
            await _insert(db, HILL, SCAR, kind="teleport")
        async with _api(db) as c:
            assert len((await c.get(f"/locations/{HILL}/movements", params={"limit": 2})).json()["items"]) == 2
            for bad in (0, 101, SQLI):
                assert (await c.get(f"/locations/{HILL}/movements", params={"limit": bad})).status_code == 422

    async def test_unknown_location_is_empty_not_404(self, db):
        async with _api(db) as c:
            r = await c.get("/locations/424242/movements")
        assert r.status_code == 200 and r.json() == {"items": []}

    async def test_sql_injection_in_path_is_422(self, db):
        async with _api(db) as c:
            r = await c.get(f"/locations/{SQLI}/movements")
        assert r.status_code == 422

    async def test_deterministic_text(self, db):
        await _insert(db, HILL, SCAR, other=PORT)
        async with _api(db) as c:
            a = (await c.get(f"/locations/{HILL}/movements")).json()["items"][0]["parts"]
            b = (await c.get(f"/locations/{HILL}/movements")).json()["items"][0]["parts"]
        assert a == b


class TestLastId:

    async def test_last_movement_id(self, db):
        async with _api(db) as c:
            assert (await c.get(f"/locations/{HILL}/posts/last-id")).json() == \
                {"last_post_id": None, "last_movement_id": None}
        await _insert(db, HILL, SCAR)
        await _insert(db, PORT, SCAR)
        await db.execute(text("INSERT INTO posts (character_id, location_id, content) VALUES (10, 1, 'x')"))
        await db.commit()
        async with _api(db) as c:
            body = (await c.get(f"/locations/{HILL}/posts/last-id")).json()
        assert body == {"last_post_id": 1, "last_movement_id": 1}


# ═══════════════════════════════════════════════════════════════════════════════ favourites notices via the batch

class TestFavouritesNotices:

    async def _fav(self, db, user, loc):
        await db.execute(text("INSERT INTO location_favorites (user_id, location_id) VALUES (:u, :l)"),
                         {"u": user, "l": loc})
        await db.commit()

    async def test_arrival_notifies_subscribers_but_not_the_owner(self, db, sent):
        await self._fav(db, 500, PORT)
        await self._fav(db, 100, PORT)               # Шрам's own account
        await _batch(db, [_move(SCAR, HILL, PORT)])
        assert sent == [(500, "На локацию «Порт» прибыл Шрам")]

    async def test_departure_location_subscribers_get_nothing(self, db, sent):
        await self._fav(db, 500, HILL)
        await _batch(db, [_move(SCAR, HILL, PORT)])
        assert sent == []

    async def test_move_and_post_is_announced_by_its_post(self, db, sent):
        await self._fav(db, 500, PORT)
        await _batch(db, [_move(SCAR, HILL, PORT, announced=True)])
        assert sent == [] and len(await _rows(db)) == 2   # the feed still gets the rows

    async def test_appear_is_not_notified_but_teleport_is(self, db, sent):
        await self._fav(db, 500, PORT)
        await _batch(db, [_move(SCAR, None, PORT, kind="appear")])
        assert sent == []
        await _batch(db, [_move(ADA, HILL, PORT, kind="teleport")])
        assert sent == [(500, "На локацию «Порт» прибыла Ада")]

    async def test_burst_in_one_batch_is_one_notice(self, db, sent):
        await self._fav(db, 500, PORT)
        await _batch(db, [_move(SCAR, HILL, PORT), _move(ADA, HILL, PORT), _move(ONO, HILL, PORT)])
        assert sent == [(500, "На локацию «Порт» прибыли 3 персонажа")]

    async def test_notifier_failure_never_fails_the_batch(self, db, monkeypatch):
        await self._fav(db, 500, PORT)
        broken = MagicMock()
        broken.add.side_effect = RuntimeError("boom")
        monkeypatch.setattr(movement_notify, "notifier", broken)
        r = await _batch(db, [_move(SCAR, HILL, PORT)])
        assert r.status_code == 200 and r.json() == {"written": 2}


# ═══════════════════════════════════════════════════════════════════════════════ name_genitive admin field

class _Loc(SimpleNamespace):
    pass


def _session_with(loc):
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.first.return_value = loc
    session.execute = MagicMock(side_effect=lambda *a, **k: _async(result))
    session.commit = MagicMock(side_effect=lambda: _async(None))
    session.refresh = MagicMock(side_effect=lambda *a: _async(None))
    session.rollback = MagicMock(side_effect=lambda: _async(None))
    return session


async def _async(value):
    return value


def _loc(**kw):
    base = dict(id=1, name="Холм Эха", name_genitive="Холма Эха", is_port=False, is_sea_zone=False,
                port_sea_zone_id=None, is_customs=False, is_pirate_haven=False, type="location")
    base.update(kw)
    return _Loc(**base)


class TestGenitiveField:

    @pytest.fixture(autouse=True)
    def _no_validators(self, monkeypatch):
        monkeypatch.setattr(crud, "validate_sea_fields", lambda *a, **k: _async(None))
        monkeypatch.setattr(crud, "validate_customs_flag", lambda *a, **k: _async(None))
        monkeypatch.setattr(crud, "validate_pirate_haven_flag", lambda *a, **k: None)

    async def test_set_trimmed(self):
        loc = _loc(name_genitive=None)
        await crud.update_location(_session_with(loc), 1, schemas.LocationUpdate(name_genitive="  Холма   Эха "))
        assert loc.name_genitive == "Холма Эха"

    async def test_blank_clears(self):
        loc = _loc()
        await crud.update_location(_session_with(loc), 1, schemas.LocationUpdate(name_genitive="   "))
        assert loc.name_genitive is None

    async def test_rename_without_genitive_clears_it(self):
        loc = _loc()
        await crud.update_location(_session_with(loc), 1, schemas.LocationUpdate(name="Порт"))
        assert loc.name == "Порт" and loc.name_genitive is None

    async def test_rename_with_genitive_keeps_the_new_one(self):
        loc = _loc()
        await crud.update_location(_session_with(loc), 1,
                                   schemas.LocationUpdate(name="Порт", name_genitive="Порта"))
        assert loc.name_genitive == "Порта"

    async def test_same_name_keeps_it(self):
        loc = _loc()
        await crud.update_location(_session_with(loc), 1, schemas.LocationUpdate(name="Холм Эха"))
        assert loc.name_genitive == "Холма Эха"

    def test_max_length(self):
        with pytest.raises(Exception):
            schemas.LocationUpdate(name_genitive="я" * 256)
        assert schemas.LocationCreate(name="X", name_genitive="я" * 255).name_genitive == "я" * 255

    def test_read_schema_carries_it(self):
        assert "name_genitive" in schemas.LocationRead.__fields__


# ═══════════════════════════════════════════════════════════════════════════════ quick_move contract

class TestQuickMoveContract:

    def test_route_uses_the_new_response_model(self):
        route = next(r for r in main.app.routes
                     if getattr(r, "path", "") == "/locations/{destination_location_id}/quick_move")
        assert route.response_model is schemas.QuickMoveResponse

    def test_quick_move_source_no_longer_posts(self):
        import inspect
        src = inspect.getsource(main.quick_move)
        assert "create_post" not in src and "прибывает в локацию" not in src
        assert "Новый пост" not in src


# ═══════════════════════════════════════════════════════════════════════════════ migration 087

def _migration():
    spec = importlib.util.spec_from_file_location("mig087", os.path.join(VERSIONS, "087_location_movements.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMigration:

    def test_revision_and_parent(self):
        mod = _migration()
        assert mod.revision == "087_location_movements" and len(mod.revision) <= 32
        assert mod.down_revision == "086_quest_leads"

    def test_table_declares_the_fk_index_and_the_fk_comes_after(self):
        mod = _migration()
        calls = []
        op = MagicMock()
        op.create_table.side_effect = lambda name, *cols: calls.append(("table", name, cols))
        op.create_index.side_effect = lambda *a, **k: calls.append(("index",) + a)
        op.create_foreign_key.side_effect = lambda *a, **k: calls.append(("fk",) + a)
        op.add_column.side_effect = lambda *a, **k: calls.append(("column",) + a)
        state = {"tables": {"Locations", "posts"}, "indexes": set(), "fks": set()}

        class Insp:
            def get_table_names(self):
                return list(state["tables"] | ({"location_movements"} if calls else set()))

            def get_indexes(self, table):
                created = [c for c in calls if c[0] == "table"]
                if created and table == "location_movements":
                    return [{"name": i.name} for i in created[0][2] if hasattr(i, "expressions")]
                return []

            def get_foreign_keys(self, table):
                return []

            def get_columns(self, table):
                return [{"name": "id"}, {"name": "name"}]

        bind = MagicMock()
        bind.dialect.name = "mysql"
        bind.execute.return_value.fetchall.return_value = []
        op.get_bind.return_value = bind
        mod.op = op
        mod.inspect = lambda _b: Insp()
        mod.upgrade()
        kinds = [c[0] for c in calls]
        assert kinds.index("table") < kinds.index("fk")
        table_indexes = {i.name for i in calls[0][2] if hasattr(i, "expressions")}
        assert {"ix_lm_location_created", "ix_lm_created"} <= table_indexes
        assert "index" not in kinds                     # created with the table, not again
        assert ("column", "Locations") == calls[-1][:2]

    def test_rerun_on_a_migrated_schema_changes_nothing(self):
        mod = _migration()
        op = MagicMock()
        bind = MagicMock()
        bind.dialect.name = "mysql"
        bind.execute.return_value.fetchall.return_value = []
        op.get_bind.return_value = bind

        class Insp:
            def get_table_names(self):
                return ["Locations", "posts", "location_movements"]

            def get_indexes(self, table):
                return [{"name": "ix_lm_location_created"}, {"name": "ix_lm_created"}]

            def get_foreign_keys(self, table):
                return [{"name": "fk_lm_location"}]

            def get_columns(self, table):
                return [{"name": "name_genitive"}]

        mod.op = op
        mod.inspect = lambda _b: Insp()
        mod.upgrade()
        op.create_table.assert_not_called()
        op.create_index.assert_not_called()
        op.create_foreign_key.assert_not_called()
        op.add_column.assert_not_called()

    async def test_cleanup_deletes_exactly_the_old_auto_posts(self, db):
        mod = _migration()
        posts = [
            "<em>*Маг прибывает в локацию*</em>",                       # the auto-post
            "<em>*Ада Светлая прибывает в локацию*</em>",               # name with a space
            "<p>Маг прибывает в локацию и садится.</p>",                # a real post with the phrase
            "<em>*Маг прибывает в локацию*</em> и ещё текст",          # edited → survives
            "<em>*Маг входит.*</em><p>Долгий пост.</p><em>*Ада прибывает в локацию*</em>",  # LIKE spans → survives
            "<em>*МАГ ПРИБЫВАЕТ В ЛОКАЦИЮ*</em>",                        # not the exact shape → survives
            "Обычный пост",
        ]
        for content in posts:
            await db.execute(text("INSERT INTO posts (character_id, location_id, content) VALUES (1, 1, :c)"),
                             {"c": content})
        await db.commit()

        def _run(sync_conn):
            return mod._delete_auto_posts(sync_conn)

        conn = await db.connection()
        deleted = await conn.run_sync(_run)
        await db.commit()
        left = [r[0] for r in (await db.execute(text("SELECT content FROM posts ORDER BY id"))).fetchall()]
        assert deleted == 2
        assert left == posts[2:]

    def test_downgrade_drops_table_and_column(self):
        mod = _migration()
        op = MagicMock()

        class Insp:
            def get_table_names(self):
                return ["location_movements"]

            def get_columns(self, table):
                return [{"name": "name_genitive"}]

        mod.op = op
        mod.inspect = lambda _b: Insp()
        mod.downgrade()
        op.drop_table.assert_called_once_with("location_movements")
        op.drop_column.assert_called_once_with("Locations", "name_genitive")
