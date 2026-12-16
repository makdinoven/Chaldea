"""The «Навык» gate of RP posts (FEAT-238).

A post may carry ``skill_uses`` — the author's own skills used in the post (max 10, each once). Every skill adds
``SKILL_GATE_SYMBOL_COST`` characters to the post budget, spends its resolved mana / energy (character-attributes
``/internal/skill-cast``) and goes on cooldown measured in the author's WRITTEN posts
(``character_post_counters.post_seq``). Untargeted = a pure RP mark. A target may be chosen only for skills
with peaceful rows (heal HP / restore mana / energy / stamina): the caster, or a player character standing on
the post's location (not in battle, conscious, not the same account) — then the battle amounts are applied
at once, capped at max.

Not an ``action_gates`` type: it unlocks nothing later. State lives in ``post_skill_uses`` (snapshot of the
card for the feed) and ``character_post_counters``.
"""

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Tuple

import httpx
from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

import account_links
import models
import schemas
from config import settings

logger = logging.getLogger(__name__)

INTERNAL_SERVICE_TOKEN = os.environ.get("INTERNAL_SERVICE_TOKEN", "")

SKILL_GATE_SYMBOL_COST = 300
POST_SKILLS_MAX = schemas.POST_SKILLS_MAX
PEACEFUL_RESOURCES = ("hp", "mana", "energy", "stamina")
PEACEFUL_SIDES_SELF = {"self"}
PEACEFUL_SIDES_TARGET = {"ally", "all_allies"}
CAST_TIMEOUT_SECONDS = 5.0
READ_TIMEOUT_SECONDS = 5.0

TARGETING_NONE = "none"
TARGETING_SELF = "self"
TARGETING_ANY = "any"

# Same aliases as battle-service buffs._ATTRIBUTE_ALIASES (none of them is a resource today, kept for parity).
_ATTRIBUTE_ALIASES = {
    "crit_chance": "critical_hit_chance",
    "dodge_chance": "dodge",
    "crit_damage": "critical_damage",
}

MSG_DUPLICATE = "Навык можно применить в посте только один раз"
MSG_NOT_OWNED = "У персонажа нет этого навыка"
MSG_SKILLS_UNAVAILABLE = "Не удалось проверить навыки, попробуйте ещё раз"
MSG_COOLDOWN = "Навык «{name}» перезаряжается: {left}"
MSG_NO_PEACEFUL = "Навык «{name}» нельзя направить на цель — у него нет лечения или восстановления"
MSG_SELF_ONLY = "Навык «{name}» действует только на самого персонажа"
MSG_TARGET_NOT_HERE = "Цель не находится на этой локации"
MSG_TARGET_IN_BATTLE = "Цель сейчас в бою"
MSG_TARGET_UNCONSCIOUS = "Цель без сознания — навык на неё не подействует"
MSG_CAST_FAILED = "Не удалось применить навык, попробуйте ещё раз"
MSG_POST_FAILED = "Не удалось опубликовать пост"
MSG_COUNTER_RACE = "Персонаж уже публикует другой пост — попробуйте ещё раз"
MSG_OPTIONS_FAILED = "Не удалось загрузить навыки"

REASON_NO_MANA = "не хватает маны"
REASON_NO_ENERGY = "не хватает энергии"
TARGET_REASON_IN_BATTLE = "В бою"
TARGET_REASON_UNCONSCIOUS = "Без сознания"


def _internal_headers() -> dict:
    return {"X-Internal-Token": INTERNAL_SERVICE_TOKEN}


# ------------------------------------------------------------------------------------------------ pure helpers

