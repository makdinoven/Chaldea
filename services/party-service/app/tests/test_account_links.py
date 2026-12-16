"""FEAT-239: no two characters of one account in a squad.

Pure helper tests (``account_links`` on a tiny SQLite ``characters`` table), the invite / accept refusals on the
test_party.py harness (account keys come from its registry) and the data-only cleanup migration 002.
"""
import importlib.util
import os
import types

import pytest
from sqlalchemy import create_engine, text

import account_links
import main
import models
from tests.test_party import _TestSession, _client, _reg, _setup, CHARS  # noqa: F401 (autouse fixture)

PARTY_MESSAGE = "Нельзя быть в одном отряде со своим персонажем"
_REAL_ACCOUNT_KEYS = account_links.account_keys  # captured before the harness patches it


# --------------------------------------------------------------------------------------------- pure helper

@pytest.fixture()
def chars_db():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE characters (id INTEGER PRIMARY KEY, user_id INTEGER, is_npc INTEGER)"))
        c.execute(text("INSERT INTO characters VALUES (1, 10, 0), (2, 10, 0), (3, 20, 0), (4, NULL, 1), "
                       "(5, NULL, 0), (6, 10, 1)"))
    with eng.connect() as conn:
        yield conn


def test_account_key_pure():
    assert account_links.account_key(10, 0) == 10
    assert account_links.account_key(10, False) == 10
    assert account_links.account_key(None, 0) is None
    assert account_links.account_key(10, 1) is None  # an NPC never has an account


def test_helpers_on_sqlite(chars_db, monkeypatch):
    monkeypatch.setattr(account_links, "account_keys", _REAL_ACCOUNT_KEYS)
    assert account_links.characters_share_account(chars_db, 1, 2) is True
    assert account_links.characters_share_account(chars_db, 1, 1) is False      # the same character
    assert account_links.characters_share_account(chars_db, 1, 3) is False      # another account
    assert account_links.characters_share_account(chars_db, 4, 5) is False      # NPC / unlinked
    assert account_links.characters_share_account(chars_db, 1, 6) is False      # NPC with a user_id
    assert account_links.characters_share_account(chars_db, 1, 999) is False   # unknown id
    assert account_links.same_account_character_ids(chars_db, 1, [1, 2, 3, 4, 6]) == {2}
    assert account_links.same_account_character_ids(chars_db, 5, [1, 2]) == set()
    assert account_links.drop_conflicting(chars_db, [2, 3, 4, 1], [3]) == [2, 4]  # 3 vs against, 1 repeats 2
    assert account_links.drop_conflicting(chars_db, [], [1]) == []



# --------------------------------------------------------------------------------------------- invite / accept

def _party(leader=1, user=10, loc=1):
    _reg(leader, user_id=user, loc=loc)
    lead = _client(user)
    pid = lead.post("/party/", json={"leader_character_id": leader, "name": "Отряд"}).json()["id"]
    return lead, pid


def test_invite_own_alt_refused_before_gate(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "_has_action_gate", lambda *a, **k: calls.append(a) or True)
    lead, pid = _party()
    _reg(2, user_id=10, loc=1)  # the leader's own second character
    r = lead.post(f"/party/{pid}/invite", json={"character_id": 2})
    assert r.status_code == 403
    assert r.json()["detail"] == PARTY_MESSAGE
    assert calls == []  # the gate is not even looked at
    mine = lead.get("/party/mine", params={"character_id": 1}).json()
    assert [m["character_id"] for m in mine["members"]] == [1]


def test_invite_alt_of_invited_member_refused():
    lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    _reg(3, user_id=20, loc=1)  # same account as 2
    assert lead.post(f"/party/{pid}/invite", json={"character_id": 2}).status_code == 200
    r = lead.post(f"/party/{pid}/invite", json={"character_id": 3})
    assert r.status_code == 403
    assert r.json()["detail"] == PARTY_MESSAGE


