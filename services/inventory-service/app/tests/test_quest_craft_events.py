"""FEAT-219 task #4 — inventory-service `craft_item` quest emitter.

* a successful craft sends one `craft_item` event after the commit: target =
  result item, increment = result quantity, meta = profession / recipe / kind;
* refining sends the same event with `kind = "refine"` and the produced
  quantity (doubles included);
* a failed craft / refine sends nothing;
* the transport posts to the locations batch route with the internal token,
  never raises, and a failing send does not break the craft response.
"""

import logging
from unittest.mock import patch

import pytest

import models
import quest_events
from auth_http import get_current_user_via_http
from main import app
from tests.feat165_helpers import (
    OWNER, PROF_ID,
    ensure_characters, seed_professions, assign_profession, make_item,
    add_stack, add_conversion, make_recipe, owned_quantity,
)

ORE, INGOT, SWORD = 100, 200, 300
BATCH_PATH = "/locations/quests/internal/auto-progress/batch"
NEVER_DOUBLE = 0.999


@pytest.fixture()
def sent(monkeypatch):
    """Record what the routes hand to the (background) sender."""
    batches = []
    monkeypatch.setattr(quest_events, "send_quest_events", lambda events: batches.append(list(events)))
    return batches


@pytest.fixture()
def env(client, db_session, sent):
    ensure_characters(db_session)
    seed_professions(db_session)
    make_item(db_session, ORE, "Медная руда", subcategory="ore")
    make_item(db_session, INGOT, "Медный слиток", subcategory="ingot")
    make_item(db_session, SWORD, "Медный меч", item_type="main_weapon")
    add_conversion(db_session, ORE, "blacksmith", INGOT, source_quantity=2, result_quantity=1)
    app.dependency_overrides[get_current_user_via_http] = lambda: OWNER
    yield {"client": client, "db": db_session, "sent": sent}
    app.dependency_overrides.pop(get_current_user_via_http, None)


def _recipe(db, result_quantity=1):
    recipe = make_recipe(db, 7, "blacksmith", SWORD)
    recipe.result_quantity = result_quantity
    db.add(models.RecipeIngredient(recipe_id=7, item_id=ORE, quantity=2))
    db.add(models.CharacterRecipe(character_id=1, recipe_id=7))
    db.commit()
    return recipe


class TestCraftEmits:

    def test_craft_sends_one_event(self, env):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 5)
        _recipe(db, result_quantity=3)

        resp = c.post("/inventory/crafting/1/craft", json={"recipe_id": 7})

        assert resp.status_code == 200, resp.text
        assert owned_quantity(db, 1, SWORD) == 3
        assert env["sent"] == [[{
            "event_type": "craft_item", "character_id": 1, "target_id": SWORD, "increment": 3,
            "meta": {"profession_id": PROF_ID["blacksmith"], "recipe_id": 7, "kind": "craft"},
        }]]

    def test_failed_craft_sends_nothing(self, env):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 1)  # needs 2
        _recipe(db)

        resp = c.post("/inventory/crafting/1/craft", json={"recipe_id": 7})

        assert resp.status_code == 400
        assert env["sent"] == []

    def test_failing_sender_does_not_break_the_craft(self, env, monkeypatch):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 2)
        _recipe(db)

        class _Down:
            def __init__(self, *a, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def post(self, *a, **kw):
                raise RuntimeError("locations down")

        # the real sender with a broken transport
        monkeypatch.setattr(quest_events, "send_quest_events", REAL_SEND)
        monkeypatch.setattr(quest_events, "HTTP_CLIENT", _Down)
        resp = c.post("/inventory/crafting/1/craft", json={"recipe_id": 7})

        assert resp.status_code == 200, resp.text
        assert owned_quantity(db, 1, SWORD) == 1


class TestRefineEmits:

    def test_refine_sends_refine_event(self, env):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 5)

        with patch("crud.random.random", return_value=NEVER_DOUBLE):
            resp = c.post("/inventory/crafting/1/refine", json={"source_item_id": ORE, "quantity": 5})

        assert resp.status_code == 200, resp.text
        assert env["sent"] == [[{
            "event_type": "craft_item", "character_id": 1, "target_id": INGOT, "increment": 2,
            "meta": {"profession_id": PROF_ID["blacksmith"], "recipe_id": None, "kind": "refine"},
        }]]

    def test_failed_refine_sends_nothing(self, env):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 1)  # below the 2:1 proportion

        resp = c.post("/inventory/crafting/1/refine", json={"source_item_id": ORE, "quantity": 1})

        assert resp.status_code == 400
        assert env["sent"] == []


# ---------------------------------------------------------------- transport

REAL_SEND = quest_events.send_quest_events  # captured before any autouse stub runs


def _recorder(status=200, exc=None):
    calls = []

    class _Client:
        def __init__(self, *a, **kw):
            calls.append(("init", kw))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kwargs):
            calls.append((url, kwargs))
            if exc is not None:
                raise exc

            class _R:
                status_code = status
            return _R()

    return _Client, calls