def posts_word(n: int) -> str:
    """Russian plural of «пост» for n."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return "пост"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "поста"
    return "постов"


def cooldown_left_text(n: int) -> str:
    return f"ещё {int(n)} {posts_word(n)}"


def normalize_attribute(row: dict) -> str:
    """Normalised attribute of a resolved effect row — same rule as battle-service ``buffs._normalize_effect``:
    ``attribute_key`` (canonicalised) if set, else the effect name lower-cased with ``_`` (``buff:`` /
    ``resist:`` names are never resources)."""
    key = row.get("attribute_key")
    if key:
        return _ATTRIBUTE_ALIASES.get(key, key)
    name = str(row.get("effect_name") or "")
    parts = [s.strip().lower() for s in name.split(":", 1)]
    if len(parts) == 2 and parts[0] in ("buff", "resist"):
        return f"{parts[0]}:{parts[1]}"
    return name.replace(" ", "_").lower()


def heal_amount(magnitude, duration) -> int:
    """All battle doses at once: magnitude × max(1, duration), rounded half-up (default D2)."""
    total = Decimal(str(magnitude or 0)) * max(1, int(duration or 0))
    return int(total.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def peaceful_rows(effects) -> Dict[str, List[dict]]:
    """{"self": [{resource, amount}], "target": [{resource, amount}]} — the peaceful rows of a resolved skill:
    a resource attribute, positive magnitude, side self (→ caster) or ally / all_allies (→ the chosen target).
    Negative / enemy rows, buffs and damage are pure RP. Amounts summed per resource and side."""
    out = {"self": {}, "target": {}}
    for row in effects or []:
        try:
            magnitude = float(row.get("magnitude") or 0)
        except (TypeError, ValueError):
            continue
        if magnitude <= 0:
            continue
        resource = normalize_attribute(row)
        if resource not in PEACEFUL_RESOURCES:
            continue
        side = row.get("target_side") or "self"
        if side in PEACEFUL_SIDES_SELF:
            bucket = out["self"]
        elif side in PEACEFUL_SIDES_TARGET:
            bucket = out["target"]
        else:
            continue
        amount = heal_amount(magnitude, row.get("duration"))
        if amount > 0:
            bucket[resource] = bucket.get(resource, 0) + amount
    return {side: [{"resource": r, "amount": a} for r, a in rows.items()] for side, rows in out.items()}


def targeting_of(peaceful: Dict[str, List[dict]]) -> str:
    if peaceful.get("target"):
        return TARGETING_ANY
    if peaceful.get("self"):
        return TARGETING_SELF
    return TARGETING_NONE


def cooldown_remaining(last_seq: int, cooldown: int, current_seq: int) -> int:
    """Posts left before the skill is usable again. Used in post P with cooldown cd → unavailable in posts
    P+1..P+cd, usable in P+cd+1. ``current_seq`` = the author's last written post number."""
    return max(0, int(last_seq) + int(cooldown) - int(current_seq))


# ------------------------------------------------------------------------------------------------ counter

def _insert_ignore(session: AsyncSession) -> str:
    return "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"


def _for_update(session: AsyncSession) -> str:
    return "" if session.bind.dialect.name == "sqlite" else " FOR UPDATE"


async def read_post_seq(session: AsyncSession, character_id: int) -> int:
    value = (await session.execute(
        text("SELECT post_seq FROM character_post_counters WHERE character_id = :c"), {"c": int(character_id)},
    )).scalar()
    return int(value or 0)


async def lock_post_counter(session: AsyncSession, character_id: int) -> int:
    """Create the counter row if missing and lock it (held until the post commit / rollback). Locking read →
    the latest committed value."""
    await session.execute(
        text(f"{_insert_ignore(session)} INTO character_post_counters (character_id, post_seq) VALUES (:c, 0)"),
        {"c": int(character_id)},
    )
    value = (await session.execute(
        text(f"SELECT post_seq FROM character_post_counters WHERE character_id = :c{_for_update(session)}"),
        {"c": int(character_id)},
    )).scalar()
    return int(value or 0)


async def bump_post_counter(session: AsyncSession, character_id: int) -> int:
    """+1 written post, inside the caller's transaction (the caller commits together with the post).
    Returns the new value = the number of this post."""
    await session.execute(
        text(f"{_insert_ignore(session)} INTO character_post_counters (character_id, post_seq) VALUES (:c, 0)"),
        {"c": int(character_id)},
    )
    await session.execute(
        text("UPDATE character_post_counters SET post_seq = post_seq + 1, updated_at = CURRENT_TIMESTAMP "
             "WHERE character_id = :c"),
        {"c": int(character_id)},
    )
    return await read_post_seq(session, character_id)


