"""
Tests for the post editor colours (FEAT-254):
GET/PUT /users/me/editor-colors — auth, normalisation, validation, caps, dedupe,
partial updates, injection-like strings, isolation between accounts.
"""

import json

import pytest

import models
from auth import create_access_token

URL = "/users/me/editor-colors"


def _make_user(db, user_id, username):
    user = models.User(
        id=user_id,
        email=f"{username}@test.com",
        username=username,
        hashed_password="fakehash",
        role="user",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _h(user):
    token = create_access_token(data={"sub": user.email}, role=user.role)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def player(db_session):
    return _make_user(db_session, 1, "player")


# --------------------------------------------------------------------------- auth

def test_get_requires_auth(client):
    assert client.get(URL).status_code == 401


def test_put_requires_auth(client):
    assert client.put(URL, json={"last_color": "#ffffff"}).status_code == 401


def test_invalid_token_rejected(client):
    resp = client.get(URL, headers={"Authorization": "Bearer not-a-token"})
    assert resp.status_code == 401


# --------------------------------------------------------------------------- defaults / roundtrip

def test_defaults_empty(client, player):
    resp = client.get(URL, headers=_h(player))
    assert resp.status_code == 200
    assert resp.json() == {"saved_colors": [], "last_color": None}


def test_put_and_get_roundtrip(client, player):
    resp = client.put(
        URL,
        json={"saved_colors": ["#C9A227", "abc", "#FFF", "112233"], "last_color": "C9A227"},
        headers=_h(player),
    )
    assert resp.status_code == 200
    expected = {
        "saved_colors": ["#c9a227", "#aabbcc", "#ffffff", "#112233"],
        "last_color": "#c9a227",
    }
    assert resp.json() == expected
    assert client.get(URL, headers=_h(player)).json() == expected


def test_dedupe_preserves_order(client, player):
    resp = client.put(
        URL,
        json={"saved_colors": ["#ff0000", "#F00", "ff0000", "#00ff00", "#ff0000"]},
        headers=_h(player),
    )
    assert resp.status_code == 200
    assert resp.json()["saved_colors"] == ["#ff0000", "#00ff00"]


def test_partial_update_keeps_other_field(client, player):
    client.put(URL, json={"saved_colors": ["#111111"], "last_color": "#222222"}, headers=_h(player))
    resp = client.put(URL, json={"last_color": "#333333"}, headers=_h(player))
    assert resp.json() == {"saved_colors": ["#111111"], "last_color": "#333333"}
    resp = client.put(URL, json={"saved_colors": []}, headers=_h(player))
    assert resp.json() == {"saved_colors": [], "last_color": "#333333"}


def test_last_color_null_clears(client, player):
    client.put(URL, json={"last_color": "#222222"}, headers=_h(player))
    resp = client.put(URL, json={"last_color": None}, headers=_h(player))
    assert resp.status_code == 200
    assert resp.json()["last_color"] is None


def test_empty_body_is_noop(client, player):
    client.put(URL, json={"saved_colors": ["#111111"]}, headers=_h(player))
    resp = client.put(URL, json={}, headers=_h(player))
    assert resp.status_code == 200
    assert resp.json()["saved_colors"] == ["#111111"]


# --------------------------------------------------------------------------- caps

def test_cap_24_accepted(client, player):
    colors = [f"#{i:06x}" for i in range(24)]
    resp = client.put(URL, json={"saved_colors": colors}, headers=_h(player))
    assert resp.status_code == 200
    assert len(resp.json()["saved_colors"]) == 24


def test_cap_25_rejected(client, player):
    colors = [f"#{i:06x}" for i in range(25)]
    resp = client.put(URL, json={"saved_colors": colors}, headers=_h(player))
    assert resp.status_code == 422
    assert "24" in resp.json()["detail"]


def test_duplicates_do_not_count_toward_cap(client, player):
    colors = [f"#{i:06x}" for i in range(24)] * 2  # 48 raw, 24 unique
    resp = client.put(URL, json={"saved_colors": colors}, headers=_h(player))
    assert resp.status_code == 200
    assert len(resp.json()["saved_colors"]) == 24


def test_huge_list_rejected(client, player):
    resp = client.put(URL, json={"saved_colors": ["#ffffff"] * 1000}, headers=_h(player))
    assert resp.status_code == 422


# --------------------------------------------------------------------------- validation / security

@pytest.mark.parametrize(
    "bad",
    [
        "",
        "#",
        "#ff",
        "#ffff",
        "#fffffff",
        "#gggggg",
        "red",
        "rgb(1,2,3)",
        " #ffffff; background:url(x)",
        "#fff' OR '1'='1",
        "'; DROP TABLE users; --",
        "<script>alert(1)</script>",
        "#ff0000\"><img src=x onerror=alert(1)>",
        "#ff00０0",  # full-width digit
    ],
)
def test_invalid_saved_color_rejected(client, player, bad):
    resp = client.put(URL, json={"saved_colors": ["#ffffff", bad]}, headers=_h(player))
    assert resp.status_code == 422
    assert isinstance(resp.json()["detail"], str)
    # nothing was stored
    assert client.get(URL, headers=_h(player)).json()["saved_colors"] == []


@pytest.mark.parametrize("bad", ["<b>", "javascript:alert(1)", "#12345g", "x" * 5000])
def test_invalid_last_color_rejected(client, player, bad):
    resp = client.put(URL, json={"last_color": bad}, headers=_h(player))
    assert resp.status_code == 422
    assert client.get(URL, headers=_h(player)).json()["last_color"] is None


def test_non_string_items_rejected(client, player):
    resp = client.put(URL, json={"saved_colors": [123456]}, headers=_h(player))
    assert resp.status_code == 422
    resp = client.put(URL, json={"last_color": 123}, headers=_h(player))
    assert resp.status_code == 422


def test_saved_colors_null_rejected(client, player):
    resp = client.put(URL, json={"saved_colors": None}, headers=_h(player))
    assert resp.status_code == 422


def test_saved_colors_not_a_list_rejected(client, player):
    resp = client.put(URL, json={"saved_colors": "#ffffff"}, headers=_h(player))
    assert resp.status_code == 422


# --------------------------------------------------------------------------- storage robustness / isolation

def test_corrupt_stored_value_reads_as_clean(client, db_session, player):
    player.editor_saved_colors = json.dumps(["#ABC", "junk", 5, "#aabbcc", "#123456"])
    player.editor_last_color = "zzzzzzz"
    db_session.commit()
    resp = client.get(URL, headers=_h(player))
    assert resp.status_code == 200
    assert resp.json() == {"saved_colors": ["#aabbcc", "#123456"], "last_color": None}


def test_non_json_stored_value_reads_as_empty(client, db_session, player):
    player.editor_saved_colors = "not json"
    db_session.commit()
    assert client.get(URL, headers=_h(player)).json()["saved_colors"] == []


def test_accounts_are_isolated(client, db_session, player):
    other = _make_user(db_session, 2, "other")
    client.put(URL, json={"saved_colors": ["#010101"], "last_color": "#020202"}, headers=_h(player))
    assert client.get(URL, headers=_h(other)).json() == {"saved_colors": [], "last_color": None}


def test_stored_as_json_in_users_row(client, db_session, player):
    client.put(URL, json={"saved_colors": ["#ABCDEF"]}, headers=_h(player))
    db_session.refresh(player)
    assert json.loads(player.editor_saved_colors) == ["#abcdef"]
