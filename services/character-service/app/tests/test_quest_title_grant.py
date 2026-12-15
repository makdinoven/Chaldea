"""FEAT-233: quest reward titles — ``POST /characters/internal/titles/grant`` (locations-service, after its commit).

* grants the title like an admin grant (``is_custom``), the XP of the title (with the XP-book multiplier, asked
  only when the title carries XP) and the usual «Вы получили новый титул» notification;
* idempotent: a repeat / a title the character already holds answers 200 ``already_had`` — nothing duplicated,
  no second XP, no second notification;
* 404 for an unknown title / character, internal token required, bad input 422.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import AsyncMock, patch  # noqa: E402

import models  # noqa: E402
from tests.test_titles import (  # noqa: E402,F401  (fixtures + helpers, no test classes)
    INTERNAL_HEADERS, _create_character, _create_character_attributes, _create_title_direct, _get_attr,
    db_session, title_client,
)

PATH = "/characters/internal/titles/grant"


def _grant(client, char_id, title_id, headers=INTERNAL_HEADERS):
    return client.post(PATH, json={"character_id": char_id, "title_id": title_id}, headers=headers)


def _holders(db, char_id, title_id):
    return db.query(models.CharacterTitle).filter(
        models.CharacterTitle.character_id == char_id,
        models.CharacterTitle.title_id == title_id,
    ).all()


@patch("main.send_title_unlocked_notification", new_callable=AsyncMock)
def test_grants_the_title_and_notifies(mock_notify, db_session, title_client):
    title = _create_title_direct(db_session, name="Спаситель Хопфенау")
    char = _create_character(db_session, user_id=5)
    resp = _grant(title_client, char.id, title.id_title)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"granted": True, "already_had": False, "title_name": "Спаситель Хопфенау"}
    rows = _holders(db_session, char.id, title.id_title)
    assert len(rows) == 1 and rows[0].is_custom is True
    mock_notify.assert_awaited_once_with(5, "Спаситель Хопфенау")


@patch("main.send_title_unlocked_notification", new_callable=AsyncMock)
def test_repeat_is_idempotent(mock_notify, db_session, title_client):
    title = _create_title_direct(db_session, name="Повтор")
    char = _create_character(db_session, user_id=5)
    assert _grant(title_client, char.id, title.id_title).json()["granted"] is True
    replay = _grant(title_client, char.id, title.id_title)
    assert replay.status_code == 200
    assert replay.json() == {"granted": False, "already_had": True, "title_name": "Повтор"}
    assert len(_holders(db_session, char.id, title.id_title)) == 1
    assert mock_notify.await_count == 1                 # no second notification


@patch("main.send_title_unlocked_notification", new_callable=AsyncMock)
def test_a_title_held_already_is_fine(mock_notify, db_session, title_client):
    """Granted by an admin (or another quest) before — the quest reward is a no-op, not an error."""
    title = _create_title_direct(db_session, name="Уже есть")
    char = _create_character(db_session, user_id=5)
    db_session.add(models.CharacterTitle(character_id=char.id, title_id=title.id_title, is_custom=False))
    db_session.commit()
    resp = _grant(title_client, char.id, title.id_title)
    assert resp.status_code == 200 and resp.json()["already_had"] is True
    assert _holders(db_session, char.id, title.id_title)[0].is_custom is False   # untouched
    mock_notify.assert_not_awaited()


@patch("main.send_title_unlocked_notification", new_callable=AsyncMock)
def test_title_xp_is_awarded_once_with_the_book_multiplier(mock_notify, db_session, title_client):
    title = _create_title_direct(db_session, name="С опытом", reward_passive_exp=100, reward_active_exp=10)
    char = _create_character(db_session, user_id=5)
    _create_character_attributes(db_session, char.id, passive_experience=0, active_experience=0)
    with patch("crud.get_character_xp_multiplier_async", AsyncMock(return_value=1.5)) as book:
        assert _grant(title_client, char.id, title.id_title).json()["granted"] is True
        assert _grant(title_client, char.id, title.id_title).json()["already_had"] is True
    book.assert_awaited_once()                          # asked once (not for the replay)
    assert _get_attr(db_session, char.id, "passive_experience") == 150
    assert _get_attr(db_session, char.id, "active_experience") == 10   # the book multiplies passive XP only


@patch("main.send_title_unlocked_notification", new_callable=AsyncMock)
def test_no_xp_title_does_not_ask_for_the_book(mock_notify, db_session, title_client):
    title = _create_title_direct(db_session, name="Без опыта")
    char = _create_character(db_session, user_id=5)
    with patch("crud.get_character_xp_multiplier_async", AsyncMock(return_value=2.0)) as book:
        assert _grant(title_client, char.id, title.id_title).status_code == 200
    book.assert_not_awaited()


@patch("main.send_title_unlocked_notification", new_callable=AsyncMock)
def test_a_failed_notification_does_not_fail_the_grant(mock_notify, db_session, title_client):
    mock_notify.side_effect = RuntimeError("rabbit down")
    title = _create_title_direct(db_session, name="Тихий")
    char = _create_character(db_session, user_id=5)
    resp = _grant(title_client, char.id, title.id_title)
    assert resp.status_code == 200 and resp.json()["granted"] is True
    assert len(_holders(db_session, char.id, title.id_title)) == 1


def test_unknown_title_or_character_is_404(db_session, title_client):
    title = _create_title_direct(db_session, name="Есть")
    char = _create_character(db_session)
    resp = _grant(title_client, char.id, 99999)
    assert resp.status_code == 404 and resp.json()["detail"] == "Титул не найден"
    resp = _grant(title_client, 99999, title.id_title)
    assert resp.status_code == 404 and resp.json()["detail"] == "Персонаж не найден"


def test_internal_token_required(db_session, title_client):
    title = _create_title_direct(db_session, name="Секрет")
    char = _create_character(db_session)
    assert _grant(title_client, char.id, title.id_title, headers={}).status_code in (401, 403)
    assert _grant(title_client, char.id, title.id_title, headers={"X-Internal-Token": "wrong"}).status_code \
        in (401, 403)
    assert _holders(db_session, char.id, title.id_title) == []


def test_bad_input_is_422(db_session, title_client):
    for body in ({"character_id": 0, "title_id": 1}, {"character_id": 1, "title_id": 0},
                 {"character_id": "1 OR 1=1", "title_id": 1}, {"character_id": 1}):
        assert title_client.post(PATH, json=body, headers=INTERNAL_HEADERS).status_code == 422