async def last_uses(session: AsyncSession, character_id: int) -> Dict[int, Tuple[int, int]]:
    """{skill_id: (post_seq, cooldown)} of the LAST use of every skill the character has used in posts."""
    rows = (await session.execute(
        text(
            "SELECT u.skill_id, u.post_seq, u.cooldown FROM post_skill_uses u "
            "JOIN (SELECT skill_id, MAX(post_seq) AS m FROM post_skill_uses WHERE character_id = :c "
            "      GROUP BY skill_id) x ON x.skill_id = u.skill_id AND x.m = u.post_seq "
            "WHERE u.character_id = :c"
        ),
        {"c": int(character_id)},
    )).fetchall()
    out: Dict[int, Tuple[int, int]] = {}
    for skill_id, seq, cd in rows:
        prev = out.get(int(skill_id))
        if prev is None or int(cd or 0) > prev[1]:
            out[int(skill_id)] = (int(seq), int(cd or 0))
    return out


async def cooldowns(session: AsyncSession, character_id: int) -> Tuple[int, Dict[int, int]]:
    """(current post_seq, {skill_id: posts left}) — only skills still cooling down."""
    current = await read_post_seq(session, character_id)
    left = {}
    for skill_id, (seq, cd) in (await last_uses(session, character_id)).items():
        r = cooldown_remaining(seq, cd, current)
        if r > 0:
            left[skill_id] = r
    return current, left


# ------------------------------------------------------------------------------------------------ remote calls

async def fetch_resolved_skills(character_id: int) -> List[dict]:
    """Every owned skill of the character, resolved by skills-service (internal). Failure → 503."""
    url = f"{settings.SKILLS_SERVICE_URL}/skills/internal/characters/{int(character_id)}/resolved-skills"
    try:
        async with httpx.AsyncClient(timeout=READ_TIMEOUT_SECONDS) as client:
            resp = await client.get(url, headers=_internal_headers())
    except httpx.HTTPError as exc:
        logger.warning("resolved-skills failed for %s: %s", character_id, type(exc).__name__)
        raise HTTPException(status_code=503, detail=MSG_SKILLS_UNAVAILABLE)
    if resp.status_code != 200:
        logger.warning("resolved-skills for %s returned %s", character_id, resp.status_code)
        raise HTTPException(status_code=503, detail=MSG_SKILLS_UNAVAILABLE)
    data = resp.json()
    return data if isinstance(data, list) else []


async def cast(character_id: int, cost_mana: int, cost_energy: int, restores: List[dict]) -> dict:
    """POST attributes /internal/skill-cast. 400/404/409 → the same status + Russian detail; anything else →
    503 «Не удалось применить навык…»."""
    url = f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/internal/skill-cast"
    body = {"caster_id": int(character_id), "cost_mana": int(cost_mana), "cost_energy": int(cost_energy),
            "restores": restores}
    try:
        async with httpx.AsyncClient(timeout=CAST_TIMEOUT_SECONDS) as client:
            resp = await client.post(url, json=body, headers=_internal_headers())
    except httpx.HTTPError as exc:
        logger.warning("skill-cast failed for %s: %s", character_id, type(exc).__name__)
        raise HTTPException(status_code=503, detail=MSG_CAST_FAILED)
    if resp.status_code in (400, 404, 409):
        detail = None
        try:
            detail = resp.json().get("detail")
        except Exception:
            pass
        if not isinstance(detail, str) or not detail:
            detail = MSG_CAST_FAILED
        raise HTTPException(status_code=resp.status_code, detail=detail)
    if resp.status_code != 200:
        logger.warning("skill-cast for %s returned %s", character_id, resp.status_code)
        raise HTTPException(status_code=503, detail=MSG_CAST_FAILED)
    return resp.json()


