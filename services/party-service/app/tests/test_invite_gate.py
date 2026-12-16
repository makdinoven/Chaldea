"""FEAT-237 stage 3 (QA task #14): `POST /party/{id}/invite` needs the leader's «Пригласить в отряд» post gate.

Checked (not consumed) in locations-service via `GET /locations/internal/action-gate` with
X-Internal-Token; fails CLOSED on any error. Uses the test_party.py harness (in-memory SQLite,
character registry) — its autouse fixture stubs the gate open, so every test here re-patches it.
"""
from unittest.mock import MagicMock, patch

import httpx
import pytest

import main
from tests.test_party import _client, _reg, _setup  # noqa: F401  (autouse fixture re-exported)

GATE_MESSAGE = "Нужен пост с действием «Пригласить в отряд» с этим персонажем"


def _gate(open_):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"open": open_}
    return resp


@pytest.fixture()
def real_gate(monkeypatch):
    """Undo the harness stub: the real helper runs, only httpx.get is faked per test."""
    monkeypatch.setattr(main, "_has_action_gate", _REAL_HAS_ACTION_GATE)


_REAL_HAS_ACTION_GATE = main._has_action_gate


def _party(leader=1, user=10, loc=1):
    _reg(leader, user_id=user, loc=loc)
    lead = _client(user)
    pid = lead.post("/party/", json={"leader_character_id": leader, "name": "Отряд"}).json()["id"]
    return lead, pid


def test_without_gate_403_and_nobody_invited(real_gate):
    lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    with patch("main.httpx.get", return_value=_gate(False)):
        r = lead.post(f"/party/{pid}/invite", json={"character_id": 2})
    assert r.status_code == 403
    assert r.json()["detail"] == GATE_MESSAGE
    mine = lead.get("/party/mine", params={"character_id": 1}).json()
    assert [m["character_id"] for m in mine["members"]] == [1]


def test_with_gate_invited_and_check_args(real_gate):
    lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    with patch.object(main, "internal_token_headers", return_value={"X-Internal-Token": "tok"}), \
            patch("main.httpx.get", return_value=_gate(True)) as get:
        r = lead.post(f"/party/{pid}/invite", json={"character_id": 2})
    assert r.status_code == 200, r.text
    assert {m["character_id"]: m["status"] for m in r.json()["members"]}[2] == "invited"
    assert get.call_args.args[0].endswith("/locations/internal/action-gate")
    assert get.call_args.kwargs["params"] == {
        "character_id": 1, "location_id": 1, "action_type": "party_invite", "target_ref": 2,
    }
    assert get.call_args.kwargs["headers"] == {"X-Internal-Token": "tok"}


def test_gate_is_persistent_two_invites_one_post(real_gate):
    """A checked gate is not consumed: inviting a second player with a still-open gate works."""
    lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    _reg(3, user_id=30, loc=1)
    with patch("main.httpx.get", return_value=_gate(True)) as get:
        assert lead.post(f"/party/{pid}/invite", json={"character_id": 2}).status_code == 200
        assert lead.post(f"/party/{pid}/invite", json={"character_id": 3}).status_code == 200
    assert get.call_count == 2
    assert not hasattr(get, "post") or not get.post.called


@pytest.mark.parametrize("failure", [
    MagicMock(status_code=500, json=MagicMock(return_value={})),
    MagicMock(status_code=401, json=MagicMock(return_value={})),
    httpx.ConnectError("down"),
    httpx.ReadTimeout("slow"),
], ids=["5xx", "401", "connect-error", "timeout"])
def test_fails_closed(real_gate, failure):
    lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    kwargs = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
    with patch("main.httpx.get", **kwargs):
        r = lead.post(f"/party/{pid}/invite", json={"character_id": 2})
    assert r.status_code == 403
    assert r.json()["detail"] == GATE_MESSAGE


def test_other_location_answers_before_the_gate(real_gate):
    lead, pid = _party()
    _reg(2, user_id=20, loc=2)
    with patch("main.httpx.get") as get:
        r = lead.post(f"/party/{pid}/invite", json={"character_id": 2})
    assert r.status_code == 400
    get.assert_not_called()


def test_non_leader_cannot_invite(real_gate):
    _lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    _reg(3, user_id=30, loc=1)
    with patch("main.httpx.get", return_value=_gate(True)) as get:
        r = _client(20).post(f"/party/{pid}/invite", json={"character_id": 3})
    assert r.status_code == 403
    get.assert_not_called()


def test_target_already_in_party_answers_before_the_gate(real_gate):
    lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    with patch("main.httpx.get", return_value=_gate(True)):
        assert lead.post(f"/party/{pid}/invite", json={"character_id": 2}).status_code == 200
    with patch("main.httpx.get") as get:
        r = lead.post(f"/party/{pid}/invite", json={"character_id": 2})
    assert r.status_code == 409
    get.assert_not_called()