class TestTransport:

    def test_posts_batch_with_token(self, monkeypatch):
        monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "tok")
        client_cls, calls = _recorder()
        monkeypatch.setattr(quest_events, "HTTP_CLIENT", client_cls)
        event = quest_events.craft_item_event(1, SWORD, 2, 1, 7, quest_events.CRAFT_KIND_CRAFT)

        REAL_SEND([event, None])

        assert calls[0] == ("init", {"timeout": quest_events.QUEST_EVENT_TIMEOUT_SECONDS})
        url, kw = calls[1]
        assert url.endswith(BATCH_PATH)
        assert kw["json"] == {"events": [event]}
        assert kw["headers"] == {"X-Internal-Token": "tok"}

    def test_nothing_to_send_makes_no_call(self, monkeypatch):
        client_cls, calls = _recorder()
        monkeypatch.setattr(quest_events, "HTTP_CLIENT", client_cls)
        REAL_SEND([None])
        REAL_SEND([])
        assert calls == []

    @pytest.mark.parametrize("status,exc", [(503, None), (200, RuntimeError("down"))])
    def test_failures_logged_at_warning(self, monkeypatch, caplog, status, exc):
        client_cls, _ = _recorder(status=status, exc=exc)
        monkeypatch.setattr(quest_events, "HTTP_CLIENT", client_cls)
        with caplog.at_level(logging.WARNING, logger="inventory-service"):
            REAL_SEND([quest_events.craft_item_event(1, SWORD, 1, 1, 7, "craft")])
        assert any(r.levelno == logging.WARNING and "[QUEST]" in r.getMessage() for r in caplog.records)

    def test_event_builder_skips_empty_results(self):
        assert quest_events.craft_item_event(1, None, 1, 1, 7, "craft") is None
        assert quest_events.craft_item_event(1, SWORD, 0, 1, 7, "craft") is None
        big = quest_events.craft_item_event(1, SWORD, 10 ** 9, 1, 7, "craft")
        assert big["increment"] == quest_events.QUEST_INCREMENT_MAX


# ---------------------------------------------------------------- task #10 (QA)