async def refund(character_id: int, mana: int, energy: int) -> bool:
    """Compensating refund after a failed post commit (existing internal /recover). Best effort."""
    if not mana and not energy:
        return True
    url = f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/{int(character_id)}/recover"
    try:
        async with httpx.AsyncClient(timeout=CAST_TIMEOUT_SECONDS) as client:
            resp = await client.post(url, json={"mana_recovery": int(mana), "energy_recovery": int(energy)},
                                     headers=_internal_headers())
        if resp.status_code == 200:
            return True
        logger.error("skill refund for %s returned %s (mana %s, energy %s)", character_id, resp.status_code,
                     mana, energy)
    except httpx.HTTPError as exc:
        logger.error("skill refund for %s failed: %s (mana %s, energy %s)", character_id,
                     type(exc).__name__, mana, energy)
    return False


# ------------------------------------------------------------------------------------------------ targets

async def _characters(session: AsyncSession, ids) -> Dict[int, dict]:
    ids = sorted({int(i) for i in ids})
    if not ids:
        return {}
    rows = (await session.execute(
        text("SELECT id, name, is_npc, current_location_id, unconscious_until, user_id FROM characters "
             "WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)),
        {"ids": ids},
    )).fetchall()
    # A character without an account (orphaned / service row) is never a player target: treated like an NPC.
    return {int(r[0]): {"id": int(r[0]), "name": r[1], "is_npc": bool(r[2]) or r[5] is None,
                        "location_id": int(r[3]) if r[3] is not None else None,
                        "unconscious_until": r[4]} for r in rows}


def _is_knocked_out(unconscious_until, now: Optional[datetime] = None) -> bool:
    if unconscious_until is None:
        return False
    if isinstance(unconscious_until, str):
        try:
            unconscious_until = datetime.fromisoformat(unconscious_until)
        except ValueError:
            return False
    if unconscious_until.tzinfo is not None:
        unconscious_until = (unconscious_until - unconscious_until.utcoffset()).replace(tzinfo=None)
    return unconscious_until > (now or datetime.utcnow())


async def _in_battle_ids(session: AsyncSession, ids) -> set:
    """Same predicate as main.check_not_in_battle, batched."""
    ids = sorted({int(i) for i in ids})
    if not ids:
        return set()
    rows = (await session.execute(
        text("SELECT DISTINCT bp.character_id FROM battles b "
             "JOIN battle_participants bp ON b.id = bp.battle_id "
             "WHERE bp.character_id IN :ids AND b.status IN ('pending', 'in_progress') "
             "AND bp.dropped_out_at IS NULL").bindparams(bindparam("ids", expanding=True)),
        {"ids": ids},
    )).fetchall()
    return {int(r[0]) for r in rows}


async def _zero_hp_ids(session: AsyncSession, ids) -> set:
    ids = sorted({int(i) for i in ids})
    if not ids:
        return set()
    rows = (await session.execute(
        text("SELECT character_id FROM character_attributes WHERE character_id IN :ids "
             "AND current_health <= 0").bindparams(bindparam("ids", expanding=True)),
        {"ids": ids},
    )).fetchall()
    return {int(r[0]) for r in rows}


# ------------------------------------------------------------------------------------------------ plan

@dataclass
class SkillPlan:
    character_id: int
    planned_seq: int = 0
    cost_mana: int = 0
    cost_energy: int = 0
    restores: List[dict] = field(default_factory=list)   # [{character_id, resource, amount}] summed
    rows: List[dict] = field(default_factory=list)        # one per skill: snapshot for post_skill_uses
    cast_result: Optional[dict] = None

    @property
    def empty(self) -> bool:
        return not self.rows


def _skill_name(skill: dict) -> str:
    return str(skill.get("name") or "")


async def plan_skill_uses(session: AsyncSession, character_id: int, location_id: int,
                          skill_uses) -> SkillPlan:
    """Validate the post's skill uses (no side effects): ownership (resolved list of skills-service),
    cooldown, targets; sum the costs and the restores. Raises the Russian 4xx of FEAT-238 §3.4."""
    plan = SkillPlan(character_id=int(character_id))
    uses = [(int(u.skill_id), int(u.target_character_id) if u.target_character_id else None)
            for u in (skill_uses or [])]
    if not uses:
        return plan
    if len({sid for sid, _t in uses}) != len(uses):
        raise HTTPException(status_code=400, detail=MSG_DUPLICATE)

    owned = {int(s["skill_id"]): s for s in await fetch_resolved_skills(character_id)}
    for sid, _t in uses:
        if sid not in owned:
            raise HTTPException(status_code=400, detail=MSG_NOT_OWNED)

    plan.planned_seq, left = await cooldowns(session, character_id)
    for sid, _t in uses:
        if left.get(sid):
            raise HTTPException(status_code=400, detail=MSG_COOLDOWN.format(
                name=_skill_name(owned[sid]), left=cooldown_left_text(left[sid])))

    others = {t for _s, t in uses if t is not None and t != int(character_id)}
    info = await _characters(session, others | {int(character_id)})
    for sid, target in uses:
        if target is None:
            continue
        peaceful = peaceful_rows(owned[sid].get("effects"))
        if not peaceful["self"] and not peaceful["target"]:
            raise HTTPException(status_code=400, detail=MSG_NO_PEACEFUL.format(name=_skill_name(owned[sid])))
        if target != int(character_id) and not peaceful["target"]:
            raise HTTPException(status_code=400, detail=MSG_SELF_ONLY.format(name=_skill_name(owned[sid])))
    if others:
        for t in sorted(others):
            row = info.get(t)
            if row is None or row["is_npc"] or row["location_id"] is None or row["location_id"] != int(location_id):
                raise HTTPException(status_code=400, detail=MSG_TARGET_NOT_HERE)
            if await account_links.characters_share_account(session, int(character_id), t):
                raise HTTPException(status_code=403, detail=account_links.SAME_ACCOUNT_MESSAGE)
        in_battle = await _in_battle_ids(session, others)
        if in_battle:
            raise HTTPException(status_code=400, detail=MSG_TARGET_IN_BATTLE)
        zero_hp = await _zero_hp_ids(session, others)
        if zero_hp or any(_is_knocked_out(info[t]["unconscious_until"]) for t in others):
            raise HTTPException(status_code=400, detail=MSG_TARGET_UNCONSCIOUS)

    totals: Dict[Tuple[int, str], int] = {}
    for sid, target in uses:
        skill = owned[sid]
        plan.cost_mana += int(skill.get("cost_mana") or 0)
        plan.cost_energy += int(skill.get("cost_energy") or 0)
        row_restores = []
        if target is not None:
            peaceful = peaceful_rows(skill.get("effects"))
            for r in peaceful["self"]:
                row_restores.append({"character_id": int(character_id), "resource": r["resource"],
                                     "amount": r["amount"]})
            for r in peaceful["target"]:
                row_restores.append({"character_id": int(target), "resource": r["resource"],
                                     "amount": r["amount"]})
        for r in row_restores:
            key = (r["character_id"], r["resource"])
            totals[key] = totals.get(key, 0) + r["amount"]
        target_name = None
        if target is not None:
            target_row = info.get(int(target))
            target_name = target_row["name"] if target_row else None
        plan.rows.append({
            "skill_id": sid,
            "cooldown": int(skill.get("cooldown") or 0),
            "skill_name": _skill_name(skill)[:100],
            "skill_image": skill.get("skill_image"),
            "skill_level": int(skill.get("level") or 0),
            "perk_names": list(skill.get("perk_names") or []),
            "cost_mana": int(skill.get("cost_mana") or 0),
            "cost_energy": int(skill.get("cost_energy") or 0),
            "target_character_id": target,
            "target_name": target_name,
            "requested": row_restores,
        })
    plan.restores = [{"character_id": c, "resource": r, "amount": a} for (c, r), a in totals.items()]
    return plan


def _distribute_applied(plan: SkillPlan) -> None:
    """Split the REAL applied amounts of the cast (per character+resource) over the skills of the post, in
    order (the cap eats the last skills' share first)."""
    left: Dict[Tuple[int, str], int] = {}
    for a in (plan.cast_result or {}).get("applied") or []:
        key = (int(a["character_id"]), str(a["resource"]))
        left[key] = left.get(key, 0) + int(a.get("applied") or 0)
    for row in plan.rows:
        applied = []
        for r in row.pop("requested", []):
            key = (r["character_id"], r["resource"])
            amount = min(r["amount"], left.get(key, 0))
            left[key] = left.get(key, 0) - amount
            applied.append({"character_id": r["character_id"], "resource": r["resource"], "amount": amount})
        row["applied"] = applied or None


async def execute_plan(session: AsyncSession, plan: SkillPlan) -> None:
    """Lock the author's post counter (held until the post commit), refuse if another written post landed
    since the plan was read, then cast. Any failure → rollback (releases the lock), no post."""
    if plan.empty:
        return
    try:
        locked_seq = await lock_post_counter(session, plan.character_id)
    except Exception:
        await session.rollback()
        raise
    if locked_seq != plan.planned_seq:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_COUNTER_RACE)
    try:
        plan.cast_result = await cast(plan.character_id, plan.cost_mana, plan.cost_energy, plan.restores)
    except HTTPException:
        await session.rollback()
        raise
    except Exception as exc:
        await session.rollback()
        logger.warning("skill-cast unexpected failure for %s: %s", plan.character_id, type(exc).__name__)
        raise HTTPException(status_code=503, detail=MSG_CAST_FAILED)
    _distribute_applied(plan)