def test_invite_other_account_allowed_and_npc_unaffected():
    lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    assert lead.post(f"/party/{pid}/invite", json={"character_id": 2}).status_code == 200
    CHARS[3] = {"id": 3, "user_id": 10, "is_npc": 1, "current_location_id": 1, "name": "НПС", "avatar": None}
    # an NPC row (even with a user_id) has no account key -> the FEAT-239 rule does not refuse it
    r = lead.post(f"/party/{pid}/invite", json={"character_id": 3})
    assert r.status_code != 403 or r.json()["detail"] != PARTY_MESSAGE


def test_accept_rechecks_and_drops_the_invite():
    lead, pid = _party()
    _reg(2, user_id=20, loc=1)
    _reg(3, user_id=20, loc=1)
    assert lead.post(f"/party/{pid}/invite", json={"character_id": 2}).status_code == 200
    assert _client(20).post(f"/party/{pid}/respond", json={"character_id": 2, "accept": True}).status_code == 200
    # legacy row (made before the rule): character 3 of the same account is invited too
    db = _TestSession()
    db.add(models.PartyMember(party_id=pid, character_id=3, user_id=20, is_leader=False,
                              status=models.MemberStatus.invited))
    db.commit()
    db.close()
    r = _client(20).post(f"/party/{pid}/respond", json={"character_id": 3, "accept": True})
    assert r.status_code == 403
    assert r.json()["detail"] == PARTY_MESSAGE
    db = _TestSession()
    assert db.query(models.PartyMember).filter_by(party_id=pid, character_id=3).first() is None
    db.close()


# --------------------------------------------------------------------------------------------- migration 002

def _load_migration():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "002_same_account_cleanup.py")
    spec = importlib.util.spec_from_file_location("mig002", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cleanup_migration_keeps_leader_then_earliest_accepted_and_is_idempotent():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE characters (id INTEGER PRIMARY KEY, user_id INTEGER, is_npc INTEGER)"))
        c.execute(text("CREATE TABLE party_members (id INTEGER PRIMARY KEY, party_id INTEGER, character_id INTEGER,"
                       " user_id INTEGER, is_leader INTEGER, status VARCHAR(10), joined_at DATETIME)"))
        c.execute(text("INSERT INTO characters VALUES (1,10,0),(2,10,0),(3,20,0),(4,20,0),(5,20,0),(6,NULL,1),"
                       "(7,NULL,1)"))
        c.execute(text(
            "INSERT INTO party_members VALUES "
            "(1,1,1,10,1,'accepted','2026-01-01'),"   # leader (account 10) — kept
            "(2,1,2,10,0,'accepted','2025-01-01'),"   # leader's alt, earlier — removed (leader wins)
            "(3,1,3,20,0,'invited','2025-01-01'),"    # account 20: invited — removed
            "(4,1,4,20,0,'accepted','2026-02-01'),"   # account 20: earliest accepted — kept
            "(5,1,5,20,0,'accepted','2026-03-01'),"   # account 20: later accepted — removed
            "(6,1,6,0,0,'accepted','2026-01-01'),"    # NPCs — untouched
            "(7,1,7,0,0,'accepted','2026-01-01'),"
            "(8,2,2,10,1,'accepted','2026-01-01')"    # another party — untouched
        ))
    mig = _load_migration()
    with eng.begin() as c:
        mig.op = types.SimpleNamespace(get_bind=lambda: c)
        mig.upgrade()
    with eng.begin() as c:
        left = [r[0] for r in c.execute(text("SELECT id FROM party_members ORDER BY id"))]
    assert left == [1, 4, 6, 7, 8]
    with eng.begin() as c:
        mig.op = types.SimpleNamespace(get_bind=lambda: c)
        mig.upgrade()  # idempotent
        mig.downgrade()  # no-op
    with eng.begin() as c:
        assert [r[0] for r in c.execute(text("SELECT id FROM party_members ORDER BY id"))] == left
