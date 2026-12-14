"""FEAT-230 follow-up — Technobook articles over 64 KB: migration 076 (`game_rules.content` TEXT -> MEDIUMTEXT,
MySQL only, re-runnable), the model type, and the 422 for content over the new 16 MB limit (create / update)."""

import importlib.util
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects import mysql

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402

ADMIN = {"id": 1, "username": "admin", "role": "admin", "permissions": ["rules:create", "rules:update"]}


def _load_076():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "076_rules_mediumtext.py")
    spec = importlib.util.spec_from_file_location("mig076", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_076_chain():
    mod = _load_076()
    assert mod.revision == "076_rules_mediumtext" and len(mod.revision) <= 32
    assert mod.down_revision == "075_quest_pools"


def test_migration_076_is_a_no_op_on_sqlite(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _load_076()
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE game_rules (id INTEGER PRIMARY KEY, content TEXT)"))
        conn.execute(text("INSERT INTO game_rules VALUES (1, 'статья')"))
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
            mod.upgrade()
            mod.downgrade()
            mod.downgrade()
        assert conn.execute(text("SELECT content FROM game_rules")).scalar() == "статья"
    engine.dispose()


def _mysql_bind(type_obj):
    bind = MagicMock()
    bind.dialect.name = "mysql"
    insp = MagicMock()
    insp.get_columns.return_value = [{"name": "id", "type": mysql.BIGINT()}, {"name": "content", "type": type_obj}]
    return bind, insp


@pytest.mark.parametrize("stored, alters", [(mysql.TEXT(), True), (mysql.MEDIUMTEXT(), False)])
def test_migration_076_upgrade_alters_only_text(stored, alters):
    mod = _load_076()
    bind, insp = _mysql_bind(stored)
    with patch.object(mod.op, "get_bind", create=True, return_value=bind), \
            patch.object(mod, "inspect", return_value=insp), \
            patch.object(mod.op, "alter_column", create=True) as alter:
        mod.upgrade()
    assert alter.called is alters
    if alters:
        assert isinstance(alter.call_args.kwargs["type_"], mysql.MEDIUMTEXT)


@pytest.mark.parametrize("stored, alters", [(mysql.MEDIUMTEXT(), True), (mysql.TEXT(), False)])
def test_migration_076_downgrade_back_to_text(stored, alters):
    mod = _load_076()
    bind, insp = _mysql_bind(stored)
    with patch.object(mod.op, "get_bind", create=True, return_value=bind), \
            patch.object(mod, "inspect", return_value=insp), \
            patch.object(mod.op, "alter_column", create=True) as alter:
        mod.downgrade()
    assert alter.called is alters
    if alters:
        assert type(alter.call_args.kwargs["type_"]).__name__.upper() == "TEXT"


def test_model_is_mediumtext():
    assert isinstance(models.GameRule.__table__.c.content.type, mysql.MEDIUMTEXT)


def test_schema_limit():
    big_but_ok = "ж" * 40_000  # ~80 KB in UTF-8: over the old TEXT, fine now
    assert schemas.GameRuleUpdate(content=big_but_ok).content == big_but_ok
    too_big = "ж" * (schemas.GAME_RULE_CONTENT_MAX_BYTES // 2 + 1)  # 1 byte over 16 MB
    for model in (schemas.GameRuleCreate, schemas.GameRuleUpdate):
        with pytest.raises(ValidationError) as exc:
            model(title="Задания", content=too_big)
        assert "Текст статьи слишком большой" in str(exc.value)


@pytest.fixture()
def client():
    return TestClient(main.app)


@patch("crud.update_rule", new_callable=AsyncMock)
@patch("crud.create_rule", new_callable=AsyncMock)
@patch("auth_http.requests.get")
def test_endpoints_answer_422_in_russian(mock_auth, mock_create, mock_update, client):
    mock_auth.return_value = MagicMock(status_code=200, json=MagicMock(return_value=ADMIN))
    too_big = "ж" * (schemas.GAME_RULE_CONTENT_MAX_BYTES // 2 + 1)
    headers = {"Authorization": "Bearer t"}
    for method, url in (("post", "/rules/create"), ("put", "/rules/21/update")):
        resp = getattr(client, method)(url, json={"title": "Задания", "content": too_big}, headers=headers)
        assert resp.status_code == 422
        assert resp.json()["detail"][0]["msg"].startswith("Текст статьи слишком большой: не больше 16 МБ")
    mock_create.assert_not_awaited()
    mock_update.assert_not_awaited()