def use_models(plan: SkillPlan, post_id: int, post_seq: int) -> List[models.PostSkillUse]:
    return [models.PostSkillUse(
        post_id=int(post_id), character_id=plan.character_id, skill_id=row["skill_id"], post_seq=int(post_seq),
        cooldown=row["cooldown"], skill_name=row["skill_name"], skill_image=row["skill_image"],
        skill_level=row["skill_level"], perk_names=row["perk_names"] or None, cost_mana=row["cost_mana"],
        cost_energy=row["cost_energy"], target_character_id=row["target_character_id"],
        target_name=row["target_name"], applied=row.get("applied"),
    ) for row in plan.rows]


def marks_of_plan(plan: Optional[SkillPlan]) -> List[dict]:
    if plan is None or plan.empty:
        return []
    return [_mark(row["skill_id"], row["skill_name"], row["skill_image"], row["skill_level"], row["perk_names"],
                  row["target_character_id"], row["target_name"], row.get("applied")) for row in plan.rows]


def _mark(skill_id, name, image, level, perk_names, target_id, target_name, applied) -> dict:
    return {
        "skill_id": int(skill_id),
        "name": name,
        "image": image,
        "level": int(level or 0),
        "perk_names": list(perk_names or []),
        "target_character_id": int(target_id) if target_id is not None else None,
        "target_name": target_name,
        "applied": [dict(a) for a in (applied or [])],
    }


