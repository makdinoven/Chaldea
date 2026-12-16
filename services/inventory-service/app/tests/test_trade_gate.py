"""FEAT-237 stage 3 (QA task #14): `POST /inventory/trade/propose` needs the initiator's «Обмен» post gate.

The gate lives in locations-service (`GET /locations/internal/action-gate`, X-Internal-Token) and is
CHECKED, not consumed — it stays valid while the character stays on the location. The check fails
closed: any error / non-200 from locations-service refuses the trade (403).
"""

from unittest.mock import MagicMock, patch

import httpx
import pytest

import main
from auth_http import get_current_user_via_http, UserRead
from tests.test_trade import _create_characters_table, _insert_character

pytestmark = pytest.mark.real_trade_gate

GATE_MESSAGE = "Нужен пост с действием «Обмен» с этим персонажем"


@pytest.fixture()
def env(client, db_session):
    _create_characters_table(db_session)
    _insert_character(db_session, 1, user_id=1, name="Alice", location=1, gold=500)
    _insert_character(db_session, 2, user_id=2, name="Bob", location=1, gold=300)
    _insert_character(db_session, 3, user_id=3, name="Eve", location=2, gold=0)
    db_session.commit()
    from main import app

    user = UserRead(id=1, username="alice", role="user", permissions=[])
    app.dependency_overrides[get_current_user_via_http] = lambda: user
    with patch("main.publish_notification_sync"):
        yield {"client": client, "db": db_session, "app": app}
    app.dependency_overrides.pop(get_current_user_via_http, None)


def _propose(client, initiator=1, target=2):
    return client.post("/inventory/trade/propose", json={
        "initiator_character_id": initiator, "target_character_id": target,
    })


def _gate_response(open_):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"open": open_}
    return resp


class TestProposeNeedsGate:
    def test_without_gate_403_and_no_trade(self, env):
        with patch("main.httpx.get", return_value=_gate_response(False)) as get:
            r = _propose(env["client"])
        assert r.status_code == 403
        assert r.json()["detail"] == GATE_MESSAGE
        assert get.call_count == 1
        n = env["db"].execute(main.text("SELECT COUNT(*) FROM trade_offers")).scalar()
        assert n == 0

    def test_with_gate_trade_created_and_check_args(self, env):
        with patch.dict("os.environ", {"INTERNAL_SERVICE_TOKEN": "tok"}), \
                patch("main.httpx.get", return_value=_gate_response(True)) as get:
            r = _propose(env["client"])
        assert r.status_code == 201, r.text
        url = get.call_args.args[0]
        kwargs = get.call_args.kwargs
        assert url.endswith("/locations/internal/action-gate")
        assert kwargs["params"] == {
            "character_id": 1, "location_id": 1, "action_type": "trade", "target_ref": 2,
        }
        assert kwargs["headers"] == {"X-Internal-Token": "tok"}
        assert kwargs["timeout"] == main.GATE_CHECK_TIMEOUT_SECONDS

    def test_gate_is_checked_not_consumed_second_proposal_after_cancel(self, env):
        """The same gate opens a second trade after the first is cancelled (persistent gate)."""
        c = env["client"]
        with patch("main.httpx.get", return_value=_gate_response(True)) as get:
            first = _propose(c)
            assert first.status_code == 201, first.text
            cancel = c.post(f"/inventory/trade/{first.json()['trade_id']}/cancel")
            assert cancel.status_code == 200
            second = _propose(c)
        assert second.status_code == 201, second.text
        assert get.call_count == 2
        # only GETs (checks) — the helper never POSTs a consume
        assert all(call.args[0].endswith("/locations/internal/action-gate") for call in get.call_args_list)

    @pytest.mark.parametrize("failure", [
        MagicMock(status_code=500, json=MagicMock(return_value={})),
        MagicMock(status_code=401, json=MagicMock(return_value={"detail": "bad token"})),
        httpx.ConnectError("down"),
        httpx.ReadTimeout("slow"),
    ], ids=["5xx", "401", "connect-error", "timeout"])
    def test_fails_closed(self, env, failure):
        kwargs = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
        with patch("main.httpx.get", **kwargs):
            r = _propose(env["client"])
        assert r.status_code == 403
        assert r.json()["detail"] == GATE_MESSAGE


class TestChecksBeforeTheGate:
    """Cheaper validations answer first and never call locations-service."""

    def test_self_trade(self, env):
        with patch("main.httpx.get") as get:
            r = _propose(env["client"], 1, 1)
        assert r.status_code == 400
        get.assert_not_called()

    def test_other_location(self, env):
        with patch("main.httpx.get") as get:
            r = _propose(env["client"], 1, 3)
        assert r.status_code == 400
        get.assert_not_called()

    def test_foreign_initiator(self, env):
        with patch("main.httpx.get") as get:
            r = _propose(env["client"], 2, 1)
        assert r.status_code == 403
        get.assert_not_called()

    def test_unauthenticated(self, client, db_session):
        r = client.post("/inventory/trade/propose", json={"initiator_character_id": 1, "target_character_id": 2})
        assert r.status_code == 401


class TestHelper:
    def test_open_true(self):
        with patch("main.httpx.get", return_value=_gate_response(True)):
            assert main._has_action_gate(1, 5, "trade", 2) is True

    def test_open_false(self):
        with patch("main.httpx.get", return_value=_gate_response(False)):
            assert main._has_action_gate(1, 5, "trade", 2) is False

    def test_garbage_body_is_false(self):
        resp = MagicMock(status_code=200)
        resp.json.side_effect = ValueError("not json")
        with patch("main.httpx.get", return_value=resp):
            assert main._has_action_gate(1, 5, "trade", 2) is False
