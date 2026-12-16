"""
FEAT-238 #5 (QA) — skills-service: GET /skills/internal/characters/{id}/resolved-skills.

Internal bulk resolver used by locations-service for the «Навык» post gate.
Real ORM rows (no crud mocks): numbers must equal the single-skill resolver
``GET /skills/{id}/resolved`` (same numbers battle uses), perk names come from
the selected perks only, ordered by skill name; empty list for no skills.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from httpx import ASGITransport  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

_engine = create_async_engine(
    "sqlite+aiosqlite://",
    connect_args={"check_same_thread": False},
)
_Session = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)

import auth_http  # noqa: E402
import models  # noqa: E402
import main as main_module  # noqa: E402
from main import app  # noqa: E402
from auth_http import allow_jwt_or_service_token  # noqa: E402

app.router.on_startup.clear()

TOKEN = "test-internal-token-feat238"
GOOD = {"X-Internal-Token": TOKEN}
CHAR = 100
EMPTY_CHAR = 200


def _path(cid) -> str:
    return f"/skills/internal/characters/{cid}/resolved-skills"


async def _override_get_db():
    async with _Session() as session:
        yield session


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)


@pytest_asyncio.fixture()
async def client():
    async with _engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    async with _Session() as db:
        # Skill A: «Ярость» — attack, two perks, one picked.
        db.add(models.Skill(id=1, name="Ярость", skill_type="Attack", skill_image="a.png",
                            cost_energy=5, cost_mana=10, cooldown=2, level_requirement=1))
        # Skill B: «Исцеление» — heal for ally, no perks picked.
        db.add(models.Skill(id=2, name="Исцеление", skill_type="Support",
                            cost_energy=0, cost_mana=30, cooldown=0, level_requirement=1))
        # Skill C: not owned.
        db.add(models.Skill(id=3, name="Чужой", skill_type="Attack",
                            cost_energy=1, cost_mana=1, cooldown=1, level_requirement=1))
        await db.flush()
        db.add(models.SkillBaseEffect(skill_id=2, effect_name="hp", target_side="ally",
                                      chance=100, duration=2, magnitude=15.0, attribute_key="hp"))
        db.add(models.SkillPerk(id=10, skill_id=1, name="Жгучая", delta_cost_mana=4,
                                delta_cost_energy=-2, delta_cooldown=1))
        db.add(models.SkillPerk(id=11, skill_id=1, name="Не выбрана", delta_cost_mana=99))
        await db.flush()
        db.add(models.SkillPerkEffect(skill_perk_id=10, effect_name="mana", target_side="self",
                                      chance=100, duration=1, magnitude=5.0, attribute_key="mana"))
        cs1 = models.CharacterSkill(id=1, character_id=CHAR, skill_id=1, level=1)
        cs2 = models.CharacterSkill(id=2, character_id=CHAR, skill_id=2, level=0)
        db.add_all([cs1, cs2])
        await db.flush()
        db.add(models.CharacterSkillPerk(character_skill_id=1, skill_perk_id=10))
        await db.commit()

    app.dependency_overrides[main_module.get_db] = _override_get_db
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
    async with _engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.drop_all)


class TestAuth:
    @pytest.mark.asyncio
    async def test_no_token_rejected(self, client):
        resp = await client.get(_path(CHAR))
        assert resp.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_wrong_token_rejected(self, client):
        resp = await client.get(_path(CHAR), headers={"X-Internal-Token": "nope"})
        assert resp.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_bearer_with_secret_rejected(self, client):
        resp = await client.get(_path(CHAR), headers={"Authorization": f"Bearer {TOKEN}"})
        assert resp.status_code in (401, 403)


class TestPayload:
    @pytest.mark.asyncio
    async def test_owned_skills_ordered_by_name(self, client):
        resp = await client.get(_path(CHAR), headers=GOOD)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        # «Исцеление» < «Ярость»; the not-owned skill is absent.
        assert [s["skill_id"] for s in data] == [2, 1]
        assert [s["name"] for s in data] == ["Исцеление", "Ярость"]

    @pytest.mark.asyncio
    async def test_perk_deltas_and_names(self, client):
        data = (await client.get(_path(CHAR), headers=GOOD)).json()
        rage = next(s for s in data if s["skill_id"] == 1)
        assert rage["cost_mana"] == 14
        assert rage["cost_energy"] == 3
        assert rage["cooldown"] == 3
        assert rage["level"] == 1
        assert rage["selected_perk_ids"] == [10]
        assert rage["perk_names"] == ["Жгучая"]
        assert rage["skill_image"] == "a.png"
        assert rage["skill_type"] == "Attack"
        assert [(e["effect_name"], e["target_side"], e["magnitude"]) for e in rage["effects"]] == [
            ("mana", "self", 5.0)
        ]
        heal = next(s for s in data if s["skill_id"] == 2)
        assert heal["perk_names"] == []
        assert heal["effects"][0]["attribute_key"] == "hp"
        assert heal["effects"][0]["duration"] == 2

    @pytest.mark.asyncio
    async def test_numbers_equal_single_resolver(self, client):
        async def _svc():
            return None

        app.dependency_overrides[allow_jwt_or_service_token] = _svc
        bulk = (await client.get(_path(CHAR), headers=GOOD)).json()
        for item in bulk:
            single = (await client.get(
                f"/skills/{item['skill_id']}/resolved", params={"character_id": CHAR}
            )).json()
            for key in ("cost_mana", "cost_energy", "cooldown", "level", "selected_perk_ids",
                        "skill_type"):
                assert item[key] == single[key], key
            assert len(item["effects"]) == len(single["effects"])

    @pytest.mark.asyncio
    async def test_empty_for_no_skills(self, client):
        resp = await client.get(_path(EMPTY_CHAR), headers=GOOD)
        assert resp.status_code == 200
        assert resp.json() == []

    @pytest.mark.asyncio
    async def test_non_positive_id_empty(self, client):
        resp = await client.get(_path(0), headers=GOOD)
        assert resp.status_code == 200
        assert resp.json() == []

    @pytest.mark.asyncio
    async def test_non_int_id_422(self, client):
        resp = await client.get(_path("1;DROP"), headers=GOOD)
        assert resp.status_code == 422


class TestRouteOrder:
    def test_registered_before_generic(self):
        paths = [r.path for r in app.routes]
        assert paths.index("/skills/internal/characters/{character_id}/resolved-skills") < \
            paths.index("/skills/{skill_id}")