# ------------------------------------------------------------------------------------------------ feed

async def skill_marks_for_posts(session: AsyncSession, post_ids) -> Dict[int, List[dict]]:
    """{post_id: [SkillMark]} — one batch query from the snapshot columns. Best effort (no marks on error)."""
    ids = sorted({int(p) for p in post_ids or []})
    if not ids:
        return {}
    try:
        rows = (await session.execute(
            text("SELECT post_id, skill_id, skill_name, skill_image, skill_level, perk_names, "
                 "target_character_id, target_name, applied FROM post_skill_uses WHERE post_id IN :ids "
                 "ORDER BY post_id, id").bindparams(bindparam("ids", expanding=True)),
            {"ids": ids},
        )).fetchall()
    except Exception as e:
        logger.warning(f"skill_marks_for_posts failed: {e}")
        return {}
    out: Dict[int, List[dict]] = {}
    for r in rows:
        out.setdefault(int(r[0]), []).append(
            _mark(r[1], r[2], r[3], r[4], _json(r[5]), r[6], r[7], _json(r[8])))
    return out


def _json(value):
    if value is None or isinstance(value, (list, dict)):
        return value
    import json
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ options

async def _attributes_now(character_id: int) -> dict:
    """Settle regen then read current mana / energy (internal). Failure → 503."""
    try:
        async with httpx.AsyncClient(timeout=READ_TIMEOUT_SECONDS) as client:
            settle = await client.post(f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/internal/settle-regen",
                                       json={"character_ids": [int(character_id)]}, headers=_internal_headers())
            if settle.status_code != 200:
                raise HTTPException(status_code=503, detail=MSG_OPTIONS_FAILED)
            resp = await client.get(f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/internal/{int(character_id)}",
                                    headers=_internal_headers())
    except httpx.HTTPError as exc:
        logger.warning("post-skill-options attributes failed for %s: %s", character_id, type(exc).__name__)
        raise HTTPException(status_code=503, detail=MSG_OPTIONS_FAILED)
    if resp.status_code != 200:
        raise HTTPException(status_code=503, detail=MSG_OPTIONS_FAILED)
    return resp.json()


