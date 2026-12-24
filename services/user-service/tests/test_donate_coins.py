"""FEAT-265 — donate coins (future premium currency): internal idempotent credit route.

POST /users/internal/{user_id}/donate-coins/credit
- requires X-Internal-Token (401 without / wrong, 503 when unset is covered by the shared gate tests);
- credits once per idempotency_key: a repeat answers duplicate=true and adds nothing;
- the same key for another account -> 409; bad amounts -> 400; unknown user -> 404;
- the balance is exposed on /users/me (`donate_coins`).
"""
import pytest

import auth
import models
from crud import create_user
from schemas import UserCreate

INTERNAL_TOKEN = "test-internal-token"
HEADERS = {"X-Internal-Token": INTERNAL_TOKEN}


@pytest.fixture(autouse=True)
def _internal_token_configured(monkeypatch):
    monkeypatch.setattr(auth, "INTERNAL_SERVICE_TOKEN", INTERNAL_TOKEN)


def _user(db, n=1):
    return create_user(db, UserCreate(email=f"dc{n}@test.com", username=f"dcuser{n}", password="Pass1234"))


def _credit(client, user_id, amount=5, key="k1", headers=HEADERS):
    return client.post(f"/users/internal/{user_id}/donate-coins/credit",
                       json={"amount": amount, "reason": "tarot_reward", "idempotency_key": key},
                       headers=headers)


class TestDonateCoinCredit:
    def test_new_user_has_zero(self, db_session):
        user = _user(db_session)
        assert user.donate_coins == 0

    def test_credit_once_per_key(self, client, db_session):
        user = _user(db_session)
        first = _credit(client, user.id, 5, "activity_tarot:u:1:d:2026-12-24:r:0:donate_coins")
        assert first.status_code == 200
        assert first.json() == {"user_id": user.id, "donate_coins": 5, "duplicate": False}
        again = _credit(client, user.id, 5, "activity_tarot:u:1:d:2026-12-24:r:0:donate_coins")
        assert again.status_code == 200
        assert again.json()["duplicate"] is True and again.json()["donate_coins"] == 5
        other = _credit(client, user.id, 3, "another-key")
        assert other.json()["donate_coins"] == 8
        rows = db_session.query(models.DonateCoinLedger).filter_by(user_id=user.id).all()
        assert sorted(r.amount for r in rows) == [3, 5]

    def test_same_key_for_another_account_is_rejected(self, client, db_session):
        a, b = _user(db_session, 1), _user(db_session, 2)
        assert _credit(client, a.id, 5, "shared").status_code == 200
        resp = _credit(client, b.id, 5, "shared")
        assert resp.status_code == 409
        db_session.refresh(b)
        assert b.donate_coins == 0

    @pytest.mark.parametrize("amount", [0, -1, 1_000_001])
    def test_bad_amount(self, client, db_session, amount):
        user = _user(db_session)
        assert _credit(client, user.id, amount).status_code == 400

    def test_missing_key_is_422(self, client, db_session):
        user = _user(db_session)
        resp = client.post(f"/users/internal/{user.id}/donate-coins/credit",
                           json={"amount": 1, "reason": "x"}, headers=HEADERS)
        assert resp.status_code == 422

    def test_unknown_user(self, client, db_session):
        assert _credit(client, 999999).status_code == 404

    def test_requires_internal_token(self, client, db_session):
        user = _user(db_session)
        assert _credit(client, user.id, headers={}).status_code == 401
        assert _credit(client, user.id, headers={"X-Internal-Token": "wrong"}).status_code == 401
        db_session.refresh(user)
        assert user.donate_coins == 0

    def test_me_response_carries_the_balance(self):
        import schemas
        assert schemas.MeResponse.__fields__["donate_coins"].default == 0