class TestCraftEmitsExtra:

    def test_refine_doubles_count_in_the_increment(self, env):
        """Every doubled batch is part of the produced quantity the event carries."""
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 6)  # 3 batches of 2:1

        with patch("crud.random.random", return_value=0.0):  # always double
            resp = c.post("/inventory/crafting/1/refine", json={"source_item_id": ORE, "quantity": 6})

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["doubled_batches"] == 3 and body["result_quantity"] == 6
        assert owned_quantity(db, 1, INGOT) == 6
        [[event]] = env["sent"]
        assert event["increment"] == 6 == body["result_quantity"]
        assert event["target_id"] == INGOT and event["meta"]["kind"] == "refine"

    def test_refine_leftover_not_counted(self, env):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 5)
        with patch("crud.random.random", return_value=NEVER_DOUBLE):
            resp = c.post("/inventory/crafting/1/refine", json={"source_item_id": ORE, "quantity": 5})
        assert resp.status_code == 200
        assert env["sent"][0][0]["increment"] == resp.json()["result_quantity"] == 2

    def test_two_crafts_two_separate_batches(self, env):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 4)
        _recipe(db, result_quantity=1)
        assert c.post("/inventory/crafting/1/craft", json={"recipe_id": 7}).status_code == 200
        assert c.post("/inventory/crafting/1/craft", json={"recipe_id": 7}).status_code == 200
        assert len(env["sent"]) == 2
        assert all(b[0]["increment"] == 1 and "source_key" not in b[0] for b in env["sent"])

    @pytest.mark.parametrize("case", ["no_profession", "unknown_recipe", "not_learned", "wrong_profession"])
    def test_rejected_crafts_send_nothing(self, env, case):
        db, c = env["db"], env["client"]
        add_stack(db, 1, ORE, 5)
        if case != "no_profession":
            assign_profession(db, 1, "alchemist" if case == "wrong_profession" else "blacksmith")
        recipe_id = 7
        if case == "unknown_recipe":
            recipe_id = 9999
        elif case == "not_learned":
            make_recipe(db, 7, "blacksmith", SWORD)
            db.add(models.RecipeIngredient(recipe_id=7, item_id=ORE, quantity=2))
            db.commit()
        else:
            _recipe(db)

        resp = c.post("/inventory/crafting/1/craft", json={"recipe_id": recipe_id})

        assert resp.status_code in (400, 404), resp.text
        assert owned_quantity(db, 1, SWORD) == 0
        assert env["sent"] == []

    def test_refine_unknown_item_sends_nothing(self, env):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        resp = c.post("/inventory/crafting/1/refine", json={"source_item_id": 424242, "quantity": 2})
        assert resp.status_code == 404
        assert env["sent"] == []

    def test_commit_failure_sends_nothing(self, env, monkeypatch):
        """The event is queued only after a successful commit."""
        from sqlalchemy.orm import Session as _Session
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 4)
        _recipe(db)

        def _boom(self):
            raise RuntimeError("commit failed")

        monkeypatch.setattr(_Session, "commit", _boom)
        resp = c.post("/inventory/crafting/1/craft", json={"recipe_id": 7})
        resp2 = c.post("/inventory/crafting/1/refine", json={"source_item_id": ORE, "quantity": 2})
        monkeypatch.undo()

        assert resp.status_code == 500 and resp2.status_code == 500
        assert env["sent"] == []

    def test_foreign_character_craft_rejected_and_silent(self, env):
        """Security: crafting for somebody else's character never emits progress for him."""
        db, c = env["db"], env["client"]
        assign_profession(db, 2, "blacksmith")
        add_stack(db, 2, ORE, 4)
        make_recipe(db, 7, "blacksmith", SWORD)
        db.add(models.RecipeIngredient(recipe_id=7, item_id=ORE, quantity=2))
        db.add(models.CharacterRecipe(character_id=2, recipe_id=7))
        db.commit()

        resp = c.post("/inventory/crafting/2/craft", json={"recipe_id": 7})
        resp2 = c.post("/inventory/crafting/2/refine", json={"source_item_id": ORE, "quantity": 2})

        assert resp.status_code == 403 and resp2.status_code == 403
        assert env["sent"] == []

    def test_unauthenticated_craft_sends_nothing(self, env):
        app.dependency_overrides.pop(get_current_user_via_http, None)
        resp = env["client"].post("/inventory/crafting/1/craft", json={"recipe_id": 7})
        assert resp.status_code in (401, 403)
        assert env["sent"] == []

    def test_failing_sender_does_not_break_refine(self, env, monkeypatch):
        db, c = env["db"], env["client"]
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 2)
        client_cls, _ = _recorder(exc=RuntimeError("locations down"))
        monkeypatch.setattr(quest_events, "send_quest_events", REAL_SEND)
        monkeypatch.setattr(quest_events, "HTTP_CLIENT", client_cls)
        with patch("crud.random.random", return_value=NEVER_DOUBLE):
            resp = c.post("/inventory/crafting/1/refine", json={"source_item_id": ORE, "quantity": 2})
        assert resp.status_code == 200, resp.text
        assert owned_quantity(db, 1, INGOT) == 1

    def test_real_sender_runs_after_the_response_with_the_event(self, env, monkeypatch):
        """End to end through the background task: one POST to the batch route with the craft event."""
        db, c = env["db"], env["client"]
        monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "tok")
        client_cls, calls = _recorder()
        monkeypatch.setattr(quest_events, "send_quest_events", REAL_SEND)
        monkeypatch.setattr(quest_events, "HTTP_CLIENT", client_cls)
        assign_profession(db, 1, "blacksmith")
        add_stack(db, 1, ORE, 2)
        _recipe(db, result_quantity=2)

        assert c.post("/inventory/crafting/1/craft", json={"recipe_id": 7}).status_code == 200

        posts = [kw for name, kw in calls if name != "init"]
        assert len(posts) == 1
        assert posts[0]["headers"] == {"X-Internal-Token": "tok"}
        assert posts[0]["json"]["events"][0]["increment"] == 2
        assert "source_key" not in posts[0]["json"]


class TestTransportSecurity:

    def test_missing_token_sends_empty_header_and_never_raises(self, monkeypatch, caplog):
        monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
        client_cls, calls = _recorder(status=401)
        monkeypatch.setattr(quest_events, "HTTP_CLIENT", client_cls)
        with caplog.at_level(logging.WARNING, logger="inventory-service"):
            REAL_SEND([quest_events.craft_item_event(1, SWORD, 1, 1, 7, "craft")])
        assert calls[1][1]["headers"] == {"X-Internal-Token": ""}
        assert any("401" in r.getMessage() for r in caplog.records)

    def test_transport_error_log_has_no_exception_text(self, monkeypatch, caplog):
        """Only the exception type is logged — no URL / token / payload leaks."""
        monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "secret-token")
        client_cls, _ = _recorder(exc=RuntimeError("secret-token http://locations-service/leak"))
        monkeypatch.setattr(quest_events, "HTTP_CLIENT", client_cls)
        with caplog.at_level(logging.WARNING, logger="inventory-service"):
            REAL_SEND([quest_events.craft_item_event(1, SWORD, 1, 1, 7, "craft")])
        text_ = " ".join(r.getMessage() for r in caplog.records)
        assert "RuntimeError" in text_ and "secret-token" not in text_

    def test_meta_is_plain_ints_and_kind(self):
        """Security: the event is built only from values the route resolved from the DB (no request strings)."""
        ev = quest_events.craft_item_event(1, SWORD, 3, None, None, quest_events.CRAFT_KIND_REFINE)
        assert ev == {"event_type": "craft_item", "character_id": 1, "target_id": SWORD, "increment": 3,
                      "meta": {"profession_id": None, "recipe_id": None, "kind": "refine"}}