async def post_skill_options(session: AsyncSession, character_id: int, location_id: int) -> dict:
    """The composer's «Навыки» section: owned skills with costs / cooldown / why unavailable / targeting, and
    the possible targets on this location (self first) with why disabled."""
    try:
        skills = await fetch_resolved_skills(character_id)
    except HTTPException:
        raise HTTPException(status_code=503, detail=MSG_OPTIONS_FAILED)
    attrs = await _attributes_now(character_id)
    mana = int(attrs.get("current_mana") or 0)
    energy = int(attrs.get("current_energy") or 0)
    _current, left = await cooldowns(session, character_id)

    out_skills = []
    for s in skills:
        sid = int(s["skill_id"])
        peaceful = peaceful_rows(s.get("effects"))
        cost_mana, cost_energy = int(s.get("cost_mana") or 0), int(s.get("cost_energy") or 0)
        remaining = int(left.get(sid, 0))
        if remaining:
            reason = cooldown_left_text(remaining)
        elif cost_mana > mana:
            reason = REASON_NO_MANA
        elif cost_energy > energy:
            reason = REASON_NO_ENERGY
        else:
            reason = None
        out_skills.append({
            "skill_id": sid, "name": s.get("name") or "", "skill_image": s.get("skill_image"),
            "skill_type": s.get("skill_type"), "level": int(s.get("level") or 0),
            "perk_names": list(s.get("perk_names") or []), "cost_mana": cost_mana, "cost_energy": cost_energy,
            "cooldown": int(s.get("cooldown") or 0), "cooldown_remaining": remaining,
            "unavailable_reason": reason, "targeting": targeting_of(peaceful), "peaceful": peaceful,
        })

    rows = (await session.execute(
        text("SELECT id, name, avatar, unconscious_until FROM characters "
             "WHERE current_location_id = :loc AND is_npc = 0 AND user_id IS NOT NULL ORDER BY name, id"),
        {"loc": int(location_id)},
    )).fetchall()
    candidates = [int(r[0]) for r in rows]
    self_row = None
    if int(character_id) not in candidates:
        self_row = (await session.execute(
            text("SELECT id, name, avatar, unconscious_until FROM characters WHERE id = :c"),
            {"c": int(character_id)},
        )).fetchone()
    same_account = await account_links.same_account_character_ids(session, character_id, candidates)
    others = [c for c in candidates if c != int(character_id)]
    in_battle = await _in_battle_ids(session, others)
    zero_hp = await _zero_hp_ids(session, others)

    targets = []
    for r in ([self_row] if self_row is not None else []) + list(rows):
        cid = int(r[0])
        is_self = cid == int(character_id)
        if is_self:
            reason = None
        elif cid in same_account:
            reason = account_links.SAME_ACCOUNT_MESSAGE
        elif cid in in_battle:
            reason = TARGET_REASON_IN_BATTLE
        elif cid in zero_hp or _is_knocked_out(r[3]):
            reason = TARGET_REASON_UNCONSCIOUS
        else:
            reason = None
        targets.append({"character_id": cid, "name": r[1] or "", "avatar": r[2], "is_self": is_self,
                        "disabled_reason": reason})
    targets.sort(key=lambda t: (not t["is_self"],))
    return {"current_mana": mana, "current_energy": energy, "skills": out_skills, "targets": targets}
