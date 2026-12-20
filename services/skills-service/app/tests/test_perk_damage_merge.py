"""
(FEAT-256) Perk damage is a bonus to the skill, not a separate hit.

The resolver adds the summed ``amount`` of all selected perks' damage rows to
the first enemy-targeted base damage row (or the first base row when none is
aimed at the enemy). Type / chance / AoE / weapon slot / target of perk rows
are ignored. A skill without base damage rows ignores perk damage entirely.
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

import models  # noqa: E402
import crud  # noqa: E402


def _row(id_, amount, side="enemy", dtype="fire", **extra):
    return {
        "id": id_, "damage_type": dtype, "amount": amount, "description": None,
        "chance": 100, "target_side": side, "weapon_slot": "main_weapon",
        "aoe_shape": "single", "aoe_falloff": 50, "aoe_max_targets": 3, **extra,
    }


def _skill(base_damage, perks, base_effects=None):
    return {
        "id": 1, "name": "S", "skill_type": "attack", "skill_image": None,
        "base": {
            "cost_energy": 5, "cost_mana": 5, "cooldown": 1, "level_requirement": 1,
            "damage_entries": base_damage, "effects": base_effects or [],
        },
        "perks": perks,
    }


def _perk(id_, damage=(), effects=()):
    return {
        "id": id_, "name": f"P{id_}", "delta_cost_energy": None,
        "delta_cost_mana": None, "delta_cooldown": None,
        "damage_entries": list(damage), "effects": list(effects),
    }


def _cs(*perk_ids, level=1):
    return SimpleNamespace(
        level=level,
        selected_perks=[SimpleNamespace(skill_perk_id=p) for p in perk_ids],
    )


# ---------------------------------------------------------------------------
# pure merge
# ---------------------------------------------------------------------------

class TestMergePerkDamage:

    def test_single_base_row_gets_bonus(self):
        out = crud._merge_perk_damage([_row(1, 10)], [_row(9, 4, dtype="ice")])
        assert len(out) == 1
        assert out[0]["amount"] == 14
        # type / chance / aoe stay the base row's
        assert out[0]["damage_type"] == "fire"
        assert out[0]["id"] == 1

    def test_bonus_goes_to_first_enemy_row(self):
        base = [_row(1, 5, side="self"), _row(2, 10), _row(3, 7)]
        out = crud._merge_perk_damage(base, [_row(9, 3)])
        assert [d["amount"] for d in out] == [5, 13, 7]

    def test_all_enemies_counts_as_enemy(self):
        base = [_row(1, 5, side="self"), _row(2, 10, side="all_enemies")]
        out = crud._merge_perk_damage(base, [_row(9, 2)])
        assert [d["amount"] for d in out] == [5, 12]

    def test_first_is_lowest_id_not_list_order(self):
        base = [_row(7, 10), _row(3, 20)]
        out = crud._merge_perk_damage(base, [_row(9, 1)])
        assert [d["amount"] for d in out] == [10, 21]

    def test_no_enemy_row_falls_back_to_first_row(self):
        base = [_row(1, 5, side="self"), _row(2, 6, side="ally")]
        out = crud._merge_perk_damage(base, [_row(9, 4)])
        assert [d["amount"] for d in out] == [9, 6]

    def test_several_perk_rows_summed(self):
        out = crud._merge_perk_damage(
            [_row(1, 10)], [_row(8, 2), _row(9, 3, side="self"), _row(10, -1)]
        )
        assert len(out) == 1
        assert out[0]["amount"] == 14

    def test_no_base_damage_ignores_perk_damage(self):
        assert crud._merge_perk_damage([], [_row(9, 50)]) == []

    def test_no_perk_damage_keeps_base(self):
        base = [_row(1, 10), _row(2, 3)]
        out = crud._merge_perk_damage(base, [])
        assert out == base

    def test_source_rows_not_mutated(self):
        base = [_row(1, 10)]
        crud._merge_perk_damage(base, [_row(9, 5)])
        assert base[0]["amount"] == 10


# ---------------------------------------------------------------------------
# resolver (pure part)
# ---------------------------------------------------------------------------

class TestResolveFrom:

    def test_several_perks_one_hit(self):
        sk = _skill(
            [_row(1, 10), _row(2, 2)],
            [_perk(100, [_row(50, 3)]), _perk(101, [_row(51, 4, dtype="ice")]), _perk(102)],
        )
        res = crud._resolve_from(sk, _cs(100, 101, 102), 7)
        assert len(res["damage_entries"]) == 2
        assert [d["amount"] for d in res["damage_entries"]] == [17, 2]
        assert res["damage_entries"][0]["damage_type"] == "fire"

    def test_unselected_perk_damage_not_added(self):
        sk = _skill([_row(1, 10)], [_perk(100, [_row(50, 3)])])
        res = crud._resolve_from(sk, _cs(), 7)
        assert res["damage_entries"][0]["amount"] == 10

    def test_perk_without_damage(self):
        eff = {"effect_name": "slow", "target_side": "enemy", "attribute_key": None,
               "magnitude": 1, "duration": 1, "chance": 100}
        sk = _skill([_row(1, 10)], [_perk(100, effects=[eff])])
        res = crud._resolve_from(sk, _cs(100), 7)
        assert [d["amount"] for d in res["damage_entries"]] == [10]
        assert len(res["effects"]) == 1

    def test_support_skill_never_becomes_attack(self):
        sk = _skill([], [_perk(100, [_row(50, 25)])])
        res = crud._resolve_from(sk, _cs(100), 7)
        assert res["damage_entries"] == []

    def test_response_shape_unchanged(self):
        sk = _skill([_row(1, 10)], [_perk(100, [_row(50, 3)])])
        res = crud._resolve_from(sk, _cs(100), 7)
        assert set(res) == {
            "skill_id", "character_id", "level", "selected_perk_ids", "skill_type",
            "cost_energy", "cost_mana", "cooldown", "level_requirement",
            "damage_entries", "effects",
        }
        assert set(res["damage_entries"][0]) == set(_row(1, 10))


# ---------------------------------------------------------------------------
# DB-backed: resolve_owned_skills (FEAT-238 consumer) gets the same numbers
# ---------------------------------------------------------------------------

_engine = create_async_engine("sqlite+aiosqlite://", connect_args={"check_same_thread": False})
_Session = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)


@pytest_asyncio.fixture()
async def db():
    async with _engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    async with _Session() as session:
        yield session
    async with _engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.drop_all)


async def _seed(db: AsyncSession):
    db.add(models.Skill(id=1, name="Удар", skill_type="attack", purchase_cost=10))
    db.add(models.Skill(id=2, name="Щит", skill_type="defense", purchase_cost=10))
    await db.flush()
    db.add(models.SkillBaseDamage(id=1, skill_id=1, damage_type="physical", amount=10.0,
                                  chance=90, target_side="self"))
    db.add(models.SkillBaseDamage(id=2, skill_id=1, damage_type="fire", amount=5.0,
                                  chance=80, target_side="enemy", aoe_shape="splash"))
    db.add(models.SkillPerk(id=10, skill_id=1, name="Жар"))
    db.add(models.SkillPerk(id=11, skill_id=1, name="Пыл"))
    db.add(models.SkillPerk(id=20, skill_id=2, name="Шипы"))
    await db.flush()
    db.add(models.SkillPerkDamage(skill_perk_id=10, damage_type="ice", amount=3.0,
                                  chance=100, target_side="enemy", aoe_shape="all"))
    db.add(models.SkillPerkDamage(skill_perk_id=11, damage_type="ice", amount=4.0,
                                  chance=100, target_side="enemy"))
    db.add(models.SkillPerkDamage(skill_perk_id=20, damage_type="physical", amount=30.0,
                                  chance=100, target_side="enemy"))
    db.add(models.CharacterSkill(id=1, character_id=100, skill_id=1, level=2))
    db.add(models.CharacterSkill(id=2, character_id=100, skill_id=2, level=1))
    await db.flush()
    db.add(models.CharacterSkillPerk(character_skill_id=1, skill_perk_id=10))
    db.add(models.CharacterSkillPerk(character_skill_id=1, skill_perk_id=11))
    db.add(models.CharacterSkillPerk(character_skill_id=2, skill_perk_id=20))
    await db.commit()


@pytest.mark.asyncio
async def test_resolve_owned_and_single_agree(db):
    await _seed(db)
    owned = {r["skill_id"]: r for r in await crud.resolve_owned_skills(db, 100)}

    attack = owned[1]
    assert len(attack["damage_entries"]) == 2
    by_id = {d["id"]: d for d in attack["damage_entries"]}
    # +3 +4 go to the enemy row (id 2), its type / chance / AoE are kept
    assert by_id[2]["amount"] == 12.0
    assert by_id[2]["damage_type"] == "fire"
    assert by_id[2]["chance"] == 80
    assert by_id[2]["aoe_shape"] == "splash"
    assert by_id[1]["amount"] == 10.0

    # defence skill without base damage: perk damage ignored, no attack
    assert owned[2]["damage_entries"] == []

    single = await crud.resolve_character_skill(db, 100, 1)
    assert single["damage_entries"] == attack["damage_entries"]
