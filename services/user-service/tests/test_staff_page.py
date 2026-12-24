"""
Tests for the «Администрация» page (FEAT-264):
GET /users/staff (public) and PUT /users/admin/staff/{user_id} (admin only).
Covers the staff filter, absence of private fields, hidden members, sorting,
the admin-only guard, validation and an injection-like string stored verbatim.
"""

import pytest

import models
from auth import create_access_token

LIST_URL = "/users/staff"


def _put_url(user_id):
    return f"/users/admin/staff/{user_id}"


def _seed_roles(db):
    roles = {}
    for rid, name, level in ((1, "user", 0), (2, "editor", 20), (3, "moderator", 50), (4, "admin", 100)):
        role = models.Role(id=rid, name=name, level=level, description=name)
        db.add(role)
        roles[name] = role
    db.commit()
    return roles


def _make_user(db, user_id, username, role, **extra):
    user = models.User(
        id=user_id,
        email=f"{username}@test.com",
        username=username,
        hashed_password="fakehash",
        role=role.name,
        role_id=role.id,
        **extra,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _h(user):
    token = create_access_token(data={"sub": user.email}, role=user.role)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def team(db_session):
    roles = _seed_roles(db_session)
    return {
        "roles": roles,
        "admin": _make_user(db_session, 1, "zeta_admin", roles["admin"], role_display_name="Создатель"),
        "admin2": _make_user(db_session, 2, "alpha_admin", roles["admin"]),
        "moder": _make_user(db_session, 3, "moder", roles["moderator"], staff_duties="Чат и жалобы"),
        "editor": _make_user(db_session, 4, "editor", roles["editor"]),
        "player": _make_user(db_session, 5, "player", roles["user"]),
    }


# --------------------------------------------------------------------------- GET /users/staff

def test_staff_list_is_public_and_filters_roles(client, team):
    resp = client.get(LIST_URL)
    assert resp.status_code == 200
    ids = [m["user_id"] for m in resp.json()]
    assert set(ids) == {1, 2, 3, 4}
    assert 5 not in ids


def test_staff_list_exposes_no_private_fields(client, team):
    data = client.get(LIST_URL).json()
    expected_keys = {
        "user_id", "username", "avatar", "role", "role_display_name",
        "role_level", "staff_duties", "staff_order",
    }
    for member in data:
        assert set(member.keys()) == expected_keys
        assert "email" not in member
        assert "permissions" not in member
        assert "staff_hidden" not in member
    assert "@test.com" not in str(data)


def test_staff_list_sorting_level_then_order_then_username(client, team, db_session):
    team["admin"].staff_order = 0
    team["admin2"].staff_order = 0
    db_session.commit()
    names = [m["username"] for m in client.get(LIST_URL).json()]
    # admins first (alphabetical on equal order), then moderator, then editor
    assert names == ["alpha_admin", "zeta_admin", "moder", "editor"]

    team["admin"].staff_order = 1
    team["admin2"].staff_order = 5
    db_session.commit()
    names = [m["username"] for m in client.get(LIST_URL).json()]
    assert names == ["zeta_admin", "alpha_admin", "moder", "editor"]


def test_staff_list_fields_values(client, team):
    data = {m["user_id"]: m for m in client.get(LIST_URL).json()}
    assert data[1]["role"] == "admin"
    assert data[1]["role_level"] == 100
    assert data[1]["role_display_name"] == "Создатель"
    assert data[3]["staff_duties"] == "Чат и жалобы"
    assert data[4]["staff_duties"] is None


def test_hidden_staff_excluded(client, team, db_session):
    team["moder"].staff_hidden = True
    db_session.commit()
    ids = [m["user_id"] for m in client.get(LIST_URL).json()]
    assert 3 not in ids
    assert set(ids) == {1, 2, 4}


def test_user_without_role_id_not_listed(client, team, db_session):
    legacy = models.User(id=6, email="legacy@test.com", username="legacy", hashed_password="x", role="admin")
    db_session.add(legacy)
    db_session.commit()
    ids = [m["user_id"] for m in client.get(LIST_URL).json()]
    assert 6 not in ids


def test_staff_list_empty(client, db_session):
    _seed_roles(db_session)
    resp = client.get(LIST_URL)
    assert resp.status_code == 200
    assert resp.json() == []


# --------------------------------------------------------------------------- PUT /users/admin/staff/{id}

def test_put_requires_auth(client, team):
    assert client.put(_put_url(3), json={"staff_order": 1}).status_code == 401


@pytest.mark.parametrize("who", ["moder", "editor", "player"])
def test_put_forbidden_for_non_admin(client, team, who):
    resp = client.put(_put_url(3), json={"staff_duties": "x"}, headers=_h(team[who]))
    assert resp.status_code == 403


def test_put_updates_all_fields(client, team):
    resp = client.put(
        _put_url(4),
        json={"staff_duties": "  Тексты Технобука  ", "staff_order": 3, "staff_hidden": True},
        headers=_h(team["admin"]),
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "user_id": 4,
        "username": "editor",
        "staff_duties": "Тексты Технобука",
        "staff_order": 3,
        "staff_hidden": True,
    }
    assert 4 not in [m["user_id"] for m in client.get(LIST_URL).json()]


def test_put_partial_keeps_other_fields(client, team):
    client.put(_put_url(3), json={"staff_order": 7}, headers=_h(team["admin"]))
    body = client.put(_put_url(3), json={"staff_hidden": False}, headers=_h(team["admin"])).json()
    assert body["staff_order"] == 7
    assert body["staff_duties"] == "Чат и жалобы"


def test_put_blank_or_null_duties_clears(client, team):
    body = client.put(_put_url(3), json={"staff_duties": "   "}, headers=_h(team["admin"])).json()
    assert body["staff_duties"] is None
    client.put(_put_url(3), json={"staff_duties": "x"}, headers=_h(team["admin"]))
    body = client.put(_put_url(3), json={"staff_duties": None}, headers=_h(team["admin"])).json()
    assert body["staff_duties"] is None


def test_put_duties_exactly_200_ok(client, team):
    resp = client.put(_put_url(3), json={"staff_duties": "я" * 200}, headers=_h(team["admin"]))
    assert resp.status_code == 200
    assert len(resp.json()["staff_duties"]) == 200


def test_put_duties_too_long_422(client, team):
    resp = client.put(_put_url(3), json={"staff_duties": "я" * 201}, headers=_h(team["admin"]))
    assert resp.status_code == 422
    assert "200" in resp.json()["detail"]


@pytest.mark.parametrize("order", [-1, 10000])
def test_put_order_out_of_range_422(client, team, order):
    resp = client.put(_put_url(3), json={"staff_order": order}, headers=_h(team["admin"]))
    assert resp.status_code == 422
    assert "Порядок" in resp.json()["detail"]


@pytest.mark.parametrize("payload", [{"staff_order": "5"}, {"staff_hidden": "yes"}, {"staff_duties": 123}])
def test_put_wrong_types_422(client, team, payload):
    resp = client.put(_put_url(3), json=payload, headers=_h(team["admin"]))
    assert resp.status_code == 422


def test_put_null_hidden_or_order_422(client, team):
    assert client.put(_put_url(3), json={"staff_hidden": None}, headers=_h(team["admin"])).status_code == 422
    assert client.put(_put_url(3), json={"staff_order": None}, headers=_h(team["admin"])).status_code == 422


def test_put_unknown_user_404(client, team):
    resp = client.put(_put_url(999), json={"staff_order": 1}, headers=_h(team["admin"]))
    assert resp.status_code == 404


def test_put_non_staff_user_400(client, team):
    resp = client.put(_put_url(5), json={"staff_duties": "x"}, headers=_h(team["admin"]))
    assert resp.status_code == 400
    assert "администрацию" in resp.json()["detail"]


def test_put_injection_like_string_stored_verbatim(client, team, db_session):
    evil = "'; DROP TABLE users; -- <script>alert(1)</script>"
    resp = client.put(_put_url(3), json={"staff_duties": evil}, headers=_h(team["admin"]))
    assert resp.status_code == 200
    assert resp.json()["staff_duties"] == evil
    data = {m["user_id"]: m for m in client.get(LIST_URL).json()}
    assert data[3]["staff_duties"] == evil
    # the table is still there and intact
    assert db_session.query(models.User).count() == 5


def test_admin_list_includes_staff_fields(client, team):
    client.put(_put_url(3), json={"staff_order": 2, "staff_hidden": True}, headers=_h(team["admin"]))
    resp = client.get("/users/admin/list", params={"page_size": 100}, headers=_h(team["admin"]))
    assert resp.status_code == 200
    item = next(i for i in resp.json()["items"] if i["id"] == 3)
    assert item["staff_order"] == 2
    assert item["staff_hidden"] is True
    assert item["staff_duties"] == "Чат и жалобы"
