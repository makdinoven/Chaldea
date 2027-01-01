import json
from datetime import datetime, timedelta, timezone
from os import supports_fd
from typing import List, Dict

import asyncio
from fastapi import FastAPI, Depends, HTTPException, APIRouter, Query, WebSocket, WebSocketDisconnect, Body
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text, select

from crud import create_battle, write_turn, get_logs_for_turn, finish_battle, get_battle, get_active_battle_for_character
from schemas import (
    BattleCreated, BattleCreate, DungeonBattleCreate, DialogueBattleCreate, GuardBattleCreate, ActionResponse, ActionRequest, LogResponse,
    BattleRewards, BattleRewardItem, PartyMobAttack, MobAttack,
    PackAttack, PartyPackAttack,
    CaravanRaidBattleCreate, CaravanRaidBattleCreated, CustomsFightCreate,
    SeaRaidBattleCreate, SeaRaidBattleCreated,
    SeaBoardingBattleCreate, SeaBoardingBattleCreated,
    PvpInviteRequest, PvpInviteResponse, PvpRespondRequest, PvpRespondAcceptResponse,
    PendingInvitationsResponse, IncomingInvitation, OutgoingInvitation,
    CancelInvitationResponse, InBattleResponse,
    PvpAttackRequest, NpcAttackRequest,
    BattleHistoryItem, BattleStats, BattleHistoryResponse,
    AdminBattleParticipant, AdminBattleListItem, AdminBattleListResponse,
    AdminBattleStateResponse, AdminForceFinishResponse,
    AdminFreezeRequest, AdminFreezeResponse,
    LocationBattleParticipant, LocationBattleItem, LocationBattlesResponse,
    SpectateStateResponse, BattlePreviewOut,
    JoinRequestCreate, JoinRequestResponse, JoinRequestListItem, JoinRequestListResponse,
    AdminJoinRequestItem, AdminJoinRequestListResponse, AdminJoinRequestActionResponse,
    PartyCreateRequest, PartyInviteRequest, PartyRespondRequest,
    PartyMemberOut, PartyStateResponse, IncomingPartyInvite,
    IncomingPartyInvitesResponse, PartyStartResponse, PartyActionResponse,
)
from models import BattleType, BattleHistory, BattleResult, PvpInvitation, PvpInvitationStatus, BattleStatus, BattleJoinRequest, JoinRequestStatus, BattleParticipant, BattleParty, BattlePartyMember, BattlePartyStatus, PartyMemberStatus
from rabbitmq_publisher import publish_notification, CATEGORY_PARTY
from auth_http import (
    get_current_user_via_http,
    UserRead,
    require_permission,
    authenticate_websocket,
    verify_internal_token,
)
from battle_visibility import require_battle_log_access
import ws_manager
from mongo_client import get_mongo_db
from database import get_db, AsyncSessionLocal
from battle_engine import decrement_cooldowns, set_cooldown
from inventory_client import get_fast_slots, consume_item, get_equipment_durability, update_durability
from character_client import get_character_profile
from buffs import decrement_durations, aggregate_modifiers, apply_new_effects, build_percent_damage_buffs, \
    build_percent_resist_buffs, _normalize_effect, tick_periodic_effects, evaluate_control, \
    first_cycle_limit_skills, remove_effects
from battle_engine import fetch_full_attributes, apply_flat_modifiers, fetch_main_weapon, fetch_weapons, compute_damage_with_rolls, roll_chance, roll_dodge
from stat_caps import effective_stat
from redis_state import init_battle_state, load_state, save_state, get_redis_client, ZSET_DEADLINES, cache_snapshot, \
    get_cached_snapshot, KEY_BATTLE_TURNS, state_key, compute_initiative, \
    utc_now, parse_deadline, deadline_epoch, STATE_TTL_HOURS, get_saber_run_stacks, set_saber_run_stacks
from config import settings
from mongo_helpers import save_snapshot, load_snapshot
from tasks import save_log
from skills_client import character_has_skill, get_resolved_skill, get_item, character_skills, get_character_subclass
from passives import passive_damage_bonus, PASSIVE_SABER
import passives
import faction_passives
import pvp_bonus  # FEAT-277
import httpx
import logging
import activity_lock
import account_links  # FEAT-239
import os
import random
import uuid
logging.basicConfig(
    level=logging.DEBUG,               # DEBUG, чтобы видеть максимум
    format="%(levelname)s | %(name)s | %(asctime)s | %(message)s",
)
logger = logging.getLogger("battle-service")

# FEAT-195: luck adds 0.1 pp per EFFECTIVE point to the attacker's effect procs
# (mirror of battle_engine.LUCK_PROC_PER_POINT, used for the hit roll).
LUCK_PROC_PER_POINT = 0.1


def _internal_token_headers() -> dict:
    """Headers for outgoing calls into another service's /internal/ routes
    (FEAT-162 §3.4).

    Read from env at call time (not import time), matching the inline
    `os.environ.get("INTERNAL_SERVICE_TOKEN", ...)` this module already used
    for /characters/internal/unlink.
    """
    return {"X-Internal-Token": os.environ.get("INTERNAL_SERVICE_TOKEN", "")}


app = FastAPI(title="Battle Service")

cors_origins = os.environ.get("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

router = APIRouter(prefix="/battles", tags=["battles"])

def next_pid_after(cur, order, participants=None):   # order = [id,id,…]
    """Next participant after `cur` in turn order. When a participants map is
    given, skip the dead (hp <= 0) so the 'next up' preview never points at a
    corpse in group battles."""
    idx = order.index(cur)
    n = len(order)
    for step in range(1, n + 1):
        cand = order[(idx + step) % n]
        if participants is None or participants.get(str(cand), {}).get("hp", 1) > 0:
            return cand
    return order[(idx + 1) % n]


def resolve_aoe_targets(shape, primary_pid, alive_enemy_list, falloff_pct=50, max_targets=3):
    """FEAT-146: resolve an attack damage entry's target set from its AoE shape.

    Returns a list of (pid, multiplier). The primary (chosen) target always takes
    full damage; secondary targets take `falloff_pct`%. Adjacency (splash/cleave)
    is by position in the live enemy lineup (as shown in the battle).
    """
    import random as _rng
    shape = (shape or "single").lower()
    lineup = [int(p) for p in alive_enemy_list]
    if shape == "single" or primary_pid not in lineup or len(lineup) <= 1:
        return [(primary_pid, 1.0)]
    mult = max(0.0, min(1.0, (50 if falloff_pct is None else falloff_pct) / 100.0))
    idx = lineup.index(primary_pid)
    out = [(primary_pid, 1.0)]
    if shape == "all":
        out += [(p, mult) for p in lineup if p != primary_pid]
    elif shape == "cleave":
        if idx + 1 < len(lineup):
            out.append((lineup[idx + 1], mult))
    elif shape == "splash":
        if idx - 1 >= 0:
            out.append((lineup[idx - 1], mult))
        if idx + 1 < len(lineup):
            out.append((lineup[idx + 1], mult))
    elif shape == "random_n":
        others = [p for p in lineup if p != primary_pid]
        n = max(0, (max_targets or 1) - 1)
        picks = others if n >= len(others) else _rng.sample(others, n)
        out += [(p, mult) for p in picks]
    return out

def _ensure_not_on_cooldown(state: Dict, pid: int, skill_ids: list[int]) -> None:
    """
    FEAT-125: cooldowns are keyed by skill_id (was rank_id).
    Если у участника pid для любого skill_id из списка
    cooldowns[skill_id] > 0 → HTTP 400.
    """
    cd = state["participants"][str(pid)]["cooldowns"]
    for sid in skill_ids:
        remaining = cd.get(str(sid), 0)
        if remaining > 0:
            raise HTTPException(400, f"Навык на перезарядке (осталось ходов: {remaining})")

async def verify_character_ownership(db: AsyncSession, character_id: int, user_id: int):
    """Check that a character belongs to the given user."""
    result = await db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if row[0] != user_id:
        raise HTTPException(
            status_code=403,
            detail="Вы можете управлять только своими персонажами",
        )


async def fetch_character_class_id(db: AsyncSession, character_id: int) -> int:
    """Fetch id_class from characters table. Returns 1 (Warrior) as default."""
    result = await db.execute(
        text("SELECT id_class FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )
    row = result.fetchone()
    return row[0] if row and row[0] else 1


def _filter_effects_by_chance(
    effects: list, luck_bonus: float, defender_res_effects: float = 0,
    bonus_pp_fn=None, failed_out: list | None = None,
) -> list:
    """Filter effects by their chance field, applying the attacker's luck
    bonus and the defender's effect resistance.

    Each effect has a 'chance' field (0..100). Attacker's luck adds +0.1%
    per point to the proc probability. The defender subtracts their
    `res_effects` — the very stat the profile shows under «Сопр. эффектам»,
    already a percentage (endurance ×0.2 + luck ×0.1, plus equipment and
    perk modifiers). Self-effects are not resisted.

    This used to read the defender's raw `endurance` and multiply by 0.2
    here, which quietly meant equipment with `res_effects_modifier` did
    nothing in combat and the number on the profile was decorative.
    Returns only effects that passed the roll.

    FEAT-189 (both optional, defaults = old behaviour):
      bonus_pp_fn — callable(row) -> extra percentage points added to the
                    row's chance before clamping (Monk «Гармония», Agent bonus
                    on weapon coating; see passives H11a/H11b).
      failed_out  — list; every row that FAILED its roll is appended as
                    `(row, effective_chance)` (Agent post-damage re-roll).
    """
    resist_penalty = defender_res_effects or 0
    passed = []
    for eff in effects:
        base_chance = eff.get("chance", 100)
        actual_chance = base_chance + luck_bonus - resist_penalty
        if bonus_pp_fn is not None:
            actual_chance += bonus_pp_fn(eff) or 0
        if actual_chance < 0:
            actual_chance = 0
        if roll_chance(actual_chance):
            passed.append(eff)
        elif failed_out is not None:
            failed_out.append((eff, actual_chance))
    return passed


# ---------------------------------------------------------------------------
# FEAT-168: боевые эффекты расходников (зелья, свитки, яды на оружие)
#
# Всё состояние предмета едет в снапшоте быстрых слотов и в состоянии участника
# (Redis, TTL 48 ч). Бои, начатые ДО деплоя, этих полей не содержат — поэтому
# каждое новое поле читается через .get(..., default), а предмет без боевой
# настройки проходит ровно тот же путь, что и раньше (только восстановление).
# ---------------------------------------------------------------------------

ITEM_ACTION_INSTANT = "instant"
ITEM_ACTION_WEAPON_COATING = "weapon_coating"
ITEM_ACTION_CLEANSE = "cleanse"

# Строка эффекта с таким именем не накладывает эффект, а СНИМАЕТ его
# (противоядие / свиток очищения). Что именно снимать — в attribute_key,
# сколько штук — в magnitude (0 = все подходящие).
CLEANSE_EFFECT_NAME = "cleanse"

# Стороны цели, которые понимает предмет (зеркало EFFECT_TARGET_SIDES
# в inventory-service).
ITEM_TARGET_SELF = "self"
ITEM_TARGET_ENEMY = "enemy"
ITEM_TARGET_ALLY = "ally"
ITEM_TARGET_ALL_ALLIES = "all_allies"


def _item_action(slot: Dict) -> str:
    """Как применяется предмет: instant | weapon_coating | cleanse.

    Слот из старого состояния (до FEAT-168) поля не имеет — это `instant`.
    """
    return (slot.get("consumable_action") or ITEM_ACTION_INSTANT).strip().lower()


def _normalize_item_effect_row(row: Dict) -> Dict | None:
    """Приводит строку item_effects к форме, которую ждёт движок эффектов
    (та же, что у skill_perk_effects). Возвращает None для мусорной строки —
    без эффекта, но и без падения хода.
    """
    if not isinstance(row, dict):
        return None
    effect_name = (row.get("effect_name") or "").strip()
    if not effect_name:
        return None
    target_side = (row.get("target_side") or ITEM_TARGET_SELF).strip().lower()
    normalized = {
        "target_side": target_side,
        "effect_name": effect_name,
        "chance": row.get("chance", 100),
        "duration": row.get("duration", 1),
        "magnitude": row.get("magnitude", 0) or 0,
        "attribute_key": row.get("attribute_key"),
    }
    # FEAT-275: the second strength of a complex effect (Burn: dodge reduction,
    # percentage points). It used to be dropped here, so the fire-oil flask's
    # «−2% уклонения» never applied. Absent/None stays absent, as for skills.
    if row.get("secondary_magnitude") is not None:
        normalized["secondary_magnitude"] = row["secondary_magnitude"]
    return normalized


def _is_cleanse_row(row: Dict) -> bool:
    return (row.get("effect_name") or "").strip().lower() == CLEANSE_EFFECT_NAME


def _active_coating(part: Dict) -> Dict | None:
    """Действующий яд на оружии участника или None (в т.ч. для старого state)."""
    coating = part.get("weapon_coating")
    if not isinstance(coating, dict):
        return None
    try:
        turns_left = int(coating.get("turns_left", 0) or 0)
    except (TypeError, ValueError):
        return None
    return coating if turns_left > 0 else None


def _coating_bonus_damage(part: Dict) -> float:
    """Прибавка к урону от нанесённого на оружие яда (0, если яда нет)."""
    coating = _active_coating(part)
    if not coating:
        return 0.0
    try:
        return float(coating.get("bonus_damage") or 0)
    except (TypeError, ValueError):
        return 0.0


def _tick_weapon_coating(part: Dict) -> Dict | None:
    """Убавляет длительность яда на оружии в конце хода его владельца.

    Возвращает снятый (выдохшийся) яд, если он закончился, иначе None.
    Чистая функция над словарём участника — тестируется без Redis.
    """
    coating = part.get("weapon_coating")
    if not isinstance(coating, dict):
        return None
    try:
        turns_left = int(coating.get("turns_left", 0) or 0)
    except (TypeError, ValueError):
        turns_left = 0
    turns_left -= 1
    if turns_left > 0:
        coating["turns_left"] = turns_left
        return None
    part.pop("weapon_coating", None)
    return coating


async def build_participant_info(char_id: int, participant_id: int) -> dict:
    """
    Сбор ВСЕГО, что нужно зафиксировать на старте боя
    (avatar, name, attributes, skills, fast-slots).
    """
    try:
        attr = await fetch_full_attributes(char_id)
    except Exception as e:
        logger.error(f"Не удалось получить атрибуты персонажа {char_id}: {e}")
        raise HTTPException(500, f"Не удалось получить атрибуты персонажа {char_id}")

    try:
        ranks = await character_skills(char_id)
    except Exception as e:
        logger.warning(f"Не удалось получить навыки персонажа {char_id}: {e}")
        ranks = []

    try:
        slots = await get_fast_slots(char_id)
    except Exception as e:
        logger.warning(f"Не удалось получить быстрые слоты персонажа {char_id}: {e}")
        slots = []

    try:
        profile = await get_character_profile(char_id)
        name = profile["character_name"]
        avatar = profile.get("character_photo", "")
    except Exception as e:
        logger.warning(f"Не удалось получить профиль персонажа {char_id}: {e}")
        name = f"Персонаж #{char_id}"
        avatar = ""

    try:
        equip_durability = await get_equipment_durability(char_id)
    except Exception as e:
        logger.warning(f"Не удалось получить прочность экипировки персонажа {char_id}: {e}")
        equip_durability = {}

    # FEAT-188: subclass + its passive, fixed for the whole battle (like
    # initiative). Soft-fail: skills-service being down must never block the
    # battle start — the participant simply fights without a passive.
    subclass = None
    passive = None
    # FEAT-189: NPC flag from the same lookup (fallback for the PvP / join
    # paths; `_assemble_battle` overrides it with `characters.is_npc`).
    is_npc = False
    try:
        sub_info = await get_character_subclass(char_id)
        is_npc = bool(sub_info.get("is_npc"))
        if not is_npc:
            if sub_info.get("subclass_key"):
                subclass = {
                    "key": sub_info["subclass_key"],
                    "name": sub_info.get("subclass_name"),
                }
            passive = sub_info.get("passive") or None
    except Exception as e:
        logger.error(f"Не удалось получить подкласс/пассивку персонажа {char_id}: {e}")
        subclass = None
        passive = None
        is_npc = False

    # FEAT-207: faction rank passives folded into the snapshot attributes (players only; soft-fail inside)
    if not is_npc:
        faction_mods = await faction_passives.fetch_faction_passives(char_id)
        if faction_mods:
            faction_passives.apply(attr, faction_mods)

    return {
        "participant_id": participant_id,
        "character_id"  : char_id,
        "name"          : name,
        "avatar"        : avatar,
        "attributes"    : attr,
        "skills"        : ranks,
        "fast_slots"    : slots,
        "equipment_durability": equip_durability,
        "subclass"      : subclass,
        "passive"       : passive,
        "is_npc"        : is_npc,
    }


def _passive_key_of(snap: dict):
    """Passive key of a snapshot entry (FEAT-188); None for old snapshots,
    mobs and characters without a subclass."""
    passive = snap.get("passive") or {}
    if not isinstance(passive, dict):
        return None
    return passive.get("key")


def _participant_payload(snap: dict, participant_objs) -> dict:
    """Per-participant payload for `init_battle_state`, built from a
    `build_participant_info` snapshot entry. Shared by `_assemble_battle` and
    both inline PvP start paths so a new state key cannot be forgotten in one
    of them.

    `passive_state` (FEAT-189) starts empty; `_assemble_battle` overwrites it
    with the Saber run seed on the payload (never on the Mongo snapshot).
    """
    return {
        "participant_id": snap["participant_id"],
        "character_id": snap["character_id"],
        "team": next(
            pl.team for pl in participant_objs
            if pl.id == snap["participant_id"]
        ),
        "hp": snap["attributes"]["current_health"],
        "mana": snap["attributes"]["current_mana"],
        "energy": snap["attributes"]["current_energy"],
        "stamina": snap["attributes"]["current_stamina"],
        "max_hp": snap["attributes"]["max_health"],
        "max_mana": snap["attributes"]["max_mana"],
        "max_energy": snap["attributes"]["max_energy"],
        "max_stamina": snap["attributes"]["max_stamina"],
        "fast_slots": snap["fast_slots"],
        "equipment_durability": snap.get("equipment_durability", {}),
        # Initiative + agility drive the turn order (FEAT-143). Agility is
        # kept for tie-breaks; initiative is the weighted stat sum.
        "agility": snap["attributes"].get("agility", 0),
        "initiative": compute_initiative(snap["attributes"]),
        # FEAT-188: engine-side passive key (display data lives in the snapshot).
        "passive_key": _passive_key_of(snap),
        # FEAT-189: NPC flag (Saber rules) + per-battle passive state.
        "is_npc": bool(snap.get("is_npc")),
        "passive_state": {},
    }


async def _saber_seed(snap: dict, dungeon_session_id) -> dict:
    """Initial `passive_state` of a participant (FEAT-189, D12): a Saber in a
    dungeon run starts with the kill stacks of the run's previous battles.
    Everyone else (and any read failure) → {}."""
    if not dungeon_session_id or _passive_key_of(snap) != PASSIVE_SABER:
        return {}
    try:
        stacks = await get_saber_run_stacks(dungeon_session_id, snap["character_id"])
    except Exception as e:
        logger.error(
            f"Не удалось получить стаки Сейбера персонажа {snap.get('character_id')}: {e}"
        )
        return {}
    return {"saber_kills": stacks} if stacks else {}


# FEAT-277: inventory-service refuses a new copy of a limited item at its limit with this 409 code
COPIES_EXHAUSTED_CODE = "copies_exhausted"


def _copies_exhausted(resp) -> bool:
    """A 409 `copies_exhausted` answer of the inventory grant (any other answer is not)."""
    if getattr(resp, "status_code", None) != 409:
        return False
    try:
        body = resp.json()
    except Exception:
        return False
    return isinstance(body, dict) and body.get("code") == COPIES_EXHAUSTED_CODE


async def _distribute_pve_rewards(
    battle_state: dict,
    winner_team: int,
    turn_events: list,
    battle_id: int | None = None,
) -> BattleRewards | None:
    """
    After a battle finishes, check if any defeated participant is a mob.
    If so, distribute rewards (XP, gold, loot) to the winning team's player characters.
    Returns BattleRewards or None if not a PvE battle.

    FEAT-227: the mob death report carries ``battle_id`` and the winners as ``killer_character_ids`` — a unique
    mob's death record (character-service) names its killers; locations-service excludes them from «Цель
    уничтожена другими».
    """
    char_service = settings.CHARACTER_SERVICE_URL
    inv_service = settings.INVENTORY_SERVICE_URL

    # Find defeated mob participants (HP <= 0 and is_npc)
    defeated_mob_char_ids = []
    winner_char_ids = []

    for pid_str, pdata in battle_state["participants"].items():
        char_id = pdata["character_id"]
        if pdata["hp"] <= 0 and pdata["team"] != winner_team:
            # Check if this character is a mob via character-service
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.get(
                        f"{char_service}/characters/internal/mob-reward-data/{char_id}",
                        headers=_internal_token_headers(),
                    )
                    if resp.status_code == 200:
                        defeated_mob_char_ids.append((char_id, resp.json()))
            except httpx.RequestError as e:
                logger.error(f"Ошибка при проверке моба char_id={char_id}: {e}")
        elif pdata["team"] == winner_team and pdata["hp"] > 0:
            winner_char_ids.append(char_id)

    if not defeated_mob_char_ids or not winner_char_ids:
        return None

    # Aggregate rewards from all defeated mobs
    total_xp = 0
    total_gold = 0
    dropped_items: list[BattleRewardItem] = []

    for mob_char_id, reward_data in defeated_mob_char_ids:
        total_xp += reward_data.get("xp_reward", 0)
        # Mobs give no gold (2026-10-25, game design): gold comes from events, chests and trade.
        # The template's `gold_reward` is kept in the DB but no longer paid out.

        # Roll loot table
        for loot_entry in reward_data.get("loot_table", []):
            roll = random.random() * 100
            if roll < loot_entry["drop_chance"]:
                quantity = random.randint(
                    loot_entry["min_quantity"],
                    loot_entry["max_quantity"],
                )
                dropped_items.append(BattleRewardItem(
                    item_id=loot_entry["item_id"],
                    quantity=quantity,
                ))

        # Update active mob status to 'dead'
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.put(
                    f"{char_service}/characters/internal/active-mob-status/{mob_char_id}",
                    json={
                        "status": "dead",
                        "battle_id": battle_id,
                        "killer_character_ids": winner_char_ids,
                    },
                    headers=_internal_token_headers(),
                )
        except httpx.RequestError as e:
            logger.error(f"Ошибка при обновлении статуса моба char_id={mob_char_id}: {e}")

    # FEAT-277: limited items refused by inventory-service (not granted to anyone after that)
    exhausted_item_ids: set = set()
    received_item_ids: set = set()

    # Distribute rewards to each winner
    for winner_id in winner_char_ids:
        # Add XP and gold
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    f"{char_service}/characters/{winner_id}/add_rewards",
                    json={"xp": total_xp, "gold": total_gold},
                    headers=_internal_token_headers(),
                )
                if resp.status_code == 200:
                    logger.info(f"Награды добавлены для персонажа {winner_id}: xp={total_xp}, gold={total_gold}")
                else:
                    logger.error(f"Ошибка при добавлении наград для {winner_id}: {resp.status_code}")
        except httpx.RequestError as e:
            logger.error(f"Ошибка при отправке наград для {winner_id}: {e}")

        # Party XP bonus (FEAT-144 Ф2): self-bonus to the winner + trickle to
        # co-located squadmates who weren't in the fight. winner_char_ids are the
        # participants who already earned base XP (excluded from trickle).
        if total_xp > 0:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    await client.post(
                        f"{settings.PARTY_SERVICE_URL}/party/internal/xp-bonus",
                        json={
                            "character_id": winner_id,
                            "base_xp": total_xp,
                            "source": "combat",
                            "location_id": battle_state.get("location_id"),
                            "participant_character_ids": winner_char_ids,
                        },
                        headers=_internal_token_headers(),
                    )
            except Exception as e:
                logger.warning(f"party xp-bonus (combat) failed for {winner_id}: {e}")

        # Add dropped items to inventory
        for item in dropped_items:
            if item.item_id in exhausted_item_ids:
                continue  # FEAT-277: the last copy is gone — the next winner would be refused too
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.post(
                        f"{inv_service}/inventory/internal/characters/{winner_id}/items",
                        # FEAT-272: mob loot — rare+ gear arrives unidentified;
                        # FEAT-277: a new copy — a limited item at its limit simply does not drop
                        json={"item_id": item.item_id, "quantity": item.quantity, "as_loot": True,
                              "check_copies": True},
                        headers=_internal_token_headers(),
                    )
                    if resp.status_code == 200:
                        logger.info(f"Предмет {item.item_id} x{item.quantity} добавлен в инвентарь {winner_id}")
                        received_item_ids.add(item.item_id)
                    elif _copies_exhausted(resp):
                        exhausted_item_ids.add(item.item_id)
                        logger.info(f"Предмет {item.item_id} не выпал: тираж исчерпан")
                    else:
                        logger.error(f"Ошибка при добавлении предмета {item.item_id} для {winner_id}: {resp.status_code}")
            except httpx.RequestError as e:
                logger.error(f"Ошибка при добавлении предмета {item.item_id} для {winner_id}: {e}")

    # Record kills for bestiary (fire-and-forget)
    for mob_char_id, reward_data in defeated_mob_char_ids:
        for winner_id in winner_char_ids:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    await client.post(
                        f"{char_service}/characters/internal/record-mob-kill",
                        json={"character_id": winner_id, "mob_character_id": mob_char_id},
                        headers=_internal_token_headers(),
                    )
            except httpx.RequestError as e:
                logger.error(f"Ошибка записи kill для бестиария char={winner_id}, mob={mob_char_id}: {e}")

    # FEAT-277: an item nobody could receive (limit reached) did not drop — keep it out of the rewards
    dropped_items = [i for i in dropped_items
                     if i.item_id not in exhausted_item_ids or i.item_id in received_item_ids]

    # Try to resolve item names for the reward response
    for item in dropped_items:
        try:
            item_data = await get_item(item.item_id)
            item.item_name = item_data.get("name")
        except Exception:
            pass

    turn_events.append({
        "event": "pve_rewards",
        "xp": total_xp,
        "gold": total_gold,
        "items": [{"item_id": i.item_id, "item_name": i.item_name, "quantity": i.quantity} for i in dropped_items],
    })

    return BattleRewards(
        xp=total_xp,
        gold=total_gold,
        items=dropped_items,
    )


async def _pay_skill_costs(state: dict, pid: int, ranks: list[dict]) -> dict:
    """
    Проверяет и списывает cost_energy / cost_mana / cost_stamina
    для переданных рангов. Возвращает словарь списанных величин,
    чтобы записать в лог события.
    """
    pstate = state["participants"][str(pid)]

    # FEAT-189 H12: Caster «Чистая энергия» — mana per rank through
    # passives.mana_cost, BEFORE the affordability check (others: unchanged).
    spend = {"energy": 0, "mana": 0, "stamina": 0}
    raw_mana = 0
    for r in ranks:
        spend["energy"]  += r.get("cost_energy",   0)
        rank_mana = r.get("cost_mana", 0)
        raw_mana += rank_mana
        spend["mana"]    += passives.mana_cost(pstate, rank_mana)
        spend["stamina"] += r.get("cost_stamina",  0)

    # FEAT-190 H23: Necromancer «Плата кровью» — a mana shortfall is paid with
    # HP (final check here, at payment). None for everyone else → old path.
    blood = passives.blood_price(pstate, spend["mana"])

    # Проверка «хватает ли»
    res_names_ru = {"energy": "энергии", "mana": "маны", "stamina": "выносливости"}
    for res, value in spend.items():
        if res == "mana" and blood is not None:
            if not blood["affordable"]:
                raise HTTPException(
                    400,
                    f"Недостаточно маны: нужно {value}, есть {pstate[res]}. "
                    f"Доплатить здоровьем нельзя: нужно {blood['hp_cost']} HP, "
                    f"есть {float(pstate.get('hp', 0)):g} "
                    f"(должно остаться хотя бы {passives.BLOOD_MIN_HP_LEFT})",
                )
            continue
        if pstate[res] < value:
            raise HTTPException(
                400, f"Недостаточно {res_names_ru[res]}: нужно {value}, есть {pstate[res]}"
            )

    if blood is not None:
        # All the mana goes (mana → 0); the rest is HP, bypassing shields and
        # triggering nothing (self-payment, not damage). Waived when dead.
        spend["mana"] = blood["mana_paid"]
        if blood["hp_cost"] > 0 and not blood["waived"]:
            pstate["hp"] = pstate.get("hp", 0) - blood["hp_cost"]
            spend["hp_paid"] = blood["hp_cost"]

    # Списываем
    for res in ("energy", "mana", "stamina"):
        pstate[res] -= spend[res]

    # Saved mana goes into the log (`resource_spend.mana_discount`); only a
    # Caster can have it, so other participants keep the old 3-key dict.
    if pstate.get("passive_key") == passives.PASSIVE_CASTER:
        discount = raw_mana - spend["mana"]
        if discount > 0:
            spend["mana_discount"] = discount

    return spend


async def _resolve_defeated_enemies(
    battle_state: dict,
    winner_team: int | None,
    db_session: AsyncSession,
) -> list[dict]:
    """Classify every defeated enemy of the winning team (FEAT-218 R3).

    Returns ``[{character_id, participant_id, is_npc, level, mob_template_id,
    tier}, ...]`` for each participant with ``hp <= 0`` outside
    ``winner_team``; empty on a draw. ``participant_id`` is the battle-state
    participant key (FEAT-221: it makes the per-enemy ``meta.group_ref``).

    Must run BEFORE the ``_notify_*_battle_end`` callbacks: sea raids, caravan
    raids and boarding battles make character-service despawn their mobs (the
    ``active_mobs`` rows are deleted), after which a mob is indistinguishable
    from a plain NPC and its kill would never count for ``kill_mob*`` quests.
    A failed lookup degrades to "not an NPC" for that enemy only.
    """
    defeated: list[dict] = []
    if winner_team is None:
        return defeated
    for pid, pdata in battle_state["participants"].items():
        if pdata["hp"] > 0 or pdata["team"] == winner_team:
            continue
        enemy_char_id = pdata["character_id"]
        enemy_info = {
            "character_id": enemy_char_id, "participant_id": pid, "is_npc": False,
            "level": 0, "mob_template_id": None, "tier": None,
        }
        try:
            row = await db_session.execute(
                text("SELECT is_npc, level FROM characters WHERE id = :cid"),
                {"cid": enemy_char_id},
            )
            r = row.fetchone()
            if r and r[0]:
                enemy_info["is_npc"] = True
                enemy_info["level"] = r[1] or 0
                # A mob = an NPC with an active_mobs row (still present here).
                mob_row = await db_session.execute(
                    text("""
                        SELECT am.mob_template_id, mt.tier
                        FROM active_mobs am
                        JOIN mob_templates mt ON mt.id = am.mob_template_id
                        WHERE am.character_id = :cid
                        LIMIT 1
                    """),
                    {"cid": enemy_char_id},
                )
                mr = mob_row.fetchone()
                if mr:
                    enemy_info["mob_template_id"] = mr[0]
                    enemy_info["tier"] = mr[1]
        except Exception as e:
            logger.warning(f"[QUEST] Не удалось определить побеждённого {enemy_char_id}: {e}")
        defeated.append(enemy_info)
    return defeated


def _quest_group_ref(battle_id: int | None, enemy: dict) -> str | None:
    """FEAT-221: the shared deed of one defeated enemy — ``battle:{id}:{participant_id}``.

    Every winner gets its own event for the same enemy; party quests count the
    enemy once per run by this ref (solo quests ignore it). Stable across a
    replayed battle end. ``None`` without a battle id or participant id."""
    pid = enemy.get("participant_id")
    if battle_id is None or pid is None:
        return None
    return f"battle:{battle_id}:{pid}"


def _quest_event_for_enemy(
    char_id: int,
    enemy: dict,
    location_id: int | None = None,
    group_ref: str | None = None,
) -> dict:
    """Exactly ONE quest event per defeated enemy (FEAT-218 R2). The
    locations-service matcher fans it out: ``kill_mob`` -> kill_mob /
    kill_mob_any / kill_mob_tier / defeat_any; ``defeat_npc`` -> defeat_npc /
    defeat_any; ``defeat_any`` (a player) -> defeat_any. Sending the fan-out
    targets as separate events counted them twice.

    FEAT-219: the battle location goes into ``meta.location_id`` so kill
    objectives filtered by location / region can match. A battle without a
    location sends no ``location_id`` (filtered objectives then don't match).

    FEAT-221: an optional ``group_ref`` goes into ``meta.group_ref`` (additive)."""
    if enemy.get("mob_template_id") is not None:
        meta = {"tier": enemy.get("tier")}
        if location_id is not None:
            meta["location_id"] = location_id
        if group_ref is not None:
            meta["group_ref"] = group_ref
        return {
            "event_type": "kill_mob",
            "character_id": char_id,
            "target_id": enemy["mob_template_id"],
            "meta": meta,
        }
    extra: dict = {}
    if location_id is not None:
        extra["location_id"] = location_id
    if group_ref is not None:
        extra["group_ref"] = group_ref
    loc_meta = {"meta": extra} if extra else {}
    if enemy.get("is_npc"):
        return {
            "event_type": "defeat_npc",
            "character_id": char_id,
            "target_id": enemy["character_id"],
            **loc_meta,
        }
    return {"event_type": "defeat_any", "character_id": char_id, **loc_meta}


QUEST_BATCH_MAX_EVENTS = 500  # locations-service batch route limit (FEAT-218 §3.2)


async def _send_quest_events(events: list[dict], battle_id: int | None) -> None:
    """All quest events of one battle in one batch call (FEAT-218 R3).

    ``source_key = "battle:{id}"`` makes a replayed battle end a no-op in
    locations-service. Failures are logged at WARNING with the status code and
    never break the battle end. Above the route limit the events are split and
    every further chunk gets its own key suffix (``battle:{id}:2`` ...)."""
    if not events:
        return
    url = f"{settings.LOCATIONS_SERVICE_URL}/locations/quests/internal/auto-progress/batch"
    for idx in range(0, len(events), QUEST_BATCH_MAX_EVENTS):
        chunk = events[idx:idx + QUEST_BATCH_MAX_EVENTS]
        part = idx // QUEST_BATCH_MAX_EVENTS
        source_key = None
        if battle_id is not None:
            source_key = f"battle:{battle_id}" if part == 0 else f"battle:{battle_id}:{part + 1}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    url,
                    json={"source_key": source_key, "events": chunk},
                    headers=_internal_token_headers(),
                )
            if resp.status_code != 200:
                logger.warning(
                    f"[QUEST] Прогресс заданий за бой {battle_id} не принят: "
                    f"status={resp.status_code}, событий={len(chunk)}"
                )
        except Exception as e:
            logger.warning(
                f"[QUEST] Прогресс заданий за бой {battle_id} не отправлен "
                f"(событий={len(chunk)}): {e}"
            )


async def _track_cumulative_stats(
    battle_state: dict,
    winner_team: int | None,
    battle_type: str,
    turn_number: int,
    db_session: AsyncSession,
    defeated_enemies: list[dict] | None = None,
    battle_id: int | None = None,
) -> None:
    """
    Best-effort POST of cumulative battle stats to character-attributes-service
    for each player participant after a battle ends (FEAT-078), plus the quest
    auto-progress batch (FEAT-218).

    `defeated_enemies` should come from `_resolve_defeated_enemies` called
    before the despawning `_notify_*` callbacks; when omitted it is resolved
    here (mobs already despawned then count as plain NPCs).

    Never raises — all errors are logged and swallowed so the battle end flow
    is not disrupted.
    """
    is_pvp = battle_type in ("pvp_training", "pvp_death")

    if defeated_enemies is None:
        defeated_enemies = await _resolve_defeated_enemies(battle_state, winner_team, db_session)
    battle_location_id = battle_state.get("location_id")
    # pve_kills / pve_points: NPC / mob enemies only (points are level-weighted:
    # a lvl-25 mob is worth 25).
    defeated_npc_count = sum(1 for e in defeated_enemies if e.get("is_npc"))
    defeated_npc_level_sum = sum((e.get("level") or 0) for e in defeated_enemies if e.get("is_npc"))
    quest_events: list[dict] = []

    url = f"{settings.CHAR_ATTRS_SERVICE_URL}/attributes/cumulative_stats/increment"

    for pid_str, pdata in battle_state["participants"].items():
        char_id = pdata["character_id"]

        # Skip NPC/mob participants — only track stats for player characters
        try:
            npc_check = await db_session.execute(
                text("SELECT is_npc FROM characters WHERE id = :cid"),
                {"cid": char_id},
            )
            npc_row = npc_check.fetchone()
            if npc_row and npc_row[0]:
                continue
        except Exception:
            pass  # If we can't check, still try to post stats

        is_winner = (
            winner_team is not None
            and pdata["team"] == winner_team
            and pdata["hp"] > 0
        )
        is_loser = (
            winner_team is not None
            and (pdata["team"] != winner_team or pdata["hp"] <= 0)
        )

        # --- Build increments dict ---
        increments: dict[str, int] = {
            "total_damage_dealt": pdata.get("total_damage_dealt", 0),
            "total_damage_received": pdata.get("total_damage_received", 0),
            "total_battles": 1,
            "total_rounds_survived": turn_number,
        }

        # PvP wins/losses count ONLY in real PvP battles (was previously
        # incremented for every battle, including PvE — see is_pvp above).
        if is_pvp:
            if is_winner:
                increments["pvp_wins"] = 1
            elif is_loser:
                increments["pvp_losses"] = 1

        # PvE kills (count) + PvE points (level-weighted): only for winners
        if is_winner and defeated_npc_count > 0:
            increments["pve_kills"] = defeated_npc_count
        if is_winner and defeated_npc_level_sum > 0:
            increments["pve_points"] = defeated_npc_level_sum

        # Low HP win: winner's HP was < 10% of max at battle end
        if is_winner:
            max_hp = pdata.get("max_hp", 1)
            if max_hp > 0 and pdata["hp"] < max_hp * 0.10:
                increments["low_hp_wins"] = 1

        # Win streak tracking (all battles)
        resets: dict[str, int] = {}
        if is_winner:
            increments["current_win_streak"] = 1
        elif is_loser:
            resets["current_win_streak"] = 0

        # --- Build set_max dict ---
        set_max: dict[str, int] = {}
        battle_damage = pdata.get("total_damage_dealt", 0)
        if battle_damage > 0:
            set_max["max_damage_single_battle"] = battle_damage

        # Remove zero-value entries to keep payload clean
        increments = {k: v for k, v in increments.items() if v != 0}

        if not increments and not set_max and not resets:
            continue

        payload = {
            "character_id": char_id,
            "increments": increments,
            "set_max": set_max if set_max else {},
            "resets": resets if resets else {},
        }

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                # FEAT-167 #17: /attributes/cumulative_stats/increment is
                # internal-only now — send the shared token.
                resp = await client.post(
                    url, json=payload, headers=_internal_token_headers()
                )
                if resp.status_code == 200:
                    logger.info(
                        f"[CUMULATIVE] Статистика обновлена для персонажа {char_id}: "
                        f"increments={increments}, set_max={set_max}"
                    )
                else:
                    logger.error(
                        f"[CUMULATIVE] Ошибка обновления статистики для персонажа {char_id}: "
                        f"status={resp.status_code}, body={resp.text}"
                    )
        except Exception as e:
            logger.error(
                f"[CUMULATIVE] Не удалось отправить статистику для персонажа {char_id}: {e}"
            )

        # --- Quest credit (FEAT-218 R3): every player of the winning team,
        # alive or fallen; cumulative stats above keep the alive-only rule.
        if winner_team is not None and pdata["team"] == winner_team:
            for enemy in defeated_enemies:
                quest_events.append(
                    _quest_event_for_enemy(
                        char_id, enemy, battle_location_id,
                        _quest_group_ref(battle_id, enemy),
                    )
                )

    await _send_quest_events(quest_events, battle_id)


async def _ensure_not_activity_locked(
    db, character_id: int, subject: str = "Персонаж", allow_dungeon_session_id=None,
) -> None:
    """FEAT-175: refuse (409) a character who is in a dungeon run or knocked
    out. `allow_dungeon_session_id` exempts characters locked into THAT run —
    the dungeon's own battles."""
    lock = await activity_lock.get_activity_lock(db, character_id)
    if not lock["locked"]:
        return
    if (
        allow_dungeon_session_id is not None
        and lock["reason"] == activity_lock.REASON_DUNGEON
        and lock["dungeon_session_id"] == allow_dungeon_session_id
    ):
        return
    raise HTTPException(409, activity_lock.lock_message(lock, subject=subject))


NPC_UNAVAILABLE = "Этот персонаж сейчас недоступен для боя"
# FEAT-253: an NPC walking with a player on a quest escort cannot be attacked (same text as locations-service)
NPC_ESCORTED = "Житель сейчас в пути под охраной"


async def _npc_escorted(db, character_id: int) -> bool:
    """FEAT-253: ``characters.npc_follow_character_id`` is set (character-service 061). Deploy skew: the column is
    missing -> not escorted (logged)."""
    try:
        row = (await db.execute(
            text("SELECT npc_follow_character_id FROM characters WHERE id = :cid"), {"cid": character_id},
        )).fetchone()
    except Exception as e:
        if activity_lock._is_missing_column(e, ("npc_follow_character_id",)):
            logger.warning("characters.npc_follow_character_id ещё нет (миграция character-service 061 "
                           "не применена) — сопровождение не проверяется")
            return False
        raise
    return row is not None and row[0] is not None


async def _ensure_npc_available(db, character_id: int) -> None:
    """FEAT-198 §3.6: 409 when the participant is an NPC that is dead or knocked out
    (`unconscious_until` in the future). Players and unknown ids pass (checked elsewhere)."""
    row = (await db.execute(
        text("SELECT is_npc, npc_status, unconscious_until FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )).fetchone()
    if not row or row[0] not in (1, True):
        return
    npc_status = row[1] if len(row) > 1 else None
    unconscious_until = row[2] if len(row) > 2 else None
    if npc_status == "dead" or _is_ko(unconscious_until):
        raise HTTPException(409, NPC_UNAVAILABLE)
    if await _npc_escorted(db, character_id):
        raise HTTPException(409, NPC_ESCORTED)
    # FEAT-200 (fix 1): an NPC with no health left (e.g. revived without a heal) is not a valid target —
    # a battle against it would end on the first hit. No attributes row = no data, let it pass.
    hp_row = (await db.execute(
        text("SELECT current_health FROM character_attributes WHERE character_id = :cid"),
        {"cid": character_id},
    )).fetchone()
    hp = hp_row[0] if hp_row else None
    if isinstance(hp, (int, float)) and not isinstance(hp, bool) and hp <= 0:
        raise HTTPException(409, NPC_UNAVAILABLE)


async def _is_activity_locked(db, character_id: int) -> bool:
    return (await activity_lock.get_activity_lock(db, character_id))["locked"]


async def _assemble_battle(db, player_ids, teams, battle_type, location_id, dungeon_session_id=None,
                          law_encounter_id=None, caravan_raid_id=None,
                          autobattle_forbidden_character_ids=None, sea_raid_id=None,
                          sea_boarding_id=None):
    """Create the Battle + participants, init Redis state, register NPCs.

    Shared by the public create endpoint and the party-start flow. Validation
    (ownership, location, team sizes) is the caller's responsibility.
    `autobattle_forbidden_character_ids` (FEAT-212): characters flagged
    `autobattle_forbidden` in the Redis state (caravan escorts in a raid).
    Returns (battle_obj, participant_objs, first_actor_pid, deadline).
    """
    # FEAT-198: the guard-battle tag is passed only when set (older call shapes stay unchanged).
    tag = {"law_encounter_id": law_encounter_id} if law_encounter_id is not None else {}
    # FEAT-211: the caravan-raid tag, same rule.
    if caravan_raid_id is not None:
        tag["caravan_raid_id"] = caravan_raid_id
    # FEAT-214: the sea-raid tag, same rule.
    if sea_raid_id is not None:
        tag["sea_raid_id"] = sea_raid_id
    # FEAT-217: the boarding tag, same rule.
    if sea_boarding_id is not None:
        tag["sea_boarding_id"] = sea_boarding_id
    battle_obj, participant_objs = await create_battle(
        db, player_ids, teams, battle_type=battle_type, location_id=location_id,
        dungeon_session_id=dungeon_session_id, **tag,
    )

    first_actor_pid = participant_objs[0].id
    deadline = utc_now() + timedelta(hours=settings.TURN_TIMEOUT_HOURS)

    participants_info = []
    for p in participant_objs:
        participants_info.append(await build_participant_info(p.character_id, p.id))

    # FEAT-189: `characters.is_npc` is the source of truth for the NPC flag
    # (snapshot + Redis state). The same per-participant query feeds the
    # autobattle registration below. A failed query keeps the skills-service
    # fallback in the snapshot and skips registration (as before).
    npc_flags: dict = {}
    for p in participant_objs:
        try:
            result = await db.execute(
                text("SELECT is_npc FROM characters WHERE id = :cid"),
                {"cid": p.character_id},
            )
            row = result.fetchone()
            npc_flags[p.id] = bool(row and row[0])
        except Exception as e:
            logger.error(f"Ошибка при проверке NPC для participant {p.id}: {e}")
    for snap in participants_info:
        if snap["participant_id"] in npc_flags:
            snap["is_npc"] = npc_flags[snap["participant_id"]]

    participants_payload = [
        _participant_payload(snap, participant_objs) for snap in participants_info
    ]
    # FEAT-189: per-battle passive seed (Saber run stacks) goes into the Redis
    # payload only — never into the snapshot that is saved to Mongo.
    for snap, payload in zip(participants_info, participants_payload):
        payload["passive_state"] = await _saber_seed(snap, dungeon_session_id)
    if autobattle_forbidden_character_ids:
        forbidden = set(autobattle_forbidden_character_ids)
        for payload in participants_payload:
            if payload["character_id"] in forbidden:
                payload["autobattle_forbidden"] = True

    await save_snapshot(battle_obj.id, participants_info)
    rds = await get_redis_client()
    await cache_snapshot(rds, battle_obj.id, participants_info)

    await init_battle_state(
        battle_id=battle_obj.id,
        participants_payload=participants_payload,
        first_actor_participant_id=first_actor_pid,
        deadline_at=deadline,
        location_id=location_id,
        dungeon_session_id=dungeon_session_id,
    )
    await rds.zadd(KEY_BATTLE_TURNS.format(id=battle_obj.id), {"0": 1})

    # Auto-register NPC/mob participants with autobattle-service
    for p in participant_objs:
        if not npc_flags.get(p.id):
            continue
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                reg_resp = await client.post(
                    f"{settings.AUTOBATTLE_SERVICE_URL}/internal/register",
                    json={"participant_id": p.id, "battle_id": battle_obj.id},
                    headers=_internal_token_headers(),
                )
                if reg_resp.status_code != 200:
                    logger.warning(
                        f"Не удалось зарегистрировать моба в autobattle: "
                        f"{reg_resp.status_code} - {reg_resp.text}"
                    )
        except httpx.RequestError as e:
            logger.error(f"Ошибка при регистрации моба в autobattle: {e}")
        except Exception as e:
            logger.error(f"Ошибка при регистрации NPC participant {p.id} в autobattle: {e}")

    return battle_obj, participant_objs, first_actor_pid, deadline


@router.post("/", response_model=BattleCreated, status_code=201)
async def create_battle_endpoint(
    battle_in: BattleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("battles:manage")),
):
    """
    FEAT-237 stage 3 (Q8): direct battle creation is admin-only (`battles:manage`).
    Players attack through gated routes (`/mob-attack`, `/npc-attack`, `/pvp/*`).
    Создаём бой и инициализируем состояние в Redis.
    `battle_in.players` — список объектов
    `{ character_id: int, team: int }`
    """
    player_ids = [p.character_id for p in battle_in.players]
    teams = [p.team if p.team is not None else idx % 2 for idx, p in enumerate(battle_in.players)]

    # 0. Ownership: at least one character must belong to the current user
    user_owns_any = False
    for cid in player_ids:
        result = await db.execute(
            text("SELECT user_id FROM characters WHERE id = :cid"),
            {"cid": cid},
        )
        row = result.fetchone()
        if row and row[0] == current_user.id:
            user_owns_any = True
            break
    if not user_owns_any:
        raise HTTPException(
            status_code=403,
            detail="Вы должны участвовать в бою своим персонажем",
        )

    # 0.5. Check none of the players are already in battle
    for cid in player_ids:
        existing_battle = await get_active_battle_for_character(db, cid)
        if existing_battle:
            raise HTTPException(400, "Персонаж уже в бою")
    # FEAT-198: a dead or knocked-out NPC (e.g. a guard KO'd for 6 h) cannot be fought.
    for cid in player_ids:
        await _ensure_npc_available(db, cid)
    # FEAT-175: no battles outside the dungeon flow for locked characters
    # (dungeon battles go through POST /battles/internal/dungeon).
    for cid in player_ids:
        await _ensure_not_activity_locked(db, cid)

    # 1. Проверка минимального количества участников
    if len(battle_in.players) < 2:
        raise HTTPException(400, "Нужно минимум два участника")

    # 1.1. Per-team size cap (group battles). Engine is N-agnostic; this is a guard.
    team_sizes: dict[int, int] = {}
    for t in teams:
        team_sizes[t] = team_sizes.get(t, 0) + 1
    if any(size > settings.BATTLE_MAX_TEAM_SIZE for size in team_sizes.values()):
        raise HTTPException(
            400,
            f"В одной команде не может быть больше {settings.BATTLE_MAX_TEAM_SIZE} участников",
        )

    # 1.5. Same-location check: every participant must share current_location_id
    locations: set = set()
    for cid in player_ids:
        loc_result = await db.execute(
            text("SELECT current_location_id FROM characters WHERE id = :cid"),
            {"cid": cid},
        )
        loc_row = loc_result.fetchone()
        if not loc_row:
            raise HTTPException(404, f"Персонаж {cid} не найден")
        locations.add(loc_row[0])
    if len(locations) > 1 or None in locations:
        raise HTTPException(400, "Все участники боя должны находиться в одной локации")
    battle_location_id = locations.pop()

    # 2-5. Assemble the battle (DB rows, Redis state, NPC registration)
    bt = battle_in.battle_type or "pve"
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, bt, battle_location_id
    )

    # 6. Возвращаем ответ
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


COMBAT_GATE_TYPE = "combat"
CARAVAN_GATE_TYPE = "caravan"  # FEAT-211: post gate naming a caravan (target_ref = caravan id)
# FEAT-237 stage 3: player / NPC interactions through post gates (all consumed on use).
PVP_GATE_TYPE = "pvp"
DUEL_GATE_TYPE = "duel"
NPC_ATTACK_GATE_TYPE = "npc_attack"
PVP_GATE_MESSAGE = "Нужен пост с действием «Нападение на игрока» с этим персонажем"
DUEL_GATE_MESSAGE = "Нужен пост с действием «Вызов на бой» с этим персонажем"
NPC_ATTACK_GATE_MESSAGE = "Нужен пост с действием «Нападение на НПС» с этим персонажем"
NPC_ATTACK_MOB_MESSAGE = "На мобов нападают через раздел «Противники»"
NPC_NOT_A_MOB_MESSAGE = "Это не моб — на НПС нападают через пост с действием «Нападение на НПС»"


async def _consume_action_gate(character_id: int, location_id: int, action_type: str, target_ref: int) -> bool:
    """Consume the attacker's post action-gate of `action_type` naming `target_ref`
    at this location (FEAT-145; generalised in FEAT-211). Returns True if a gate was
    consumed (action allowed). Any failure = not consumed."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{settings.LOCATIONS_SERVICE_URL}/locations/internal/action-gate/consume",
                json={
                    "character_id": character_id,
                    "location_id": location_id,
                    "action_type": action_type,
                    "target_ref": target_ref,
                },
                headers=_internal_token_headers(),
            )
            if resp.status_code == 200:
                return bool(resp.json().get("consumed"))
    except Exception as e:
        logger.warning(f"{action_type} gate consume failed: {e}")
    return False


async def _consume_combat_gate(character_id: int, location_id: int, mob_character_id: int) -> bool:
    """Consume the attacker's combat action-gate for this mob (FEAT-145). Returns
    True if a gate was consumed (attack allowed)."""
    return await _consume_action_gate(character_id, location_id, COMBAT_GATE_TYPE, mob_character_id)


async def _validate_location_mob(db, mob_character_id: int, location_id: int, require_mob: bool = False):
    """Assert a character id is an NPC/mob on the given location.

    FEAT-237 stage 3 review: ``require_mob`` (the player-facing `/mob-attack`) also demands
    ``npc_role = 'mob'`` — a regular NPC is attacked through `/npc-attack` (its own 1000-char
    «Нападение на НПС» gate and a `pvp_attack` battle with law hooks); otherwise a cheap combat
    post naming an NPC would bypass that gate. The dialogue-battle route leaves it off: a
    dialogue may start a fight with the NPC itself."""
    row = (await db.execute(
        text("SELECT current_location_id, is_npc, npc_role FROM characters WHERE id = :cid"),
        {"cid": mob_character_id},
    )).fetchone()
    if not row:
        raise HTTPException(404, "Моб не найден")
    if not row[1]:
        raise HTTPException(400, "Это не моб")
    if require_mob and (row[2] or "") != "mob":
        raise HTTPException(400, NPC_NOT_A_MOB_MESSAGE)
    if row[0] != location_id:
        raise HTTPException(400, "Моб находится в другой локации")
    # FEAT-198: a dead or knocked-out NPC (e.g. a defeated guard) is not a target.
    await _ensure_npc_available(db, mob_character_id)


@router.post("/mob-attack", response_model=BattleCreated, status_code=201)
async def mob_attack(
    req: MobAttack,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Solo attack on a location mob (FEAT-145): requires a combat post that named
    this mob as a target. The gate is consumed on engage."""
    attacker = await _get_character_info(db, req.character_id)
    if not attacker:
        raise HTTPException(404, "Персонаж не найден")
    if attacker["user_id"] != current_user.id:
        raise HTTPException(403, "Используйте своего персонажа")
    loc = attacker["current_location_id"]
    if loc is None:
        raise HTTPException(400, "Персонаж не находится в локации")
    await _validate_location_mob(db, req.mob_character_id, loc, require_mob=True)
    if await get_active_battle_for_character(db, req.character_id):
        raise HTTPException(400, "Персонаж уже в бою")
    await _ensure_not_activity_locked(db, req.character_id)
    if await get_active_battle_for_character(db, req.mob_character_id):
        raise HTTPException(400, "Этот моб уже в бою")

    if not await _consume_combat_gate(req.character_id, loc, req.mob_character_id):
        raise HTTPException(403, "Нужен боевой пост с этой целью, чтобы напасть")

    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, [req.character_id, req.mob_character_id], [0, 1], "pve", loc
    )
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


@router.post("/npc-attack", response_model=BattleCreated, status_code=201)
async def npc_attack(
    req: NpcAttackRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-237 stage 3: attack a non-mob NPC on the location. Requires an «Нападение на НПС» post
    naming this NPC; the gate is consumed on engage. Battle type stays `pvp_attack` (as the old
    `POST /battles/` route the UI used), so law / reputation hooks on battle end are unchanged."""
    attacker = await _get_character_info(db, req.character_id)
    if not attacker:
        raise HTTPException(404, "Персонаж не найден")
    if attacker["user_id"] != current_user.id:
        raise HTTPException(403, "Используйте своего персонажа")
    loc = attacker["current_location_id"]
    if loc is None:
        raise HTTPException(400, "Персонаж не находится в локации")
    npc_row = (await db.execute(
        text("SELECT is_npc, npc_role, current_location_id FROM characters WHERE id = :cid"),
        {"cid": req.npc_id},
    )).fetchone()
    if not npc_row:
        raise HTTPException(404, "НПС не найден")
    if not npc_row[0]:
        raise HTTPException(400, "Это не НПС")
    if (npc_row[1] or "") == "mob":
        raise HTTPException(400, NPC_ATTACK_MOB_MESSAGE)
    if npc_row[2] != loc:
        raise HTTPException(400, "НПС находится в другой локации")
    await _ensure_npc_available(db, req.npc_id)
    if await get_active_battle_for_character(db, req.character_id):
        raise HTTPException(400, "Персонаж уже в бою")
    if await get_active_battle_for_character(db, req.npc_id):
        raise HTTPException(400, "Этот НПС уже в бою")
    await _ensure_not_activity_locked(db, req.character_id)

    if not await _consume_action_gate(req.character_id, loc, NPC_ATTACK_GATE_TYPE, req.npc_id):
        raise HTTPException(403, NPC_ATTACK_GATE_MESSAGE)

    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, [req.character_id, req.npc_id], [0, 1], "pvp_attack", loc
    )
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


async def _squad_roster(leader_id: int, location_id: int) -> list:
    """Co-located squad roster of the leader from party-service (FEAT-144 Ф3).
    400 when not in a party / nobody at the location, 503 when party-service is down."""
    data = {}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{settings.PARTY_SERVICE_URL}/party/internal/active-members",
                params={"character_id": leader_id, "location_id": location_id},
                headers=_internal_token_headers(),
            )
            if resp.status_code == 200:
                data = resp.json()
    except Exception as e:
        logger.error(f"party active-members failed: {e}")
        raise HTTPException(503, "Сервис отрядов недоступен")

    if not data.get("party_id"):
        raise HTTPException(400, "Вы не состоите в отряде")
    members = data.get("member_character_ids", [])
    if not members:
        raise HTTPException(400, "Нет соотрядцев на этой локации")
    return members


async def _free_squadmates(db, leader_id: int, location_id: int, members: list | None = None) -> list:
    """The leader's co-located squadmates who are free to fight, capped at the team size
    (shared by the party mob attack and the FEAT-211 caravan raid).

    `members` = an already fetched `_squad_roster` (the party mob attack validates its target
    between the two steps, so its error order stays as before); fetched here when omitted.
    Busy squadmates — actively gathering (FEAT-144 Ф3), already in a battle or activity-locked —
    are skipped; the fight proceeds with whoever is free. The leader must be free."""
    if members is None:
        members = await _squad_roster(leader_id, location_id)

    gathering = set()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            gresp = await client.post(
                f"{settings.LOCATIONS_SERVICE_URL}/locations/internal/gathering-status",
                json={"character_ids": members},
                headers=_internal_token_headers(),
            )
            if gresp.status_code == 200:
                gathering = set(gresp.json().get("gathering_character_ids", []))
    except Exception as e:
        logger.warning(f"gathering-status check failed: {e}")

    await _ensure_not_activity_locked(db, leader_id)
    available = []
    for cid in members:
        if cid in gathering:
            continue
        if await get_active_battle_for_character(db, cid):
            continue
        if await _is_activity_locked(db, cid):  # FEAT-175: dungeon / knocked out
            continue
        available.append(cid)

    if leader_id not in available:
        raise HTTPException(400, "Вы сейчас заняты (сбор или бой)")
    if len(available) > settings.BATTLE_MAX_TEAM_SIZE:
        available = available[: settings.BATTLE_MAX_TEAM_SIZE]
    return available


@router.post("/party/mob-attack", response_model=BattleCreated, status_code=201)
async def party_mob_attack(
    req: PartyMobAttack,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Group fight vs a mob (FEAT-144 Ф3). The party leader pulls their co-located
    squadmates onto team 0; the mob is team 1. Party membership is the consent —
    members don't approve each fight. Non-leaders cannot start a group fight."""
    leader = await _get_character_info(db, req.leader_character_id)
    if not leader:
        raise HTTPException(404, "Персонаж не найден")
    if leader["user_id"] != current_user.id:
        raise HTTPException(403, "Используйте своего персонажа")
    loc = leader["current_location_id"]
    if loc is None:
        raise HTTPException(400, "Персонаж не находится в локации")

    # Co-located squad roster from party-service.
    members = await _squad_roster(req.leader_character_id, loc)

    # Validate the mob: it must be an NPC on the leader's location.
    mob_row = (await db.execute(
        text("SELECT current_location_id, is_npc, npc_role FROM characters WHERE id = :cid"),
        {"cid": req.mob_character_id},
    )).fetchone()
    if not mob_row:
        raise HTTPException(404, "Моб не найден")
    if not mob_row[1]:
        raise HTTPException(400, "Групповая атака доступна только по мобам")
    # FEAT-237 stage 3 review: regular NPCs only through `/npc-attack` (see `_validate_location_mob`).
    if (mob_row[2] or "") != "mob":
        raise HTTPException(400, NPC_NOT_A_MOB_MESSAGE)
    if mob_row[0] != loc:
        raise HTTPException(400, "Моб находится в другой локации")
    await _ensure_npc_available(db, req.mob_character_id)  # FEAT-198: no dead / knocked-out targets

    available = await _free_squadmates(db, req.leader_character_id, loc, members=members)

    # GATE (FEAT-145): the initiator's combat post must have named this mob.
    if not await _consume_combat_gate(req.leader_character_id, loc, req.mob_character_id):
        raise HTTPException(403, "Нужен боевой пост с этой целью, чтобы напасть группой")

    player_ids = available + [req.mob_character_id]
    teams = [0] * len(available) + [1]
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, "pve", loc
    )
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


# ---------------------------------------------------------------------------
# Mob pack attacks (FEAT-147): a player / party fights a whole pack (team 1 = all
# living pack members). Pack roster comes from character-service.
# ---------------------------------------------------------------------------
async def _get_pack_roster(active_pack_id: int) -> dict | None:
    """Fetch a spawned pack's living roster from character-service."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{settings.CHARACTER_SERVICE_URL}/characters/internal/mob-pack/{active_pack_id}",
                headers=_internal_token_headers(),
            )
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 404:
                return None
    except httpx.RequestError as e:
        logger.error(f"pack roster fetch failed: {e}")
        raise HTTPException(503, "Сервис персонажей недоступен")
    return None


@router.post("/pack-attack", response_model=BattleCreated, status_code=201)
async def pack_attack(
    req: PackAttack,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Solo attack on a whole mob pack (FEAT-147). Team 0 = the player, team 1 =
    all living pack members (truncated to the team cap; the lead is always kept)."""
    attacker = await _get_character_info(db, req.character_id)
    if not attacker:
        raise HTTPException(404, "Персонаж не найден")
    if attacker["user_id"] != current_user.id:
        raise HTTPException(403, "Используйте своего персонажа")
    loc = attacker["current_location_id"]
    if loc is None:
        raise HTTPException(400, "Персонаж не находится в локации")

    roster = await _get_pack_roster(req.active_pack_id)
    if not roster:
        raise HTTPException(404, "Стая не найдена")
    if roster["location_id"] != loc:
        raise HTTPException(400, "Стая находится в другой локации")
    mob_ids = roster.get("member_character_ids") or []
    if not mob_ids:
        raise HTTPException(400, "В стае не осталось живых мобов")

    if await get_active_battle_for_character(db, req.character_id):
        raise HTTPException(400, "Персонаж уже в бою")
    await _ensure_not_activity_locked(db, req.character_id)
    lead_id = roster.get("lead_character_id") or mob_ids[0]
    if await get_active_battle_for_character(db, lead_id):
        raise HTTPException(400, "Эта стая уже в бою")

    # GATE (FEAT-145): the combat post must have named this pack (via its lead mob).
    if not await _consume_combat_gate(req.character_id, loc, lead_id):
        raise HTTPException(403, "Нужен боевой пост с этой стаей, чтобы напасть")

    # Team cap: mob side truncated to the cap; the lead (first, smallest id) is kept.
    mob_ids = mob_ids[: settings.BATTLE_MAX_TEAM_SIZE]

    player_ids = [req.character_id] + mob_ids
    teams = [0] + [1] * len(mob_ids)
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, "pve", loc
    )
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


@router.post("/party/pack-attack", response_model=BattleCreated, status_code=201)
async def party_pack_attack(
    req: PartyPackAttack,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Group fight vs a whole mob pack (FEAT-147). Team 0 = co-located squadmates,
    team 1 = all living pack members. Both sides are truncated to the team cap."""
    leader = await _get_character_info(db, req.leader_character_id)
    if not leader:
        raise HTTPException(404, "Персонаж не найден")
    if leader["user_id"] != current_user.id:
        raise HTTPException(403, "Используйте своего персонажа")
    loc = leader["current_location_id"]
    if loc is None:
        raise HTTPException(400, "Персонаж не находится в локации")

    roster = await _get_pack_roster(req.active_pack_id)
    if not roster:
        raise HTTPException(404, "Стая не найдена")
    if roster["location_id"] != loc:
        raise HTTPException(400, "Стая находится в другой локации")
    mob_ids = roster.get("member_character_ids") or []
    if not mob_ids:
        raise HTTPException(400, "В стае не осталось живых мобов")
    lead_id = roster.get("lead_character_id") or mob_ids[0]
    if await get_active_battle_for_character(db, lead_id):
        raise HTTPException(400, "Эта стая уже в бою")

    # Co-located squad roster from party-service.
    data = {}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{settings.PARTY_SERVICE_URL}/party/internal/active-members",
                params={"character_id": req.leader_character_id, "location_id": loc},
                headers=_internal_token_headers(),
            )
            if resp.status_code == 200:
                data = resp.json()
    except Exception as e:
        logger.error(f"party active-members failed: {e}")
        raise HTTPException(503, "Сервис отрядов недоступен")

    if not data.get("party_id"):
        raise HTTPException(400, "Вы не состоите в отряде")
    members = data.get("member_character_ids", [])
    if not members:
        raise HTTPException(400, "Нет соотрядцев на этой локации")

    # Exclude busy squadmates (gathering or already in battle); the leader must be free.
    gathering = set()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            gresp = await client.post(
                f"{settings.LOCATIONS_SERVICE_URL}/locations/internal/gathering-status",
                json={"character_ids": members},
                headers=_internal_token_headers(),
            )
            if gresp.status_code == 200:
                gathering = set(gresp.json().get("gathering_character_ids", []))
    except Exception as e:
        logger.warning(f"gathering-status check failed: {e}")

    await _ensure_not_activity_locked(db, req.leader_character_id)
    available = []
    for cid in members:
        if cid in gathering:
            continue
        if await get_active_battle_for_character(db, cid):
            continue
        if await _is_activity_locked(db, cid):  # FEAT-175: dungeon / knocked out
            continue
        available.append(cid)

    if req.leader_character_id not in available:
        raise HTTPException(400, "Вы сейчас заняты (сбор или бой)")
    if len(available) > settings.BATTLE_MAX_TEAM_SIZE:
        available = available[: settings.BATTLE_MAX_TEAM_SIZE]

    # GATE (FEAT-145): the initiator's combat post must have named this pack.
    if not await _consume_combat_gate(req.leader_character_id, loc, lead_id):
        raise HTTPException(403, "Нужен боевой пост с этой стаей, чтобы напасть группой")

    mob_ids = mob_ids[: settings.BATTLE_MAX_TEAM_SIZE]
    player_ids = available + mob_ids
    teams = [0] * len(available) + [1] * len(mob_ids)
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, "pve", loc
    )
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


# ---------------------------------------------------------------------------
# Forced PvP with admin approval (FEAT-145 §7). Needs a "pvp" intent post naming
# the victim; the request waits in Redis until an admin approves it into a battle.
# ---------------------------------------------------------------------------
async def _consume_pvp_gate(character_id: int, location_id: int, victim_character_id: int) -> bool:
    return await _consume_action_gate(character_id, location_id, PVP_GATE_TYPE, victim_character_id)


def _rd(v):
    return v.decode() if isinstance(v, (bytes, bytearray)) else v


async def _pvp_req_create(data: dict) -> int:
    rds = await get_redis_client()
    rid = int(await rds.incr("pvp:forced_request:next_id"))
    await rds.hset("pvp:forced_requests", str(rid), json.dumps(data))
    return rid


async def _pvp_req_list() -> list:
    rds = await get_redis_client()
    raw = await rds.hgetall("pvp:forced_requests")
    out = []
    for k, v in (raw or {}).items():
        try:
            d = json.loads(_rd(v))
            d["id"] = int(_rd(k))
            out.append(d)
        except Exception:
            pass
    return sorted(out, key=lambda d: d["id"])


async def _pvp_req_get(rid: int) -> dict:
    rds = await get_redis_client()
    v = await rds.hget("pvp:forced_requests", str(rid))
    return json.loads(_rd(v)) if v else None


async def _pvp_req_delete(rid: int) -> None:
    rds = await get_redis_client()
    await rds.hdel("pvp:forced_requests", str(rid))


@router.post("/pvp/forced-request")
async def pvp_forced_request(
    req: PvpAttackRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Request a no-consent PvP attack. Requires a "pvp" intent post naming the
    victim; creates a pending request an admin must approve (FEAT-145 §7)."""
    if req.attacker_character_id == req.victim_character_id:
        raise HTTPException(400, "Нельзя напасть на самого себя")
    attacker = await _get_character_info(db, req.attacker_character_id)
    if not attacker:
        raise HTTPException(404, "Персонаж не найден")
    if attacker["user_id"] != current_user.id:
        raise HTTPException(403, "Используйте своего персонажа")
    victim = await _get_character_info(db, req.victim_character_id)
    if not victim:
        raise HTTPException(404, "Целевой персонаж не найден")
    loc = attacker["current_location_id"]
    if loc is None or loc != victim["current_location_id"]:
        raise HTTPException(400, "Персонажи должны находиться в одной локации")
    loc_row = (await db.execute(
        text("SELECT marker_type FROM Locations WHERE id = :lid"), {"lid": loc},
    )).fetchone()
    if loc_row and loc_row[0] == "safe":
        raise HTTPException(400, "Нападение невозможно на безопасной локации")
    if await get_active_battle_for_character(db, req.attacker_character_id):
        raise HTTPException(400, "Персонаж уже в бою")
    if await get_active_battle_for_character(db, req.victim_character_id):
        raise HTTPException(400, "Целевой персонаж уже в бою")
    await _ensure_not_activity_locked(db, req.attacker_character_id)
    await _ensure_not_activity_locked(db, req.victim_character_id, subject="Цель")
    # FEAT-239: never against a character of the own account (before the gate is consumed).
    if await account_links.characters_share_account(db, req.attacker_character_id, req.victim_character_id):
        raise HTTPException(403, account_links.FIGHT_MESSAGE)
    if not await _consume_pvp_gate(req.attacker_character_id, loc, req.victim_character_id):
        raise HTTPException(403, PVP_GATE_MESSAGE)

    rid = await _pvp_req_create({
        "attacker_character_id": req.attacker_character_id,
        "victim_character_id": req.victim_character_id,
        "battle_type": getattr(req, "battle_type", None) or "pvp_death",
        "location_id": loc,
        "attacker_name": await _get_character_name(db, req.attacker_character_id),
        "victim_name": await _get_character_name(db, req.victim_character_id),
    })
    return {"request_id": rid, "status": "pending_admin"}


@router.get("/admin/pvp-requests")
async def admin_list_pvp_requests(
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    return await _pvp_req_list()


@router.post("/admin/pvp-requests/{request_id}/approve")
async def admin_approve_pvp_request(
    request_id: int,
    db: AsyncSession = Depends(get_db),
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    r = await _pvp_req_get(request_id)
    if not r:
        raise HTTPException(404, "Заявка не найдена")
    if (await get_active_battle_for_character(db, r["attacker_character_id"])
            or await get_active_battle_for_character(db, r["victim_character_id"])):
        await _pvp_req_delete(request_id)
        raise HTTPException(400, "Один из участников уже в бою")
    if (await _is_activity_locked(db, r["attacker_character_id"])
            or await _is_activity_locked(db, r["victim_character_id"])):
        await _pvp_req_delete(request_id)
        raise HTTPException(409, "Один из участников находится в подземелье или без сознания")
    # FEAT-239: re-check at approval (old requests / accounts linked later) — the request is rejected.
    if await account_links.characters_share_account(db, r["attacker_character_id"], r["victim_character_id"]):
        await _pvp_req_delete(request_id)
        raise HTTPException(409, account_links.FIGHT_MESSAGE)
    loc = r["location_id"]
    team0, team1 = await _pvp_rosters(db, r["attacker_character_id"], loc, r["victim_character_id"], loc)
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, team0 + team1, [0] * len(team0) + [1] * len(team1),
        BattleType(r.get("battle_type", "pvp_death")), loc,
    )
    await _pvp_req_delete(request_id)
    return {"battle_id": battle_obj.id, "detail": "approved"}


@router.post("/admin/pvp-requests/{request_id}/reject")
async def admin_reject_pvp_request(
    request_id: int,
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    if not await _pvp_req_get(request_id):
        raise HTTPException(404, "Заявка не найдена")
    await _pvp_req_delete(request_id)
    return {"detail": "rejected"}


# -----------------------------------------------------------
# Internal endpoints (service-to-service only)
# -----------------------------------------------------------
# FEAT-170: gated by the shared `X-Internal-Token` header instead of a JWT.
# nginx blocks `/battles/internal/` from outside; this is the inner layer.
# The browser uses the public twins `GET /battles/{id}/state` and
# `POST /battles/{id}/action`, which stay JWT-gated and unchanged.
@router.post(
    "/internal/dungeon",
    response_model=BattleCreated,
    status_code=201,
    dependencies=[Depends(verify_internal_token)],
)
async def internal_create_dungeon_battle(
    body: DungeonBattleCreate,
    db: AsyncSession = Depends(get_db),
):
    """FEAT-175: create a dungeon battle (dungeon-service only).

    Team 1 = the party: every member must be locked into exactly this dungeon
    session (that is the exemption from the dungeon activity lock) and free of
    other battles. Team 2 = freshly spawned dungeon mobs. The battle is tagged
    with `dungeon_session_id`, so its end is reported back to dungeon-service.
    No JWT: the run may continue from a callback with nobody's request around.
    """
    if len(body.players) < 2:
        raise HTTPException(400, "Нужно минимум два участника")
    player_ids = [p.character_id for p in body.players]
    teams = [p.team if p.team is not None else 1 for p in body.players]
    if not any(t == 1 for t in teams) or not any(t == 2 for t in teams):
        raise HTTPException(400, "Нужны команда группы (1) и команда мобов (2)")
    for cid, team in zip(player_ids, teams):
        if await get_active_battle_for_character(db, cid):
            raise HTTPException(409, "Персонаж уже в бою")
        if team == 1:
            lock = await activity_lock.get_activity_lock(db, cid)
            if not (
                lock["reason"] == activity_lock.REASON_DUNGEON
                and lock["dungeon_session_id"] == body.dungeon_session_id
            ):
                raise HTTPException(
                    409,
                    activity_lock.lock_message(lock) or "Персонаж не участвует в этом забеге",
                )
    loc_row = (await db.execute(
        text("SELECT current_location_id FROM characters WHERE id = :cid"),
        {"cid": player_ids[teams.index(1)]},
    )).fetchone()
    location_id = loc_row[0] if loc_row else None

    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, "pve", location_id,
        dungeon_session_id=body.dungeon_session_id,
    )
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


@router.post(
    "/internal/dialogue-battle",
    response_model=BattleCreated,
    status_code=201,
    dependencies=[Depends(verify_internal_token)],
)
async def internal_create_dialogue_battle(
    body: DialogueBattleCreate,
    db: AsyncSession = Depends(get_db),
):
    """FEAT-218 R14: a fight started by an NPC dialogue action (locations-service only).

    Same checks as `POST /battles/mob-attack` except the combat-post gate — the
    caller already verified the dialogue gate and owns the character check:
    the character stands on `location_id`, the mob is an available NPC there,
    neither side is in a battle, the character is not activity-locked.
    Team 0 = the character, team 1 = the mob; an ordinary PvE battle.
    """
    attacker = await _get_character_info(db, body.character_id)
    if not attacker:
        raise HTTPException(404, "Персонаж не найден")
    if not attacker["user_id"]:
        raise HTTPException(400, "Бой из диалога доступен только персонажу игрока")
    if attacker["current_location_id"] != body.location_id:
        raise HTTPException(400, "Персонаж находится в другой локации")
    await _validate_location_mob(db, body.mob_character_id, body.location_id)
    if await get_active_battle_for_character(db, body.character_id):
        raise HTTPException(409, "Персонаж уже в бою")
    await _ensure_not_activity_locked(db, body.character_id)
    if await get_active_battle_for_character(db, body.mob_character_id):
        raise HTTPException(409, "Этот моб уже в бою")

    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, [body.character_id, body.mob_character_id], [0, 1], "pve", body.location_id
    )
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


GUARD_ROLE = "guard"
GUARD_BATTLE_TYPE = "pvp_attack"   # FEAT-198 L6: the «Нападение» type, so no battle_type ENUM change
PLAYER_TEAM = 1
GUARD_TEAM = 2
GUARD_NOT_FOUND = "Стражник не найден"
GUARD_UNAVAILABLE = "Стражник сейчас недоступен для боя"
GUARD_BUSY = "Стражник сейчас занят — попробуйте чуть позже"
GUARD_ELSEWHERE = "Стражник находится в другой локации"
NOT_THIS_ENCOUNTER = "Персонажа не останавливала эта стража"


def _is_ko(unconscious_until) -> bool:
    until = activity_lock._as_naive_utc(unconscious_until)
    return until is not None and until > datetime.utcnow()


@router.post(
    "/internal/guard",
    response_model=BattleCreated,
    status_code=201,
    dependencies=[Depends(verify_internal_token)],
)
async def internal_create_guard_battle(
    body: GuardBattleCreate,
    db: AsyncSession = Depends(get_db),
):
    """FEAT-198 §3.6: a law-encounter fight (character-service only).

    Team 1 = the player, who must hold the `law_encounter` activity lock with exactly this
    encounter id (that is the lock exemption, like the dungeon one) and be free of battles.
    Team 2 = the guard: an NPC with role `guard`, alive, not knocked out, not in a battle, at
    the player's location. The battle is a `pvp_attack` tagged with `law_encounter_id`, so its
    end is reported to character-service (`_notify_law_battle_end`).
    """
    cid = body.character_id
    if await get_active_battle_for_character(db, cid):
        raise HTTPException(409, "Персонаж уже в бою")
    lock = await activity_lock.get_activity_lock(db, cid)
    if not (
        lock["reason"] == activity_lock.REASON_LAW_ENCOUNTER
        and lock.get("law_encounter_id") == body.law_encounter_id
    ):
        message = NOT_THIS_ENCOUNTER
        if lock["locked"] and lock["reason"] != activity_lock.REASON_LAW_ENCOUNTER:
            message = activity_lock.lock_message(lock)  # jailed / dungeon / ... win over the exemption
        raise HTTPException(409, message)

    player_row = (await db.execute(
        text("SELECT current_location_id FROM characters WHERE id = :cid"),
        {"cid": cid},
    )).fetchone()
    if not player_row:
        raise HTTPException(404, "Персонаж не найден")
    location_id = player_row[0]

    guard_row = (await db.execute(
        text(
            "SELECT is_npc, npc_role, npc_status, unconscious_until, current_location_id "
            "FROM characters WHERE id = :gid"
        ),
        {"gid": body.guard_npc_id},
    )).fetchone()
    if not guard_row or not guard_row[0] or guard_row[1] != GUARD_ROLE:
        raise HTTPException(409, GUARD_NOT_FOUND)
    if guard_row[2] == "dead" or _is_ko(guard_row[3]):
        raise HTTPException(409, GUARD_UNAVAILABLE)
    if location_id is None or guard_row[4] != location_id:
        raise HTTPException(409, GUARD_ELSEWHERE)
    if await get_active_battle_for_character(db, body.guard_npc_id):
        raise HTTPException(409, GUARD_BUSY)
    if await _is_activity_locked(db, body.guard_npc_id):
        raise HTTPException(409, GUARD_UNAVAILABLE)

    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, [cid, body.guard_npc_id], [PLAYER_TEAM, GUARD_TEAM], GUARD_BATTLE_TYPE, location_id,
        law_encounter_id=body.law_encounter_id,
    )
    return BattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
    )


async def _get_law_encounter_id(db, battle_id: int):
    row = (await db.execute(
        text("SELECT law_encounter_id FROM battles WHERE id = :bid"),
        {"bid": battle_id},
    )).fetchone()
    value = row[0] if row else None
    return value if isinstance(value, int) else None


async def _post_law_callback(payload: dict) -> None:
    """Fire-and-forget POST to character-service with 3 retries. A miss is not fatal: the law
    scheduler pass polls GET /battles/internal/{id}/result for `fighting` encounters."""
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/law/battle-result"
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=_internal_token_headers())
            if resp.status_code < 500:
                if resp.status_code >= 400:
                    logger.warning(
                        "Law callback for battle %s answered %s: %s",
                        payload.get("battle_id"), resp.status_code, resp.text[:200],
                    )
                return
        except httpx.RequestError as e:
            logger.warning("Law callback for battle %s failed: %s", payload.get("battle_id"), e)
        await asyncio.sleep(1 + attempt * 2)
    logger.error("Law callback for battle %s gave up after retries", payload.get("battle_id"))


async def _notify_law_battle_end(db, battle_id: int, winner_team, aborted: bool = False) -> None:
    """FEAT-198: if this is a guard battle, report the outcome to character-service.
    No-op for every battle without the `law_encounter_id` tag."""
    try:
        encounter_id = await _get_law_encounter_id(db, battle_id)
    except Exception as e:  # never break the battle ending over the callback
        logger.error("Law callback lookup failed for battle %s: %s", battle_id, e)
        return
    if encounter_id is None:
        return
    payload = {
        "battle_id": battle_id,
        "law_encounter_id": encounter_id,
        "winner_team": winner_team,
        "aborted": aborted,
    }
    asyncio.create_task(_post_law_callback(payload))


# ---------------------------------------------------------------------------
# FEAT-211: caravan raid battles. character-service creates the raid row and spawns the
# guards, then asks battle-service for the fight; the end is reported back.
# ---------------------------------------------------------------------------
CARAVAN_RAIDER_TEAM = 0
CARAVAN_GUARD_TEAM = 1
CARAVAN_NOT_HERE = "Каравана нет в вашей локации"
CARAVAN_GUARDS_UNAVAILABLE = "Охрана каравана недоступна"
CARAVAN_GATE_REQUIRED = "Нужен боевой пост с этим караваном, чтобы напасть"
CARAVAN_JOIN_FORBIDDEN = "К налёту на караван нельзя присоединиться"


async def _ensure_caravan_guards(db, guard_ids: list, location_id: int,
                                 message: str = CARAVAN_GUARDS_UNAVAILABLE) -> None:
    """Every guard must be an NPC at the raid location, alive, not knocked out, not in a
    battle and not activity-locked; ids must be distinct. Otherwise 409 with `message`
    (FEAT-214: the sea raid reuses it for its monsters with its own text)."""
    if len(set(guard_ids)) != len(guard_ids):
        raise HTTPException(409, message)
    for gid in guard_ids:
        row = (await db.execute(
            text(
                "SELECT is_npc, npc_status, unconscious_until, current_location_id "
                "FROM characters WHERE id = :gid"
            ),
            {"gid": gid},
        )).fetchone()
        if not row or row[0] not in (1, True):
            raise HTTPException(409, message)
        if row[1] == "dead" or _is_ko(row[2]) or row[3] != location_id:
            raise HTTPException(409, message)
        if await get_active_battle_for_character(db, gid):
            raise HTTPException(409, message)
        if await _is_activity_locked(db, gid):
            raise HTTPException(409, message)


async def _escort_available(db, character_id: int, location_id: int) -> bool:
    """FEAT-212: may this hired escort join the raid on the caravan team?

    A player (`is_npc = 0`) at the raid location, not in an active battle, whose activity
    lock is either absent or the caravan-escort lock itself — the ONLY lock exemption."""
    row = (await db.execute(
        text("SELECT is_npc, current_location_id FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )).fetchone()
    if not row or row[0] not in (0, False):
        return False
    if row[1] is None or row[1] != location_id:
        return False
    if await get_active_battle_for_character(db, character_id):
        return False
    lock = await activity_lock.get_activity_lock(db, character_id)
    return lock["reason"] in (None, activity_lock.REASON_CARAVAN_ESCORT)


@router.post(
    "/internal/caravan-raid",
    response_model=CaravanRaidBattleCreated,
    status_code=201,
    dependencies=[Depends(verify_internal_token)],
)
async def internal_create_caravan_raid_battle(
    body: CaravanRaidBattleCreate,
    db: AsyncSession = Depends(get_db),
):
    """FEAT-211 §3.7 (B1): a caravan raid fight (character-service only).

    Team 0 = the leader (solo) or the leader's free co-located squad (`group`, same roster
    rules as the party mob attack); team 1 = the caravan guards (NPCs spawned by
    character-service at the location). Requires consuming the leader's post gate of type
    `caravan` naming this caravan. The battle is `pve`, tagged with `caravan_raid_id`, so its
    end is reported to character-service (`_notify_caravan_battle_end`).

    FEAT-212: `escort_character_ids` = hired player escorts. Guards + escorts must fit one team
    (else 400). Each escort is silently skipped unless `_escort_available`; placed escorts go to
    team 1, are flagged `autobattle_forbidden` in the state and are never registered with
    autobattle. An escort can never be an attacker (leader -> neutral 409, squadmates filtered)."""
    escort_requested = list(dict.fromkeys(body.escort_character_ids or []))  # dedupe, keep order
    if len(body.guard_character_ids) + len(escort_requested) > settings.BATTLE_MAX_TEAM_SIZE:
        raise HTTPException(
            400,
            f"В одной команде не может быть больше {settings.BATTLE_MAX_TEAM_SIZE} участников",
        )
    leader_id = body.leader_character_id
    if leader_id in escort_requested:
        # Neutral on purpose (the escort lock text): never reveal the caravan's escorts.
        raise HTTPException(409, activity_lock.lock_message(
            {"locked": True, "reason": activity_lock.REASON_CARAVAN_ESCORT}))
    leader_row = (await db.execute(
        text("SELECT current_location_id FROM characters WHERE id = :cid"),
        {"cid": leader_id},
    )).fetchone()
    if not leader_row:
        raise HTTPException(404, "Персонаж не найден")
    loc = body.location_id
    if leader_row[0] is None or leader_row[0] != loc:
        raise HTTPException(400, CARAVAN_NOT_HERE)
    if await get_active_battle_for_character(db, leader_id):
        raise HTTPException(409, "Персонаж уже в бою")
    await _ensure_not_activity_locked(db, leader_id)

    guard_ids = list(body.guard_character_ids)
    await _ensure_caravan_guards(db, guard_ids, loc)

    if body.group:
        attackers = await _free_squadmates(db, leader_id, loc)
    else:
        attackers = [leader_id]
    # FEAT-212: defence in depth for the "rat" — an escort is never on the raiders' team
    # (a squadmate escort is already skipped by its activity lock).
    escort_set = set(escort_requested)
    attackers = [cid for cid in attackers if cid not in escort_set]

    escort_ids = []
    guard_set = set(guard_ids)
    for cid in escort_requested:
        if cid in guard_set:
            continue
        if await _escort_available(db, cid, loc):
            escort_ids.append(cid)

    # FEAT-239: the leader never fights an escort of the own account (refused before the gate is consumed);
    # auto-pulled squadmates sharing an account with an escort are skipped silently.
    if await account_links.same_account_character_ids(db, leader_id, escort_ids):
        raise HTTPException(409, account_links.FIGHT_MESSAGE)
    attackers = [cid for cid in attackers if cid == leader_id] + await account_links.drop_conflicting(
        db, [cid for cid in attackers if cid != leader_id], escort_ids)

    # GATE (FEAT-145 / FEAT-211): the leader's post must have named this caravan.
    if not await _consume_action_gate(leader_id, loc, CARAVAN_GATE_TYPE, body.caravan_id):
        raise HTTPException(403, CARAVAN_GATE_REQUIRED)

    defenders = guard_ids + escort_ids
    player_ids = attackers + defenders
    teams = [CARAVAN_RAIDER_TEAM] * len(attackers) + [CARAVAN_GUARD_TEAM] * len(defenders)
    # FEAT-212: the escort flag is passed only when set (older call shapes stay unchanged).
    escort_tag = {"autobattle_forbidden_character_ids": escort_ids} if escort_ids else {}
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, "pve", loc, caravan_raid_id=body.caravan_raid_id, **escort_tag,
    )
    return CaravanRaidBattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
        attacker_character_ids=attackers,
        escort_character_ids=escort_ids,
    )


# ---------------------------------------------------------------------------
# FEAT-216: customs / patrol fight on a contraband caravan. Same tag (`caravan_raid_id`) and
# end machinery as the raid; no post gate (a legal action), the enforcer side is either a
# player officer (+ free squad) or NPC law guards.
# ---------------------------------------------------------------------------
CUSTOMS_ENFORCER_TEAM = 0
CUSTOMS_CARAVAN_TEAM = 1
CUSTOMS_MODE_REQUIRED = "Нужен либо таможенник, либо стража"
CUSTOMS_ENFORCERS_UNAVAILABLE = "Стража недоступна"
CUSTOMS_NO_DEFENDERS = "Защитников каравана нет"


@router.post(
    "/internal/customs-fight",
    response_model=CaravanRaidBattleCreated,
    status_code=201,
    dependencies=[Depends(verify_internal_token)],
)
async def internal_create_customs_fight(
    body: CustomsFightCreate,
    db: AsyncSession = Depends(get_db),
):
    """FEAT-216 section 3.7 (B1): a customs (officer) or patrol (NPC guards) fight on a
    contraband caravan (character-service only).

    Exactly one mode (else 400): `leader_character_id` — the officer, checked like the raid
    leader (at the location, not in battle, not activity-locked), team 0 = him or his free
    co-located squad (`group`), escorts filtered out; OR `enforcer_npc_ids` — NPC guards on
    team 0 (`_ensure_caravan_guards`; NPCs are driven by autobattle like any PvE NPC, the
    engine and the autobattle strategy are team-agnostic). Team 1 = caravan mobs
    (`_ensure_caravan_guards`, may be empty) + escorts that pass `_escort_available` (others
    silently skipped). No action-gate consumption. No defenders placed (NPC mode: no escort
    placed) -> 409 «Защитников каравана нет» (character-service then confiscates without a
    fight). The battle is `pve`, tagged `caravan_raid_id` (end notify / `/result` / join ban
    reused), placed escorts flagged `autobattle_forbidden`."""
    enforcer_npcs = list(body.enforcer_npc_ids or [])
    has_leader = body.leader_character_id is not None
    if has_leader == bool(enforcer_npcs):
        raise HTTPException(400, CUSTOMS_MODE_REQUIRED)
    escort_requested = list(dict.fromkeys(body.escort_character_ids or []))  # dedupe, keep order
    guard_ids = list(body.guard_character_ids or [])
    if len(guard_ids) + len(escort_requested) > settings.BATTLE_MAX_TEAM_SIZE:
        raise HTTPException(
            400,
            f"В одной команде не может быть больше {settings.BATTLE_MAX_TEAM_SIZE} участников",
        )
    if set(enforcer_npcs) & set(guard_ids):
        raise HTTPException(400, CUSTOMS_ENFORCERS_UNAVAILABLE)
    loc = body.location_id

    if has_leader:
        leader_id = body.leader_character_id
        if leader_id in escort_requested:
            # Neutral on purpose (the escort lock text): never reveal the caravan's escorts.
            raise HTTPException(409, activity_lock.lock_message(
                {"locked": True, "reason": activity_lock.REASON_CARAVAN_ESCORT}))
        leader_row = (await db.execute(
            text("SELECT current_location_id FROM characters WHERE id = :cid"),
            {"cid": leader_id},
        )).fetchone()
        if not leader_row:
            raise HTTPException(404, "Персонаж не найден")
        if leader_row[0] is None or leader_row[0] != loc:
            raise HTTPException(400, CARAVAN_NOT_HERE)
        if await get_active_battle_for_character(db, leader_id):
            raise HTTPException(409, "Персонаж уже в бою")
        await _ensure_not_activity_locked(db, leader_id)
    else:
        await _ensure_caravan_guards(db, enforcer_npcs, loc, message=CUSTOMS_ENFORCERS_UNAVAILABLE)

    if guard_ids:
        await _ensure_caravan_guards(db, guard_ids, loc)

    if has_leader:
        if body.group:
            attackers = await _free_squadmates(db, leader_id, loc)
        else:
            attackers = [leader_id]
        # Defence in depth (FEAT-212 "rat"): an escort is never on the enforcers' team.
        escort_set = set(escort_requested)
        attackers = [cid for cid in attackers if cid not in escort_set]
    else:
        attackers = enforcer_npcs

    escort_ids = []
    guard_set = set(guard_ids)
    attacker_set = set(attackers)
    for cid in escort_requested:
        if cid in guard_set or cid in attacker_set:
            continue
        if await _escort_available(db, cid, loc):
            escort_ids.append(cid)

    if has_leader:
        # FEAT-239: the officer never fights an escort of the own account; squadmates sharing an account
        # with an escort are skipped silently.
        if await account_links.same_account_character_ids(db, leader_id, escort_ids):
            raise HTTPException(409, account_links.FIGHT_MESSAGE)
        attackers = [cid for cid in attackers if cid == leader_id] + await account_links.drop_conflicting(
            db, [cid for cid in attackers if cid != leader_id], escort_ids)

    if not has_leader and not escort_ids:
        raise HTTPException(409, CUSTOMS_NO_DEFENDERS)
    defenders = guard_ids + escort_ids
    if not defenders:
        raise HTTPException(409, CUSTOMS_NO_DEFENDERS)
    if len(attackers) > settings.BATTLE_MAX_TEAM_SIZE or len(defenders) > settings.BATTLE_MAX_TEAM_SIZE:
        raise HTTPException(
            400,
            f"В одной команде не может быть больше {settings.BATTLE_MAX_TEAM_SIZE} участников",
        )

    player_ids = attackers + defenders
    teams = [CUSTOMS_ENFORCER_TEAM] * len(attackers) + [CUSTOMS_CARAVAN_TEAM] * len(defenders)
    escort_tag = {"autobattle_forbidden_character_ids": escort_ids} if escort_ids else {}
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, "pve", loc, caravan_raid_id=body.caravan_raid_id, **escort_tag,
    )
    return CaravanRaidBattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
        attacker_character_ids=attackers,
        escort_character_ids=escort_ids,
    )


async def _get_caravan_raid_id(db, battle_id: int):
    row = (await db.execute(
        text("SELECT caravan_raid_id FROM battles WHERE id = :bid"),
        {"bid": battle_id},
    )).fetchone()
    value = row[0] if row else None
    return value if isinstance(value, int) else None


async def _post_caravan_callback(payload: dict) -> None:
    """Fire-and-forget POST to character-service with 3 retries. A miss is not fatal: the
    caravan pass polls GET /battles/internal/{id}/result for `fighting` raids."""
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/caravans/raid-result"
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=_internal_token_headers())
            if resp.status_code < 500:
                if resp.status_code >= 400:
                    logger.warning(
                        "Caravan callback for battle %s answered %s: %s",
                        payload.get("battle_id"), resp.status_code, resp.text[:200],
                    )
                return
        except httpx.RequestError as e:
            logger.warning("Caravan callback for battle %s failed: %s", payload.get("battle_id"), e)
        await asyncio.sleep(1 + attempt * 2)
    logger.error("Caravan callback for battle %s gave up after retries", payload.get("battle_id"))


def _fallen_from_state(state) -> list:
    """FEAT-212: character ids of participants who fell (hp <= 0) or dropped out (24 h
    timeout), from a Redis battle state. Empty for a missing state."""
    if not state:
        return []
    fallen = set()
    for pdata in (state.get("participants") or {}).values():
        hp = pdata.get("hp")
        if pdata.get("dropped_out") or (isinstance(hp, (int, float)) and hp <= 0):
            cid = pdata.get("character_id")
            if isinstance(cid, int):
                fallen.add(cid)
    return sorted(fallen)


async def _notify_caravan_battle_end(db, battle_id: int, winner_team, aborted: bool = False,
                                     state=None) -> None:
    """FEAT-211: if this is a caravan raid battle, report the outcome to character-service.
    No-op for every battle without the `caravan_raid_id` tag.
    FEAT-212: + `fallen_character_ids` from the final state (`[]` when no state is passed —
    force-finish)."""
    try:
        raid_id = await _get_caravan_raid_id(db, battle_id)
    except Exception as e:  # never break the battle ending over the callback
        logger.error("Caravan callback lookup failed for battle %s: %s", battle_id, e)
        return
    if raid_id is None:
        return
    payload = {
        "battle_id": battle_id,
        "caravan_raid_id": raid_id,
        "winner_team": winner_team,
        "aborted": aborted,
        "fallen_character_ids": _fallen_from_state(state),
    }
    asyncio.create_task(_post_caravan_callback(payload))


# ---------------------------------------------------------------------------
# FEAT-214: sea raid battles. character-service rolls the attack on a ship deck, spawns the
# hidden monsters there and asks battle-service for the fight; the end is reported back.
# ---------------------------------------------------------------------------
SEA_CREW_TEAM = 0
SEA_MONSTER_TEAM = 1
SEA_MOBS_UNAVAILABLE = "Морские монстры недоступны"
SEA_NO_FIGHTERS = "Некому защищать палубу"
SEA_JOIN_TEAM = "Против морских монстров можно встать только на сторону экипажа"


async def _sea_fighter_available(db, character_id: int, location_id: int) -> bool:
    """FEAT-214: may this deck player be pulled into the sea raid?

    A player (`is_npc = 0`) standing on the deck, not in an active battle, not
    activity-locked (unconscious, jail, reading, asleep, ...) and with `current_health > 0`.
    FEAT-215: a caravan escort sailing with its cargo fights the monsters like everyone on
    deck — the caravan-escort lock is the ONLY lock exemption (as in `_escort_available`)."""
    row = (await db.execute(
        text("SELECT is_npc, current_location_id FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )).fetchone()
    if not row or row[0] not in (0, False):
        return False
    if row[1] is None or row[1] != location_id:
        return False
    if await get_active_battle_for_character(db, character_id):
        return False
    lock = await activity_lock.get_activity_lock(db, character_id)
    if lock["reason"] not in (None, activity_lock.REASON_CARAVAN_ESCORT):
        return False
    hp_row = (await db.execute(
        text("SELECT current_health FROM character_attributes WHERE character_id = :cid"),
        {"cid": character_id},
    )).fetchone()
    if not hp_row or hp_row[0] is None or hp_row[0] <= 0:
        return False
    return True


@router.post(
    "/internal/sea-raid",
    response_model=SeaRaidBattleCreated,
    status_code=201,
    dependencies=[Depends(verify_internal_token)],
)
async def internal_create_sea_raid_battle(
    body: SeaRaidBattleCreate,
    db: AsyncSession = Depends(get_db),
):
    """FEAT-214 section 3.8: a forced deck fight against sea monsters (character-service only).

    Server-initiated: no post gate, no ownership. Team 0 = the deck players, each silently
    skipped unless `_sea_fighter_available` (none left -> 409); team 1 = the monsters (NPCs
    spawned by character-service on the deck, checked like caravan guards -> 409). The battle
    is `pve`, tagged with `sea_raid_id`, so its end is reported to character-service
    (`_notify_sea_battle_end`). Rewards / loss = the ordinary PvE end."""
    loc = body.location_id
    mob_ids = list(body.mob_character_ids)
    await _ensure_caravan_guards(db, mob_ids, loc, message=SEA_MOBS_UNAVAILABLE)

    mob_set = set(mob_ids)
    placed = []
    for cid in dict.fromkeys(body.player_character_ids):  # dedupe, keep order
        if cid in mob_set:
            continue
        if await _sea_fighter_available(db, cid, loc):
            placed.append(cid)
    if not placed:
        raise HTTPException(409, SEA_NO_FIGHTERS)

    player_ids = placed + mob_ids
    teams = [SEA_CREW_TEAM] * len(placed) + [SEA_MONSTER_TEAM] * len(mob_ids)
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, "pve", loc, sea_raid_id=body.sea_raid_id,
    )
    return SeaRaidBattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
        player_character_ids=placed,
    )


async def _get_sea_raid_id(db, battle_id: int):
    row = (await db.execute(
        text("SELECT sea_raid_id FROM battles WHERE id = :bid"),
        {"bid": battle_id},
    )).fetchone()
    value = row[0] if row else None
    return value if isinstance(value, int) else None


async def _post_sea_callback(payload: dict) -> None:
    """Fire-and-forget POST to character-service with 3 retries. A miss is not fatal: the
    sea pass polls GET /battles/internal/{id}/result for `fighting` raids."""
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/sea/raid-result"
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=_internal_token_headers())
            if resp.status_code < 500:
                if resp.status_code >= 400:
                    logger.warning(
                        "Sea raid callback for battle %s answered %s: %s",
                        payload.get("battle_id"), resp.status_code, resp.text[:200],
                    )
                return
        except httpx.RequestError as e:
            logger.warning("Sea raid callback for battle %s failed: %s", payload.get("battle_id"), e)
        await asyncio.sleep(1 + attempt * 2)
    logger.error("Sea raid callback for battle %s gave up after retries", payload.get("battle_id"))


async def _notify_sea_battle_end(db, battle_id: int, winner_team, aborted: bool = False) -> None:
    """FEAT-214: if this is a sea raid battle, report the outcome to character-service.
    No-op for every battle without the `sea_raid_id` tag."""
    try:
        raid_id = await _get_sea_raid_id(db, battle_id)
    except Exception as e:  # never break the battle ending over the callback
        logger.error("Sea raid callback lookup failed for battle %s: %s", battle_id, e)
        return
    if raid_id is None:
        return
    payload = {
        "battle_id": battle_id,
        "sea_raid_id": raid_id,
        "winner_team": winner_team,
        "aborted": aborted,
    }
    asyncio.create_task(_post_sea_callback(payload))


# ---------------------------------------------------------------------------
# FEAT-217: boarding battles. A player pirate ship boards another ship; character-service
# splits both decks into battle groups and asks battle-service for one fight per group.
# Nobody is moved: the boarding party stays on the pirate deck, the defenders on the victim
# deck (= the battle's location). Participant access (state / actions / WS) is by ownership,
# so a participant need not stand at the battle's location.
# ---------------------------------------------------------------------------
BOARDING_ATTACKER_TEAM = 0
BOARDING_DEFENDER_TEAM = 1
BOARDING_GUARDS_UNAVAILABLE = "Охрана корабля недоступна"
BOARDING_NO_ATTACKERS = "Абордажной команде некому идти в бой"
BOARDING_NO_DEFENDERS = "Палубу некому защищать"
BOARDING_JOIN_FORBIDDEN = "К абордажному бою нельзя присоединиться"


@router.post(
    "/internal/sea-boarding",
    response_model=SeaBoardingBattleCreated,
    status_code=201,
    dependencies=[Depends(verify_internal_token)],
)
async def internal_create_sea_boarding_battle(
    body: SeaBoardingBattleCreate,
    db: AsyncSession = Depends(get_db),
):
    """FEAT-217 section 3.8 (B1): one battle group of a boarding (character-service only).

    Server-initiated: no post gate, no ownership. Defenders + guards > 5 -> 400. Guards = NPC
    mobs spawned on the victim deck (`_ensure_caravan_guards` -> 409). Team 0 = attackers, each
    silently skipped unless `_sea_fighter_available` on `attacker_location_id` (none -> 409);
    team 1 = defenders skipped unless `_sea_fighter_available` on `location_id`, + the guards
    (no defender and no guard -> 409, character-service treats it as a free win). The battle is
    `pve` at `location_id` (victim deck), tagged `sea_boarding_id`; its end is reported to
    character-service (`_notify_sea_boarding_end`). Rewards / loss = the ordinary PvE end."""
    guard_ids = list(body.guard_mob_ids or [])
    defender_requested = list(dict.fromkeys(body.defender_character_ids or []))  # dedupe, keep order
    if len(guard_ids) + len(defender_requested) > settings.BATTLE_MAX_TEAM_SIZE:
        raise HTTPException(
            400,
            f"В одной команде не может быть больше {settings.BATTLE_MAX_TEAM_SIZE} участников",
        )
    loc = body.location_id
    if guard_ids:
        await _ensure_caravan_guards(db, guard_ids, loc, message=BOARDING_GUARDS_UNAVAILABLE)

    taken = set(guard_ids)
    attackers = []
    for cid in dict.fromkeys(body.attacker_character_ids):
        if cid in taken:
            continue
        if await _sea_fighter_available(db, cid, body.attacker_location_id):
            attackers.append(cid)
            taken.add(cid)
    if not attackers:
        raise HTTPException(409, BOARDING_NO_ATTACKERS)

    defenders = []
    for cid in defender_requested:
        if cid in taken:
            continue
        if await _sea_fighter_available(db, cid, loc):
            defenders.append(cid)
            taken.add(cid)
    if not defenders and not guard_ids:
        raise HTTPException(409, BOARDING_NO_DEFENDERS)
    # FEAT-239: attackers sharing an account with a defender are skipped silently (the victim ship's owner
    # check is in character-service); none left -> the usual «no attackers».
    attackers = await account_links.drop_conflicting(db, attackers, defenders)
    if not attackers:
        raise HTTPException(409, BOARDING_NO_ATTACKERS)

    player_ids = attackers + defenders + guard_ids
    teams = ([BOARDING_ATTACKER_TEAM] * len(attackers)
             + [BOARDING_DEFENDER_TEAM] * (len(defenders) + len(guard_ids)))
    battle_obj, participant_objs, first_actor_pid, deadline = await _assemble_battle(
        db, player_ids, teams, "pve", loc, sea_boarding_id=body.sea_boarding_group_id,
    )
    return SeaBoardingBattleCreated(
        battle_id=battle_obj.id,
        participants=[p.id for p in participant_objs],
        next_actor=first_actor_pid,
        deadline_at=deadline,
        attacker_character_ids=attackers,
        defender_character_ids=defenders,
    )


async def _get_sea_boarding_id(db, battle_id: int):
    row = (await db.execute(
        text("SELECT sea_boarding_id FROM battles WHERE id = :bid"),
        {"bid": battle_id},
    )).fetchone()
    value = row[0] if row else None
    return value if isinstance(value, int) else None


async def _post_sea_boarding_callback(payload: dict) -> None:
    """Fire-and-forget POST to character-service with 3 retries. A miss is not fatal: the
    sea pass polls GET /battles/internal/{id}/result for `fighting` boarding groups."""
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/sea/boarding-result"
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=_internal_token_headers())
            if resp.status_code < 500:
                if resp.status_code >= 400:
                    logger.warning(
                        "Boarding callback for battle %s answered %s: %s",
                        payload.get("battle_id"), resp.status_code, resp.text[:200],
                    )
                return
        except httpx.RequestError as e:
            logger.warning("Boarding callback for battle %s failed: %s", payload.get("battle_id"), e)
        await asyncio.sleep(1 + attempt * 2)
    logger.error("Boarding callback for battle %s gave up after retries", payload.get("battle_id"))


async def _notify_sea_boarding_end(db, battle_id: int, winner_team, aborted: bool = False) -> None:
    """FEAT-217: if this is a boarding battle, report the outcome to character-service (I1).
    No-op for every battle without the `sea_boarding_id` tag."""
    try:
        group_id = await _get_sea_boarding_id(db, battle_id)
    except Exception as e:  # never break the battle ending over the callback
        logger.error("Boarding callback lookup failed for battle %s: %s", battle_id, e)
        return
    if group_id is None:
        return
    payload = {
        "battle_id": battle_id,
        "sea_boarding_group_id": group_id,
        "winner_team": winner_team,
        "aborted": aborted,
    }
    asyncio.create_task(_post_sea_boarding_callback(payload))


async def _post_faction_callback(payload: dict) -> None:
    """FEAT-207: fire-and-forget POST of a finished battle to character-service (kill points), 3 retries. A miss
    only loses the points of that battle (the endpoint is idempotent per battle, so retries are safe)."""
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/factions/battle-result"
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=_internal_token_headers())
            if resp.status_code < 500:
                if resp.status_code >= 400:
                    logger.warning(
                        "Faction callback for battle %s answered %s: %s",
                        payload.get("battle_id"), resp.status_code, resp.text[:200],
                    )
                return
        except httpx.RequestError as e:
            logger.warning("Faction callback for battle %s failed: %s", payload.get("battle_id"), e)
        await asyncio.sleep(1 + attempt * 2)
    logger.error("Faction callback for battle %s gave up after retries", payload.get("battle_id"))


async def _faction_battle_payload(db, battle_id: int, battle_state: dict, winner_team) -> dict:
    """{battle_id, battle_type, winner_team, participants: [{character_id, team, alive, mob_template_id}]}."""
    row = (await db.execute(text("SELECT battle_type FROM battles WHERE id = :bid"), {"bid": battle_id})).fetchone()
    battle_type = row[0] if row else "pve"
    battle_type = getattr(battle_type, "value", battle_type)
    parts = []
    for pdata in (battle_state.get("participants") or {}).values():
        parts.append({"character_id": int(pdata["character_id"]), "team": int(pdata["team"]),
                      "alive": (pdata.get("hp") or 0) > 0, "mob_template_id": None})
    losers = sorted({p["character_id"] for p in parts if p["team"] != winner_team})
    if losers:
        placeholders = ", ".join(f":c{i}" for i in range(len(losers)))
        rows = (await db.execute(
            text(f"SELECT character_id, mob_template_id FROM active_mobs WHERE character_id IN ({placeholders})"),
            {f"c{i}": cid for i, cid in enumerate(losers)},
        )).fetchall()
        templates = {int(r[0]): int(r[1]) for r in rows if r[1] is not None}
        for p in parts:
            if p["team"] != winner_team:
                p["mob_template_id"] = templates.get(p["character_id"])
    return {"battle_id": int(battle_id), "battle_type": str(battle_type), "winner_team": int(winner_team),
            "participants": parts[:50]}


async def _notify_faction_battle_end(db, battle_id: int, battle_state: dict, winner_team) -> None:
    """FEAT-207: report every finished battle with a winner; never breaks the battle ending."""
    try:
        payload = await _faction_battle_payload(db, battle_id, battle_state, winner_team)
    except Exception as e:
        logger.error("Faction callback payload of battle %s failed: %s", battle_id, e)
        return
    asyncio.create_task(_post_faction_callback(payload))


async def _get_dungeon_session_id(db, battle_id: int):
    row = (await db.execute(
        text("SELECT dungeon_session_id FROM battles WHERE id = :bid"),
        {"bid": battle_id},
    )).fetchone()
    value = row[0] if row else None
    return value if isinstance(value, int) else None


async def _post_dungeon_callback(payload: dict) -> None:
    """Fire-and-forget POST to dungeon-service. A miss is not fatal: the
    dungeon page also polls GET /battles/internal/{id}/state and the battle row."""
    url = f"{settings.DUNGEON_SERVICE_URL}/dungeons/internal/battle-callback"
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=_internal_token_headers())
            if resp.status_code < 500:
                if resp.status_code >= 400:
                    logger.warning(
                        "Dungeon callback for battle %s answered %s: %s",
                        payload.get("battle_id"), resp.status_code, resp.text[:200],
                    )
                return
        except httpx.RequestError as e:
            logger.warning("Dungeon callback for battle %s failed: %s", payload.get("battle_id"), e)
        await asyncio.sleep(1 + attempt * 2)
    logger.error("Dungeon callback for battle %s gave up after retries", payload.get("battle_id"))


async def _notify_dungeon_battle_end(
    db, battle_id: int, winner_team, battle_state, aborted: bool = False,
) -> None:
    """FEAT-175: if this battle belongs to a dungeon run, report the outcome."""
    try:
        session_id = await _get_dungeon_session_id(db, battle_id)
    except Exception as e:  # never break the battle ending over the callback
        logger.error("Dungeon callback lookup failed for battle %s: %s", battle_id, e)
        return
    if session_id is None:
        return
    defeated = []
    for pdata in ((battle_state or {}).get("participants") or {}).values():
        if (pdata.get("hp") or 0) <= 0 and pdata.get("character_id") is not None:
            defeated.append(pdata["character_id"])
    payload = {
        "battle_id": battle_id,
        "session_id": session_id,
        "winner_team": winner_team,
        "defeated_characters": defeated,
        "aborted": aborted,
    }
    asyncio.create_task(_post_dungeon_callback(payload))


async def _fallen_for_result(db, battle_id: int, winner_team) -> list:
    """FEAT-212 (B2): fallen participants of a caravan raid for the polling fallback.
    Redis state when present; else `dropped_out_at` rows plus the whole losing team."""
    try:
        state = await load_state(battle_id)
    except Exception as e:
        logger.warning("Fallen lookup: state of battle %s unreadable: %s", battle_id, e)
        state = None
    if state:
        return _fallen_from_state(state)
    rows = (await db.execute(
        text("SELECT character_id, team, dropped_out_at FROM battle_participants WHERE battle_id = :bid"),
        {"bid": battle_id},
    )).fetchall()
    fallen = set()
    for row in rows:
        character_id = row[0]
        team = row[1] if len(row) > 1 else None
        dropped_out_at = row[2] if len(row) > 2 else None
        if dropped_out_at is not None or (winner_team is not None and team != winner_team):
            fallen.add(character_id)
    return sorted(fallen)


@router.get("/internal/{battle_id}/result", dependencies=[Depends(verify_internal_token)])
async def internal_battle_result(battle_id: int, db: AsyncSession = Depends(get_db)):
    """FEAT-175: durable outcome for dungeon-service's polling fallback once the
    Redis state has expired. `winner_team` comes from battle_history (written
    at the normal end); a force-finished battle has none."""
    battle = await get_battle(db, battle_id)
    if not battle:
        raise HTTPException(404, "Бой не найден")
    status = battle.status.value if hasattr(battle.status, "value") else str(battle.status)
    winner_team = None
    has_history = False
    if status in ("finished", "forfeit"):
        rows = (await db.execute(
            text(
                "SELECT bp.team, bh.result FROM battle_participants bp "
                "JOIN battle_history bh ON bh.battle_id = bp.battle_id "
                "AND bh.character_id = bp.character_id "
                "WHERE bp.battle_id = :bid"
            ),
            {"bid": battle_id},
        )).fetchall()
        for team, result in rows:
            has_history = True
            result_val = result.value if hasattr(result, "value") else result
            if result_val == "victory":
                winner_team = team
    law_encounter_id = getattr(battle, "law_encounter_id", None)
    law_encounter_id = law_encounter_id if isinstance(law_encounter_id, int) else None
    caravan_raid_id = getattr(battle, "caravan_raid_id", None)
    caravan_raid_id = caravan_raid_id if isinstance(caravan_raid_id, int) else None
    fallen_character_ids = (
        await _fallen_for_result(db, battle_id, winner_team) if caravan_raid_id is not None else []
    )
    sea_raid_id = getattr(battle, "sea_raid_id", None)
    sea_raid_id = sea_raid_id if isinstance(sea_raid_id, int) else None
    sea_boarding_id = getattr(battle, "sea_boarding_id", None)
    sea_boarding_id = sea_boarding_id if isinstance(sea_boarding_id, int) else None
    return {
        "battle_id": battle_id,
        "status": status,
        "dungeon_session_id": battle.dungeon_session_id,
        "law_encounter_id": law_encounter_id,  # FEAT-198 (additive)
        "caravan_raid_id": caravan_raid_id,  # FEAT-211 (additive)
        "sea_raid_id": sea_raid_id,  # FEAT-214 (additive)
        "sea_boarding_id": sea_boarding_id,  # FEAT-217 (additive)
        "winner_team": winner_team,
        "fallen_character_ids": fallen_character_ids,  # FEAT-212 (additive, caravan raids only)
        # Finished without history = force-finished (admin / abandonment).
        "aborted": status in ("finished", "forfeit") and not has_history,
    }


@router.get("/internal/{battle_id}/state", dependencies=[Depends(verify_internal_token)])
async def get_state_internal(battle_id: int):
    """Internal endpoint for autobattle-service and dungeon-service —
    requires `X-Internal-Token`, not a JWT."""
    state = await load_state(battle_id)
    if not state:
        raise HTTPException(404, "State not found")

    rds = await get_redis_client()
    snapshot = await get_cached_snapshot(rds, battle_id)
    if snapshot is None:
        snap_doc = await load_snapshot(battle_id)
        if snap_doc:
            snapshot = snap_doc["participants"]
            await cache_snapshot(rds, battle_id, snapshot)

    runtime = {
        "turn_number": state["turn_number"],
        "deadline_at": state["deadline_at"],
        "current_actor": state["next_actor"],
        "next_actor": next_pid_after(state["next_actor"], state["turn_order"], state["participants"]),
        "first_actor": state["first_actor"],
        "turn_order": state["turn_order"],
        "first_cycle": state.get("first_cycle", False),
        "total_turns": state["total_turns"],
        "last_turn": state["last_turn"],
        "participants": {
            pid: {
                "hp": state["participants"][pid]["hp"],
                "mana": state["participants"][pid]["mana"],
                "energy": state["participants"][pid]["energy"],
                "stamina": state["participants"][pid]["stamina"],
                "cooldowns": state["participants"][pid]["cooldowns"],
                "fast_slots": state["participants"][pid].get("fast_slots", []),
                "team": state["participants"][pid]["team"],
                "character_id": state["participants"][pid]["character_id"],
                "max_hp": state["participants"][pid].get("max_hp", 0),
                # FEAT-190 E20: total passive shield (0 for old states).
                "shield": passives.shield_total(state["participants"][pid]),
                "max_mana": state["participants"][pid].get("max_mana", 0),
                "max_energy": state["participants"][pid].get("max_energy", 0),
                "max_stamina": state["participants"][pid].get("max_stamina", 0),
                # FEAT-163 3.8: additive, defaults to False for pre-deploy states.
                "dropped_out": bool(state["participants"][pid].get("dropped_out", False)),
                # FEAT-212: caravan escort — autobattle is refused (additive, False by default).
                "autobattle_forbidden": bool(state["participants"][pid].get("autobattle_forbidden", False)),
                # FEAT-168: нанесённый на оружие яд (или None). Клиент по нему
                # показывает баннер и блокирует второй яд. В боях, начатых до
                # деплоя, ключа нет — отдаём None.
                "weapon_coating": state["participants"][pid].get("weapon_coating"),
            }
            for pid in state["participants"]
        },
        "active_effects": state["active_effects"],
        "rewards": state.get("rewards"),
    }

    return {"snapshot": snapshot, "runtime": runtime}


@router.post(
    "/internal/{battle_id}/action",
    response_model=ActionResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def make_action_internal(
    battle_id: int,
    request: ActionRequest,
    db_session: AsyncSession = Depends(get_db),
):
    """Internal endpoint for autobattle-service — requires `X-Internal-Token`.
    Keeps `skip_ownership=True` by design: that is exactly why the route must
    never be reachable without the shared token."""
    return await _make_action_core(battle_id, request, db_session, skip_ownership=True)


# battle_service/main.py
@router.get("/{battle_id}/state")
async def get_state(
    battle_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    state = await load_state(battle_id)
    if not state:
        raise HTTPException(404, "State not found")

    # Ownership: verify the user has a character participating in this battle
    participant_character_ids = [
        state["participants"][pid]["character_id"]
        for pid in state["participants"]
    ]
    user_is_participant = False
    for cid in participant_character_ids:
        result = await db.execute(
            text("SELECT user_id FROM characters WHERE id = :cid"),
            {"cid": cid},
        )
        row = result.fetchone()
        if row and row[0] == current_user.id:
            user_is_participant = True
            break
    if not user_is_participant:
        raise HTTPException(
            status_code=403,
            detail="Вы не участвуете в этом бою",
        )

    # snapshot кладём в ответ (берём из Redis, а если нет — из Mongo)
    rds = await get_redis_client()
    snapshot = await get_cached_snapshot(rds, battle_id)
    if snapshot is None:
        snap_doc = await load_snapshot(battle_id)
        if snap_doc:
            snapshot = snap_doc["participants"]
            await cache_snapshot(rds, battle_id, snapshot)

    # Load battle record for pause status
    battle_record = await get_battle(db, battle_id)
    is_paused = battle_record.is_paused if battle_record else False
    # FEAT-163: reason comes from battles.pause_reason (already loaded, no extra
    # query); the fallback covers rows paused before the column existed.
    paused_reason = (
        (battle_record.pause_reason if battle_record else None)
        or JOIN_REQUEST_PAUSE_REASON
    ) if is_paused else None

    runtime = {
               "turn_number": state["turn_number"],
               "deadline_at": state["deadline_at"],
               "current_actor": state["next_actor"],
               "next_actor": next_pid_after(state["next_actor"], state["turn_order"], state["participants"]),
               "first_actor": state["first_actor"],
               "turn_order": state["turn_order"],
        "first_cycle": state.get("first_cycle", False),
               "total_turns": state["total_turns"],
               "last_turn": state["last_turn"],
               "participants": {
                      pid: {
                            "hp": state["participants"][pid]["hp"],
                            "mana": state["participants"][pid]["mana"],
                            "energy": state["participants"][pid]["energy"],
                            "stamina": state["participants"][pid]["stamina"],
                            "cooldowns": state["participants"][pid]["cooldowns"],
                            "fast_slots": state["participants"][pid].get("fast_slots", []),
                            "team": state["participants"][pid]["team"],
                            "character_id": state["participants"][pid]["character_id"],
                            # FEAT-163 3.8: additive, defaults to False.
                            "dropped_out": bool(
                                state["participants"][pid].get("dropped_out", False)
                            ),
                            # FEAT-212: caravan escort — hide the autobattle toggle.
                            "autobattle_forbidden": bool(
                                state["participants"][pid].get("autobattle_forbidden", False)
                            ),
                            # FEAT-168: яд на оружии (или None).
                            "weapon_coating": state["participants"][pid].get("weapon_coating"),
                            # FEAT-190 E20: total passive shield (0 for old states).
                            "shield": passives.shield_total(state["participants"][pid]),
                        }
                            for pid in state["participants"]
                    },
                "active_effects": state["active_effects"],
                "is_paused": is_paused,
                "paused_reason": paused_reason,
                "rewards": state.get("rewards"),
                }

    return {"snapshot": snapshot, "runtime": runtime}


@router.get("/{battle_id}/spectate", response_model=SpectateStateResponse)
async def spectate_battle(
    battle_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """
    Spectate endpoint — returns battle state for observers at the same location.
    No participant ownership required, but user must have a character at the battle's location.
    """
    # 1. Load battle from MySQL
    battle_record = await get_battle(db, battle_id)
    if not battle_record:
        raise HTTPException(status_code=404, detail="Бой не найден")
    if battle_record.status not in (BattleStatus.pending, BattleStatus.in_progress):
        raise HTTPException(status_code=404, detail="Бой не активен")

    if not battle_record.location_id:
        raise HTTPException(status_code=404, detail="Бой не привязан к локации")

    # 2. Get user's characters and check if any is at the same location
    result = await db.execute(
        text("SELECT id, current_location_id FROM characters WHERE user_id = :uid"),
        {"uid": current_user.id},
    )
    user_characters = result.fetchall()
    user_at_location = any(
        row[1] == battle_record.location_id for row in user_characters
    )
    if not user_at_location:
        raise HTTPException(
            status_code=403,
            detail="Вы должны быть на той же локации для наблюдения",
        )

    # 3. Load state from Redis
    state = await load_state(battle_id)
    if not state:
        raise HTTPException(status_code=404, detail="Состояние боя не найдено")

    # 4. Load snapshot (Redis cache → MongoDB fallback)
    rds = await get_redis_client()
    snapshot = await get_cached_snapshot(rds, battle_id)
    if snapshot is None:
        snap_doc = await load_snapshot(battle_id)
        if snap_doc:
            snapshot = snap_doc["participants"]
            await cache_snapshot(rds, battle_id, snapshot)

    # 5. Build runtime with pause info
    is_paused = battle_record.is_paused
    # FEAT-163: dynamic reason, see get_state_internal above.
    paused_reason = (
        battle_record.pause_reason or JOIN_REQUEST_PAUSE_REASON
    ) if is_paused else None

    runtime = {
        "turn_number": state["turn_number"],
        "deadline_at": state["deadline_at"],
        "current_actor": state["next_actor"],
        "next_actor": next_pid_after(state["next_actor"], state["turn_order"], state["participants"]),
        "first_actor": state["first_actor"],
        "turn_order": state["turn_order"],
        "first_cycle": state.get("first_cycle", False),
        "total_turns": state["total_turns"],
        "last_turn": state["last_turn"],
        "participants": {
            pid: {
                "hp": state["participants"][pid]["hp"],
                "mana": state["participants"][pid]["mana"],
                "energy": state["participants"][pid]["energy"],
                "stamina": state["participants"][pid]["stamina"],
                "cooldowns": state["participants"][pid]["cooldowns"],
                "fast_slots": state["participants"][pid].get("fast_slots", []),
                "team": state["participants"][pid]["team"],
                "character_id": state["participants"][pid]["character_id"],
                "max_hp": state["participants"][pid].get("max_hp", 0),
                # FEAT-190 E20: total passive shield (0 for old states).
                "shield": passives.shield_total(state["participants"][pid]),
                "max_mana": state["participants"][pid].get("max_mana", 0),
                "max_energy": state["participants"][pid].get("max_energy", 0),
                "max_stamina": state["participants"][pid].get("max_stamina", 0),
                # FEAT-163 3.8: additive, defaults to False for pre-deploy states.
                "dropped_out": bool(state["participants"][pid].get("dropped_out", False)),
                # FEAT-212: caravan escort — autobattle is refused (additive, False by default).
                "autobattle_forbidden": bool(state["participants"][pid].get("autobattle_forbidden", False)),
                # FEAT-168: нанесённый на оружие яд (или None). Клиент по нему
                # показывает баннер и блокирует второй яд. В боях, начатых до
                # деплоя, ключа нет — отдаём None.
                "weapon_coating": state["participants"][pid].get("weapon_coating"),
            }
            for pid in state["participants"]
        },
        "active_effects": state["active_effects"],
        "is_paused": is_paused,
        "paused_reason": paused_reason,
    }

    return {"snapshot": snapshot, "runtime": runtime}


@router.get("/{battle_id}/preview", response_model=BattlePreviewOut)
async def get_battle_preview(
    battle_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """
    Compact active-battle preview for the profile Battles tab (FEAT-151).

    JWT + participant-ownership check (same semantics as /state). Reads only
    Redis runtime state, the snapshot (name/avatar) and the `battles` MySQL
    row + shared `Locations` table — no cross-service HTTP calls.
    """
    # 1. Battle must exist and still be active
    battle_record = await get_battle(db, battle_id)
    if not battle_record:
        raise HTTPException(status_code=404, detail="Бой не найден")
    if battle_record.status not in (BattleStatus.pending, BattleStatus.in_progress):
        raise HTTPException(status_code=404, detail="Бой не найден или уже завершён")

    # 2. Runtime state must exist (finished-battle race → 404)
    state = await load_state(battle_id)
    if not state:
        raise HTTPException(status_code=404, detail="Бой не найден или уже завершён")

    # 3. Ownership: verify the user has a character participating in this battle
    #    (mirrors /state); remember the requester's team to compute is_ally.
    own_team = None
    for pdata in state["participants"].values():
        cid = pdata.get("character_id")
        if cid is None:
            continue
        result = await db.execute(
            text("SELECT user_id FROM characters WHERE id = :cid"),
            {"cid": cid},
        )
        row = result.fetchone()
        if row and row[0] == current_user.id:
            own_team = pdata["team"]
            break
    if own_team is None:
        raise HTTPException(
            status_code=403,
            detail="Вы не участвуете в этом бою",
        )

    # 4. Snapshot for name/avatar (Redis cache → MongoDB fallback)
    rds = await get_redis_client()
    snapshot = await get_cached_snapshot(rds, battle_id)
    if snapshot is None:
        snap_doc = await load_snapshot(battle_id)
        if snap_doc:
            snapshot = snap_doc["participants"]
            await cache_snapshot(rds, battle_id, snapshot)
    snap_by_pid = {str(p["participant_id"]): p for p in (snapshot or [])}

    def participant_name(pid: str) -> str:
        snap = snap_by_pid.get(pid)
        if snap and snap.get("name"):
            return snap["name"]
        return f"Участник #{pid}"

    # 5. Location name from the shared Locations table (single raw-SQL read)
    location_id = battle_record.location_id
    location_name = None
    if location_id is not None:
        result = await db.execute(
            text("SELECT name FROM Locations WHERE id = :lid"),
            {"lid": location_id},
        )
        row = result.fetchone()
        if row:
            location_name = row[0]

    current_actor = state["next_actor"]
    turn_order = [
        {
            "participant_id": str(pid),
            "name": participant_name(str(pid)),
            "is_current": pid == current_actor,
        }
        for pid in state["turn_order"]
    ]

    participants = []
    for pid, pdata in state["participants"].items():
        snap = snap_by_pid.get(pid)
        hp = pdata.get("hp", 0)
        participants.append(
            {
                "participant_id": pid,
                "character_id": pdata.get("character_id"),
                "name": participant_name(pid),
                "avatar": (snap.get("avatar") or None) if snap else None,
                "team": str(pdata["team"]),
                "is_ally": pdata["team"] == own_team,
                "is_alive": hp > 0,
                "hp": hp,
                "max_hp": pdata.get("max_hp", 0),
                # FEAT-190 E20: total passive shield (0 for old states).
                "shield": passives.shield_total(pdata),
                "mana": pdata.get("mana", 0),
                "max_mana": pdata.get("max_mana", 0),
            }
        )

    battle_type = battle_record.battle_type
    return {
        "battle_id": battle_id,
        "battle_type": battle_type.value if isinstance(battle_type, BattleType) else battle_type,
        "turn_number": state["turn_number"],
        "location_id": location_id,
        "location_name": location_name,
        "turn_order": turn_order,
        "participants": participants,
    }


# ---------------------------------------------------------------------------
# Pause / Resume helpers (used by join-request and admin approve/reject)
# ---------------------------------------------------------------------------
# FEAT-163: the pause reason used to be hardcoded at every render site. It is now
# stored in battles.pause_reason (MySQL is the source of truth, because an admin
# freeze is expected to outlive the 48h Redis state TTL) and mirrored into the
# Redis state next to the existing "paused" flag.
JOIN_REQUEST_PAUSE_REASON = "Рассматривается заявка на присоединение"
ADMIN_FREEZE_DEFAULT_REASON = "Бой заморожен администратором"
PAUSE_REASON_MAX_LENGTH = 255


async def pause_battle(
    db: AsyncSession,
    battle_id: int,
    reason: str = JOIN_REQUEST_PAUSE_REASON,
    by_admin: bool = False,
) -> None:
    """
    Pause a battle: set is_paused / pause_reason / paused_by_admin in MySQL,
    update Redis state (paused flag + pause_reason + remaining_deadline_seconds),
    remove deadline from ZSET.
    """
    # 1. MySQL: set is_paused = True
    await db.execute(
        text(
            "UPDATE battles SET is_paused = 1, pause_reason = :reason,"
            " paused_by_admin = :by_admin WHERE id = :bid"
        ),
        {"bid": battle_id, "reason": reason, "by_admin": 1 if by_admin else 0},
    )
    await db.commit()

    # 2. Redis state: set paused, store remaining deadline seconds
    state = await load_state(battle_id)
    if state:
        now = utc_now()
        # Состояние боя могло быть создано до FEAT-161 и нести смещение +03:00 —
        # parse_deadline приводит обе формы к наивному UTC.
        if state.get("paused") and state.get("remaining_deadline_seconds") is not None:
            # Already paused (e.g. an admin freeze upgrading a join-request pause):
            # deadline_at is stale, so keep the remainder captured the first time.
            remaining = state["remaining_deadline_seconds"]
        else:
            deadline_at = parse_deadline(state.get("deadline_at"))
            remaining = max(0, (deadline_at - now).total_seconds()) if deadline_at else 0
        state["paused"] = True
        state["pause_reason"] = reason
        state["remaining_deadline_seconds"] = remaining
        await save_state(battle_id, state)

        # 3. Remove deadline from ZSET
        rds = await get_redis_client()
        for pid_str in state["participants"]:
            await rds.zrem(ZSET_DEADLINES, f"{battle_id}:{pid_str}")

    # Publish battle_paused to WS clients (FEAT-074)
    try:
        rds_pub = await get_redis_client()
        await rds_pub.publish(
            f"battle:{battle_id}:state_update",
            json.dumps({"type": "battle_paused", "data": {"is_paused": True, "reason": reason}}),
        )
    except Exception as e:
        logger.error(f"WS publish (battle_paused) failed for battle {battle_id}: {e}")

    logger.info(f"Battle {battle_id} paused (by_admin={by_admin}): {reason}")


async def resume_battle_if_ready(db: AsyncSession, battle_id: int) -> bool:
    """
    Check if there are remaining pending join requests.
    If none, resume the battle. Returns True if resumed.

    FEAT-163: an admin freeze outranks the join-request pause. While
    battles.paused_by_admin is set this function bails out, so approving or
    rejecting a join request can no longer silently cancel a freeze. Admin
    unfreeze clears the flag first and then calls this very function.
    """
    # FEAT-163: admin freeze wins — do not resume until it is lifted.
    admin_freeze = await db.execute(
        text("SELECT paused_by_admin FROM battles WHERE id = :bid"),
        {"bid": battle_id},
    )
    admin_freeze_row = admin_freeze.fetchone()
    if admin_freeze_row and admin_freeze_row[0]:
        logger.info(
            f"Battle {battle_id} stays paused: frozen by admin"
        )
        return False

    # Check for remaining pending requests
    result = await db.execute(
        text("""
            SELECT COUNT(*) FROM battle_join_requests
            WHERE battle_id = :bid AND status = 'pending'
        """),
        {"bid": battle_id},
    )
    pending_count = result.scalar()
    if pending_count > 0:
        return False

    # Resume: MySQL
    await db.execute(
        text(
            "UPDATE battles SET is_paused = 0, pause_reason = NULL,"
            " paused_by_admin = 0 WHERE id = :bid"
        ),
        {"bid": battle_id},
    )
    await db.commit()

    # Resume: Redis state
    state = await load_state(battle_id)
    if state:
        remaining_secs = state.get("remaining_deadline_seconds", 60)
        now = utc_now()
        new_deadline = now + timedelta(seconds=remaining_secs)

        state["paused"] = False
        state["pause_reason"] = None
        state["remaining_deadline_seconds"] = None
        state["deadline_at"] = new_deadline.isoformat()
        await save_state(battle_id, state)

        # Re-add deadline to ZSET for the current actor
        rds = await get_redis_client()
        next_actor = state["next_actor"]
        member = f"{battle_id}:{next_actor}"
        await rds.zadd(ZSET_DEADLINES, {member: deadline_epoch(new_deadline)})

    # Notify all participants: "Бой продолжается!"
    participants_result = await db.execute(
        text("""
            SELECT DISTINCT c.user_id
            FROM battle_participants bp
            JOIN characters c ON bp.character_id = c.id
            WHERE bp.battle_id = :bid AND c.is_npc = 0
        """),
        {"bid": battle_id},
    )
    for row in participants_result.fetchall():
        try:
            await publish_notification(
                target_user_id=row[0],
                message="Бой продолжается!",
                ws_type="battle_resumed",
                ws_data={"battle_id": battle_id},
            )
        except Exception as e:
            logger.error(f"Ошибка уведомления при возобновлении боя: {e}")

    # Publish battle_paused (resumed) to WS clients (FEAT-074)
    try:
        rds_pub = await get_redis_client()
        await rds_pub.publish(
            f"battle:{battle_id}:state_update",
            json.dumps({"type": "battle_paused", "data": {"is_paused": False, "reason": None}}),
        )
    except Exception as e:
        logger.error(f"WS publish (battle_resumed) failed for battle {battle_id}: {e}")

    logger.info(f"Battle {battle_id} resumed")
    return True


async def _auto_reject_pending_join_requests(db: AsyncSession, battle_id: int) -> None:
    """Auto-reject all pending join requests when a battle finishes."""
    await db.execute(
        text("""
            UPDATE battle_join_requests
            SET status = 'rejected', reviewed_at = NOW()
            WHERE battle_id = :bid AND status = 'pending'
        """),
        {"bid": battle_id},
    )
    await db.commit()


# FEAT-164: the end-of-battle resource sync also resets the passive-regen anchor
# (character_attributes.regen_anchor_at) so battle time is never credited as rest.
_RESOURCE_SYNC_SQL = text("""
    UPDATE character_attributes
    SET current_health = :hp,
        current_mana = :mana,
        current_energy = :energy,
        current_stamina = :stamina,
        regen_anchor_at = UTC_TIMESTAMP()
    WHERE character_id = :cid
""")
_RESOURCE_SYNC_SQL_LEGACY = text("""
    UPDATE character_attributes
    SET current_health = :hp,
        current_mana = :mana,
        current_energy = :energy,
        current_stamina = :stamina
    WHERE character_id = :cid
""")
_TRAINING_LOSER_SQL = text(
    "UPDATE character_attributes SET current_health = 1, regen_anchor_at = UTC_TIMESTAMP() "
    "WHERE character_id = :cid"
)
_TRAINING_LOSER_SQL_LEGACY = text(
    "UPDATE character_attributes SET current_health = 1 WHERE character_id = :cid"
)


def _is_missing_anchor_column(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "regen_anchor_at" in msg and ("unknown column" in msg or "no such column" in msg)


async def _execute_with_anchor_fallback(db: AsyncSession, anchored, legacy, params: dict) -> None:
    """Run the anchored UPDATE; if character-attributes-service has not migrated
    yet (unknown column), retry the old statement without the anchor. Commits."""
    try:
        await db.execute(anchored, params)
        await db.commit()
    except Exception as e:
        if not _is_missing_anchor_column(e):
            raise
        await db.rollback()
        logger.warning(
            f"regen_anchor_at ещё не существует (миграция атрибутов не применена), "
            f"синхронизация без сброса якоря для персонажа {params.get('cid')}"
        )
        await db.execute(legacy, params)
        await db.commit()


async def _sync_final_resources(db: AsyncSession, char_id: int, pdata: dict) -> None:
    await _execute_with_anchor_fallback(
        db,
        _RESOURCE_SYNC_SQL,
        _RESOURCE_SYNC_SQL_LEGACY,
        {
            "hp": max(0, int(pdata["hp"])),
            "mana": max(0, int(pdata["mana"])),
            "energy": max(0, int(pdata["energy"])),
            "stamina": max(0, int(pdata["stamina"])),
            "cid": char_id,
        },
    )


async def _finalize_battle(
    db_session: AsyncSession,
    battle_id: int,
    battle_state: Dict,
    winner_team: int | None,
    turn_events: List[Dict],
    turn_number: int,
    by_timeout: bool = False,
) -> BattleRewards | None:
    """End a battle and run every post-battle consequence (FEAT-163 T6).

    Extracted verbatim from `_make_action_core` so the turn-timeout sweeper can
    reach the *same* ending a killing blow reaches, instead of growing a parallel
    one. Everything happens in the original order: MySQL status, join-request
    auto-reject, resource sync, durability sync, final Redis save + 300 s expire,
    deadline ZSET cleanup, the `battle_finished` event, PvP consequences, PvE
    rewards, NPC death, battle history, cumulative stats, `save_log` and the two
    WS publishes.

    `turn_events` is mutated in place (the `battle_finished` event is appended to
    it), matching what the inlined block did.

    `by_timeout` marks a finish reached through the turn-timeout dropout rather
    than a killing blow. It deliberately changes nothing today — a timeout is a
    loss like any other (Architecture Decision 3.11) — and exists only so the
    distinction is cheap to act on later.

    Returns the PvE rewards payload, or None when there are none.
    """
    # Update battle status in MySQL
    await finish_battle(db_session, battle_id)

    # Auto-reject all pending join requests
    await _auto_reject_pending_join_requests(db_session, battle_id)

    # Sync final resources (HP, mana, energy, stamina) back to character_attributes DB
    for pid_str, pdata in battle_state["participants"].items():
        char_id = pdata["character_id"]
        try:
            await _sync_final_resources(db_session, char_id, pdata)
            logger.info(f"Ресурсы персонажа {char_id} синхронизированы после боя")
        except Exception as e:
            logger.error(f"Не удалось синхронизировать ресурсы персонажа {char_id}: {e}")

    # Sync equipment durability back to inventory-service (best-effort)
    for pid_str, pdata in battle_state["participants"].items():
        equip_dur = pdata.get("equipment_durability", {})
        entries = []
        for slot_type, slot_data in equip_dur.items():
            if slot_data and slot_data.get("max_durability", 0) > 0:
                entries.append({
                    "slot_type": slot_type,
                    "new_durability": slot_data["current_durability"],
                })
        if entries:
            try:
                await update_durability(pdata["character_id"], entries)
                logger.info(f"Прочность экипировки персонажа {pdata['character_id']} синхронизирована после боя")
            except Exception as e:
                logger.error(f"Failed to sync durability for character {pdata['character_id']}: {e}")

    # Update Redis state one last time with final HP values
    battle_state["turn_number"] = turn_number
    await save_state(battle_id, battle_state)

    # Expire Redis state (keep for 5 minutes for final reads, then auto-delete)
    redis = await get_redis_client()
    await redis.expire(state_key(battle_id), 300)

    # Clean up deadline entries
    for pid_str in battle_state["participants"]:
        await redis.zrem(ZSET_DEADLINES, f"{battle_id}:{pid_str}")

    turn_events.append({
        "event": "battle_finished",
        "winner_team": winner_team,
    })

    # PvP post-battle consequences: training duel → set loser HP to 1
    if winner_team is not None:
        try:
            bt_result = await db_session.execute(
                text("SELECT battle_type FROM battles WHERE id = :bid"),
                {"bid": battle_id},
            )
            bt_row = bt_result.fetchone()
            if bt_row and bt_row[0] == "pvp_training":
                for pid_str, pdata in battle_state["participants"].items():
                    if pdata["hp"] <= 0 and pdata["team"] != winner_team:
                        await _execute_with_anchor_fallback(
                            db_session,
                            _TRAINING_LOSER_SQL,
                            _TRAINING_LOSER_SQL_LEGACY,
                            {"cid": pdata["character_id"]},
                        )
                        logger.info(
                            f"PvP training: HP персонажа {pdata['character_id']} установлен в 1"
                        )
            elif bt_row and bt_row[0] == "pvp_death":
                for pid_str, pdata in battle_state["participants"].items():
                    if pdata["hp"] <= 0 and pdata["team"] != winner_team:
                        loser_char_id = pdata["character_id"]
                        # Fetch loser's user_id BEFORE unlink (it will be set to NULL)
                        loser_user_id = None
                        try:
                            loser_user_result = await db_session.execute(
                                text("SELECT user_id FROM characters WHERE id = :cid"),
                                {"cid": loser_char_id},
                            )
                            loser_user_row = loser_user_result.fetchone()
                            if loser_user_row:
                                loser_user_id = loser_user_row[0]
                        except Exception as lookup_err:
                            logger.error(
                                f"PvP death: ошибка поиска user_id для персонажа "
                                f"{loser_char_id}: {lookup_err}"
                            )
                        # Unlink loser's character via character-service internal endpoint
                        try:
                            async with httpx.AsyncClient(timeout=10.0) as client:
                                resp = await client.post(
                                    f"{settings.CHARACTER_SERVICE_URL}/characters/internal/unlink",
                                    json={"character_id": loser_char_id},
                                    # FEAT-162 §3.4: /characters/internal/unlink
                                    # требует X-Internal-Token.
                                    headers={
                                        "X-Internal-Token": os.environ.get(
                                            "INTERNAL_SERVICE_TOKEN", ""
                                        )
                                    },
                                )
                                if resp.status_code == 200:
                                    logger.info(
                                        f"PvP death: персонаж {loser_char_id} отвязан от пользователя"
                                    )
                                else:
                                    logger.error(
                                        f"PvP death: ошибка отвязки персонажа {loser_char_id}: "
                                        f"{resp.status_code} - {resp.text}"
                                    )
                        except httpx.RequestError as exc:
                            logger.error(
                                f"PvP death: не удалось связаться с character-service для отвязки "
                                f"персонажа {loser_char_id}: {exc}"
                            )
                        # Send notification to loser about character loss
                        if loser_user_id:
                            try:
                                await publish_notification(
                                    target_user_id=loser_user_id,
                                    message="Ваш персонаж погиб в смертельном бою! Персонаж отвязан от аккаунта.",
                                    ws_type="pvp_death_character_lost",
                                    ws_data={"character_id": loser_char_id},
                                )
                            except Exception as notify_err:
                                logger.error(
                                    f"PvP death: ошибка отправки уведомления для персонажа "
                                    f"{loser_char_id}: {notify_err}"
                                )
                        else:
                            logger.warning(
                                f"PvP death: не удалось отправить уведомление — "
                                f"user_id не найден для персонажа {loser_char_id}"
                            )
        except Exception as e:
            logger.error(f"Ошибка при обработке последствий PvP-боя: {e}")

    # PvE rewards: check if defeated participant is a mob
    battle_rewards = None
    if winner_team is not None:
        battle_rewards = await _distribute_pve_rewards(
            battle_state, winner_team, turn_events, battle_id=battle_id
        )

    # Store rewards in Redis state so frontend can read them via polling
    if battle_rewards:
        battle_state["rewards"] = battle_rewards.dict()
        await save_state(battle_id, battle_state)

    # NPC death: mark defeated NPCs (not mobs) as dead
    if winner_team is not None:
        # FEAT-197: every character of the winning side (alive or fallen) is a killer for the
        # region reputation; character-service keeps only real players (is_npc = 0) and keys the
        # event by battle_id, so a repeated report never applies twice.
        killer_character_ids = sorted({
            int(p["character_id"])
            for p in battle_state["participants"].values()
            if p["team"] == winner_team
        })
        for pid_str, pdata in battle_state["participants"].items():
            if pdata["hp"] <= 0 and pdata["team"] != winner_team:
                defeated_char_id = pdata["character_id"]
                try:
                    npc_check = await db_session.execute(
                        text(
                            "SELECT is_npc, npc_role FROM characters "
                            "WHERE id = :cid AND is_npc = 1 AND (npc_role IS NULL OR npc_role != 'mob')"
                        ),
                        {"cid": defeated_char_id},
                    )
                    npc_row = npc_check.fetchone()
                    if npc_row:
                        try:
                            async with httpx.AsyncClient(timeout=10.0) as client:
                                resp = await client.put(
                                    f"{settings.CHARACTER_SERVICE_URL}/characters/internal/npc-status/{defeated_char_id}",
                                    json={
                                        "status": "dead",
                                        "battle_id": battle_id,
                                        "killer_character_ids": killer_character_ids,
                                    },
                                    headers=_internal_token_headers(),
                                )
                                if resp.status_code == 200:
                                    logger.info(
                                        f"NPC death: NPC {defeated_char_id} помечен как dead"
                                    )
                                else:
                                    logger.error(
                                        f"NPC death: ошибка обновления статуса NPC {defeated_char_id}: "
                                        f"{resp.status_code} - {resp.text}"
                                    )
                        except httpx.RequestError as exc:
                            logger.error(
                                f"NPC death: не удалось связаться с character-service "
                                f"для NPC {defeated_char_id}: {exc}"
                            )
                except Exception as e:
                    logger.error(f"NPC death: ошибка проверки NPC {defeated_char_id}: {e}")

    # FEAT-218 R3: classify the defeated enemies NOW — the caravan / sea / boarding
    # callbacks below make character-service despawn their mobs (active_mobs rows
    # deleted), after which a mob looks like a plain NPC and never counts as kill_mob.
    defeated_enemies = await _resolve_defeated_enemies(battle_state, winner_team, db_session)

    # FEAT-198: a guard battle reports its outcome to character-service AFTER the NPC-death loop
    # (the guard KO, reputation and wanted have already been applied through npc-status).
    await _notify_law_battle_end(db_session, battle_id, winner_team)
    # FEAT-211: a caravan raid reports its outcome (loot / crime are settled by character-service).
    await _notify_caravan_battle_end(db_session, battle_id, winner_team, state=battle_state)
    # FEAT-214: a sea raid reports its outcome (character-service settles the raid row, despawns).
    await _notify_sea_battle_end(db_session, battle_id, winner_team)
    # FEAT-217: a boarding battle reports its outcome (character-service settles the group).
    await _notify_sea_boarding_end(db_session, battle_id, winner_team)
    # FEAT-207: faction kill points (fire-and-forget; character-service decides who gets what)
    if winner_team is not None:
        await _notify_faction_battle_end(db_session, battle_id, battle_state, winner_team)

    # Save battle history to MySQL
    try:
        # Query battle_type from DB
        bh_bt_result = await db_session.execute(
            text("SELECT battle_type FROM battles WHERE id = :bid"),
            {"bid": battle_id},
        )
        bh_bt_row = bh_bt_result.fetchone()
        bh_battle_type = bh_bt_row[0] if bh_bt_row else "pve"

        # Get character names from snapshot (MongoDB/Redis) — avoids charset issues with raw SQL
        names_map = {}
        try:
            rds = await get_redis_client()
            snapshot = await get_cached_snapshot(rds, battle_id)
            if snapshot is None:
                snap_doc = await load_snapshot(battle_id)
                if snap_doc:
                    snapshot = snap_doc.get("participants", [])
            if snapshot:
                for p in snapshot:
                    names_map[p["character_id"]] = p.get("name", f"Персонаж #{p['character_id']}")
        except Exception as snap_err:
            logger.warning(f"[HISTORY] Failed to load snapshot for names: {snap_err}")

        logger.info(f"[HISTORY] names_map from snapshot: {names_map}")

        for pid_str, pdata in battle_state["participants"].items():
            char_id = pdata["character_id"]
            char_name = names_map.get(char_id, f"Персонаж #{char_id}")
            is_winner = (winner_team is not None
                         and pdata["team"] == winner_team
                         and pdata["hp"] > 0)
            result_val = BattleResult.victory if is_winner else BattleResult.defeat

            # Collect opponent info
            opp_names = []
            opp_ids = []
            for other_pid, other_pdata in battle_state["participants"].items():
                if other_pid != pid_str:
                    other_id = other_pdata["character_id"]
                    opp_names.append(names_map.get(other_id, f"Персонаж #{other_id}"))
                    opp_ids.append(other_id)

            history_entry = BattleHistory(
                battle_id=battle_id,
                character_id=char_id,
                character_name=char_name,
                opponent_names=opp_names,
                opponent_character_ids=opp_ids,
                battle_type=bh_battle_type,
                result=result_val,
                finished_at=datetime.utcnow(),
            )
            db_session.add(history_entry)

        await db_session.commit()
        logger.info(f"Battle history saved for battle {battle_id}")
    except Exception as e:
        logger.error(f"Failed to save battle history for battle {battle_id}: {e}")

    # --- Cumulative stats tracking (FEAT-078) ---
    await _track_cumulative_stats(
        battle_state=battle_state,
        winner_team=winner_team,
        battle_type=bh_battle_type,
        turn_number=turn_number,
        db_session=db_session,
        defeated_enemies=defeated_enemies,
        battle_id=battle_id,
    )

    # Save log via Celery
    save_log.delay(battle_id, turn_number, turn_events)

    # Publish battle_state + battle_finished to WS via Redis Pub/Sub (FEAT-074)
    try:
        rds_ws = await get_redis_client()
        snapshot_ws = await get_cached_snapshot(rds_ws, battle_id)
        if snapshot_ws is None:
            snap_doc_ws = await load_snapshot(battle_id)
            if snap_doc_ws:
                snapshot_ws = snap_doc_ws["participants"]
        runtime_ws = _build_runtime(battle_state)
        # Send final state
        await rds_ws.publish(
            f"battle:{battle_id}:state_update",
            json.dumps({"type": "battle_state", "data": {"snapshot": snapshot_ws, "runtime": runtime_ws}}),
        )
        # Send battle_finished event
        rewards_data = battle_rewards.dict() if battle_rewards else None
        await rds_ws.publish(
            f"battle:{battle_id}:state_update",
            json.dumps({"type": "battle_finished", "data": {"winner_team": winner_team, "rewards": rewards_data}}),
        )
    except Exception as e:
        logger.error(f"WS publish (battle_finished) failed for battle {battle_id}: {e}")

    # FEAT-175: dungeon battles report back (after rewards, so the dungeon can
    # despawn its mobs safely).
    await _notify_dungeon_battle_end(db_session, battle_id, winner_team, battle_state)

    return battle_rewards


async def _make_action_core(
    battle_id: int,
    request: ActionRequest,
    db_session: AsyncSession,
    skip_ownership: bool = False,
    current_user=None,
):
    """Core action logic shared by authenticated and internal endpoints."""

    # ------------------------------------------------------------------------------
    # 1. Получаем Redis-состояние боя
    # ------------------------------------------------------------------------------
    battle_record = await get_battle(db_session, battle_id)
    if battle_record and battle_record.status.value == "finished":
        raise HTTPException(400, "Бой уже завершён")

    battle_state: Dict | None = await load_state(battle_id)
    logger.debug(f"[ACTION] battle_id={battle_id}, request={request.dict()}")
    if battle_state is None:
        raise HTTPException(404, "Бой не найден")

    # ------------------------------------------------------------------------------
    # 1.1. Check if battle is paused (join request being reviewed)
    # ------------------------------------------------------------------------------
    if battle_state.get("paused"):
        # FEAT-163: tell the player why — a frozen battle is not a join request.
        pause_detail = battle_state.get("pause_reason") or "рассматриваются заявки на присоединение"
        raise HTTPException(400, f"Бой приостановлен — {pause_detail}")

    # ------------------------------------------------------------------------------
    # 1.5. Ownership check (skipped for internal/autobattle calls)
    # ------------------------------------------------------------------------------
    if not skip_ownership and current_user:
        participant_info_auth = battle_state["participants"].get(str(request.participant_id))
        if participant_info_auth is None:
            raise HTTPException(404, "Участник не найден в этом бою")
        await verify_character_ownership(
            db_session, participant_info_auth["character_id"], current_user.id
        )

    # ------------------------------------------------------------------------------
    # 2. Проверяем, что сейчас ход указанного участника
    # ------------------------------------------------------------------------------
    if battle_state["next_actor"] != request.participant_id:
        raise HTTPException(403, "Сейчас не ваш ход")

    # ------------------------------------------------------------------------------
    # 3. Кулдауны тикают ТОЛЬКО у ходящего участника — после проверки
    # `_ensure_not_on_cooldown` (конец шага 4), до `set_cooldown` навыков
    # этого хода. Эффекты (баффы/дебаффы) тикают в КОНЦЕ хода их владельца —
    # см. секцию 9.6.
    # ------------------------------------------------------------------------------

    # ------------------------------------------------------------------------------
    # 4. Валидация владения ранками
    # ------------------------------------------------------------------------------
    participant_info = battle_state["participants"][str(request.participant_id)]
    attacker_character_id: int = participant_info["character_id"]

    for skill_id in filter(
        None,
        [
            request.skills.attack_skill_id,
            request.skills.defense_skill_id,
            request.skills.support_skill_id,
        ],
    ):
        if not await character_has_skill(attacker_character_id, skill_id):
            raise HTTPException(
                400,
                "Персонаж не владеет этим навыком",
            )
    skill_ids = [
        s_id for s_id in [
            request.skills.attack_skill_id,
            request.skills.defense_skill_id,
            request.skills.support_skill_id,
        ] if s_id
    ]
    _ensure_not_on_cooldown(battle_state, request.participant_id, skill_ids)
    # Own-turn cooldown tick: CD N blocks exactly the N following own turns
    # (available on the N+1-th), regardless of how many fighters are in the
    # battle. Runs after the check (the stored value is "own turns still
    # blocked, this one included") and before this turn's set_cooldown, so a
    # skill used now is not decremented in the same turn.
    decrement_cooldowns(battle_state, request.participant_id)

    # ------------------------------------------------------------------------------
    # 5. Готовим атрибуты + активные модификаторы атакующего
    # ------------------------------------------------------------------------------
    attr_cache: dict[int, dict] ={}

    async def attrs(cid: int) -> dict:
        if cid not in attr_cache:
            attr_cache[cid] = await fetch_full_attributes(cid)
        return attr_cache[cid]

    base_attacker_attributes = await attrs(attacker_character_id)
    attacker_weapons = await fetch_weapons(attacker_character_id)

    # Fetch attacker's class for class-aware damage formula
    attacker_class_id = await fetch_character_class_id(db_session, attacker_character_id)
    # Luck bonus for the attacker's effect procs: 0.1 pp per EFFECTIVE point of
    # the attacker's BUFFED luck — the same value the hit roll uses (FEAT-195).
    # Same formula as battle_engine.luck_proc_bonus; computed here from the
    # never-mocked stat_caps because test suites swap battle_engine for a mock.
    _buffed_attacker = apply_flat_modifiers(
        base_attacker_attributes,
        aggregate_modifiers(
            battle_state.get("active_effects", {}).get(str(request.participant_id), []),
            base_attributes=base_attacker_attributes,
        ),
    )
    attacker_luck_bonus = LUCK_PROC_PER_POINT * effective_stat(
        _buffed_attacker.get("luck", 0) if isinstance(_buffed_attacker, dict) else 0
    )

    # События этого хода копим в список
    turn_events: List[Dict] = []

    # --- Control effects (FEAT-143 group B), checked at the START of the turn ---
    # Stun / Poison-paralysis neutralize the whole action; Knockdown / Windburn
    # block a specific skill type. Nulling the skills here means everything
    # downstream (skill_use log, costs, damage, effects) simply does nothing.
    _full_skip, _blocked_types = evaluate_control(
        battle_state.get("active_effects", {}).get(str(request.participant_id), [])
    )
    if _full_skip:
        request.skills.attack_skill_id = None
        request.skills.defense_skill_id = None
        request.skills.support_skill_id = None
        request.skills.item_id = None
        turn_events.append({
            "event": "control_skip",
            "who": request.participant_id,
            "control": _full_skip,
        })
    else:
        for _bt in _blocked_types:
            _field = f"{_bt}_skill_id"
            if getattr(request.skills, _field, None):
                setattr(request.skills, _field, None)
                turn_events.append({
                    "event": "control_block",
                    "who": request.participant_id,
                    "skill_type": _bt,
                })

    # FEAT-189 H1: turn start for passives (Gladiator ramp counts only turns
    # not lost to Stun / Poison-paralysis).
    passives.on_turn_start(battle_state, request.participant_id, bool(_full_skip))

    # --- First cycle (FEAT-143): one skill type per turn until every fighter has
    # had one turn. The flag is cleared when the turn order wraps — see the turn
    # advance below. Tying the unlock to the initiator's 2nd turn used to strand
    # the whole battle in first-cycle mode whenever the initiator died first:
    # dead slots are skipped, so that 2nd turn never came.
    if battle_state.get("first_cycle", False):
        # Only ONE of attack/defense/support this turn (items are not restricted).
        # The frontend enforces this too; this is the safety net for malformed /
        # NPC requests.
        (
            request.skills.attack_skill_id,
            request.skills.defense_skill_id,
            request.skills.support_skill_id,
        ) = first_cycle_limit_skills(
            request.skills.attack_skill_id,
            request.skills.defense_skill_id,
            request.skills.support_skill_id,
        )

    # Record which skills the actor used this turn (FEAT-143 log readability).
    # The frontend resolves skill_id -> name from the battle snapshot, so we only
    # need to emit the id + kind here. Items are already logged via item_use.
    for _kind, _sid in (
        ("attack", request.skills.attack_skill_id),
        ("defense", request.skills.defense_skill_id),
        ("support", request.skills.support_skill_id),
    ):
        if _sid and _sid > 0:
            turn_events.append({
                "event": "skill_use",
                "who": request.participant_id,
                "skill_id": _sid,
                "kind": _kind,
            })

    # --- Resolve the action's target (replaces the 1v1 round-robin) ---
    # The "defender" is whoever the offensive part of this action hits: the
    # client-chosen target_id, or (backward compat / NPC) the first alive enemy.
    participants_map = battle_state["participants"]
    attacker_team = participant_info.get("team")
    alive_enemies = [
        int(pid) for pid, pdata in participants_map.items()
        if pdata.get("team") != attacker_team and pdata.get("hp", 0) > 0
    ]
    if request.target_id is not None:
        target = participants_map.get(str(request.target_id))
        if target is None:
            raise HTTPException(400, "Цель не найдена в этом бою")
        if target.get("team") == attacker_team:
            raise HTTPException(400, "Нельзя атаковать союзника")
        if target.get("hp", 0) <= 0:
            raise HTTPException(400, "Цель уже повержена")
        defender_pid = int(request.target_id)
    elif alive_enemies:
        defender_pid = alive_enemies[0]
    else:
        raise HTTPException(400, "Нет живых целей")
    defender_info = participants_map[str(defender_pid)]
    defender_character_id = defender_info["character_id"]

    # --- Resolve the ALLY target for support "ally" effects (FEAT-143) ---
    # A chosen living teammate (self allowed). Falls back to self when none/invalid
    # is supplied, so a support skill never fails for lack of an ally target.
    ally_target_pid = request.participant_id
    _ally_req = getattr(request, "ally_target_id", None)
    if _ally_req is not None:
        _at = participants_map.get(str(_ally_req))
        if _at is not None and _at.get("team") == attacker_team and _at.get("hp", 0) > 0:
            ally_target_pid = int(_ally_req)

    # All living teammates (self included) — target set for "all_allies" mass
    # buffs/heals (FEAT-143 step 2).
    alive_allies = [
        int(pid) for pid, pdata in participants_map.items()
        if pdata.get("team") == attacker_team and pdata.get("hp", 0) > 0
    ]

    base_defender_attributes = await attrs(defender_character_id)
    defender_buff_modifiers = aggregate_modifiers(
        battle_state.get("active_effects", {}).get(str(defender_pid), []),
        base_attributes=base_defender_attributes,
    )
    defender_attributes = apply_flat_modifiers(
        base_defender_attributes, defender_buff_modifiers
    )

    async def _res_effects_now(pid: int) -> float:
        """Resistance to effects as it stands this turn: the character's own
        `res_effects` plus whatever active effects add to it (a Curse lowering
        endurance lowers it too — derived stats follow primary attributes)."""
        _pd = participants_map.get(str(pid))
        if not _pd:
            return 0
        _base = await attrs(_pd["character_id"])
        _mods = aggregate_modifiers(
            battle_state.get("active_effects", {}).get(str(pid), []), base_attributes=_base,
        )
        _a = apply_flat_modifiers(_base, _mods)
        # Vulnerability to effects eats into it, as vul_<type> does for damage
        # (buffs.net_resist; not imported — test suites mock `buffs` by name).
        return float(_a.get("res_effects") or 0) - float(_a.get("vul_effects") or 0)

    # ------------------------------------------------------------------------------
    # 5.1. FEAT-189: subclass passives — shared helpers.
    # All passive logic and every passive random roll live in passives.py; the
    # helpers below are the ONLY places this function touches passives, so a
    # passive cannot be wired into one path and forgotten in another. For a
    # participant without a passive every helper reduces to the old code path
    # (same calls, same objects, same events).
    # ------------------------------------------------------------------------------
    actor_pid: int = request.participant_id

    def _chance_bonus_fn(target_pid: int | None = None, crit_targets=None):
        """bonus_pp_fn for enemy-side rows of the actor: Monk H11a, plus the
        Agent's H11b bonus for rows rolled after a crit on `target_pid`."""
        agent_bonus = crit_targets is not None and target_pid in crit_targets

        def _fn(row):
            bonus = passives.effect_chance_bonus_pp(participant_info, row)
            if agent_bonus:
                bonus += passives.weak_spot_bonus_pp(participant_info, row)
            return bonus
        return _fn

    async def _roll_enemy_effects(rows, target_pid: int, failed_out=None, crit_targets=None):
        """Chance roll for the actor's ENEMY-side rows on `target_pid`."""
        return _filter_effects_by_chance(
            rows,
            attacker_luck_bonus,
            await _res_effects_now(target_pid),
            bonus_pp_fn=_chance_bonus_fn(target_pid, crit_targets),
            failed_out=failed_out,
        )

    def _land_enemy_effects(target_pid: int, rows, **apply_kw):
        """Applies the actor's ENEMY-side rows that passed their roll.

        H11c (Trickster / Salamander +1 turn, on copies) → H11d (Monk's first
        control is dropped, `control_immune` event) → apply_new_effects.
        Returns `(applied_rows, contributions)`; callers log `applied_rows`
        (nothing applied → no apply_effects event)."""
        adjusted, contribs = passives.adjust_outgoing_enemy_rows(
            participant_info, rows, actor_pid
        )
        if not contribs:
            adjusted = rows
        kept, immune_events = passives.filter_incoming_control(
            participants_map.get(str(target_pid)), adjusted, target_pid
        )
        if not immune_events:
            kept = adjusted
        turn_events.extend(immune_events)
        if kept:
            apply_kw.setdefault("is_enemy", True)
            _apply_with_passives(target_pid, kept, owner_pid=actor_pid, **apply_kw)
        return kept, contribs

    # --- FEAT-190: shields / heals / vow around every HP change ---------------
    # buffs only CALLS these closures (absorb_fn / overheal_fn); the logic is
    # in passives.py. Passive-less battles: absorb returns the amount as-is
    # and on_heal returns [] → identical state and events.
    # Procs raised while effects land (shield_absorb, tide, vow) are DEFERRED
    # and flushed at the next helper call / checkpoint, so they follow the
    # caller's own `apply_effects` event in the log.
    _pending_absorbs: Dict[int, float] = {}
    _pending_procs: List[Dict] = []

    def _absorb_fn(pid: int, amount):
        remaining, absorbed = passives.absorb(battle_state, pid, amount)
        if absorbed > 0:
            _pending_absorbs[pid] = _pending_absorbs.get(pid, 0.0) + absorbed
        return remaining

    def _overheal_fn(pid: int, intended, applied, owner_id):
        _pending_procs.extend(
            passives.on_heal(battle_state, owner_id, pid, intended, applied)
        )

    def _flush_absorbs() -> None:
        """Appends the deferred passive procs: one `shield_absorb` per holder
        (effect / DoT damage), then tide / vow procs in raise order."""
        for _pid, _amount in list(_pending_absorbs.items()):
            _ev = passives.shield_absorb_event(battle_state, _pid, _amount)
            if _ev is not None:
                turn_events.append(_ev)
        _pending_absorbs.clear()
        if _pending_procs:
            turn_events.extend(_pending_procs)
            _pending_procs.clear()

    def _apply_with_passives(target_pid: int, rows, **apply_kw) -> None:
        """apply_new_effects with the shield / tide callbacks + vow check on
        the target (E12). Used by every apply site of `_make_action_core`
        except the passive-sourced rows of `end_of_action`."""
        _flush_absorbs()
        _before = passives.snapshot_hp(battle_state)
        apply_new_effects(
            battle_state, target_pid, rows,
            absorb_fn=_absorb_fn, overheal_fn=_overheal_fn, **apply_kw,
        )
        _pending_procs.extend(passives.check_vows(battle_state, _before))

    def _apply_effects(target_pid: int, rows, **apply_kw) -> None:
        """Non-enemy rows of the actor (self / ally / all_allies / item)."""
        apply_kw.setdefault("owner_pid", actor_pid)
        _apply_with_passives(target_pid, rows, **apply_kw)

    def _actor_alive() -> bool:
        """E10: an actor killed by a reflect strikes no more this action."""
        return participants_map.get(str(actor_pid), {}).get("hp", 0) > 0

    # Enemies the actor LANDED a hit on this action (Etheriad, E17).
    _landed_enemies: List[int] = []

    def _note_landed(actx) -> None:
        for _t in passives.landed_targets(actx):
            if _t not in _landed_enemies:
                _landed_enemies.append(_t)

    def _effects_event(who: int, kind: str, rows, contribs=None, **extra) -> Dict:
        ev = {"event": "apply_effects", "who": who, "kind": kind, **extra,
              "effects": [_normalize_effect(e) for e in rows]}
        if contribs:
            ev["passives"] = list(contribs)
        return ev

    def _finish_target_ctx(pid: int, tattrs, resists, allow_redirect: bool = True) -> Dict:
        """Target ctx of one attack: H5 (Lancer stat deltas) → H4 (defender
        resist deltas, on a copy) → dodge roll → H6 (Trickster deceit, only
        if not dodged; FEAT-190 E19: `redirect_pid` = the attacker's ally the
        deceived attack goes into, None → the attack just fails; extra hits
        pass `allow_redirect=False`). Untouched objects when no passive
        applies."""
        deltas = passives.stat_deltas(battle_state, pid)
        if deltas:
            tattrs = passives.apply_stat_deltas(tattrs, deltas)
        res_delta, res_contribs = passives.defender_resist_mods(battle_state, pid, actor_pid)
        if res_delta:
            resists = dict(resists)
            for _t, _d in res_delta.items():
                resists[_t] = resists.get(_t, 0) + _d
        dodged = roll_dodge(tattrs.get("dodge", 0))
        deceived = False
        redirect_pid = None
        if (not dodged
                and participants_map.get(str(pid), {}).get("team") != attacker_team
                and passives.roll_deceit(battle_state, pid)):
            deceived = True
            if allow_redirect:
                redirect_pid = passives.deceit_redirect_target(battle_state, actor_pid, pid)
        ctx = {
            "attrs": tattrs,
            "resists": resists,
            "dodged": dodged,
            "deceived": deceived,
            "contributions": res_contribs,
        }
        if redirect_pid is not None:
            ctx["redirect_pid"] = redirect_pid
        return ctx

    async def _build_target_ctx(pid: int, allow_redirect: bool = True) -> Dict:
        _base = await attrs(participants_map[str(pid)]["character_id"])
        _mods = aggregate_modifiers(
            battle_state.get("active_effects", {}).get(str(pid), []), base_attributes=_base,
        )
        _tattrs = apply_flat_modifiers(_base, _mods)
        return _finish_target_ctx(
            pid, _tattrs, build_percent_resist_buffs(_mods, _tattrs), allow_redirect,
        )

    async def _plain_ctx(pid: int) -> Dict:
        """FEAT-190 E19: ctx for an ally hit by a redirected «Обман» blow —
        attrs + effect mods and resists only: no H4/H5, no dodge, no deceit."""
        _base = await attrs(participants_map[str(pid)]["character_id"])
        _mods = aggregate_modifiers(
            battle_state.get("active_effects", {}).get(str(pid), []), base_attributes=_base,
        )
        _tattrs = apply_flat_modifiers(_base, _mods)
        return {
            "attrs": _tattrs,
            "resists": build_percent_resist_buffs(_mods, _tattrs),
            "dodged": False,
            "deceived": False,
            "contributions": [],
        }

    def _copy_buffs(pct_buffs):
        """Snapshot of the effects-only % damage buffs, taken BEFORE rage /
        H2 pct are added in place (E19 redirect strikes use it)."""
        return dict(pct_buffs) if isinstance(pct_buffs, dict) else pct_buffs

    def _redirect_target(ctx: Dict):
        """The living ally a deceived ctx redirects into, or None."""
        _r = ctx.get("redirect_pid")
        if _r is None:
            return None
        if participants_map.get(str(_r), {}).get("hp", 0) <= 0:
            return None
        return _r

    def _actor_attrs(base_attrs):
        """Attacker attrs copy with Lancer gains (H5); unchanged otherwise."""
        deltas = passives.stat_deltas(battle_state, actor_pid)
        return passives.apply_stat_deltas(base_attrs, deltas) if deltas else base_attrs

    def _miss_event(target_pid: int, ctx: Dict, extra: Dict) -> Dict:
        """Event for a dodged / deceived (target, attack) pair."""
        ev = {
            "event": "damage", "source": actor_pid,
            "target": target_pid, "dodged": True, "final": 0, **extra,
        }
        if ctx.get("deceived"):
            ev["deceived"] = True
            ev.setdefault("passives", []).append(passives.deceit_contribution(target_pid))
        return ev

    def _log_miss(target_pid: int, ctx: Dict, extra: Dict) -> None:
        turn_events.append(_miss_event(target_pid, ctx, extra))
        if ctx.get("dodged"):
            # H7 — a real dodge (never deceit): Assassin's shadow.
            turn_events.extend(passives.on_dodged(battle_state, target_pid))

    async def _strike(target_pid: int, dmg: Dict, mult: float, ctx: Dict, actx,
                      pct_buffs, attacker_attrs, weapon, event_extra: Dict,
                      rage_pct: float, rage_key, entry_slot_default: str,
                      extra_plan: Dict | None = None, redirect_from: int | None = None):
        """One damage roll on one target — shared by the skill loop, the item
        loop and passive extra hits. Returns `(dealt_int, event, post_events)`;
        nothing is appended — the caller appends `event`, then `post_events`.

        `actx` = AttackCtx from H2, or None (non-enemy item rows). H3 is
        skipped for extra hits (`extra_plan` set): they ride on the
        attack-level buffs only and never record on-hit state.

        FEAT-190 E7: the HP change goes through `passives.land_hit` — target
        shield absorb → HP loss → target vow → attacker lifesteal → Guardian
        reflect (`post_events` = vow / reflect / attacker-vow events).
        `redirect_from` = the Trickster whose «Обман» sent this blow into the
        attacker's ally (E19): caller passes a plain ctx, `actx=None`,
        rage 0; only the ally's shields act, no passives of either side."""
        _flush_absorbs()
        tmods = None
        if actx is not None and extra_plan is None:
            dtype = passives.resolve_entry_type(dmg, attacker_weapons, entry_slot_default)
            tmods = passives.target_damage_mods(
                actx, battle_state, target_pid, dtype, target_pid == actx.get("primary")
            )
        buffs_now = pct_buffs
        engine_kw = {}
        if tmods:
            if tmods["pct_by_type"]:
                buffs_now = dict(pct_buffs)
                for _t, _v in tmods["pct_by_type"].items():
                    buffs_now[_t] = buffs_now.get(_t, 0) + _v
            if tmods["force_crit"]:
                engine_kw["force_crit"] = True
            if tmods["crit_damage_bonus"]:
                engine_kw["crit_damage_bonus"] = tmods["crit_damage_bonus"]
            if tmods["resist_ignore"]:
                engine_kw["resist_ignore"] = tmods["resist_ignore"]
        dealt, log = await compute_damage_with_rolls(
            damage_entry=dmg,
            attacker_attr=attacker_attrs,
            weapon=weapon,
            percent_buffs=buffs_now,
            defender_attr=ctx["attrs"],
            percent_resists=ctx["resists"],
            class_id=attacker_class_id,
            apply_dodge=False,
            **engine_kw,
        )
        if extra_plan is not None:
            dealt *= extra_plan["mult"]
            log = {**log, "final": round(dealt, 2)}
        elif mult != 1.0:
            dealt *= mult
            log = {**log, "final": round(dealt, 2)}
            # A redirected blow's 50% is not AoE falloff (E19) — tag only real falloff.
            if redirect_from is None:
                log["aoe_falloff"] = mult
        target_state = battle_state["participants"][str(target_pid)]
        # FEAT-277: «Урон по игрокам» — after the whole normal calculation, multiplicative, players only.
        # A blow «Обман» redirected into the attacker's own ally is not the attacker's attack: no bonus.
        if redirect_from is None:
            _pvp_pct = pvp_bonus.bonus_pct(attacker_attrs, target_state)
            if _pvp_pct and dealt > 0:
                dealt = pvp_bonus.apply(dealt, _pvp_pct)
                log = {**log, "final": round(dealt, 2), pvp_bonus.PVP_BONUS_LOG_KEY: _pvp_pct}
        # FEAT-190 E7 (replaces `hp -= dealt`). Not direct → shields only.
        _hit = passives.land_hit(
            battle_state, actor_pid, target_pid, dealt, log.get("damage_type"),
            direct=actx is not None and redirect_from is None,
        )
        dealt_int = int(round(dealt))
        attacker_p = battle_state["participants"][str(actor_pid)]
        if redirect_from is None:
            # A blow «Обман» turned into the attacker's own ally is not damage
            # dealt to the enemy — keep it out of the attacker's stats/records.
            attacker_p["total_damage_dealt"] = attacker_p.get("total_damage_dealt", 0) + dealt_int
        target_state["total_damage_received"] = (
            target_state.get("total_damage_received", 0) + dealt_int
        )
        if actx is not None:
            passives.record_strike(
                actx, target_pid, dmg, log,
                is_extra=extra_plan is not None, target_attrs=ctx["attrs"],
            )
        event = {"event": "damage", "source": actor_pid, "target": target_pid, **log, **event_extra}
        if _hit["absorbed"] > 0:
            event["absorbed"] = int(round(_hit["absorbed"]))
            event["shield_left"] = _hit["shield_left"]
        if redirect_from is not None:
            # E19: a redirected blow carries only the redirect contribution.
            event["redirected"] = True
            event["deceived_by"] = redirect_from
            event["passives"] = [passives.redirect_contribution(redirect_from)]
            return dealt_int, event, _hit["post_events"]
        if rage_pct > 0:
            event["passive_key"] = rage_key
            event["passive_pct"] = rage_pct
        contribs: List[Dict] = []
        if rage_pct > 0:
            contribs.append(passives.contribution(
                rage_key, passives.KIND_DAMAGE_PCT, rage_pct, actor_pid))
        if actx is not None:
            contribs.extend(actx.get("contributions") or [])
        if tmods:
            contribs.extend(passives.attacker_contribs_for_log(
                tmods["contributions"], log))
        contribs.extend(passives.defender_contribs_for_type(
            ctx.get("contributions"), log.get("damage_type")))
        if extra_plan is not None:
            event["extra_hit"] = extra_plan["kind"]
            event["extra_mult"] = extra_plan["mult"]
            contribs.append(extra_plan["contribution"])
        # FEAT-190 E11: lifesteal / «Вера» of the attacker.
        contribs.extend(_hit["contributions"])
        # FEAT-188 logs (rage only) keep their exact shape; the list appears
        # only when some wave-1 passive touched the blow.
        if contribs and not (len(contribs) == 1 and rage_pct > 0):
            event["passives"] = contribs
        return dealt_int, event, _hit["post_events"]

    async def _finish_passive_attack(actx, failed_by_target: Dict, rage_pct, rage_key,
                                     pct_buffs, attacker_attrs, weapon_of, event_extra: Dict,
                                     entry_slot_default: str, apply_kw: Dict) -> int:
        """After an attack's damage loop: H9 (on-hit stacks) → Agent re-roll
        of failed pre-damage enemy rows on critted targets (D5) → H10 extra
        hit (Mechanic / Sparkmage). Returns extra damage dealt (int)."""
        turn_events.extend(passives.finish_attack(actx, battle_state))

        # FEAT-190 E10: a dead attacker lands no Agent re-roll rows either.
        for _t in (passives.critted_targets(actx) if _actor_alive() else []):
            _failed = failed_by_target.get(_t) or []
            _tp = participants_map.get(str(_t))
            if not _failed or not _tp or _tp.get("hp", 0) <= 0:
                continue
            _won = [dict(row) for row, chance in _failed
                    if passives.weak_spot_reroll(participant_info, row, chance)]
            if not _won:
                continue
            _applied, _ = _land_enemy_effects(_t, _won, **apply_kw)
            if _applied:
                turn_events.append(passives.weak_spot_event(
                    actor_pid, _t, [_normalize_effect(r) for r in _applied]))

        # FEAT-190 E17: enemies landed by the attack itself (before the extra
        # hit, which never records on-hit state).
        _note_landed(actx)

        # FEAT-190 E10: an attacker killed by a reflect gets no extra hit.
        if not _actor_alive():
            return 0
        plan = passives.plan_extra_hit(actx, battle_state)
        if not plan:
            return 0
        _tpid = plan["target_pid"]
        _tp = participants_map.get(str(_tpid))
        if not _tp or _tp.get("hp", 0) <= 0:
            return 0
        # Extra hits never redirect (E19): a deceived extra hit is a miss.
        _ctx = await _build_target_ctx(_tpid, allow_redirect=False)
        _extra_tag = {**event_extra, "extra_hit": plan["kind"], "extra_mult": plan["mult"]}
        if _ctx["dodged"] or _ctx["deceived"]:
            _ev = _miss_event(_tpid, _ctx, _extra_tag)
            _ev.setdefault("passives", []).append(plan["contribution"])
            turn_events.append(_ev)
            if _ctx["dodged"]:
                turn_events.extend(passives.on_dodged(battle_state, _tpid))
            return 0
        _dealt, _ev, _post = await _strike(
            _tpid, plan["entry"], 1.0, _ctx, actx, pct_buffs, attacker_attrs,
            weapon_of(plan["entry"]), event_extra, rage_pct, rage_key,
            entry_slot_default, extra_plan=plan,
        )
        turn_events.append(_ev)
        turn_events.extend(_post)
        if (not _ev.get("dodged") and not _ev.get("hit_chance_failed")
                and _tpid not in _landed_enemies):
            _landed_enemies.append(_tpid)
        return _dealt

    # ------------------------------------------------------------------------------
    # 6. SUPPORT-навык (баффы на self)
    # ------------------------------------------------------------------------------
    support_id = request.skills.support_skill_id
    if support_id and support_id > 0:
        support_rank = await get_resolved_skill(support_id, attacker_character_id)

        # self-эффекты
        self_effects = [e for e in support_rank.get("effects", [])
                        if e.get("target_side") == "self"]
        if self_effects:
            _apply_effects(
                request.participant_id, self_effects,
                owner_pid=request.participant_id,
            )
            turn_events.append({
                "event": "apply_effects", "who": request.participant_id,
                "kind": "support", "effects": [_normalize_effect(e) for e in self_effects],
            })

        # enemy-эффекты (with luck-based proc chance)
        enemy_effects = [e for e in support_rank.get("effects", [])
                         if e.get("target_side") == "enemy"]
        enemy_effects = await _roll_enemy_effects(enemy_effects, defender_pid)
        if enemy_effects:
            _applied, _pc = _land_enemy_effects(defender_pid, enemy_effects)
            if _applied:
                turn_events.append(_effects_event(defender_pid, "support", _applied, _pc))

        # ally-эффекты — баф/лечение выбранного союзника (FEAT-143 ally targeting)
        ally_effects = [e for e in support_rank.get("effects", [])
                        if e.get("target_side") == "ally"]
        if ally_effects:
            _apply_effects(
                ally_target_pid, ally_effects,
                owner_pid=request.participant_id,
            )
            turn_events.append({
                "event": "apply_effects", "who": ally_target_pid,
                "kind": "support", "effects": [_normalize_effect(e) for e in ally_effects],
            })

        # all-allies эффекты — масс-баф/лечение на всю живую команду (FEAT-143 step 2)
        all_allies_effects = [e for e in support_rank.get("effects", [])
                              if e.get("target_side") == "all_allies"]
        if all_allies_effects:
            for _ally_pid in alive_allies:
                _apply_effects(
                    _ally_pid, [dict(e) for e in all_allies_effects],
                    owner_pid=request.participant_id,
                )
                turn_events.append({
                    "event": "apply_effects", "who": _ally_pid, "kind": "support",
                    "effects": [_normalize_effect(e) for e in all_allies_effects],
                })

        # all-enemies эффекты — масс-дебафф на всех живых врагов (FEAT-146),
        # с независимым броском шанса по стойкости каждого.
        all_enemies_effects = [e for e in support_rank.get("effects", [])
                               if e.get("target_side") == "all_enemies"]
        if all_enemies_effects:
            for _enemy_pid in alive_enemies:
                _eff = await _roll_enemy_effects(all_enemies_effects, _enemy_pid)
                if not _eff:
                    continue
                _applied, _pc = _land_enemy_effects(_enemy_pid, [dict(e) for e in _eff])
                if _applied:
                    turn_events.append(_effects_event(_enemy_pid, "support", _applied, _pc))

    # ------------------------------------------------------------------------------
    # 7. DEFENSE-навык (баффы на self)
    # ------------------------------------------------------------------------------
    defense_id = request.skills.defense_skill_id
    if defense_id and defense_id > 0:
        defense_rank = await get_resolved_skill(defense_id, attacker_character_id)

        self_effects = [e for e in defense_rank.get("effects", [])
                        if e.get("target_side") == "self"]
        if self_effects:
            _apply_effects(
                request.participant_id, self_effects,
                owner_pid=request.participant_id,
            )
            turn_events.append({
                "event": "apply_effects", "who": request.participant_id,
                "kind": "defense", "effects": [_normalize_effect(e) for e in self_effects],
            })

        # enemy-эффекты (with luck-based proc chance)
        enemy_effects = [e for e in defense_rank.get("effects", [])
                         if e.get("target_side") == "enemy"]
        enemy_effects = await _roll_enemy_effects(enemy_effects, defender_pid)
        if enemy_effects:
            _applied, _pc = _land_enemy_effects(defender_pid, enemy_effects)
            if _applied:
                turn_events.append(_effects_event(defender_pid, "defense", _applied, _pc))

        # ally-эффекты — на выбранного союзника (FEAT-143 ally targeting)
        ally_effects = [e for e in defense_rank.get("effects", [])
                        if e.get("target_side") == "ally"]
        if ally_effects:
            _apply_effects(
                ally_target_pid, ally_effects,
                owner_pid=request.participant_id,
            )
            turn_events.append({
                "event": "apply_effects", "who": ally_target_pid,
                "kind": "defense", "effects": [_normalize_effect(e) for e in ally_effects],
            })

        # all-allies эффекты — на всю живую команду (FEAT-143 step 2)
        all_allies_effects = [e for e in defense_rank.get("effects", [])
                              if e.get("target_side") == "all_allies"]
        if all_allies_effects:
            for _ally_pid in alive_allies:
                _apply_effects(
                    _ally_pid, [dict(e) for e in all_allies_effects],
                    owner_pid=request.participant_id,
                )
                turn_events.append({
                    "event": "apply_effects", "who": _ally_pid, "kind": "defense",
                    "effects": [_normalize_effect(e) for e in all_allies_effects],
                })

        # all-enemies эффекты — масс-дебафф на всех живых врагов (FEAT-146)
        all_enemies_effects = [e for e in defense_rank.get("effects", [])
                               if e.get("target_side") == "all_enemies"]
        if all_enemies_effects:
            for _enemy_pid in alive_enemies:
                _eff = await _roll_enemy_effects(all_enemies_effects, _enemy_pid)
                if not _eff:
                    continue
                _applied, _pc = _land_enemy_effects(_enemy_pid, [dict(e) for e in _eff])
                if _applied:
                    turn_events.append(_effects_event(_enemy_pid, "defense", _applied, _pc))

    # ------------------------------------------------------------------------------
    # 8. Использование предмета из fast-слота (одноразовое)
    # ------------------------------------------------------------------------------
    item_id = request.skills.item_id  # может быть None / 0 / >0

    if item_id and item_id > 0:
        me = str(request.participant_id)
        part = battle_state["participants"][me]

        # 1) Find matching slot by item_id in fast_slots
        matched_slot = None
        matched_idx = None
        for idx, slot in enumerate(part.get("fast_slots", [])):
            if slot["item_id"] == item_id:
                matched_slot = slot
                matched_idx = idx
                break

        if matched_slot is None:
            logger.warning(f"[ITEM] item_id={item_id} not found in fast_slots for participant {me}, skipping")
        else:
            item_name = matched_slot.get("name") or f"item#{item_id}"
            item_action = _item_action(matched_slot)

            # 2) Яд на оружие — пока действует прежний, новый нанести нельзя.
            # Отказываем ТОЛЬКО в применении предмета: предмет не расходуется,
            # остальной ход (навыки, урон) отыгрывается как обычно. Ошибка 400
            # стоила бы игроку хода — так нельзя (§3.5).
            active_coating = _active_coating(part)
            if item_action == ITEM_ACTION_WEAPON_COATING and active_coating:
                turn_events.append({
                    "event": "item_rejected",
                    "who": request.participant_id,
                    "item_id": item_id,
                    "item_name": item_name,
                    "reason": "coating_active",
                    "active_coating": active_coating.get("name"),
                    "turns_left": active_coating.get("turns_left"),
                })
                logger.info(
                    "[ITEM] coating item_id=%s rejected for participant %s: "
                    "coating %r still active", item_id, me, active_coating.get("name"),
                )
            else:
                # 3) Try to consume item in inventory (best-effort, does not block usage)
                try:
                    consume_result = await consume_item(
                        attacker_character_id, item_id, matched_slot.get("slot_type")
                    )
                    if consume_result.get("status") != "ok":
                        logger.warning(
                            f"[ITEM] Failed to consume item_id={item_id} in inventory for character "
                            f"{attacker_character_id}: {consume_result.get('detail', 'unknown error')}"
                        )
                except Exception as exc:
                    logger.warning(f"[ITEM] consume_item call failed for item_id={item_id}: {exc}")

                # 4) Apply recovery from CACHED slot fields (always — slot exists in battle)
                recovery_payload = {
                    key.replace("_recovery", ""): matched_slot[key]
                    for key in (
                        "health_recovery",
                        "mana_recovery",
                        "energy_recovery",
                        "stamina_recovery",
                    )
                    if matched_slot.get(key)
                }

                for res, delta in recovery_payload.items():
                    old = part[res if res != "health" else "hp"]
                    mx = part[f"max_{res if res != 'health' else 'hp'}"]
                    new = min(old + delta, mx)
                    part[res if res != "health" else "hp"] = new
                    if res == "health":
                        # FEAT-190 E18c: the Auromancer's potion overheal → tide.
                        _pending_procs.extend(passives.on_heal(
                            battle_state, actor_pid, actor_pid, delta, new - old,
                        ))

                # ── 5) Боевые эффекты предмета (FEAT-168).
                # Строки приходят в той же форме, что у навыков, поэтому их
                # можно отдать движку без перевода. У предмета без эффектов
                # список пуст — шаги 5–7 просто не выполняются.
                item_effect_rows = [
                    r for r in (
                        _normalize_item_effect_row(raw)
                        for raw in (matched_slot.get("effects") or [])
                    ) if r is not None
                ]

                def _item_targets(side: str) -> List[int]:
                    if side == ITEM_TARGET_ENEMY:
                        return [defender_pid]
                    if side == ITEM_TARGET_ALLY:
                        return [ally_target_pid]
                    if side == ITEM_TARGET_ALL_ALLIES:
                        return list(alive_allies)
                    return [request.participant_id]

                # Яд на оружие: его enemy-строки — это то, что получает цель ПРИ
                # ПОПАДАНИИ, а не сейчас. Они уезжают в weapon_coating.
                coating_effect_rows: List[Dict] = []
                if item_action == ITEM_ACTION_WEAPON_COATING:
                    def _goes_on_the_blade(r: Dict) -> bool:
                        return r["target_side"] == ITEM_TARGET_ENEMY and not _is_cleanse_row(r)

                    coating_effect_rows = [r for r in item_effect_rows if _goes_on_the_blade(r)]
                    item_effect_rows = [r for r in item_effect_rows if not _goes_on_the_blade(r)]

                applied_effect_log: List[Dict] = []
                removed_effect_log: List[Dict] = []
                # FEAT-189: failed enemy rows -> Agent re-roll after the damage.
                _item_failed_rows: Dict[int, list] = {}

                for row in item_effect_rows:
                    side = row["target_side"]
                    targets = _item_targets(side)
                    is_enemy_side = side == ITEM_TARGET_ENEMY
                    for _tpid in targets:
                        # Бросок шанса — та же формула, что у навыков
                        # (удача атакующего, стойкость цели для вражеских строк).
                        if is_enemy_side:
                            _passed = await _roll_enemy_effects(
                                [row], _tpid,
                                failed_out=(
                                    None if _is_cleanse_row(row)
                                    else _item_failed_rows.setdefault(_tpid, [])
                                ),
                            )
                        else:
                            _passed = _filter_effects_by_chance(
                                [row], attacker_luck_bonus, 0,
                            )
                        if not _passed:
                            continue
                        if _is_cleanse_row(row):
                            # Очищение: что снимать — attribute_key, сколько —
                            # magnitude (0 = все подходящие). Полный контроль
                            # с пропуском хода не снимается никогда (buffs.py).
                            try:
                                _limit = int(row.get("magnitude") or 0)
                            except (TypeError, ValueError):
                                _limit = 0
                            removed = remove_effects(
                                battle_state, _tpid,
                                selector=row.get("attribute_key") or "",
                                limit=max(0, _limit),
                            )
                            if removed:
                                removed_effect_log.extend(removed)
                                turn_events.append({
                                    "event": "effects_removed",
                                    "who": _tpid,
                                    "target": _tpid,
                                    "source": request.participant_id,
                                    "item_id": item_id,
                                    "item_name": item_name,
                                    "removed": removed,
                                })
                            continue
                        _row_contribs: List[Dict] = []
                        if is_enemy_side:
                            # FEAT-189: same landing wrapper as skills (duration
                            # +1, Monk immunity).
                            _applied, _row_contribs = _land_enemy_effects(
                                _tpid, [dict(row)], is_enemy=True,
                                source=("item", item_id),
                            )
                            if not _applied:
                                continue
                            _logged_row = _applied[0] if _row_contribs else row
                        else:
                            _apply_effects(
                                _tpid, [dict(row)],
                                is_enemy=is_enemy_side,
                                owner_pid=request.participant_id,
                                # Эффекты ПРЕДМЕТА обновляются, а не копятся: тот же
                                # предмет продлевает свою запись, чужой предмет и
                                # навыки не трогаются (FEAT-168).
                                source=("item", item_id),
                            )
                            _logged_row = row
                        _normalized = _normalize_effect(_logged_row)
                        applied_effect_log.append(_normalized)
                        _item_eff_event = {
                            "event": "apply_effects",
                            "who": _tpid,
                            "kind": "item",
                            "item_id": item_id,
                            "item_name": item_name,
                            "effects": [_normalized],
                        }
                        if _row_contribs:
                            _item_eff_event["passives"] = _row_contribs
                        turn_events.append(_item_eff_event)

                # ── 6) Урон от предмета (свитки) — та же формула, что у навыков:
                # криты, сопротивления, уклонение, AoE.
                item_damage_rows = matched_slot.get("damage_entries") or []
                item_damage_total = 0
                if item_damage_rows:
                    _item_mods = aggregate_modifiers(
                        battle_state.get("active_effects", {}).get(me, []),
                        base_attributes=base_attacker_attributes,
                    )
                    _item_plain_attrs = apply_flat_modifiers(
                        base_attacker_attributes, _item_mods
                    )
                    _item_attacker_attrs = _actor_attrs(_item_plain_attrs)
                    _item_pct_damage = build_percent_damage_buffs(_item_mods)
                    # FEAT-190 E19: effects-only buffs for «Обман» redirects
                    # (no rage, no attack-level passive %).
                    _item_pct_plain = _copy_buffs(_item_pct_damage)
                    # FEAT-188: пассивка подкласса (Ярость Берсерка) — в общий
                    # процент урона; считается один раз по текущему HP.
                    _item_passive_pct, _item_passive_key = passive_damage_bonus(part)
                    if _item_passive_pct > 0:
                        _item_pct_damage["all"] = _item_pct_damage.get("all", 0) + _item_passive_pct
                    # FEAT-189 H2: a damaging item (scroll) is an attack like a
                    # skill — passives open it with the enemy-side entry types.
                    _item_enemy_rows = [
                        d for d in item_damage_rows
                        if isinstance(d, dict)
                        and (d.get("target_side") or ITEM_TARGET_ENEMY).strip().lower()
                        == ITEM_TARGET_ENEMY
                    ]
                    _item_actx = passives.begin_attack(
                        battle_state, request.participant_id, defender_pid,
                        [passives.resolve_entry_type(d, attacker_weapons, "no_weapon")
                         for d in _item_enemy_rows],
                        "item",
                    ) if _item_enemy_rows else None
                    if _item_actx is not None and _item_actx["pct"] > 0:
                        _item_pct_damage["all"] = _item_pct_damage.get("all", 0) + _item_actx["pct"]
                    _item_ctx: Dict[int, Dict] = {}
                    _item_dodge_logged: set = set()
                    _item_event_extra = {
                        "source_kind": "item", "item_id": item_id, "item_name": item_name,
                    }

                    async def _item_ctx_for(pid: int) -> Dict:
                        if pid not in _item_ctx:
                            _item_ctx[pid] = await _build_target_ctx(pid)
                        return _item_ctx[pid]

                    def _item_weapon_of(dmg: Dict):
                        return (
                            None
                            if dmg.get("weapon_slot", "no_weapon") == "no_weapon"
                            else attacker_weapons.get(dmg.get("weapon_slot"))
                        )

                    # Поле `chance` у строк урона НЕ бросается — намеренно, ровно
                    # как в шаге атаки для урона навыков: попадание решают
                    # уклонение и сопротивления. Админка поле шанса у строк урона
                    # не показывает, чтобы не обещать несуществующий бросок.
                    _item_plain_ctx: Dict[int, Dict] = {}
                    for dmg in item_damage_rows:
                        # FEAT-190 E10: an actor killed by a reflect stops.
                        if not _actor_alive():
                            break
                        if not isinstance(dmg, dict):
                            continue
                        _side = (dmg.get("target_side") or ITEM_TARGET_ENEMY).strip().lower()
                        if _side == ITEM_TARGET_ENEMY:
                            _targets = resolve_aoe_targets(
                                dmg.get("aoe_shape", "single"), defender_pid, alive_enemies,
                                dmg.get("aoe_falloff", 50), dmg.get("aoe_max_targets", 3),
                            )
                        else:
                            _targets = [(p, 1.0) for p in _item_targets(_side)]
                        for _tpid, _tmult in _targets:
                            if not _actor_alive():
                                break
                            _tpart = participants_map.get(str(_tpid))
                            if not _tpart or _tpart.get("hp", 0) <= 0:
                                continue
                            _ctx = await _item_ctx_for(_tpid)
                            if _ctx["dodged"] or _ctx["deceived"]:
                                if _tpid not in _item_dodge_logged:
                                    _item_dodge_logged.add(_tpid)
                                    _log_miss(_tpid, _ctx, _item_event_extra)
                                _rpid = _redirect_target(_ctx) if _ctx["deceived"] else None
                                if _rpid is None:
                                    continue
                                # FEAT-190 E19: «Обман» sends this entry into
                                # the attacker's ally at 50%, no passives.
                                if _rpid not in _item_plain_ctx:
                                    _item_plain_ctx[_rpid] = await _plain_ctx(_rpid)
                                _dealt_int, _item_dmg_event, _post = await _strike(
                                    _rpid, dmg, _tmult * passives.REDIRECT_MULT,
                                    _item_plain_ctx[_rpid], None,
                                    _item_pct_plain, _item_plain_attrs,
                                    _item_weapon_of(dmg), _item_event_extra,
                                    0, None, "no_weapon", redirect_from=_tpid,
                                )
                            else:
                                _dealt_int, _item_dmg_event, _post = await _strike(
                                    _tpid, dmg, _tmult, _ctx,
                                    _item_actx if _side == ITEM_TARGET_ENEMY else None,
                                    _item_pct_damage, _item_attacker_attrs,
                                    _item_weapon_of(dmg), _item_event_extra,
                                    _item_passive_pct, _item_passive_key, "no_weapon",
                                )
                            item_damage_total += _dealt_int
                            turn_events.append(_item_dmg_event)
                            turn_events.extend(_post)

                    if _item_actx is not None:
                        item_damage_total += await _finish_passive_attack(
                            _item_actx, _item_failed_rows,
                            _item_passive_pct, _item_passive_key,
                            _item_pct_damage, _item_attacker_attrs, _item_weapon_of,
                            _item_event_extra, "no_weapon",
                            {"is_enemy": True, "source": ("item", item_id)},
                        )

                # ── 7) Нанесение яда на оружие.
                # FEAT-190 E10: not for an actor killed by the item's own reflect.
                if item_action == ITEM_ACTION_WEAPON_COATING and _actor_alive():
                    try:
                        _coating_turns = int(matched_slot.get("coating_turns") or 0)
                    except (TypeError, ValueError):
                        _coating_turns = 0
                    try:
                        _coating_bonus = float(matched_slot.get("coating_bonus_damage") or 0)
                    except (TypeError, ValueError):
                        _coating_bonus = 0.0
                    if _coating_turns > 0:
                        part["weapon_coating"] = {
                            "item_id": item_id,
                            "name": item_name,
                            "bonus_damage": _coating_bonus,
                            "turns_left": _coating_turns,
                            "effects": [dict(r) for r in coating_effect_rows],
                        }
                        turn_events.append({
                            "event": "weapon_coating_applied",
                            "who": request.participant_id,
                            "item_id": item_id,
                            "item_name": item_name,
                            "turns": _coating_turns,
                            "bonus_damage": _coating_bonus,
                        })
                    else:
                        logger.warning(
                            "[ITEM] item_id=%s помечен как weapon_coating, но coating_turns=%s "
                            "— яд не нанесён", item_id, matched_slot.get("coating_turns"),
                        )

                # ── 8) Слот расходуется целиком: в быстром слоте лежит ровно один
                # предмет (при надевании он списан из сумки), пополнить пояс
                # можно только вне боя. `quantity` в снапшоте — бывший остаток
                # сумки — больше не читается: из-за него один слот давал
                # столько применений, сколько таких предметов лежало в сумке.
                quantity_left = 0
                part["fast_slots"].pop(matched_idx)

                # 9) Log item_use event
                turn_events.append({
                    "event": "item_use",
                    "who": request.participant_id,
                    "item_id": item_id,
                    "item_name": item_name,
                    "recovery": recovery_payload,
                    "action": item_action,
                    "effects": applied_effect_log,
                    "removed": removed_effect_log,
                    "damage": item_damage_total,
                    "quantity_left": quantity_left,
                })
                logger.debug(
                    f"[ITEM] consumed item_id={item_id}, action={item_action}, "
                    f"recovery={recovery_payload}, effects={len(applied_effect_log)}, "
                    f"damage={item_damage_total}, left={quantity_left}"
                )

    # ------------------------------------------------------------------------------
    # 9. ATTACK-навык
    # ------------------------------------------------------------------------------
    attack_id = request.skills.attack_skill_id
    logger.debug(f"[SKILL] attack_skill_id={request.skills.attack_skill_id}")
    # FEAT-190 E10: an attacker killed by a reflect in the scroll step does
    # nothing further — no attack effect rows (9.0–9.0e), no damage, no H2.
    # Costs and cooldowns are still charged below (the action was taken).
    if attack_id and attack_id > 0 and _actor_alive():
        attack_rank = await get_resolved_skill(attack_id, attacker_character_id)
        logger.debug(f"[SKILL] attack_skill resolved={attack_rank}")

        # ── 9.0. Apply attack self-effects BEFORE damage so they buff this hit
        attack_self_effects = [e for e in attack_rank.get("effects", [])
                               if e.get("target_side") == "self"]
        if attack_self_effects:
            _apply_effects(
                request.participant_id, attack_self_effects,
                owner_pid=request.participant_id,
            )
            turn_events.append({
                "event": "apply_effects", "who": request.participant_id,
                "kind": "attack",
                "effects": [_normalize_effect(e) for e in attack_self_effects],
            })

        # ── 9.0b. Apply attack enemy-effects BEFORE damage so debuffs (e.g.
        # resist-down) affect this same hit. Luck-proc filter applies.
        # FEAT-189: rows that fail here are kept for the Agent's post-damage
        # re-roll (D5) — `_failed_enemy_rows[target] = [(row, chance), ...]`.
        _failed_enemy_rows: Dict[int, list] = {}
        attack_enemy_effects = [e for e in attack_rank.get("effects", [])
                                if e.get("target_side") == "enemy"]
        attack_enemy_effects = await _roll_enemy_effects(
            attack_enemy_effects, defender_pid,
            failed_out=_failed_enemy_rows.setdefault(defender_pid, []),
        )
        if attack_enemy_effects:
            _applied, _pc = _land_enemy_effects(defender_pid, attack_enemy_effects)
            if _applied:
                turn_events.append(_effects_event(defender_pid, "attack", _applied, _pc))

        # ── 9.0c. Attack ally-effects — buff a chosen teammate (FEAT-143).
        attack_ally_effects = [e for e in attack_rank.get("effects", [])
                               if e.get("target_side") == "ally"]
        if attack_ally_effects:
            _apply_effects(
                ally_target_pid, attack_ally_effects,
                owner_pid=request.participant_id,
            )
            turn_events.append({
                "event": "apply_effects", "who": ally_target_pid,
                "kind": "attack",
                "effects": [_normalize_effect(e) for e in attack_ally_effects],
            })

        # ── 9.0d. Attack all-allies effects — mass buff the whole team (FEAT-143 step 2).
        attack_all_allies_effects = [e for e in attack_rank.get("effects", [])
                                     if e.get("target_side") == "all_allies"]
        if attack_all_allies_effects:
            for _ally_pid in alive_allies:
                _apply_effects(
                    _ally_pid, [dict(e) for e in attack_all_allies_effects],
                    owner_pid=request.participant_id,
                )
                turn_events.append({
                    "event": "apply_effects", "who": _ally_pid, "kind": "attack",
                    "effects": [_normalize_effect(e) for e in attack_all_allies_effects],
                })

        # ── 9.0e. Attack all-enemies effects — mass debuff every enemy (FEAT-146),
        # applied BEFORE damage so debuffs (e.g. resist-down) affect this hit.
        attack_all_enemies_effects = [e for e in attack_rank.get("effects", [])
                                      if e.get("target_side") == "all_enemies"]
        if attack_all_enemies_effects:
            for _enemy_pid in alive_enemies:
                _eff = await _roll_enemy_effects(
                    attack_all_enemies_effects, _enemy_pid,
                    failed_out=_failed_enemy_rows.setdefault(_enemy_pid, []),
                )
                if not _eff:
                    continue
                _applied, _pc = _land_enemy_effects(_enemy_pid, [dict(e) for e in _eff])
                if _applied:
                    turn_events.append(_effects_event(_enemy_pid, "attack", _applied, _pc))

        attacker_buff_modifiers = aggregate_modifiers(
            battle_state.get("active_effects", {}).get(str(request.participant_id), []),
            base_attributes=base_attacker_attributes,
        )
        percent_damage_buffs = build_percent_damage_buffs(attacker_buff_modifiers)
        # FEAT-190 E19: effects-only buffs for «Обман» redirects (no rage, no
        # attack-level passive %) — snapshot before both are added in place.
        _pct_plain = _copy_buffs(percent_damage_buffs)
        # FEAT-188: пассивка подкласса (Ярость Берсерка) идёт в общий процент
        # урона. Считается ОДИН раз на атаку, по HP в её начале. С FEAT-190 HP
        # атакующего может меняться внутри атаки (отражение Хранителя,
        # вампиризм) — это сознательно не пересчитывается. Старые бои без
        # passive_key → 0.
        _passive_pct, _passive_key = passive_damage_bonus(
            battle_state["participants"].get(str(request.participant_id))
        )
        if _passive_pct > 0:
            percent_damage_buffs["all"] = percent_damage_buffs.get("all", 0) + _passive_pct

        # FEAT-189 H2: open the attack for the subclass passives (Inquisitor
        # mark, Gladiator / Saber attack-level %, Assassin shadow, Mechanic duel
        # roll, Salamander reset). Its `pct` excludes rage (FEAT-188 path above).
        # An attack skill without damage rows (e.g. debuff-only) is not an
        # attack for the passives (same rule as the item path): no H2, so the
        # Assassin's shadow / Salamander kindling survive it.
        _attack_entries = [
            d for d in attack_rank.get("damage_entries", []) if isinstance(d, dict)
        ]
        _actx = passives.begin_attack(
            battle_state, request.participant_id, defender_pid,
            [passives.resolve_entry_type(d, attacker_weapons, "main_weapon")
             for d in _attack_entries],
            "skill",
        ) if _attack_entries else None
        if _actx is not None and _actx["pct"] > 0:
            percent_damage_buffs["all"] = percent_damage_buffs.get("all", 0) + _actx["pct"]

        _plain_attacker_attributes = apply_flat_modifiers(
            base_attacker_attributes, attacker_buff_modifiers
        )
        attacker_attributes = _actor_attrs(_plain_attacker_attributes)

        defender_buff_modifiers = aggregate_modifiers(
            battle_state.get("active_effects", {}).get(str(defender_pid), []),
            base_attributes=base_defender_attributes,
        )
        # Re-apply flat modifiers on defender too in case attack_enemy_effects
        # included flat stat debuffs that affect damage formula.
        defender_attributes = apply_flat_modifiers(
            base_defender_attributes, defender_buff_modifiers
        )
        defender_percent_resists = build_percent_resist_buffs(
            defender_buff_modifiers, defender_attributes
        )

        # Per-target combat context (attrs / resists / dodge) for this attack.
        # Dodge is rolled once per target (cached), so an AoE that hits a target
        # via several entries can't show "dodged" next to a landed hit. Seed the
        # primary with its already-computed context. FEAT-189: the ctx also
        # carries passive stat/resist deltas and the Trickster's deceit roll.
        _atk_ctx = {
            defender_pid: _finish_target_ctx(
                defender_pid, defender_attributes, defender_percent_resists
            )
        }
        _dodge_logged: set = set()
        _redirect_ctx: Dict[int, Dict] = {}

        async def _ctx_for(pid: int):
            if pid not in _atk_ctx:
                _atk_ctx[pid] = await _build_target_ctx(pid)
            return _atk_ctx[pid]

        def _skill_weapon_of(dmg: Dict):
            # "no_weapon": damage from attributes only, ignoring any equipped
            # weapon's modifier. Any unknown slot also resolves to None (unarmed).
            return (
                None
                if dmg.get("weapon_slot") == "no_weapon"
                else attacker_weapons.get(dmg.get("weapon_slot", "main_weapon"))
            )

        # FEAT-168: нанесённый на оружие яд действует на КАЖДУЮ строку урона,
        # которая бьёт оружием (no_weapon — свитки и голые руки — не в счёт).
        # Прибавка к урону идёт в amount ДО формулы, поэтому проходит через
        # баффы, крит и сопротивления, как любой другой урон. Яда нет (или бой
        # начат до деплоя) → строка не считается отравленной и ничего не меняется.
        #
        # ВАЖНО: «строка отравлена» определяется наличием яда и слотом оружия, а
        # НЕ величиной прибавки. Яд без прибавки к урону (`coating_bonus_damage`
        # = 0) — нормальная настройка: вся его сила в периодическом уроне. Такой
        # яд обязан вешать свои эффекты на тех, кого ударили.
        _coating = _active_coating(participant_info)
        _coating_bonus = _coating_bonus_damage(participant_info)
        _coating_hit_targets: List[int] = []

        # damage_entries — each entry resolves its own AoE target set (FEAT-146).
        for dmg in attack_rank.get("damage_entries", []):
            _weapon_slot = dmg.get("weapon_slot", "main_weapon")
            _coated_entry = _coating is not None and _weapon_slot != "no_weapon"
            if _coated_entry and _coating_bonus:
                dmg = {**dmg, "amount": (dmg.get("amount") or 0) + _coating_bonus}
            aoe_targets = resolve_aoe_targets(
                dmg.get("aoe_shape", "single"), defender_pid, alive_enemies,
                dmg.get("aoe_falloff", 50), dmg.get("aoe_max_targets", 3),
            )
            for _tpid, _tmult in aoe_targets:
                # FEAT-190 E10: an attacker killed by a reflect (here or in
                # the scroll step) strikes no more.
                if not _actor_alive():
                    break
                _ctx = await _ctx_for(_tpid)
                if _ctx["dodged"] or _ctx["deceived"]:
                    if _tpid not in _dodge_logged:
                        _dodge_logged.add(_tpid)
                        _log_miss(_tpid, _ctx, {})
                    _rpid = _redirect_target(_ctx) if _ctx["deceived"] else None
                    if _rpid is None:
                        continue
                    # FEAT-190 E19: «Обман» sends this entry into the
                    # attacker's ally at 50% — plain ctx, no passives, no
                    # coating effects (the Trickster wasn't hit).
                    if _rpid not in _redirect_ctx:
                        _redirect_ctx[_rpid] = await _plain_ctx(_rpid)
                    _, _dmg_event, _post = await _strike(
                        _rpid, dmg, _tmult * passives.REDIRECT_MULT,
                        _redirect_ctx[_rpid], None, _pct_plain,
                        _plain_attacker_attributes, _skill_weapon_of(dmg), {},
                        0, None, "main_weapon", redirect_from=_tpid,
                    )
                    turn_events.append(_dmg_event)
                    turn_events.extend(_post)
                    continue
                _, _dmg_event, _post = await _strike(
                    _tpid, dmg, _tmult, _ctx, _actx, percent_damage_buffs,
                    attacker_attributes, _skill_weapon_of(dmg), {},
                    _passive_pct, _passive_key, "main_weapon",
                )
                if _coated_entry and _tpid not in _coating_hit_targets:
                    _coating_hit_targets.append(_tpid)
                turn_events.append(_dmg_event)
                turn_events.extend(_post)

        # FEAT-168: эффекты яда вешаются на тех, кто реально получил урон
        # отравленным оружием — по одному разу за ход на цель, с обычным
        # броском шанса (удача атакующего против стойкости цели).
        # FEAT-189: Agent «Слабое место» adds its pp directly here for targets
        # it critted (the coating roll already happens after the damage).
        _coating_effects = (_coating or {}).get("effects") or []
        # FEAT-190 E10: an attacker killed by a reflect lands no more effects.
        if _coating_effects and _coating_hit_targets and _actor_alive():
            _crit_now = passives.critted_targets(_actx)
            for _tpid in _coating_hit_targets:
                _tpd = participants_map.get(str(_tpid))
                if not _tpd:
                    continue
                _rows = await _roll_enemy_effects(
                    [dict(r) for r in _coating_effects if isinstance(r, dict)],
                    _tpid, crit_targets=_crit_now,
                )
                if not _rows:
                    continue
                _applied, _pc = _land_enemy_effects(
                    _tpid, _rows,
                    # Источник — сам яд: повторные попадания продлевают его
                    # эффект, а не складывают несколько отравлений. У яда из
                    # старого состояния item_id может не быть — тогда источник
                    # не задаём и запись ведёт себя как эффект навыка.
                    source=(
                        ("item", _coating.get("item_id"))
                        if _coating.get("item_id") else None
                    ),
                )
                if _applied:
                    turn_events.append(_effects_event(
                        _tpid, "item", _applied, _pc,
                        item_id=_coating.get("item_id"),
                        item_name=_coating.get("name"),
                    ))

        # FEAT-189: H9 on-hit stacks → Agent re-roll → H10 extra hit.
        if _actx is not None:
            await _finish_passive_attack(
                _actx, _failed_enemy_rows, _passive_pct, _passive_key,
                percent_damage_buffs, attacker_attributes, _skill_weapon_of,
                {}, "main_weapon", {},
            )

    # ------------------------------------------------------------------------------
    # 9.1. Equipment durability loss (10% chance per hit to lose 1 durability)
    # ------------------------------------------------------------------------------
    import random as _rng
    WEAPON_SLOTS = ["main_weapon", "additional_weapons"]
    ARMOR_SLOTS = ["head", "body", "cloak"]
    DURABILITY_LOSS_CHANCE = 0.10  # 10% chance per action

    # Attacker's weapons: 10% chance to lose 1 durability per attack
    if attack_id and attack_id > 0:
        attacker_equip = participant_info.get("equipment_durability", {})
        for slot_type in WEAPON_SLOTS:
            slot_data = attacker_equip.get(slot_type)
            if slot_data and slot_data["max_durability"] > 0 and slot_data["current_durability"] > 0:
                if _rng.random() < DURABILITY_LOSS_CHANCE:
                    slot_data["current_durability"] = max(0, slot_data["current_durability"] - 1)
                    if slot_data["current_durability"] == 0:
                        turn_events.append({"event": "item_broken", "who": request.participant_id, "slot": slot_type})

    # Defender's armor: 10% chance to lose 1 durability per damage received
    if attack_id and attack_id > 0 and any(e.get("event") == "damage" for e in turn_events):
        defender_equip = defender_info.get("equipment_durability", {})
        for slot_type in ARMOR_SLOTS:
            slot_data = defender_equip.get(slot_type)
            if slot_data and slot_data["max_durability"] > 0 and slot_data["current_durability"] > 0:
                if _rng.random() < DURABILITY_LOSS_CHANCE:
                    slot_data["current_durability"] = max(0, slot_data["current_durability"] - 1)
                    if slot_data["current_durability"] == 0:
                        turn_events.append({"event": "item_broken", "who": defender_pid, "slot": slot_type})

    attack_rank = (
        await get_resolved_skill(request.skills.attack_skill_id, attacker_character_id)
        if request.skills.attack_skill_id else None
    )
    defense_rank = (
        await get_resolved_skill(request.skills.defense_skill_id, attacker_character_id)
        if request.skills.defense_skill_id else None
    )
    support_rank = (
        await get_resolved_skill(request.skills.support_skill_id, attacker_character_id)
        if request.skills.support_skill_id else None
    )

    spend = await _pay_skill_costs(
        battle_state,
        request.participant_id,
        [r for r in (attack_rank, defense_rank, support_rank) if r]
    )
    # FEAT-125: cooldowns are keyed by skill_id (resolved payload uses
    # `skill_id`, not `id`). Fall back to the request id for safety.
    if attack_rank and attack_rank.get("cooldown"):
        set_cooldown(battle_state, request.participant_id,
                     attack_rank.get("skill_id") or request.skills.attack_skill_id,
                     attack_rank["cooldown"])
    if defense_rank and defense_rank.get("cooldown"):
        set_cooldown(battle_state, request.participant_id,
                     defense_rank.get("skill_id") or request.skills.defense_skill_id,
                     defense_rank["cooldown"])
    if support_rank and support_rank.get("cooldown"):
        set_cooldown(battle_state, request.participant_id,
                     support_rank.get("skill_id") or request.skills.support_skill_id,
                     support_rank["cooldown"])

    _flush_absorbs()   # FEAT-190: procs deferred by the last effect landing
    _spend_event = {"event": "resource_spend", "who": request.participant_id, **spend}
    _spend_contribs: List[Dict] = []
    if spend.get("mana_discount"):
        # FEAT-189 H12: Caster «Чистая энергия» — saved mana in the log.
        _spend_contribs.append(passives.mana_discount_contribution(
            spend["mana_discount"], request.participant_id))
    if spend.get("hp_paid"):
        # FEAT-190 H23: Necromancer «Плата кровью» — HP paid for the mana.
        _spend_contribs.append(passives.blood_price_contribution(
            spend["hp_paid"], request.participant_id))
    if _spend_contribs:
        _spend_event["passives"] = _spend_contribs
    turn_events.append(_spend_event)

    # FEAT-190 H24 (E15–E17): end of the actor's action — Bard «Ритм» stacks,
    # Etheriad «Шёпот духов». After the payment (a 400 voids them too) and
    # before the DoT tick; rows are applied here (passives never import buffs)
    # with a ("passive", key) source so re-application refreshes in place.
    if _actor_alive():
        _apps, _eoa_events = passives.end_of_action(
            battle_state, actor_pid, bool(_full_skip), _landed_enemies,
        )
        for _t, _rows, _source, _is_enemy in _apps:
            apply_new_effects(
                battle_state, _t, _rows, is_enemy=_is_enemy,
                owner_pid=actor_pid, source=_source,
            )
        turn_events.extend(_eoa_events)
    logger.debug("[EVENTS] turn_events=%s", turn_events)

    # ------------------------------------------------------------------------------
    # 9.4a. Периодический урон (DoT: кровотечение/ожог/яд) от эффектов, которые
    # НАЛОЖИЛ атакующий — тикает в конце его хода, ДО декремента длительности
    # (чтобы свеженаложенные не били в этот же ход). Урон может добить цель —
    # проверка гибели ниже это учтёт.
    # ------------------------------------------------------------------------------
    # FEAT-190: shields eat DoT (absorb_fn), HoT overflow feeds the
    # Auromancer's tide (overheal_fn); a Paladin brought low by a tick gets
    # his vow (check_vows sweep after the periodic events).
    _hp_before_dot = passives.snapshot_hp(battle_state)
    periodic_events = tick_periodic_effects(
        battle_state, request.participant_id,
        absorb_fn=_absorb_fn, overheal_fn=_overheal_fn,
    )
    if periodic_events:
        attacker_p = battle_state["participants"][str(request.participant_id)]
        attacker_p["total_damage_dealt"] = attacker_p.get("total_damage_dealt", 0) + sum(
            ev["amount"] for ev in periodic_events
        )
        turn_events.extend(periodic_events)
    _flush_absorbs()
    turn_events.extend(passives.check_vows(battle_state, _hp_before_dot))

    # ------------------------------------------------------------------------------
    # 9.4. Тик длительности эффектов АТАКУЮЩЕГО (конец его хода).
    # 1-ходовые баффы (cast в support → использован в attack этого же хода) тут
    # обнуляются и удаляются. Эффекты противника НЕ трогаем — они оттикают
    # в конце ЕГО собственного хода.
    # ------------------------------------------------------------------------------
    decrement_durations(battle_state, request.participant_id)
    # FEAT-190 H17: the actor's timed shields (Auromancer tide) tick on the
    # same clock as the effects he casts.
    passives.tick_shields(battle_state, request.participant_id)

    # ------------------------------------------------------------------------------
    # 9.4b. FEAT-168: яд на оружии живёт по тем же часам — убывает в конце хода
    # своего владельца. На нуле снимается, о чём сообщаем в журнал.
    # ------------------------------------------------------------------------------
    _expired_coating = _tick_weapon_coating(participant_info)
    if _expired_coating:
        turn_events.append({
            "event": "weapon_coating_expired",
            "who": request.participant_id,
            "item_id": _expired_coating.get("item_id"),
            "item_name": _expired_coating.get("name"),
        })

    # ------------------------------------------------------------------------------
    # 9.5. Проверка HP <= 0 — завершение боя при гибели участника
    # ------------------------------------------------------------------------------
    # Mark & log each newly-defeated participant exactly once (so group battles
    # don't re-log the same corpse every turn).
    _newly_defeated: List[int] = []
    for pid_str, pdata in battle_state["participants"].items():
        if pdata["hp"] <= 0 and not pdata.get("defeated"):
            pdata["defeated"] = True
            _newly_defeated.append(int(pid_str))
            turn_events.append({
                "event": "participant_defeated",
                "who": int(pid_str),
                "hp": pdata["hp"],
            })
    # FEAT-190 H25 (E14): the dead own no more turns — their Bard / Etheriad
    # rows and shields would never tick, so they go now.
    if _newly_defeated:
        turn_events.extend(passives.on_deaths(battle_state, _newly_defeated))

    # FEAT-189 H13 (D11): every HP loss inside this action is the actor's —
    # direct hits, scrolls, extra hits and the DoT ticks of effects the actor
    # owns — so every newly defeated ENEMY of the actor is the actor's kill.
    _victims = [
        v for v in _newly_defeated
        if battle_state["participants"][str(v)].get("team") != attacker_team
    ]
    if _victims:
        _kill_events, _saber_stacks = passives.on_kills(
            battle_state, request.participant_id, _victims
        )
        turn_events.extend(_kill_events)
        if _saber_stacks is not None:
            # Soft-fail inside: a lost write only resets the run bonus.
            await set_saber_run_stacks(
                battle_state.get("dungeon_session_id"),
                participant_info["character_id"],
                _saber_stacks,
            )

    # Team-based victory: a team survives while ANY member has hp > 0. The battle
    # ends only when at most one team still has a living member.
    teams_alive = {
        pdata.get("team")
        for pdata in battle_state["participants"].values()
        if pdata["hp"] > 0
    }
    battle_finished = len(teams_alive) <= 1
    winner_team = next(iter(teams_alive)) if (battle_finished and teams_alive) else None

    # ------------------------------------------------------------------------------
    # 10. Записываем ход в БД
    # ------------------------------------------------------------------------------
    new_turn_number = battle_state["turn_number"] + 1
    started_at = utc_now()
    new_deadline = started_at + timedelta(hours=settings.TURN_TIMEOUT_HOURS)
    await write_turn(
        db_session,
        battle_id=battle_id,
        actor_participant_id=request.participant_id,
        turn_number=new_turn_number,
        skills=request.skills,
        deadline_at=new_deadline,
    )

    # ------------------------------------------------------------------------------
    # 10.5. Если бой завершён — обновляем MySQL и Redis, возвращаем результат
    # ------------------------------------------------------------------------------
    if battle_finished:
        battle_rewards = await _finalize_battle(
            db_session=db_session,
            battle_id=battle_id,
            battle_state=battle_state,
            winner_team=winner_team,
            turn_events=turn_events,
            turn_number=new_turn_number,
        )

        return ActionResponse(
            ok=True,
            turn_number=new_turn_number,
            next_actor=request.participant_id,
            deadline_at=new_deadline,
            events=turn_events,
            battle_finished=True,
            winner_team=winner_team,
            rewards=battle_rewards,
        )

    # ------------------------------------------------------------------------------
    # 11. Обновляем Redis-state (turn_number, next_actor, дедлайн)
    # ------------------------------------------------------------------------------
    # Advance along the fixed turn_order (FEAT-143) — the same list the "next up"
    # preview uses — so the two never disagree. Skip the dead.
    turn_order: List[int] = [int(pid) for pid in battle_state["turn_order"]]
    current_index = turn_order.index(request.participant_id)
    next_actor_participant_id = request.participant_id
    total = len(turn_order)
    for step in range(1, total + 1):
        cand = turn_order[(current_index + step) % total]
        if battle_state["participants"][str(cand)]["hp"] > 0:
            next_actor_participant_id = cand
            break

    # The turn order wrapped ⇒ everyone still standing has acted once ⇒ the
    # first cycle is over. Works even when the initiator is already dead.
    if battle_state.get("first_cycle", False):
        next_index = turn_order.index(next_actor_participant_id)
        if next_index <= current_index:
            battle_state["first_cycle"] = False

    battle_state["turn_number"] = new_turn_number
    battle_state["next_actor"] = next_actor_participant_id
    battle_state["deadline_at"] = new_deadline.isoformat()

    await save_state(battle_id, battle_state)

    redis = await get_redis_client()

    await redis.zadd(KEY_BATTLE_TURNS.format(id=battle_id),
                     {str(new_turn_number): 1})

    # ZSET hygiene (FEAT-163): drop the previous actor's deadline member before
    # arming the next one, otherwise battle:deadlines grows without bound.
    await redis.zrem(ZSET_DEADLINES, f"{battle_id}:{request.participant_id}")
    await redis.zadd(
        ZSET_DEADLINES,
        {f"{battle_id}:{next_actor_participant_id}": deadline_epoch(new_deadline)},
    )
    await redis.publish(
        f"battle:{battle_id}:your_turn", str(next_actor_participant_id)
    )

    # Publish state_update for WS clients (FEAT-074)
    try:
        snapshot_ws = await get_cached_snapshot(redis, battle_id)
        if snapshot_ws is None:
            snap_doc_ws = await load_snapshot(battle_id)
            if snap_doc_ws:
                snapshot_ws = snap_doc_ws["participants"]
        runtime_ws = _build_runtime(battle_state)
        await redis.publish(
            f"battle:{battle_id}:state_update",
            json.dumps({"type": "battle_state", "data": {"snapshot": snapshot_ws, "runtime": runtime_ws}}),
        )
    except Exception as e:
        logger.error(f"WS publish (state_update) failed for battle {battle_id}: {e}")

    # ------------------------------------------------------------------------------
    # 12. Асинхронно сохраняем лог хода в Mongo через Celery
    # ------------------------------------------------------------------------------
    save_log.delay(battle_id, new_turn_number, turn_events)

    # ------------------------------------------------------------------------------
    # 13. Возвращаем результат
    # ------------------------------------------------------------------------------
    return ActionResponse(
        ok=True,
        turn_number=new_turn_number,
        next_actor=next_actor_participant_id,
        deadline_at=new_deadline,
        events=turn_events
    )


@router.post("/{battle_id}/action", response_model=ActionResponse)
async def make_action(
    battle_id: int,
    request: ActionRequest,
    db_session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Authenticated action endpoint for player turns."""
    return await _make_action_core(
        battle_id, request, db_session,
        skip_ownership=False, current_user=current_user,
    )


@router.get("/battles/{battle_id}/logs")
async def list_turn_logs(
    battle_id: int,
    limit: int = 50,
    db_session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Turn log of a battle — participants, co-located spectators, admins.

    FEAT-171 §5 #2: this route used to have no auth at all and leaked
    `pve_rewards` (xp/gold) and `skill_use` to anonymous callers walking
    sequential battle ids. See `battle_visibility` for the rule.
    """
    await require_battle_log_access(db_session, battle_id, current_user)

    db = get_mongo_db()
    cursor = (
        db.battle_logs
          .find({"battle_id": battle_id})
          .sort("turn_number", -1)
          .limit(limit)
    )
    docs = [doc async for doc in cursor]
    for d in docs:
        d["_id"] = str(d["_id"])
    if not docs:
        raise HTTPException(404, "Нет логов для этого боя")
    return docs

@router.get("/battles/{battle_id}/logs/{turn_number}",
            response_model=LogResponse)
async def logs_for_turn(
    battle_id: int,
    turn_number: int,
    db_session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Single turn of the battle log — same gate as the full listing."""
    await require_battle_log_access(db_session, battle_id, current_user)

    logs = await get_logs_for_turn(battle_id, turn_number)
    if not logs:
        return {"logs": []}              # возвращаем пустой список, не 404
    return {"logs": logs}

# ---------------------------------------------------------------------------
# PvP: "Character in battle" check (Task 1.3)
# ---------------------------------------------------------------------------
@router.get("/character/{character_id}/in-battle", response_model=InBattleResponse)
async def check_character_in_battle(
    character_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Check if a character is currently in an active battle (no auth — internal)."""
    battle_id = await get_active_battle_for_character(db, character_id)
    if battle_id:
        return InBattleResponse(in_battle=True, battle_id=battle_id)
    return InBattleResponse(in_battle=False)


# ---------------------------------------------------------------------------
# PvP: Send invitation (Task 1.4)
# ---------------------------------------------------------------------------
PVP_INVITE_EXPIRY_HOURS = 3


async def _get_character_info(db: AsyncSession, character_id: int) -> dict | None:
    """Fetch basic character info from shared DB."""
    result = await db.execute(
        text("SELECT id, user_id, current_location_id, level FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )
    row = result.fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "user_id": row[1],
        "current_location_id": row[2],
        "level": row[3],
    }


async def _get_character_name(db: AsyncSession, character_id: int) -> str:
    """Fetch character name from shared DB."""
    result = await db.execute(
        text("SELECT name FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )
    row = result.fetchone()
    return row[0] if row else f"Персонаж #{character_id}"


async def _get_character_profile_info(db: AsyncSession, character_id: int) -> dict:
    """Fetch character name, avatar, level from shared DB."""
    result = await db.execute(
        text("SELECT name, avatar, level FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )
    row = result.fetchone()
    if not row:
        return {"name": f"Персонаж #{character_id}", "avatar": None, "level": 0}
    return {"name": row[0], "avatar": row[1], "level": row[2]}


@router.post("/pvp/invite", response_model=PvpInviteResponse, status_code=201)
async def send_pvp_invitation(
    req: PvpInviteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Send a PvP duel invitation (training or death duel)."""
    # Validate battle_type
    if req.battle_type not in ("pvp_training", "pvp_death"):
        raise HTTPException(400, "Недопустимый тип боя")

    # Cannot invite yourself
    if req.initiator_character_id == req.target_character_id:
        raise HTTPException(400, "Вы не можете вызвать самого себя")

    # Ownership check
    initiator = await _get_character_info(db, req.initiator_character_id)
    if not initiator:
        raise HTTPException(404, "Персонаж не найден")
    if initiator["user_id"] != current_user.id:
        raise HTTPException(403, "Вы должны использовать своего персонажа")

    # Target exists
    target = await _get_character_info(db, req.target_character_id)
    if not target:
        raise HTTPException(404, "Целевой персонаж не найден")

    # Same location
    if initiator["current_location_id"] != target["current_location_id"]:
        raise HTTPException(400, "Персонажи должны находиться в одной локации")

    # Not in battle
    if await get_active_battle_for_character(db, req.initiator_character_id):
        raise HTTPException(400, "Персонаж уже в бою")
    if await get_active_battle_for_character(db, req.target_character_id):
        raise HTTPException(400, "Целевой персонаж уже в бою")
    await _ensure_not_activity_locked(db, req.initiator_character_id)
    await _ensure_not_activity_locked(db, req.target_character_id, subject="Цель")

    # FEAT-239: no duel with a character of the own account (before the gate is consumed).
    if await account_links.characters_share_account(db, req.initiator_character_id, req.target_character_id):
        raise HTTPException(403, account_links.FIGHT_MESSAGE)

    # No duplicate pending invitation
    dup_result = await db.execute(
        text("""
            SELECT id FROM pvp_invitations
            WHERE initiator_character_id = :init_id
              AND target_character_id = :target_id
              AND status = 'pending'
            LIMIT 1
        """),
        {"init_id": req.initiator_character_id, "target_id": req.target_character_id},
    )
    if dup_result.fetchone():
        raise HTTPException(409, "У вас уже есть активное приглашение для этого игрока")

    # Phase 2 validations for pvp_death (level 30+, not safe location)
    if req.battle_type == "pvp_death":
        if initiator["level"] < 30 or target["level"] < 30:
            raise HTTPException(400, "Оба персонажа должны быть 30+ уровня для смертельного боя")
        loc_result = await db.execute(
            text("SELECT marker_type FROM Locations WHERE id = :lid"),
            {"lid": initiator["current_location_id"]},
        )
        loc_row = loc_result.fetchone()
        if loc_row and loc_row[0] == "safe":
            raise HTTPException(400, "Смертельный бой невозможен на безопасной локации")

    # FEAT-237 stage 3: a challenge needs a «Вызов на бой» post naming the target (consumed).
    if not await _consume_action_gate(
        req.initiator_character_id, initiator["current_location_id"],
        DUEL_GATE_TYPE, req.target_character_id,
    ):
        raise HTTPException(403, DUEL_GATE_MESSAGE)

    # Create invitation
    from datetime import timedelta
    expires_at = datetime.utcnow() + timedelta(hours=PVP_INVITE_EXPIRY_HOURS)
    invitation = PvpInvitation(
        initiator_character_id=req.initiator_character_id,
        target_character_id=req.target_character_id,
        location_id=initiator["current_location_id"],
        battle_type=req.battle_type,
        status=PvpInvitationStatus.pending,
        expires_at=expires_at,
    )
    db.add(invitation)
    await db.commit()
    await db.refresh(invitation)

    # Send notification to target user
    initiator_name = await _get_character_name(db, req.initiator_character_id)
    battle_type_label = "тренировочный бой" if req.battle_type == "pvp_training" else "смертельный бой"
    await publish_notification(
        target_user_id=target["user_id"],
        message=f"{initiator_name} вызывает вас на {battle_type_label}!",
        ws_type="pvp_invitation",
        ws_data={
            "invitation_id": invitation.id,
            "initiator_name": initiator_name,
            "battle_type": req.battle_type,
        },
    )

    return PvpInviteResponse(
        invitation_id=invitation.id,
        initiator_character_id=invitation.initiator_character_id,
        target_character_id=invitation.target_character_id,
        battle_type=invitation.battle_type,
        status=invitation.status.value if hasattr(invitation.status, 'value') else invitation.status,
        expires_at=invitation.expires_at,
    )


# ---------------------------------------------------------------------------
# Party-vs-party helpers (FEAT-144 Ф4): a PvP side is the character's co-located
# available squad when they lead a party, otherwise just the character.
# ---------------------------------------------------------------------------
async def _party_active_members_data(character_id: int, location_id: int) -> dict:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{settings.PARTY_SERVICE_URL}/party/internal/active-members",
                params={"character_id": character_id, "location_id": location_id},
                headers=_internal_token_headers(),
            )
            if resp.status_code == 200:
                return resp.json()
    except Exception as e:
        logger.warning(f"party active-members failed: {e}")
    return {}


async def _filter_available(db, character_ids: list) -> list:
    """Drop characters who are busy — gathering (FEAT-144 Ф3) or already in a battle."""
    gathering = set()
    if character_ids:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                gresp = await client.post(
                    f"{settings.LOCATIONS_SERVICE_URL}/locations/internal/gathering-status",
                    json={"character_ids": character_ids},
                    headers=_internal_token_headers(),
                )
                if gresp.status_code == 200:
                    gathering = set(gresp.json().get("gathering_character_ids", []))
        except Exception as e:
            logger.warning(f"gathering-status check failed: {e}")
    out = []
    for cid in character_ids:
        if cid in gathering:
            continue
        if await get_active_battle_for_character(db, cid):
            continue
        if await _is_activity_locked(db, cid):  # FEAT-175
            continue
        out.append(cid)
    return out


async def _pvp_side_roster(db, char_id: int, location_id: int) -> list:
    """The battle side for `char_id`: their co-located available squad when they
    are a party leader, otherwise a solo [char_id]."""
    data = await _party_active_members_data(char_id, location_id)
    if data.get("party_id") and data.get("leader_character_id") == char_id:
        mates = await _filter_available(
            db, [m for m in data.get("member_character_ids", []) if m != char_id]
        )
        return [char_id] + mates[: settings.BATTLE_MAX_TEAM_SIZE - 1]
    return [char_id]


async def _pvp_rosters(db, a: int, a_loc, b: int, b_loc) -> tuple:
    """FEAT-239: both PvP sides; auto-pulled squadmates who share an account with the other side are
    skipped silently (the two leaders were checked by the caller)."""
    team0 = await _pvp_side_roster(db, a, a_loc)
    team1 = await _pvp_side_roster(db, b, b_loc)
    team1 = [b] + await account_links.drop_conflicting(db, team1[1:], team0)
    team0 = [a] + await account_links.drop_conflicting(db, team0[1:], team1)
    return team0, team1


# ---------------------------------------------------------------------------
# PvP: Respond to invitation (Task 1.4)
# ---------------------------------------------------------------------------
@router.post("/pvp/invite/{invitation_id}/respond", response_model=PvpRespondAcceptResponse)
async def respond_to_pvp_invitation(
    invitation_id: int,
    req: PvpRespondRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Accept or decline a PvP duel invitation."""
    if req.action not in ("accept", "decline"):
        raise HTTPException(400, "Действие должно быть 'accept' или 'decline'")

    # Fetch invitation
    result = await db.execute(
        text("SELECT * FROM pvp_invitations WHERE id = :iid"),
        {"iid": invitation_id},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(404, "Приглашение не найдено")

    inv_id = row[0]
    init_char_id = row[1]
    target_char_id = row[2]
    location_id = row[3]
    inv_battle_type = row[4]
    inv_status = row[5]
    inv_expires_at = row[7]

    # Must be pending
    if inv_status != "pending":
        raise HTTPException(400, "Приглашение уже было обработано")

    # Check expiry
    if datetime.utcnow() > inv_expires_at:
        await db.execute(
            text("UPDATE pvp_invitations SET status = 'expired' WHERE id = :iid"),
            {"iid": invitation_id},
        )
        await db.commit()
        raise HTTPException(400, "Приглашение истекло")

    # Must be the target character's owner
    target = await _get_character_info(db, target_char_id)
    if not target or target["user_id"] != current_user.id:
        raise HTTPException(403, "Это приглашение адресовано другому игроку")

    initiator_name = await _get_character_name(db, init_char_id)
    target_name = await _get_character_name(db, target_char_id)
    initiator = await _get_character_info(db, init_char_id)

    if req.action == "decline":
        await db.execute(
            text("UPDATE pvp_invitations SET status = 'declined' WHERE id = :iid"),
            {"iid": invitation_id},
        )
        await db.commit()

        # Notify initiator
        if initiator:
            await publish_notification(
                target_user_id=initiator["user_id"],
                message=f"{target_name} отклонил ваш вызов на бой.",
            )

        return PvpRespondAcceptResponse(
            invitation_id=invitation_id,
            status="declined",
        )

    # --- ACCEPT ---
    # Re-validate: same location, not in battle
    if not initiator:
        raise HTTPException(400, "Персонаж инициатора не найден")
    if initiator["current_location_id"] != target["current_location_id"]:
        raise HTTPException(400, "Персонажи должны находиться в одной локации")
    if await get_active_battle_for_character(db, init_char_id):
        raise HTTPException(400, "Персонаж инициатора уже в бою")
    if await get_active_battle_for_character(db, target_char_id):
        raise HTTPException(400, "Персонаж уже в бою")
    await _ensure_not_activity_locked(db, init_char_id, subject="Персонаж инициатора")
    await _ensure_not_activity_locked(db, target_char_id)
    # FEAT-239: an invitation between two characters of one account (made before the rule / FEAT-240) is
    # cancelled instead of starting a battle.
    if await account_links.characters_share_account(db, init_char_id, target_char_id):
        await db.execute(
            text("UPDATE pvp_invitations SET status = 'cancelled' WHERE id = :iid"),
            {"iid": invitation_id},
        )
        await db.commit()
        raise HTTPException(403, account_links.FIGHT_MESSAGE)

    # Update invitation status
    await db.execute(
        text("UPDATE pvp_invitations SET status = 'accepted' WHERE id = :iid"),
        {"iid": invitation_id},
    )
    await db.commit()

    # Create battle (derive location_id from initiator). Party-vs-party (FEAT-144
    # Ф4): each side expands to the character's co-located available squad when
    # they lead a party, otherwise stays solo.
    pvp_location_id = initiator["current_location_id"] if initiator else None
    bt = BattleType(inv_battle_type)
    team0, team1 = await _pvp_rosters(db, init_char_id, pvp_location_id,
                                      target_char_id, target["current_location_id"])
    battle_obj, participant_objs = await create_battle(
        db,
        player_ids=team0 + team1,
        teams=[0] * len(team0) + [1] * len(team1),
        battle_type=bt,
        location_id=pvp_location_id,
    )

    # Initialize Redis state (same pattern as create_battle_endpoint)
    from datetime import timedelta
    first_actor_pid = participant_objs[0].id
    deadline = utc_now() + timedelta(hours=settings.TURN_TIMEOUT_HOURS)

    participants_info = []
    for p in participant_objs:
        participants_info.append(
            await build_participant_info(p.character_id, p.id)
        )

    participants_payload = [
        _participant_payload(snap, participant_objs) for snap in participants_info
    ]

    await save_snapshot(battle_obj.id, participants_info)
    rds = await get_redis_client()
    await cache_snapshot(rds, battle_obj.id, participants_info)

    await init_battle_state(
        battle_id=battle_obj.id,
        participants_payload=participants_payload,
        first_actor_participant_id=first_actor_pid,
        deadline_at=deadline,
        location_id=pvp_location_id,
    )
    await rds.zadd(KEY_BATTLE_TURNS.format(id=battle_obj.id), {"0": 1})

    # Notify initiator about acceptance
    battle_type_label = "тренировочный бой" if inv_battle_type == "pvp_training" else "смертельный бой"
    await publish_notification(
        target_user_id=initiator["user_id"],
        message=f"{target_name} принял ваш вызов на {battle_type_label}! Бой начинается.",
        ws_type="pvp_battle_start",
        ws_data={
            "battle_id": battle_obj.id,
            "location_id": pvp_location_id,
            "opponent_name": target_name,
            "battle_type": inv_battle_type,
        },
    )
    # Also notify target (the acceptor) with battle start info
    await publish_notification(
        target_user_id=target["user_id"],
        message=f"Бой с {initiator_name} начинается!",
        ws_type="pvp_battle_start",
        ws_data={
            "battle_id": battle_obj.id,
            "location_id": pvp_location_id,
            "opponent_name": initiator_name,
            "battle_type": inv_battle_type,
        },
    )

    return PvpRespondAcceptResponse(
        invitation_id=invitation_id,
        status="accepted",
        battle_id=battle_obj.id,
        battle_url=f"/battle/{battle_obj.id}",
    )


# ---------------------------------------------------------------------------
# PvP: Get pending invitations (Task 1.4)
# ---------------------------------------------------------------------------
@router.get("/pvp/invitations/pending", response_model=PendingInvitationsResponse)
async def get_pending_invitations(
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Get all pending PvP invitations for the current user."""
    # Get all character IDs owned by the current user
    char_result = await db.execute(
        text("SELECT id FROM characters WHERE user_id = :uid"),
        {"uid": current_user.id},
    )
    user_char_ids = [r[0] for r in char_result.fetchall()]
    if not user_char_ids:
        return PendingInvitationsResponse(incoming=[], outgoing=[])

    # Incoming invitations (user is target)
    placeholders = ", ".join(f":c{i}" for i in range(len(user_char_ids)))
    params = {f"c{i}": cid for i, cid in enumerate(user_char_ids)}

    incoming_result = await db.execute(
        text(f"""
            SELECT id, initiator_character_id, battle_type, created_at, expires_at
            FROM pvp_invitations
            WHERE target_character_id IN ({placeholders})
              AND status = 'pending'
              AND expires_at > NOW()
            ORDER BY created_at DESC
        """),
        params,
    )
    incoming_rows = incoming_result.fetchall()

    incoming = []
    for row in incoming_rows:
        profile = await _get_character_profile_info(db, row[1])
        incoming.append(IncomingInvitation(
            invitation_id=row[0],
            initiator_character_id=row[1],
            initiator_name=profile["name"],
            initiator_avatar=profile["avatar"],
            initiator_level=profile["level"],
            battle_type=row[2],
            created_at=row[3],
            expires_at=row[4],
        ))

    # Outgoing invitations (user is initiator)
    outgoing_result = await db.execute(
        text(f"""
            SELECT id, target_character_id, battle_type, status, created_at
            FROM pvp_invitations
            WHERE initiator_character_id IN ({placeholders})
              AND status = 'pending'
              AND expires_at > NOW()
            ORDER BY created_at DESC
        """),
        params,
    )
    outgoing_rows = outgoing_result.fetchall()

    outgoing = []
    for row in outgoing_rows:
        target_name = await _get_character_name(db, row[1])
        outgoing.append(OutgoingInvitation(
            invitation_id=row[0],
            target_character_id=row[1],
            target_name=target_name,
            battle_type=row[2],
            status=row[3],
            created_at=row[4],
        ))

    return PendingInvitationsResponse(incoming=incoming, outgoing=outgoing)


# ---------------------------------------------------------------------------
# PvP: Cancel invitation (Task 1.4)
# ---------------------------------------------------------------------------
@router.delete("/pvp/invite/{invitation_id}", response_model=CancelInvitationResponse)
async def cancel_pvp_invitation(
    invitation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Cancel a pending PvP invitation (only initiator can cancel)."""
    result = await db.execute(
        text("SELECT id, initiator_character_id, status FROM pvp_invitations WHERE id = :iid"),
        {"iid": invitation_id},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(404, "Приглашение не найдено")

    if row[2] != "pending":
        raise HTTPException(400, "Приглашение уже было обработано")

    # Verify ownership of initiator character
    init_info = await _get_character_info(db, row[1])
    if not init_info or init_info["user_id"] != current_user.id:
        raise HTTPException(403, "Вы можете отменять только свои приглашения")

    await db.execute(
        text("UPDATE pvp_invitations SET status = 'cancelled' WHERE id = :iid"),
        {"iid": invitation_id},
    )
    await db.commit()

    return CancelInvitationResponse(invitation_id=invitation_id, status="cancelled")


# ---------------------------------------------------------------------------
# PvP: instant attack (`POST /battles/pvp/attack`) was REMOVED in FEAT-237 stage 3 —
# it bypassed the `pvp` post gate. «Напасть» goes through `POST /battles/pvp/forced-request`.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Battle History endpoint (FEAT-065)
# ---------------------------------------------------------------------------
@router.get("/history/{character_id}", response_model=BattleHistoryResponse)
async def get_battle_history(
    character_id: int,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=50),
    battle_type: str | None = Query(None),
    result: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Public endpoint: paginated battle history with stats for a character."""
    # Build WHERE clause for filtered history query
    conditions = ["character_id = :cid"]
    params: dict = {"cid": character_id}

    if battle_type:
        conditions.append("battle_type = :bt")
        params["bt"] = battle_type
    if result:
        conditions.append("result = :res")
        params["res"] = result

    where = " AND ".join(conditions)

    # Stats query — PvP only (pvp_training, pvp_death, pvp_attack)
    stats_result = await db.execute(
        text("""
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN result = 'victory' THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN result = 'defeat' THEN 1 ELSE 0 END) as losses
            FROM battle_history
            WHERE character_id = :cid AND battle_type != 'pve'
        """),
        {"cid": character_id},
    )
    stats_row = stats_result.fetchone()
    total = stats_row[0] or 0
    wins = stats_row[1] or 0
    losses = stats_row[2] or 0
    winrate = round((wins / total) * 100, 1) if total > 0 else 0.0

    # Count query (with filters)
    count_result = await db.execute(
        text(f"SELECT COUNT(*) FROM battle_history WHERE {where}"),
        params,
    )
    total_count = count_result.scalar() or 0
    total_pages = max(1, (total_count + per_page - 1) // per_page)

    # Paginated history query
    offset = (page - 1) * per_page
    rows = await db.execute(
        text(f"""
            SELECT battle_id, opponent_names, opponent_character_ids,
                   battle_type, result, finished_at
            FROM battle_history
            WHERE {where}
            ORDER BY finished_at DESC
            LIMIT :limit OFFSET :offset
        """),
        {**params, "limit": per_page, "offset": offset},
    )

    history = []
    for row in rows.fetchall():
        raw_names = row[1]
        raw_ids = row[2]
        opp_names = raw_names if isinstance(raw_names, list) else (json.loads(raw_names) if isinstance(raw_names, str) else [])
        opp_ids = raw_ids if isinstance(raw_ids, list) else (json.loads(raw_ids) if isinstance(raw_ids, str) else [])
        history.append(BattleHistoryItem(
            battle_id=row[0],
            opponent_names=opp_names,
            opponent_character_ids=opp_ids,
            battle_type=row[3],
            result=row[4],
            finished_at=row[5],
        ))

    return BattleHistoryResponse(
        history=history,
        stats=BattleStats(total=total, wins=wins, losses=losses, winrate=winrate),
        page=page,
        per_page=per_page,
        total_count=total_count,
        total_pages=total_pages,
    )


# ---------------------------------------------------------------------------
# Admin endpoints — battle monitor (FEAT-067)
# ---------------------------------------------------------------------------

@router.get("/admin/active", response_model=AdminBattleListResponse)
async def admin_list_active_battles(
    battle_type: str | None = Query(default=None, description="Filter by battle type"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    """List all active battles (pending / in_progress) with participant info."""

    # Build WHERE clause
    where = "b.status IN ('pending', 'in_progress')"
    params: dict = {}
    if battle_type:
        where += " AND b.battle_type = :bt"
        params["bt"] = battle_type

    # Total count
    count_result = await db.execute(
        text(f"SELECT COUNT(*) FROM battles b WHERE {where}"),
        params,
    )
    total = count_result.scalar() or 0

    # Paginated battle IDs
    offset = (page - 1) * per_page
    battles_result = await db.execute(
        text(f"""
            SELECT b.id, b.status, b.battle_type, b.created_at, b.updated_at
            FROM battles b
            WHERE {where}
            ORDER BY b.created_at DESC
            LIMIT :lim OFFSET :off
        """),
        {**params, "lim": per_page, "off": offset},
    )
    battle_rows = battles_result.fetchall()

    if not battle_rows:
        return AdminBattleListResponse(battles=[], total=total, page=page, per_page=per_page)

    # Collect battle IDs and fetch participants + character info
    battle_ids = [r[0] for r in battle_rows]
    placeholders = ", ".join(f":bid{i}" for i in range(len(battle_ids)))
    bid_params = {f"bid{i}": bid for i, bid in enumerate(battle_ids)}

    parts_result = await db.execute(
        text(f"""
            SELECT bp.battle_id, bp.id AS participant_id, bp.character_id, bp.team,
                   c.name, c.level, c.is_npc
            FROM battle_participants bp
            JOIN characters c ON c.id = bp.character_id
            WHERE bp.battle_id IN ({placeholders})
            ORDER BY bp.battle_id, bp.id
        """),
        bid_params,
    )
    part_rows = parts_result.fetchall()

    # Group participants by battle_id
    parts_by_battle: dict[int, list[AdminBattleParticipant]] = {}
    for pr in part_rows:
        bid = pr[0]
        parts_by_battle.setdefault(bid, []).append(
            AdminBattleParticipant(
                participant_id=pr[1],
                character_id=pr[2],
                team=pr[3],
                character_name=pr[4] or f"Персонаж #{pr[2]}",
                level=pr[5] or 1,
                is_npc=bool(pr[6]),
            )
        )

    battles = []
    for br in battle_rows:
        battles.append(AdminBattleListItem(
            id=br[0],
            status=br[1],
            battle_type=br[2],
            created_at=br[3],
            updated_at=br[4],
            participants=parts_by_battle.get(br[0], []),
        ))

    return AdminBattleListResponse(battles=battles, total=total, page=page, per_page=per_page)


@router.get("/admin/{battle_id}/state", response_model=AdminBattleStateResponse)
async def admin_get_battle_state(
    battle_id: int,
    db: AsyncSession = Depends(get_db),
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    """Get full battle state for admin viewing (no ownership check)."""

    # Verify battle exists in MySQL
    battle = await get_battle(db, battle_id)
    if not battle:
        raise HTTPException(status_code=404, detail="Бой не найден")

    battle_dict = {
        "id": battle.id,
        "status": battle.status.value if hasattr(battle.status, "value") else str(battle.status),
        "battle_type": battle.battle_type.value if hasattr(battle.battle_type, "value") else str(battle.battle_type),
        "created_at": battle.created_at.isoformat() if battle.created_at else None,
    }

    # Load Redis state
    state = await load_state(battle_id)
    has_redis_state = state is not None

    # Load snapshot from Redis cache or MongoDB fallback
    rds = await get_redis_client()
    snapshot = await get_cached_snapshot(rds, battle_id)
    if snapshot is None:
        snap_doc = await load_snapshot(battle_id)
        if snap_doc:
            snapshot = snap_doc.get("participants")
            if snapshot:
                await cache_snapshot(rds, battle_id, snapshot)

    runtime = None
    if state is not None:
        runtime = {
            "turn_number": state["turn_number"],
            "deadline_at": state["deadline_at"],
            "current_actor": state["next_actor"],
            "next_actor": next_pid_after(state["next_actor"], state["turn_order"], state["participants"]),
            "first_actor": state["first_actor"],
            "turn_order": state["turn_order"],
        "first_cycle": state.get("first_cycle", False),
            "total_turns": state.get("total_turns", 0),
            "last_turn": state.get("last_turn", 0),
            "participants": {
                pid: {
                    "hp": state["participants"][pid]["hp"],
                    "mana": state["participants"][pid]["mana"],
                    "energy": state["participants"][pid]["energy"],
                    "stamina": state["participants"][pid]["stamina"],
                    "max_hp": state["participants"][pid].get("max_hp", 0),
                    # FEAT-190 E20: total passive shield (0 for old states).
                    "shield": passives.shield_total(state["participants"][pid]),
                    "max_mana": state["participants"][pid].get("max_mana", 0),
                    "max_energy": state["participants"][pid].get("max_energy", 0),
                    "max_stamina": state["participants"][pid].get("max_stamina", 0),
                    "cooldowns": state["participants"][pid]["cooldowns"],
                    "fast_slots": state["participants"][pid].get("fast_slots", []),
                    "team": state["participants"][pid]["team"],
                    "character_id": state["participants"][pid]["character_id"],
                }
                for pid in state["participants"]
            },
            "active_effects": state.get("active_effects", {}),
        }

    return AdminBattleStateResponse(
        battle=battle_dict,
        snapshot=snapshot,
        runtime=runtime,
        has_redis_state=has_redis_state,
    )


async def _force_finish_battle(
    db: AsyncSession,
    battle_id: int,
    state: Dict | None,
    reason: str | None = None,
) -> None:
    """Force-finish a battle: no winner, no rewards, no PvP consequences.

    Extracted from `admin_force_finish_battle` (FEAT-163 T6) so the turn-timeout
    sweeper can abandon-finish a battle whose Redis state has expired through the
    same path the admin button takes. The caller validates the battle and loads
    `state`; `state=None` means the Redis state is gone, in which case the final
    resource sync is impossible (there are no resources left to read) and the
    deadline ZSET members are enumerated from MySQL instead.

    `reason` is recorded in the service log only; nothing player-facing is emitted
    here yet.
    """

    # 3. Sync final resources back to character_attributes (if Redis state exists)
    if state:
        for pid_str, pdata in state["participants"].items():
            char_id = pdata["character_id"]
            try:
                await _sync_final_resources(db, char_id, pdata)
                logger.info(f"Force-finish: ресурсы персонажа {char_id} синхронизированы")
            except Exception as e:
                logger.error(f"Force-finish: не удалось синхронизировать ресурсы персонажа {char_id}: {e}")

    # 4. Set battle status to 'finished' in MySQL
    await finish_battle(db, battle_id)

    # 4.5. Auto-reject all pending join requests
    await _auto_reject_pending_join_requests(db, battle_id)

    # 5. Clean up Redis state and deadlines
    redis_client = await get_redis_client()
    await redis_client.delete(state_key(battle_id))

    # Clean up deadline ZSET entries. When the Redis state has expired the
    # participant ids are still recoverable from MySQL — without this the
    # members leak forever, because nothing else ever enumerates them
    # (FEAT-163 T6).
    if state:
        participant_ids = [int(pid_str) for pid_str in state["participants"]]
    else:
        rows = (await db.execute(
            text("SELECT id FROM battle_participants WHERE battle_id = :bid"),
            {"bid": battle_id},
        )).fetchall()
        participant_ids = [row[0] for row in rows]
        logger.info(
            "Force-finish: Redis state for battle %s is gone; %d participant(s) "
            "enumerated from MySQL for deadline cleanup",
            battle_id, len(participant_ids),
        )
    for pid in participant_ids:
        await redis_client.zrem(ZSET_DEADLINES, f"{battle_id}:{pid}")

    # Clean up snapshot and turns keys
    await redis_client.delete(f"battle:{battle_id}:snapshot")
    await redis_client.delete(f"battle:{battle_id}:turns")

    # 6. Publish force-finish event via Pub/Sub to notify connected clients
    await redis_client.publish(
        f"battle:{battle_id}:your_turn",
        "force_finished",
    )

    # 7. Autobattle cleanup: with Redis state deleted, autobattle-service
    # will get 404 on next state fetch and stop acting for this battle.
    # No explicit deregistration needed.

    # FEAT-175: an aborted dungeon battle must not leave the run stuck.
    await _notify_dungeon_battle_end(db, battle_id, None, state, aborted=True)
    # FEAT-198: an aborted guard battle sends the encounter back to the player's choice.
    await _notify_law_battle_end(db, battle_id, None, aborted=True)
    # FEAT-211: an aborted caravan raid releases the caravan (no loot).
    await _notify_caravan_battle_end(db, battle_id, None, aborted=True)
    # FEAT-214: an aborted sea raid releases the ship hold and despawns the monsters.
    await _notify_sea_battle_end(db, battle_id, None, aborted=True)
    # FEAT-217: an aborted boarding battle settles its group as aborted.
    await _notify_sea_boarding_end(db, battle_id, None, aborted=True)

    logger.info("Battle %s force-finished (reason=%s)", battle_id, reason)


@router.post("/admin/{battle_id}/force-finish", response_model=AdminForceFinishResponse)
async def admin_force_finish_battle(
    battle_id: int,
    db: AsyncSession = Depends(get_db),
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    """Force-finish a battle: no winner, no rewards, no PvP consequences."""

    # 1. Validate battle exists and is active
    battle = await get_battle(db, battle_id)
    if not battle:
        raise HTTPException(status_code=404, detail="Бой не найден")

    battle_status = battle.status.value if hasattr(battle.status, "value") else str(battle.status)
    if battle_status in ("finished", "forfeit"):
        raise HTTPException(status_code=400, detail="Бой уже завершён")

    # 2. Load Redis state (may be None if expired)
    state = await load_state(battle_id)

    await _force_finish_battle(db, battle_id, state, reason="Принудительно завершён администратором")

    logger.info(f"Battle {battle_id} force-finished by admin {_admin.username}")

    return AdminForceFinishResponse(
        ok=True,
        battle_id=battle_id,
        message="Бой принудительно завершён",
    )


# ---------------------------------------------------------------------------
# Admin freeze / unfreeze (FEAT-163, 3.12-3.13, 3.15)
# ---------------------------------------------------------------------------
def _validate_pause_reason(raw: str | None) -> str:
    """Strip, reject control characters, fall back to the default reason."""
    reason = (raw or "").strip()
    if not reason:
        return ADMIN_FREEZE_DEFAULT_REASON
    if any(ch < " " or ch == "" for ch in reason):
        raise HTTPException(
            status_code=400,
            detail="Причина содержит недопустимые символы",
        )
    if len(reason) > PAUSE_REASON_MAX_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Причина не должна быть длиннее {PAUSE_REASON_MAX_LENGTH} символов",
        )
    return reason


async def _notify_participants(db: AsyncSession, battle_id: int, message: str, ws_type: str) -> None:
    """Notify every non-NPC participant of a battle (non-fatal)."""
    try:
        rows = await db.execute(
            text("""
                SELECT DISTINCT c.user_id
                FROM battle_participants bp
                JOIN characters c ON bp.character_id = c.id
                WHERE bp.battle_id = :bid AND c.is_npc = 0
            """),
            {"bid": battle_id},
        )
        for row in rows.fetchall():
            try:
                await publish_notification(
                    target_user_id=row[0],
                    message=message,
                    ws_type=ws_type,
                    ws_data={"battle_id": battle_id},
                )
            except Exception as e:
                logger.error(f"Ошибка уведомления участника боя {battle_id}: {e}")
    except Exception as e:
        logger.error(f"Не удалось перечислить участников боя {battle_id}: {e}")


@router.post("/admin/{battle_id}/freeze", response_model=AdminFreezeResponse)
async def admin_freeze_battle(
    battle_id: int,
    req: AdminFreezeRequest = Body(default=AdminFreezeRequest()),
    db: AsyncSession = Depends(get_db),
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    """Freeze a battle indefinitely with an admin-typed reason."""
    battle = await get_battle(db, battle_id)
    if not battle:
        raise HTTPException(status_code=404, detail="Бой не найден")

    battle_status = battle.status.value if hasattr(battle.status, "value") else str(battle.status)
    if battle_status not in ("pending", "in_progress"):
        raise HTTPException(status_code=400, detail="Бой уже завершён")

    reason = _validate_pause_reason(req.reason if req else None)

    # Reuses the existing pause machinery: MySQL flags, Redis state mirror,
    # ZSET cleanup (the turn timer stops) and the battle_paused WS broadcast.
    await pause_battle(db, battle_id, reason=reason, by_admin=True)

    await _notify_participants(db, battle_id, reason, "battle_frozen")

    logger.info(f"Battle {battle_id} frozen by admin {_admin.username}: {reason}")

    return AdminFreezeResponse(
        ok=True,
        battle_id=battle_id,
        is_paused=True,
        reason=reason,
        message="Бой заморожен",
    )


@router.post("/admin/{battle_id}/unfreeze", response_model=AdminFreezeResponse)
async def admin_unfreeze_battle(
    battle_id: int,
    db: AsyncSession = Depends(get_db),
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    """Lift an admin freeze, reusing resume_battle_if_ready (no parallel path)."""
    battle = await get_battle(db, battle_id)
    if not battle:
        raise HTTPException(status_code=404, detail="Бой не найден")

    if not battle.is_paused:
        raise HTTPException(status_code=400, detail="Бой не приостановлен")

    # Clear the admin flag first, then let the existing resume path decide.
    await db.execute(
        text("UPDATE battles SET paused_by_admin = 0 WHERE id = :bid"),
        {"bid": battle_id},
    )
    await db.commit()

    resumed = await resume_battle_if_ready(db, battle_id)

    if not resumed:
        # A join request is still pending: the battle correctly stays paused and
        # downgrades to the join-request reason. Say so instead of no-opping.
        await pause_battle(db, battle_id, reason=JOIN_REQUEST_PAUSE_REASON, by_admin=False)
        logger.info(
            f"Battle {battle_id} unfrozen by admin {_admin.username}, "
            f"but stays paused: join request pending"
        )
        return AdminFreezeResponse(
            ok=True,
            battle_id=battle_id,
            is_paused=True,
            reason=JOIN_REQUEST_PAUSE_REASON,
            message="Бой остаётся на паузе: рассматривается заявка на присоединение",
        )

    logger.info(f"Battle {battle_id} unfrozen by admin {_admin.username}")

    return AdminFreezeResponse(
        ok=True,
        battle_id=battle_id,
        is_paused=False,
        reason=None,
        message="Бой разморожен",
    )


# ---------------------------------------------------------------------------
# Location Battles: list active battles at a location (FEAT-069 T3)
# ---------------------------------------------------------------------------
@router.get(
    "/by-location/{location_id}",
    response_model=LocationBattlesResponse,
)
async def get_battles_by_location(
    location_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Return active battles (pending/in_progress) at a given location."""
    rows = await db.execute(
        text("""
            SELECT b.id, b.status, b.battle_type, b.is_paused, b.created_at,
                   bp.id AS participant_id, bp.character_id, bp.team,
                   c.name AS character_name, c.level, c.is_npc
            FROM battles b
            JOIN battle_participants bp ON b.id = bp.battle_id
            JOIN characters c ON bp.character_id = c.id
            WHERE b.location_id = :lid
              AND b.status IN ('pending', 'in_progress')
            ORDER BY b.created_at DESC, bp.id ASC
        """),
        {"lid": location_id},
    )
    all_rows = rows.fetchall()

    # Group by battle id
    battles_map: Dict[int, dict] = {}
    for row in all_rows:
        bid = row[0]
        if bid not in battles_map:
            battles_map[bid] = {
                "id": bid,
                "status": row[1],
                "battle_type": row[2],
                "is_paused": bool(row[3]),
                "created_at": row[4],
                "participants": [],
            }
        battles_map[bid]["participants"].append(
            LocationBattleParticipant(
                participant_id=row[5],
                character_id=row[6],
                character_name=row[8],
                level=row[9],
                team=row[7],
                is_npc=bool(row[10]),
            )
        )

    battles_list = [
        LocationBattleItem(**b) for b in battles_map.values()
    ]

    return LocationBattlesResponse(battles=battles_list)


# ---------------------------------------------------------------------------
# Admin join request endpoints (FEAT-069, T6)
# NOTE: These MUST be registered BEFORE /{battle_id}/join-request* routes,
# otherwise FastAPI matches "admin" as battle_id path parameter.
# ---------------------------------------------------------------------------

@router.get("/admin/join-requests", response_model=AdminJoinRequestListResponse)
async def admin_list_join_requests(
    filter_status: str = Query(default="pending", alias="status", description="Filter by status: pending, approved, rejected"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _admin: UserRead = Depends(require_permission("battles:manage")),
):
    """List join requests with pagination and status filter (admin)."""

    # Total count
    count_result = await db.execute(
        text("""
            SELECT COUNT(*)
            FROM battle_join_requests bjr
            WHERE bjr.status = :status
        """),
        {"status": filter_status},
    )
    total = count_result.scalar() or 0

    # Paginated results with character + battle info
    offset = (page - 1) * per_page
    result = await db.execute(
        text("""
            SELECT bjr.id, bjr.battle_id, bjr.character_id,
                   c.name AS character_name, c.level AS character_level,
                   bjr.team, bjr.status, bjr.created_at,
                   b.battle_type,
                   (SELECT COUNT(*) FROM battle_participants bp WHERE bp.battle_id = bjr.battle_id) AS participants_count
            FROM battle_join_requests bjr
            JOIN characters c ON bjr.character_id = c.id
            JOIN battles b ON bjr.battle_id = b.id
            WHERE bjr.status = :status
            ORDER BY bjr.created_at DESC
            LIMIT :lim OFFSET :off
        """),
        {"status": filter_status, "lim": per_page, "off": offset},
    )
    rows = result.fetchall()

    requests = []
    for row in rows:
        status_val = row[6]
        if hasattr(status_val, "value"):
            status_val = status_val.value
        bt_val = row[8]
        if hasattr(bt_val, "value"):
            bt_val = bt_val.value
        requests.append(AdminJoinRequestItem(
            id=row[0],
            battle_id=row[1],
            character_id=row[2],
            character_name=row[3] or f"Персонаж #{row[2]}",
            character_level=row[4] or 1,
            team=row[5],
            status=status_val,
            created_at=row[7],
            battle_type=bt_val,
            battle_participants_count=row[9],
        ))

    return AdminJoinRequestListResponse(
        requests=requests, total=total, page=page, per_page=per_page
    )


@router.post(
    "/admin/join-requests/{request_id}/approve",
    response_model=AdminJoinRequestActionResponse,
)
async def admin_approve_join_request(
    request_id: int,
    db: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("battles:manage")),
):
    """Approve a join request: add player to battle, update Redis + snapshot."""

    # 1. Load request, verify pending
    req_result = await db.execute(
        text("SELECT id, battle_id, character_id, user_id, team, status FROM battle_join_requests WHERE id = :rid"),
        {"rid": request_id},
    )
    req_row = req_result.fetchone()
    if not req_row:
        raise HTTPException(404, "Заявка не найдена")

    req_status = req_row[5]
    if hasattr(req_status, "value"):
        req_status = req_status.value
    if req_status != "pending":
        raise HTTPException(400, "Заявка уже рассмотрена")

    battle_id = req_row[1]
    character_id = req_row[2]
    requester_user_id = req_row[3]
    team = req_row[4]

    # 2. Load battle, verify active
    battle = await get_battle(db, battle_id)
    if not battle:
        raise HTTPException(404, "Бой не найден")

    battle_status = battle.status.value if hasattr(battle.status, "value") else str(battle.status)
    if battle_status in ("finished", "forfeit"):
        raise HTTPException(400, "Бой уже завершён")

    # FEAT-175: the joiner may have entered a dungeon / been knocked out since.
    await _ensure_not_activity_locked(db, character_id)

    # FEAT-239: re-check — a character of the joiner's account may have entered meanwhile (or FEAT-240 links).
    own_conflict = await _same_account_participant_team(db, battle_id, character_id)
    if own_conflict is not None:
        await db.execute(
            text("UPDATE battle_join_requests SET status = 'rejected', reviewed_at = :now, reviewed_by = :aid "
                 "WHERE id = :rid"),
            {"now": datetime.utcnow(), "aid": admin.id, "rid": request_id},
        )
        await db.commit()
        raise HTTPException(409, _join_conflict_message(own_conflict, team))

    # 3. Update request status
    now = datetime.utcnow()
    await db.execute(
        text("""
            UPDATE battle_join_requests
            SET status = 'approved', reviewed_at = :now, reviewed_by = :admin_id
            WHERE id = :rid
        """),
        {"now": now, "admin_id": admin.id, "rid": request_id},
    )
    await db.commit()

    # 4. Create BattleParticipant in MySQL
    new_participant = BattleParticipant(
        battle_id=battle_id,
        character_id=character_id,
        team=team,
        joined_at=datetime.utcnow(),  # FEAT-164: late joiner's own busy start
    )
    db.add(new_participant)
    await db.commit()
    await db.refresh(new_participant)
    participant_id = new_participant.id

    # 5. Build participant info (attributes, skills, fast_slots)
    participant_info = await build_participant_info(character_id, participant_id)

    # 6. Update Redis state: add participant to participants dict + turn_order
    state = await load_state(battle_id)
    if state:
        attr = participant_info["attributes"]
        state["participants"][str(participant_id)] = {
            "character_id": character_id,
            "team": team,
            "hp": attr["current_health"],
            "mana": attr["current_mana"],
            "energy": attr["current_energy"],
            "stamina": attr["current_stamina"],
            "max_hp": attr["max_health"],
            "max_mana": attr["max_mana"],
            "max_energy": attr["max_energy"],
            "max_stamina": attr["max_stamina"],
            "fast_slots": participant_info["fast_slots"],
            "cooldowns": {},
            "total_damage_dealt": 0,
            "total_damage_received": 0,
            "equipment_durability": participant_info.get("equipment_durability", {}),
            # FEAT-188: the joiner's subclass passive (snapshot carries display data).
            "passive_key": _passive_key_of(participant_info),
            # FEAT-189: NPC flag + passive state (Saber run seed in a dungeon).
            "is_npc": bool(participant_info.get("is_npc")),
            "passive_state": await _saber_seed(
                participant_info, state.get("dungeon_session_id")
            ),
        }
        state["turn_order"].append(participant_id)
        await save_state(battle_id, state)

    # 7. Update snapshot in MongoDB and Redis cache
    rds = await get_redis_client()
    snapshot = await get_cached_snapshot(rds, battle_id)
    if snapshot is None:
        snap_doc = await load_snapshot(battle_id)
        if snap_doc:
            snapshot = snap_doc.get("participants")

    if snapshot is not None:
        # snapshot is a list of participant dicts
        snapshot.append(participant_info)
        # Update MongoDB
        mongo_db = get_mongo_db("game")
        await mongo_db.battle_snapshots.update_one(
            {"battle_id": battle_id},
            {"$set": {"participants": snapshot}},
        )
        # Update Redis cache
        await cache_snapshot(rds, battle_id, snapshot)

    # 8. Register autobattle if NPC
    try:
        is_npc_result = await db.execute(
            text("SELECT is_npc FROM characters WHERE id = :cid"),
            {"cid": character_id},
        )
        npc_row = is_npc_result.fetchone()
        if npc_row and npc_row[0]:
            autobattle_url = os.environ.get(
                "AUTOBATTLE_SERVICE_URL", "http://autobattle-service:8011"
            )
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(
                    f"{autobattle_url}/autobattle/register",
                    json={
                        "battle_id": battle_id,
                        "participant_id": participant_id,
                    },
                )
    except Exception as e:
        logger.error(f"Ошибка регистрации автобоя для NPC participant {participant_id}: {e}")

    # 9. Notify the requester
    try:
        await publish_notification(
            target_user_id=requester_user_id,
            message="Ваша заявка одобрена! Вы присоединились к бою.",
            ws_type="join_request_approved",
            ws_data={"battle_id": battle_id, "request_id": request_id},
        )
    except Exception as e:
        logger.error(f"Ошибка уведомления при одобрении заявки: {e}")

    # 10. Resume battle if no more pending requests
    await resume_battle_if_ready(db, battle_id)

    logger.info(f"Join request {request_id} approved by admin {admin.username}, participant {participant_id} added to battle {battle_id}")

    return AdminJoinRequestActionResponse(
        ok=True,
        request_id=request_id,
        message="Заявка одобрена, игрок добавлен в бой",
    )


@router.post(
    "/admin/join-requests/{request_id}/reject",
    response_model=AdminJoinRequestActionResponse,
)
async def admin_reject_join_request(
    request_id: int,
    db: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("battles:manage")),
):
    """Reject a join request and notify the requester."""

    # 1. Load request, verify pending
    req_result = await db.execute(
        text("SELECT id, battle_id, user_id, status FROM battle_join_requests WHERE id = :rid"),
        {"rid": request_id},
    )
    req_row = req_result.fetchone()
    if not req_row:
        raise HTTPException(404, "Заявка не найдена")

    req_status = req_row[3]
    if hasattr(req_status, "value"):
        req_status = req_status.value
    if req_status != "pending":
        raise HTTPException(400, "Заявка уже рассмотрена")

    battle_id = req_row[1]
    requester_user_id = req_row[2]

    # 2. Update request status
    now = datetime.utcnow()
    await db.execute(
        text("""
            UPDATE battle_join_requests
            SET status = 'rejected', reviewed_at = :now, reviewed_by = :admin_id
            WHERE id = :rid
        """),
        {"now": now, "admin_id": admin.id, "rid": request_id},
    )
    await db.commit()

    # 3. Notify the requester
    try:
        await publish_notification(
            target_user_id=requester_user_id,
            message="Ваша заявка на вступление в бой отклонена.",
            ws_type="join_request_rejected",
            ws_data={"battle_id": battle_id, "request_id": request_id},
        )
    except Exception as e:
        logger.error(f"Ошибка уведомления при отклонении заявки: {e}")

    # 4. Resume battle if no more pending requests
    await resume_battle_if_ready(db, battle_id)

    logger.info(f"Join request {request_id} rejected by admin {admin.username}")

    return AdminJoinRequestActionResponse(
        ok=True,
        request_id=request_id,
        message="Заявка отклонена",
    )


# ---------------------------------------------------------------------------
# Join Requests: submit + list (FEAT-069 T5)
# ---------------------------------------------------------------------------
async def _same_account_participant_team(db, battle_id: int, character_id: int):
    """FEAT-239: the team of a participant of this battle that shares ``character_id``'s account, else None."""
    rows = (await db.execute(
        text("SELECT character_id, team FROM battle_participants WHERE battle_id = :bid"), {"bid": battle_id},
    )).fetchall()
    team_of = {int(r[0]): r[1] for r in rows}
    same = await account_links.same_account_character_ids(db, character_id, list(team_of))
    for cid in sorted(same):
        return team_of[cid]
    return None


def _join_conflict_message(conflict_team, join_team) -> str:
    """Opposite team = a fight against the own character; same team = co-op with it."""
    return (account_links.JOIN_BATTLE_MESSAGE if conflict_team == join_team
            else account_links.FIGHT_MESSAGE)


@router.post(
    "/{battle_id}/join-request",
    response_model=JoinRequestResponse,
    status_code=201,
)
async def create_join_request(
    battle_id: int,
    req: JoinRequestCreate,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Submit a join request to an active battle."""

    # 1. Validate team
    if req.team not in (0, 1):
        raise HTTPException(400, "Команда должна быть 0 или 1")

    try:
        # 2. Battle exists and is active
        battle = await get_battle(db, battle_id)
        if not battle:
            raise HTTPException(404, "Бой не найден")
        battle_status = battle.status.value if hasattr(battle.status, "value") else str(battle.status)
        if battle_status not in ("pending", "in_progress"):
            raise HTTPException(404, "Бой не активен")
        # FEAT-211: the raid team is fixed at the start (the loot split relies on it).
        if isinstance(getattr(battle, "caravan_raid_id", None), int):
            raise HTTPException(400, CARAVAN_JOIN_FORBIDDEN)
        # FEAT-214: late boarders may only stand with the crew against the sea monsters.
        if isinstance(getattr(battle, "sea_raid_id", None), int) and req.team != SEA_CREW_TEAM:
            raise HTTPException(400, SEA_JOIN_TEAM)
        # FEAT-217: boarding sides are fixed at the start (groups, loot and marks rely on it).
        if isinstance(getattr(battle, "sea_boarding_id", None), int):
            raise HTTPException(400, BOARDING_JOIN_FORBIDDEN)

        # 3. Character belongs to current user
        await verify_character_ownership(db, req.character_id, current_user.id)

        # 4. Character is at the same location as the battle
        if not battle.location_id:
            raise HTTPException(400, "Бой не привязан к локации")
        char_result = await db.execute(
            text("SELECT current_location_id FROM characters WHERE id = :cid"),
            {"cid": req.character_id},
        )
        char_row = char_result.fetchone()
        if not char_row:
            raise HTTPException(404, "Персонаж не найден")
        if char_row[0] != battle.location_id:
            raise HTTPException(403, "Персонаж должен находиться на той же локации, что и бой")

        # 5. Character is NOT already in any active battle
        active_bid = await get_active_battle_for_character(db, req.character_id)
        if active_bid:
            raise HTTPException(400, "Персонаж уже участвует в активном бою")
        await _ensure_not_activity_locked(db, req.character_id)

        # 6. Character is not already a participant in this battle
        part_result = await db.execute(
            text("""
                SELECT id FROM battle_participants
                WHERE battle_id = :bid AND character_id = :cid
                LIMIT 1
            """),
            {"bid": battle_id, "cid": req.character_id},
        )
        if part_result.fetchone():
            raise HTTPException(400, "Персонаж уже является участником этого боя")

        # FEAT-239: no joining a battle where another character of the own account takes part (either team).
        own_conflict = await _same_account_participant_team(db, battle_id, req.character_id)
        if own_conflict is not None:
            raise HTTPException(403, _join_conflict_message(own_conflict, req.team))

        # 7. No existing join request for this character in this battle
        existing_result = await db.execute(
            text("""
                SELECT id, status FROM battle_join_requests
                WHERE battle_id = :bid AND character_id = :cid
                LIMIT 1
            """),
            {"bid": battle_id, "cid": req.character_id},
        )
        existing_row = existing_result.fetchone()
        if existing_row:
            raise HTTPException(400, "Заявка на вступление в этот бой уже подана")

        # 8. Create join request
        join_request = BattleJoinRequest(
            battle_id=battle_id,
            character_id=req.character_id,
            user_id=current_user.id,
            team=req.team,
            status=JoinRequestStatus.pending,
        )
        db.add(join_request)
        await db.commit()
        await db.refresh(join_request)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Ошибка при создании заявки на вступление в бой {battle_id}: {e}")
        await db.rollback()
        raise HTTPException(500, "Не удалось создать заявку на вступление в бой. Попробуйте позже.")

    # 9. Pause battle if not already paused (non-fatal: join request already saved)
    is_paused = battle.is_paused
    if not is_paused:
        try:
            await pause_battle(db, battle_id)
        except Exception as e:
            logger.exception(f"Ошибка при паузе боя {battle_id} после заявки: {e}")

        # Notify all participants about pause (non-fatal)
        try:
            participants_result = await db.execute(
                text("""
                    SELECT DISTINCT c.user_id
                    FROM battle_participants bp
                    JOIN characters c ON bp.character_id = c.id
                    WHERE bp.battle_id = :bid AND c.is_npc = 0
                """),
                {"bid": battle_id},
            )
            for row in participants_result.fetchall():
                try:
                    await publish_notification(
                        target_user_id=row[0],
                        message="Бой приостановлен — рассматривается заявка на присоединение",
                        ws_type="battle_paused",
                        ws_data={"battle_id": battle_id},
                    )
                except Exception as e:
                    logger.error(f"Ошибка уведомления о паузе боя: {e}")
        except Exception as e:
            logger.exception(f"Ошибка при уведомлении участников о паузе боя {battle_id}: {e}")

    return JoinRequestResponse(
        id=join_request.id,
        battle_id=join_request.battle_id,
        character_id=join_request.character_id,
        team=join_request.team,
        status=join_request.status.value if hasattr(join_request.status, "value") else str(join_request.status),
        created_at=join_request.created_at,
    )


@router.get(
    "/{battle_id}/join-requests",
    response_model=JoinRequestListResponse,
)
async def list_join_requests(
    battle_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """List join requests for a battle with character info."""
    result = await db.execute(
        text("""
            SELECT bjr.id, bjr.character_id, c.name, c.level, c.avatar,
                   bjr.team, bjr.status, bjr.created_at
            FROM battle_join_requests bjr
            JOIN characters c ON bjr.character_id = c.id
            WHERE bjr.battle_id = :bid
            ORDER BY bjr.created_at DESC
        """),
        {"bid": battle_id},
    )
    rows = result.fetchall()

    requests = []
    for row in rows:
        status_val = row[6]
        if hasattr(status_val, "value"):
            status_val = status_val.value
        requests.append(JoinRequestListItem(
            id=row[0],
            character_id=row[1],
            character_name=row[2],
            character_level=row[3],
            character_avatar=row[4],
            team=row[5],
            status=status_val,
            created_at=row[7],
        ))

    return JoinRequestListResponse(requests=requests)


# ---------------------------------------------------------------------------
# WebSocket endpoint for real-time battle state updates (FEAT-074)
# ---------------------------------------------------------------------------
@app.websocket("/battles/ws/{battle_id}")
async def battle_websocket(websocket: WebSocket, battle_id: int, token: str = Query(...)):
    """
    WebSocket endpoint for real-time battle state push.
    Auth via ?token= query param. Accepts participants and spectators.
    Server-push only (client messages are ignored).
    """
    # 1. Authenticate via JWT
    user = await authenticate_websocket(token)
    if not user:
        await websocket.close(code=4001, reason="Unauthorized")
        return

    user_id = user["id"]

    # 2. Check if user is a participant or spectator
    state = await load_state(battle_id)
    if not state:
        await websocket.close(code=4003, reason="Forbidden")
        return

    is_participant = False
    participant_character_ids = [
        state["participants"][pid]["character_id"]
        for pid in state["participants"]
    ]

    # Use a fresh DB session for auth checks
    async for db in get_db():
        # Check participant
        for cid in participant_character_ids:
            result = await db.execute(
                text("SELECT user_id FROM characters WHERE id = :cid"),
                {"cid": cid},
            )
            row = result.fetchone()
            if row and row[0] == user_id:
                is_participant = True
                break

        # If not participant, check spectator (at same location)
        if not is_participant:
            battle_record = await get_battle(db, battle_id)
            if not battle_record or not battle_record.location_id:
                await websocket.close(code=4003, reason="Forbidden")
                return
            if battle_record.status not in (BattleStatus.pending, BattleStatus.in_progress):
                await websocket.close(code=4003, reason="Forbidden")
                return

            result = await db.execute(
                text("SELECT id, current_location_id FROM characters WHERE user_id = :uid"),
                {"uid": user_id},
            )
            user_characters = result.fetchall()
            user_at_location = any(
                row[1] == battle_record.location_id for row in user_characters
            )
            if not user_at_location:
                await websocket.close(code=4003, reason="Forbidden")
                return
        break

    # 3. Accept connection
    await websocket.accept()
    await ws_manager.connect(battle_id, user_id, websocket)

    # 4. Send initial battle_state message
    try:
        rds = await get_redis_client()
        snapshot = await get_cached_snapshot(rds, battle_id)
        if snapshot is None:
            snap_doc = await load_snapshot(battle_id)
            if snap_doc:
                snapshot = snap_doc["participants"]
                await cache_snapshot(rds, battle_id, snapshot)

        # Reload state for freshest data
        current_state = await load_state(battle_id)
        if current_state:
            runtime = _build_runtime(current_state)
            await websocket.send_json({
                "type": "battle_state",
                "data": {"snapshot": snapshot, "runtime": runtime},
            })
    except Exception as e:
        logger.error("WS: failed to send initial state for battle %d: %s", battle_id, e)

    # 5. Read loop with 30s ping keepalive
    try:
        while True:
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
                # Client messages are ignored (read-only push channel)
            except asyncio.TimeoutError:
                # Send application-level ping on timeout
                await websocket.send_json({"type": "ping", "data": {}})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        await ws_manager.disconnect(battle_id, user_id)


def _build_runtime(state: dict) -> dict:
    """Build runtime dict from Redis state (reusable helper for WS messages)."""
    return {
        "turn_number": state["turn_number"],
        "deadline_at": state["deadline_at"],
        "current_actor": state["next_actor"],
        "next_actor": next_pid_after(state["next_actor"], state["turn_order"], state["participants"]),
        "first_actor": state["first_actor"],
        "turn_order": state["turn_order"],
        "first_cycle": state.get("first_cycle", False),
        "total_turns": state.get("total_turns", 0),
        "last_turn": state.get("last_turn", 0),
        "participants": {
            pid: {
                "hp": state["participants"][pid]["hp"],
                "mana": state["participants"][pid]["mana"],
                "energy": state["participants"][pid]["energy"],
                "stamina": state["participants"][pid]["stamina"],
                "cooldowns": state["participants"][pid]["cooldowns"],
                "fast_slots": state["participants"][pid].get("fast_slots", []),
                "team": state["participants"][pid]["team"],
                "character_id": state["participants"][pid]["character_id"],
                "max_hp": state["participants"][pid].get("max_hp", 0),
                # FEAT-190 E20: total passive shield (0 for old states).
                "shield": passives.shield_total(state["participants"][pid]),
                "max_mana": state["participants"][pid].get("max_mana", 0),
                "max_energy": state["participants"][pid].get("max_energy", 0),
                "max_stamina": state["participants"][pid].get("max_stamina", 0),
                # FEAT-163 3.8: additive, defaults to False for pre-deploy states.
                "dropped_out": bool(state["participants"][pid].get("dropped_out", False)),
                # FEAT-212: caravan escort — autobattle is refused (additive, False by default).
                "autobattle_forbidden": bool(state["participants"][pid].get("autobattle_forbidden", False)),
                # FEAT-168: нанесённый на оружие яд (или None). Клиент по нему
                # показывает баннер и блокирует второй яд. В боях, начатых до
                # деплоя, ключа нет — отдаём None.
                "weapon_coating": state["participants"][pid].get("weapon_coating"),
            }
            for pid in state["participants"]
        },
        "active_effects": state["active_effects"],
        "is_paused": state.get("paused", False),
        # FEAT-163: mirrored into the Redis state by pause_battle().
        "paused_reason": (
            state.get("pause_reason") or JOIN_REQUEST_PAUSE_REASON
        ) if state.get("paused") else None,
        "rewards": state.get("rewards"),
    }


# ---------------------------------------------------------------------------
# Redis Pub/Sub subscriber for state_update channel (FEAT-074, Task 3)
# ---------------------------------------------------------------------------
async def _redis_state_update_subscriber():
    """
    Subscribe to battle:*:state_update pattern and route messages
    to ws_manager.broadcast_to_battle().
    """
    try:
        rds = await get_redis_client()
        pubsub = rds.pubsub()
        await pubsub.psubscribe("battle:*:state_update")
        logger.info("Redis Pub/Sub subscriber started for battle:*:state_update")

        async for message in pubsub.listen():
            if message["type"] != "pmessage":
                continue
            try:
                channel = message["channel"]
                # Channel format: "battle:{battle_id}:state_update"
                parts = channel.split(":")
                battle_id = int(parts[1])
                data = json.loads(message["data"])
                await ws_manager.broadcast_to_battle(battle_id, data)

                # After broadcasting battle_finished, clean up WS connections
                if data.get("type") == "battle_finished":
                    # Small delay so clients receive the final message before disconnect
                    await asyncio.sleep(0.5)
                    await ws_manager.cleanup_battle(battle_id)
                    logger.info("WS subscriber: cleaned up battle %d after battle_finished", battle_id)
            except Exception as e:
                logger.error("WS subscriber: error processing message: %s", e)
    except Exception as e:
        logger.error("Redis Pub/Sub subscriber failed: %s", e)


@app.on_event("startup")
async def startup_ws_subscriber():
    """Start the Redis Pub/Sub subscriber as a background task."""
    asyncio.create_task(_redis_state_update_subscriber())
    logger.info("WS state_update subscriber task created")


# ===========================================================================
# Turn-timeout sweeper (FEAT-163 T8)
# ===========================================================================
# The deadline the engine writes on every turn advance had no reader at all:
# a player who walked away left the battle `in_progress` forever, which locks
# BOTH participants out of movement, RP posts, twelve inventory operations and
# any new battle. This loop is that missing reader.
#
# Rule: whoever misses their turn DROPS OUT. The dropout is expressed as a
# *defeat* (hp = 0 / defeated / dropped_out) and then handed to the engine's
# own post-turn resolution, so both business rules fall out with no
# special-casing - a 1v1 leaves one team alive and `_finalize_battle` runs the
# ordinary ending, a team battle leaves several teams alive and the turn simply
# advances past the dropout. There is deliberately no parallel ending here.

# Advisory, cluster-wide: only stops two replicas doing redundant reads.
# Correctness never rests on it - `container_name:` pins battle-service to one
# container today, and the atomic ZREM claim below is a guarantee on its own.
SWEEPER_LEASE_KEY = "battle:deadline_sweeper:lock"
# Per-tick batch cap: bounds Redis/MySQL load even against a large backlog.
SWEEPER_BATCH_LIMIT = 50
# Per-battle mutex TTL (seconds) - layer 2 of the idempotency design.
TIMEOUT_LOCK_TTL_SECONDS = 60
# Identifies this process so it can re-acquire (refresh) its own lease.
_SWEEPER_INSTANCE_ID = uuid.uuid4().hex

TIMEOUT_DROPOUT_MESSAGE = "Вы не сделали ход за отведённое время и выбыли из боя."
TIMEOUT_ABANDON_REASON = "Бой завершён: истёк срок ожидания хода."


def _parse_deadline_member(member: str) -> tuple[int, int] | None:
    """Parse a `battle:deadlines` member `"{battle_id}:{participant_id}"`.

    Defensive: a corrupted member must never be able to kill the loop, so
    anything unparsable returns None and the caller drops it.
    """
    try:
        battle_part, pid_part = str(member).rsplit(":", 1)
        return int(battle_part), int(pid_part)
    except (ValueError, AttributeError):
        return None


def _battle_timeout_lock_key(battle_id: int) -> str:
    return f"battle:{battle_id}:timeout:lock"


async def _notify_timeout_dropout(
    db: AsyncSession, battle_id: int, dropped_character_id: int
) -> None:
    """Tell the dropout and everyone else in the battle what happened (3.9).

    NPCs are excluded the same way the existing participant notification
    queries do it. Never fatal: a notification failure must not undo a
    completed drop.
    """
    try:
        name = await _get_character_name(db, dropped_character_id)
        rows = await db.execute(
            text("""
                SELECT c.id, c.user_id
                FROM battle_participants bp
                JOIN characters c ON bp.character_id = c.id
                WHERE bp.battle_id = :bid AND c.is_npc = 0 AND c.user_id IS NOT NULL
            """),
            {"bid": battle_id},
        )
        for char_id, user_id in rows.fetchall():
            if char_id == dropped_character_id:
                message, ws_type = TIMEOUT_DROPOUT_MESSAGE, "battle_timeout_dropout"
            else:
                message = f"{name} не успел сделать ход и выбыл из боя."
                ws_type = "battle_participant_dropped"
            try:
                await publish_notification(
                    target_user_id=user_id,
                    message=message,
                    ws_type=ws_type,
                    ws_data={"battle_id": battle_id, "character_id": dropped_character_id},
                )
            except Exception as exc:
                logger.error("Timeout notify failed for battle %s: %s", battle_id, exc)
    except Exception as exc:
        logger.error("Timeout notify enumeration failed for battle %s: %s", battle_id, exc)


async def _abandon_finish_battle(
    db: AsyncSession, battle_id: int, reason: str = TIMEOUT_ABANDON_REASON
) -> None:
    """End a battle whose Redis state is gone (3.6).

    There is no honest way to award a victory after the engine state (HP,
    teams, effects, turn order) has expired, and nothing left to continue, so
    the whole battle is abandon-finished through the existing admin
    force-finish machinery: status `finished`, no winner, no rewards, no PvP
    consequences, every ZSET member removed (participants enumerated from
    MySQL, not Redis), everyone unlocked and notified.
    """
    await db.execute(
        text("""
            UPDATE battle_participants
               SET dropped_out_at = UTC_TIMESTAMP()
             WHERE battle_id = :bid AND dropped_out_at IS NULL
        """),
        {"bid": battle_id},
    )
    await db.commit()
    await _force_finish_battle(db, battle_id, None, reason=reason)
    await _notify_participants(db, battle_id, reason, "battle_force_finished")
    logger.warning("Sweeper: battle %s abandon-finished (%s)", battle_id, reason)


async def handle_expired_turn(
    db: AsyncSession, battle_id: int, participant_id: int
) -> str:
    """Drop a participant who missed their turn, then run the ordinary ending.

    Returns a short outcome string (for logs and tests). Every early return is
    a no-op beyond the ZSET member the caller already removed.

    This is idempotency layer 3: the preconditions are re-read from the
    authoritative state *inside* the handler, so a second pass - or a pass
    racing a legitimate move - changes nothing, even if layers 1 and 2 were
    both bypassed.
    """
    battle = await get_battle(db, battle_id)
    if battle is None:
        return "no_battle"

    status = battle.status.value if hasattr(battle.status, "value") else str(battle.status)
    if status != "in_progress":
        # Stale member of an already-finished battle: cleaned up, nothing else.
        return "not_in_progress"

    state = await load_state(battle_id)
    if state is None:
        # 3.6(a): the member carries both ids, so *who* is recoverable - but the
        # engine state is not. Abandon-finish the battle.
        await _abandon_finish_battle(db, battle_id)
        return "abandoned"

    if state.get("paused") or battle.is_paused:
        # A freeze owns the ZSET (pause_battle ZREMs every member). Never
        # interfere with a frozen battle.
        return "paused"

    participants = state.get("participants", {})
    pdata = participants.get(str(participant_id))
    if pdata is None:
        return "unknown_participant"

    try:
        next_actor = int(state.get("next_actor"))
    except (TypeError, ValueError):
        next_actor = None
    if next_actor != participant_id:
        # The player already moved; this member was stale.
        return "not_current_actor"

    deadline = parse_deadline(state.get("deadline_at"))
    if deadline is None or deadline > utc_now():
        # The authoritative state disagrees with the ZSET score - trust the
        # state. This is exactly what a re-armed deadline produces.
        return "deadline_not_passed"

    if pdata.get("dropped_out") or pdata["hp"] <= 0:
        return "already_out"

    # --- the drop itself ----------------------------------------------------
    # A turn lost to the timeout is still the participant's own turn: tick
    # their cooldowns like any accepted action (same rule as _make_action_core).
    decrement_cooldowns(state, participant_id)
    pdata["dropped_out"] = True
    pdata["hp"] = 0
    pdata["defeated"] = True

    result = await db.execute(
        text("""
            UPDATE battle_participants
               SET dropped_out_at = UTC_TIMESTAMP()
             WHERE battle_id = :bid AND id = :pid AND dropped_out_at IS NULL
        """),
        {"bid": battle_id, "pid": participant_id},
    )
    await db.commit()
    if result.rowcount == 0:
        # MySQL already had them dropped while the Redis state did not. Not a
        # double drop (the resolution below is what unlocks everyone), but worth
        # knowing about.
        logger.warning(
            "Sweeper: participant %s of battle %s was already stamped dropped_out_at",
            participant_id, battle_id,
        )

    character_id = pdata["character_id"]
    turn_events: List[Dict] = [
        {"event": "participant_timed_out", "who": participant_id, "character_id": character_id},
        {"event": "participant_defeated", "who": participant_id, "hp": 0},
    ]
    # FEAT-190 H25 (E14): the dropped participant's Bard / Etheriad rows and
    # shields would never tick again — remove them (not damage: no vow etc.).
    turn_events.extend(passives.on_deaths(state, [participant_id]))
    new_turn_number = int(state.get("turn_number", 0)) + 1

    # Identical to the post-turn check in `_make_action_core`: a team survives
    # while ANY member has hp > 0.
    teams_alive = {
        p.get("team") for p in participants.values() if p["hp"] > 0
    }

    if len(teams_alive) <= 1:
        winner_team = next(iter(teams_alive)) if teams_alive else None
        # The SAME ending a killing blow takes - rewards, history, resource and
        # durability sync, cumulative stats, Mongo log, WS, ZSET cleanup and
        # status `finished` (which releases the lock for everyone).
        await _finalize_battle(
            db_session=db,
            battle_id=battle_id,
            battle_state=state,
            winner_team=winner_team,
            turn_events=turn_events,
            turn_number=new_turn_number,
            by_timeout=True,
        )
        await _notify_timeout_dropout(db, battle_id, character_id)
        logger.info(
            "Sweeper: battle %s finished by timeout of participant %s (winner_team=%s)",
            battle_id, participant_id, winner_team,
        )
        return "battle_finished"

    # --- the battle continues without the dropout ---------------------------
    # Advance along the fixed turn_order, skipping the dead - identical to the
    # advancement in `_make_action_core`. At least one participant is alive here
    # (otherwise teams_alive would be empty and we would have finished above).
    turn_order: List[int] = [int(pid) for pid in state["turn_order"]]
    current_index = turn_order.index(participant_id) if participant_id in turn_order else 0
    next_actor_participant_id = participant_id
    total = len(turn_order)
    for step in range(1, total + 1):
        cand = turn_order[(current_index + step) % total]
        if participants[str(cand)]["hp"] > 0:
            next_actor_participant_id = cand
            break

    new_deadline = utc_now() + timedelta(hours=settings.TURN_TIMEOUT_HOURS)
    state["turn_number"] = new_turn_number
    state["next_actor"] = next_actor_participant_id
    state["deadline_at"] = new_deadline.isoformat()
    await save_state(battle_id, state)

    rds = await get_redis_client()
    await rds.zadd(
        ZSET_DEADLINES,
        {f"{battle_id}:{next_actor_participant_id}": deadline_epoch(new_deadline)},
    )
    await rds.publish(f"battle:{battle_id}:your_turn", str(next_actor_participant_id))

    try:
        snapshot_ws = await get_cached_snapshot(rds, battle_id)
        if snapshot_ws is None:
            snap_doc_ws = await load_snapshot(battle_id)
            if snap_doc_ws:
                snapshot_ws = snap_doc_ws["participants"]
        await rds.publish(
            f"battle:{battle_id}:state_update",
            json.dumps({
                "type": "battle_state",
                "data": {"snapshot": snapshot_ws, "runtime": _build_runtime(state)},
            }),
        )
    except Exception as exc:
        logger.error("WS publish (timeout dropout) failed for battle %s: %s", battle_id, exc)

    try:
        save_log.delay(battle_id, new_turn_number, turn_events)
    except Exception as exc:
        logger.error("save_log failed for timeout dropout in battle %s: %s", battle_id, exc)

    await _notify_timeout_dropout(db, battle_id, character_id)
    logger.info(
        "Sweeper: participant %s dropped out of battle %s; next actor %s",
        participant_id, battle_id, next_actor_participant_id,
    )
    return "participant_dropped"


async def _sweep_due_deadlines(db: AsyncSession, rds) -> int:
    """Claim and handle every deadline that is already in the past."""
    now_epoch = deadline_epoch(utc_now())
    due = await rds.zrangebyscore(
        ZSET_DEADLINES, "-inf", now_epoch,
        start=0, num=SWEEPER_BATCH_LIMIT, withscores=True,
    )
    handled = 0
    for member, score in due:
        parsed = _parse_deadline_member(member)
        if parsed is None:
            await rds.zrem(ZSET_DEADLINES, member)
            logger.warning("Sweeper: dropped malformed deadline member %r", member)
            continue
        battle_id, participant_id = parsed

        # Idempotency layer 1 - the atomic claim. ZREM reports how many members
        # it actually removed, so of any number of concurrent passes over this
        # member exactly one gets 1. This alone prevents a double drop.
        if await rds.zrem(ZSET_DEADLINES, member) != 1:
            continue

        # Idempotency layer 2 - per-battle mutex. Serialises the handler against
        # another pass touching the same battle. Narrowing, not a guarantee (the
        # player-action path does not take it), which is why layer 3 exists.
        lock_key = _battle_timeout_lock_key(battle_id)
        token = uuid.uuid4().hex
        if not await rds.set(lock_key, token, nx=True, ex=TIMEOUT_LOCK_TTL_SECONDS):
            logger.info(
                "Sweeper: battle %s already being handled, skipping member %s",
                battle_id, member,
            )
            continue

        try:
            outcome = await handle_expired_turn(db, battle_id, participant_id)
            handled += 1
            logger.debug("Sweeper: member %s -> %s", member, outcome)
        except Exception as exc:
            # Put the member back with its original score so a later tick
            # retries; layer 3 makes the retry safe even if the handler had
            # already dropped the participant.
            logger.error("Sweeper: handling %s failed: %s", member, exc, exc_info=True)
            try:
                await db.rollback()
            except Exception:
                pass
            try:
                await rds.zadd(ZSET_DEADLINES, {member: score})
            except Exception:
                pass
        finally:
            try:
                if await rds.get(lock_key) == token:
                    await rds.delete(lock_key)
            except Exception:
                pass
    return handled


async def _keep_alive_frozen_battles(db: AsyncSession, rds) -> int:
    """Keep a frozen battle's Redis state alive for as long as the freeze lasts.

    `battle:{id}:state` expires after BATTLE_STATE_TTL_HOURS, but a freeze is
    meant to last days. If the key expires mid-freeze, `resume_battle_if_ready`
    guards its whole restore block with `if state:` - so unfreeze would clear
    `is_paused`, arm no deadline, add no ZSET member and still report success,
    leaving a battle that is unplayable AND invisible to the sweeper. One small
    indexed query plus N EXPIREs per tick keeps the freeze working.
    """
    rows = (await db.execute(
        text("SELECT id FROM battles WHERE status = 'in_progress' AND is_paused = 1")
    )).fetchall()
    refreshed = 0
    for (battle_id,) in rows:
        try:
            if await rds.expire(state_key(battle_id), STATE_TTL_HOURS * 3600):
                refreshed += 1
        except Exception as exc:
            logger.error("Sweeper: keep-alive failed for battle %s: %s", battle_id, exc)
    if refreshed:
        logger.debug("Sweeper: refreshed state TTL for %d frozen battle(s)", refreshed)
    return refreshed


async def _reconcile_stale_battles(db: AsyncSession, rds) -> int:
    """Low-frequency MySQL pass for battles with NO ZSET member at all (3.6b).

    A ZSET-keyed sweeper is structurally blind to a battle that was never
    re-armed - which is the state the battles already wedged in production are
    in. Two independent guards keep a healthy battle safe: age AND a missing
    Redis state key (a live battle rewrites that key on every turn).

    `AND is_paused = 0` is load-bearing, not cosmetic: a pause writes raw SQL,
    so it does NOT bump `updated_at` (no ORM onupdate, no MySQL
    ON UPDATE CURRENT_TIMESTAMP), and after the state TTL a week-old freeze
    matches every other condition here. Without this clause the pass meant to
    rescue orphans would destroy legitimately frozen battles.
    """
    rows = (await db.execute(
        text("""
            SELECT id FROM battles
             WHERE status = 'in_progress'
               AND is_paused = 0
               AND updated_at < UTC_TIMESTAMP() - INTERVAL :ttl HOUR
        """),
        {"ttl": STATE_TTL_HOURS},
    )).fetchall()
    recovered = 0
    for (battle_id,) in rows:
        try:
            if await rds.exists(state_key(battle_id)):
                continue  # still alive, just quiet
            await _abandon_finish_battle(db, battle_id)
            recovered += 1
        except Exception as exc:
            logger.error("Sweeper: reconciliation of battle %s failed: %s", battle_id, exc)
            try:
                await db.rollback()
            except Exception:
                pass
    if recovered:
        logger.warning("Sweeper: reconciliation recovered %d wedged battle(s)", recovered)
    return recovered


async def _acquire_sweeper_lease(rds, ttl: int) -> bool:
    """Advisory cluster-wide lease. Re-acquires our own lease on later ticks."""
    if await rds.set(SWEEPER_LEASE_KEY, _SWEEPER_INSTANCE_ID, nx=True, ex=ttl):
        return True
    holder = await rds.get(SWEEPER_LEASE_KEY)
    if holder == _SWEEPER_INSTANCE_ID:
        await rds.expire(SWEEPER_LEASE_KEY, ttl)
        return True
    return False


async def _deadline_sweeper_tick(tick: int) -> Dict[str, int]:
    """One pass: deadlines, frozen keep-alive, and (rarely) reconciliation."""
    rds = await get_redis_client()
    interval = max(1, settings.BATTLE_TIMEOUT_SWEEP_INTERVAL_SECONDS)
    if not await _acquire_sweeper_lease(rds, interval * 2):
        return {"skipped": 1}

    stats: Dict[str, int] = {}
    async with AsyncSessionLocal() as db:
        stats["deadlines"] = await _sweep_due_deadlines(db, rds)
        stats["frozen_refreshed"] = await _keep_alive_frozen_battles(db, rds)
        reconcile_every = max(1, settings.BATTLE_TIMEOUT_RECONCILE_EVERY)
        if tick % reconcile_every == 0:
            stats["reconciled"] = await _reconcile_stale_battles(db, rds)
    return stats


async def _deadline_sweeper_loop() -> None:
    """Never-die loop: a sweeper that dies silently reproduces the bug it fixes."""
    interval = max(1, settings.BATTLE_TIMEOUT_SWEEP_INTERVAL_SECONDS)
    logger.info(
        "Turn-timeout sweeper started (interval=%ss, reconcile every %s ticks, "
        "timeout=%sh, state TTL=%sh)",
        interval, settings.BATTLE_TIMEOUT_RECONCILE_EVERY,
        settings.TURN_TIMEOUT_HOURS, STATE_TTL_HOURS,
    )
    tick = 0
    while True:
        try:
            await _deadline_sweeper_tick(tick)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Turn-timeout sweeper tick failed: %s", exc, exc_info=True)
        tick += 1
        await asyncio.sleep(interval)


@app.on_event("startup")
async def startup_deadline_sweeper() -> None:
    """Start the turn-timeout sweeper, unless the kill switch is off."""
    if not settings.BATTLE_TIMEOUT_SWEEPER_ENABLED:
        logger.warning(
            "Turn-timeout sweeper disabled (BATTLE_TIMEOUT_SWEEPER_ENABLED=0)"
        )
        return
    asyncio.create_task(_deadline_sweeper_loop())
    logger.info("Turn-timeout sweeper task created")



@app.on_event("startup")
async def feat125_flush_battle_state() -> None:
    """
    FEAT-125 one-shot: the cooldowns dict in redis battle state changed
    its key schema from rank_id → skill_id. In-flight battles from the
    rank era would poison the new engine, so we flush them on first boot
    after deploy. Gated by BATTLE_RESET_ON_BOOT=1 (set in compose for the
    rollout, removed in the follow-up).
    """
    if os.environ.get("BATTLE_RESET_ON_BOOT", "").strip() != "1":
        return
    try:
        redis = await get_redis_client()
        # Scan & delete any battle:* keys.
        deleted = 0
        async for key in redis.scan_iter(match="battle:*"):
            await redis.delete(key)
            deleted += 1
        logger.warning(
            "FEAT-125 BATTLE_RESET_ON_BOOT: flushed %d battle:* keys from Redis",
            deleted,
        )
    except Exception as exc:
        logger.error("FEAT-125 BATTLE_RESET_ON_BOOT flush failed: %s", exc)


# ===========================================================================
# Party (pre-battle lobby) — assemble a group battle by inviting players
# ===========================================================================
PARTY_EXPIRY_HOURS = 2


def _enum_val(v):
    return v.value if hasattr(v, "value") else v


async def _party_members(db: AsyncSession, party_id: int):
    res = await db.execute(
        select(BattlePartyMember)
        .where(BattlePartyMember.party_id == party_id)
        .order_by(BattlePartyMember.team, BattlePartyMember.id)
    )
    return res.scalars().all()


async def _build_party_state(db: AsyncSession, party: BattleParty) -> PartyStateResponse:
    members = await _party_members(db, party.id)
    member_outs = []
    for m in members:
        prof = await _get_character_profile_info(db, m.character_id)
        member_outs.append(PartyMemberOut(
            character_id=m.character_id,
            character_name=prof.get("name") or f"Персонаж #{m.character_id}",
            character_level=prof.get("level") or 0,
            character_avatar=prof.get("avatar"),
            team=m.team,
            status=_enum_val(m.status),
            is_leader=m.is_leader,
        ))
    return PartyStateResponse(
        id=party.id,
        leader_character_id=party.leader_character_id,
        location_id=party.location_id,
        battle_type=_enum_val(party.battle_type),
        status=_enum_val(party.status),
        battle_id=party.battle_id,
        expires_at=party.expires_at,
        members=member_outs,
    )


async def _prune_party_by_location(db: AsyncSession, party: BattleParty) -> bool:
    """Drop members who left the party's location. If the leader left, cancel the
    whole party. Returns True if the party is still active, False if cancelled."""
    if party.status != BattlePartyStatus.forming:
        return party.status == BattlePartyStatus.forming

    members = await _party_members(db, party.id)
    leader_left = False
    removed = False
    for m in members:
        info = await _get_character_info(db, m.character_id)
        if not info or info["current_location_id"] != party.location_id:
            if m.is_leader:
                leader_left = True
            await db.delete(m)
            removed = True
            await publish_notification(
                target_user_id=m.user_id,
                message="Вы покинули группу, сменив локацию.",
                ws_type="party_left",
                category=CATEGORY_PARTY,
                ws_data={"party_id": party.id},
            )

    if leader_left:
        party.status = BattlePartyStatus.cancelled
        await db.commit()
        for m in await _party_members(db, party.id):
            await publish_notification(
                target_user_id=m.user_id,
                message="Группа распущена: лидер покинул локацию.",
                ws_type="party_disbanded",
                category=CATEGORY_PARTY,
                ws_data={"party_id": party.id},
            )
        return False

    if removed:
        await db.commit()
    return True


@router.post("/pvp/party", response_model=PartyStateResponse, status_code=201)
async def create_party(
    req: PartyCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Create a party lobby. The leader joins team 0 as an accepted member."""
    if req.battle_type not in ("pvp_training", "pvp_death"):
        raise HTTPException(400, "Недопустимый тип боя")

    leader = await _get_character_info(db, req.leader_character_id)
    if not leader:
        raise HTTPException(404, "Персонаж не найден")
    if leader["user_id"] != current_user.id:
        raise HTTPException(403, "Вы должны использовать своего персонажа")
    if leader["current_location_id"] is None:
        raise HTTPException(400, "Персонаж не находится в локации")
    if await get_active_battle_for_character(db, req.leader_character_id):
        raise HTTPException(400, "Персонаж уже в бою")
    await _ensure_not_activity_locked(db, req.leader_character_id)

    # Return the existing forming party if the leader already has one.
    existing = await db.execute(
        select(BattleParty).where(
            BattleParty.leader_character_id == req.leader_character_id,
            BattleParty.status == BattlePartyStatus.forming,
        )
    )
    party = existing.scalars().first()
    if party:
        return await _build_party_state(db, party)

    party = BattleParty(
        leader_character_id=req.leader_character_id,
        location_id=leader["current_location_id"],
        battle_type=req.battle_type,
        status=BattlePartyStatus.forming,
        expires_at=datetime.utcnow() + timedelta(hours=PARTY_EXPIRY_HOURS),
    )
    db.add(party)
    await db.flush()
    db.add(BattlePartyMember(
        party_id=party.id,
        character_id=req.leader_character_id,
        user_id=current_user.id,
        team=0,
        status=PartyMemberStatus.accepted,
        is_leader=True,
        responded_at=datetime.utcnow(),
    ))
    await db.commit()
    await db.refresh(party)
    return await _build_party_state(db, party)


async def _get_party_for_leader(db, party_id, current_user) -> BattleParty:
    res = await db.execute(select(BattleParty).where(BattleParty.id == party_id))
    party = res.scalars().first()
    if not party:
        raise HTTPException(404, "Группа не найдена")
    if party.status != BattlePartyStatus.forming:
        raise HTTPException(400, "Группа уже не собирается")
    leader = await _get_character_info(db, party.leader_character_id)
    if not leader or leader["user_id"] != current_user.id:
        raise HTTPException(403, "Только лидер может управлять группой")
    return party


async def _ensure_lobby_account_free(db, character_id: int, team, members) -> None:
    """FEAT-239: 403 when a lobby member shares ``character_id``'s account — on the other team it would be a
    fight against the own character, on the same team a squad with it."""
    by_char = {int(m.character_id): m for m in members}
    same = await account_links.same_account_character_ids(db, character_id, list(by_char))
    if same:
        other = by_char[sorted(same)[0]]
        raise HTTPException(403, account_links.LOBBY_MESSAGE if other.team == team
                            else account_links.FIGHT_MESSAGE)


@router.post("/pvp/party/{party_id}/invite", response_model=PartyStateResponse)
async def invite_to_party(
    party_id: int,
    req: PartyInviteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    party = await _get_party_for_leader(db, party_id, current_user)

    target = await _get_character_info(db, req.character_id)
    if not target:
        raise HTTPException(404, "Целевой персонаж не найден")
    if target["current_location_id"] != party.location_id:
        raise HTTPException(400, "Игрок должен быть в той же локации")
    if await get_active_battle_for_character(db, req.character_id):
        raise HTTPException(400, "Игрок уже в бою")
    await _ensure_not_activity_locked(db, req.character_id, subject="Игрок")

    members = await _party_members(db, party.id)
    if any(m.character_id == req.character_id for m in members):
        raise HTTPException(409, "Игрок уже в группе")
    team_count = sum(
        1 for m in members
        if m.team == req.team and m.status != PartyMemberStatus.declined
    )
    if team_count >= settings.BATTLE_MAX_TEAM_SIZE:
        raise HTTPException(400, f"В команде максимум {settings.BATTLE_MAX_TEAM_SIZE} участников")

    # FEAT-239: no second character of one account in the lobby, on any team (before the gate is consumed).
    await _ensure_lobby_account_free(
        db, req.character_id, req.team,
        [m for m in members if m.status != PartyMemberStatus.declined],
    )

    # FEAT-237 stage 3 (Q4): inviting into a group-battle lobby is a challenge — the leader needs a
    # «Вызов на бой» post naming this player (consumed).
    if not await _consume_action_gate(
        party.leader_character_id, party.location_id, DUEL_GATE_TYPE, req.character_id,
    ):
        raise HTTPException(403, DUEL_GATE_MESSAGE)

    db.add(BattlePartyMember(
        party_id=party.id,
        character_id=req.character_id,
        user_id=target["user_id"],
        team=req.team,
        status=PartyMemberStatus.invited,
    ))
    await db.commit()

    leader_name = await _get_character_name(db, party.leader_character_id)
    await publish_notification(
        target_user_id=target["user_id"],
        message=f"{leader_name} приглашает вас в группу для боя!",
        ws_type="party_invitation",
        category=CATEGORY_PARTY,
        ws_data={"party_id": party.id, "leader_name": leader_name, "team": req.team},
    )
    await db.refresh(party)
    return await _build_party_state(db, party)


@router.post("/pvp/party/{party_id}/respond", response_model=PartyStateResponse)
async def respond_to_party(
    party_id: int,
    req: PartyRespondRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    if req.action not in ("accept", "decline"):
        raise HTTPException(400, "Действие должно быть 'accept' или 'decline'")

    res = await db.execute(select(BattleParty).where(BattleParty.id == party_id))
    party = res.scalars().first()
    if not party or party.status != BattlePartyStatus.forming:
        raise HTTPException(404, "Группа не найдена или уже не собирается")

    char = await _get_character_info(db, req.character_id)
    if not char or char["user_id"] != current_user.id:
        raise HTTPException(403, "Вы должны использовать своего персонажа")

    res = await db.execute(
        select(BattlePartyMember).where(
            BattlePartyMember.party_id == party_id,
            BattlePartyMember.character_id == req.character_id,
        )
    )
    member = res.scalars().first()
    if not member:
        raise HTTPException(404, "Вас не приглашали в эту группу")
    if member.is_leader:
        raise HTTPException(400, "Лидер не отвечает на собственное приглашение")

    if req.action == "accept":
        if char["current_location_id"] != party.location_id:
            raise HTTPException(400, "Вы должны быть в локации группы")
        if await get_active_battle_for_character(db, req.character_id):
            raise HTTPException(400, "Вы уже в бою")
        await _ensure_not_activity_locked(db, req.character_id)
        # FEAT-239: re-check — another character of this account may be in the lobby by now.
        await _ensure_lobby_account_free(
            db, req.character_id, member.team,
            [m for m in await _party_members(db, party_id)
             if m.status == PartyMemberStatus.accepted and m.character_id != req.character_id],
        )
        member.status = PartyMemberStatus.accepted
    else:
        member.status = PartyMemberStatus.declined
    member.responded_at = datetime.utcnow()
    await db.commit()

    char_name = await _get_character_name(db, req.character_id)
    leader = await _get_character_info(db, party.leader_character_id)
    verb = "принял" if req.action == "accept" else "отклонил"
    if leader:
        await publish_notification(
            target_user_id=leader["user_id"],
            message=f"{char_name} {verb} приглашение в группу.",
            ws_type="party_response",
            category=CATEGORY_PARTY,
            ws_data={"party_id": party.id, "accepted": req.action == "accept"},
        )
    await db.refresh(party)
    return await _build_party_state(db, party)


@router.post("/pvp/party/{party_id}/leave", response_model=PartyActionResponse)
async def leave_party(
    party_id: int,
    character_id: int = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Leave the party (self) or, if the caller is the leader, kick a member.
    The leader leaving disbands the party."""
    res = await db.execute(select(BattleParty).where(BattleParty.id == party_id))
    party = res.scalars().first()
    if not party or party.status != BattlePartyStatus.forming:
        raise HTTPException(404, "Группа не найдена или уже не собирается")

    leader = await _get_character_info(db, party.leader_character_id)
    is_leader_call = leader and leader["user_id"] == current_user.id

    target = await _get_character_info(db, character_id)
    if not target:
        raise HTTPException(404, "Персонаж не найден")
    # You may remove yourself, or (as leader) anyone.
    if target["user_id"] != current_user.id and not is_leader_call:
        raise HTTPException(403, "Можно убрать только себя")

    res = await db.execute(
        select(BattlePartyMember).where(
            BattlePartyMember.party_id == party_id,
            BattlePartyMember.character_id == character_id,
        )
    )
    member = res.scalars().first()
    if not member:
        raise HTTPException(404, "Участник не найден в группе")

    if member.is_leader:
        # Leader leaves -> disband.
        party.status = BattlePartyStatus.cancelled
        await db.commit()
        for m in await _party_members(db, party.id):
            if not m.is_leader:
                await publish_notification(
                    target_user_id=m.user_id,
                    message="Группа распущена лидером.",
                    ws_type="party_disbanded",
                    category=CATEGORY_PARTY,
                    ws_data={"party_id": party.id},
                )
        return PartyActionResponse(ok=True, party_id=party.id, message="Группа распущена")

    kicked_user = member.user_id
    await db.delete(member)
    await db.commit()
    if kicked_user != current_user.id:
        await publish_notification(
            target_user_id=kicked_user,
            message="Вас убрали из группы.",
            ws_type="party_kicked",
            category=CATEGORY_PARTY,
            ws_data={"party_id": party.id},
        )
    return PartyActionResponse(ok=True, party_id=party.id, message="Вы покинули группу")


@router.post("/pvp/party/{party_id}/start", response_model=PartyStartResponse)
async def start_party_battle(
    party_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    party = await _get_party_for_leader(db, party_id, current_user)

    # Drop anyone who wandered off; bail if the leader left.
    if not await _prune_party_by_location(db, party):
        raise HTTPException(400, "Группа распущена")

    members = [m for m in await _party_members(db, party.id)
               if m.status == PartyMemberStatus.accepted]
    if len(members) < 2:
        raise HTTPException(400, "Нужно минимум два подтверждённых участника")
    teams_present = {m.team for m in members}
    if len(teams_present) < 2:
        raise HTTPException(400, "Должны быть заполнены минимум две команды")
    for t in teams_present:
        if sum(1 for m in members if m.team == t) > settings.BATTLE_MAX_TEAM_SIZE:
            raise HTTPException(400, f"В команде максимум {settings.BATTLE_MAX_TEAM_SIZE} участников")
    for m in members:
        if await get_active_battle_for_character(db, m.character_id):
            raise HTTPException(400, "Один из участников уже в бою")
        await _ensure_not_activity_locked(db, m.character_id)
    # FEAT-239 (use-time, legacy lobbies / FEAT-240): every account at most once among the accepted members.
    keys = await account_links.account_keys(db, [m.character_id for m in members])
    seen_keys = [keys.get(int(m.character_id)) for m in members]
    seen_keys = [k for k in seen_keys if k is not None]
    if len(seen_keys) != len(set(seen_keys)):
        raise HTTPException(403, account_links.LOBBY_MESSAGE)

    player_ids = [m.character_id for m in members]
    teams = [m.team for m in members]
    battle_obj, participant_objs, first_actor_pid, _deadline = await _assemble_battle(
        db, player_ids, teams, _enum_val(party.battle_type), party.location_id
    )

    party.status = BattlePartyStatus.started
    party.battle_id = battle_obj.id
    await db.commit()

    battle_url = f"/location/{party.location_id}/battle/{battle_obj.id}"
    for m in members:
        await publish_notification(
            target_user_id=m.user_id,
            message="Бой начинается!",
            ws_type="party_started",
            ws_data={
                "party_id": party.id,
                "battle_id": battle_obj.id,
                "location_id": party.location_id,
                "battle_url": battle_url,
            },
        )
    return PartyStartResponse(ok=True, battle_id=battle_obj.id, battle_url=battle_url)


@router.get("/pvp/party/{party_id}", response_model=PartyStateResponse)
async def get_party(
    party_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    res = await db.execute(select(BattleParty).where(BattleParty.id == party_id))
    party = res.scalars().first()
    if not party:
        raise HTTPException(404, "Группа не найдена")
    if party.status == BattlePartyStatus.forming:
        await _prune_party_by_location(db, party)
        await db.refresh(party)
    return await _build_party_state(db, party)


@router.get("/pvp/parties/incoming", response_model=IncomingPartyInvitesResponse)
async def incoming_party_invites(
    db: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Forming parties where the current user has a pending (invited) member row."""
    res = await db.execute(
        select(BattleParty, BattlePartyMember)
        .join(BattlePartyMember, BattlePartyMember.party_id == BattleParty.id)
        .where(
            BattlePartyMember.user_id == current_user.id,
            BattlePartyMember.status == PartyMemberStatus.invited,
            BattleParty.status == BattlePartyStatus.forming,
        )
    )
    invites = []
    for party, member in res.all():
        leader_name = await _get_character_name(db, party.leader_character_id)
        member_count = len(await _party_members(db, party.id))
        invites.append(IncomingPartyInvite(
            party_id=party.id,
            leader_character_id=party.leader_character_id,
            leader_name=leader_name,
            battle_type=_enum_val(party.battle_type),
            team=member.team,
            member_count=member_count,
            created_at=party.created_at,
            expires_at=party.expires_at,
        ))
    return IncomingPartyInvitesResponse(invites=invites)


@router.post("/internal/party/leave-on-move", dependencies=[Depends(verify_internal_token)])
async def party_leave_on_move(character_id: int = Query(...), db: AsyncSession = Depends(get_db)):
    """Internal: called by locations-service when a character changes location —
    remove them from any forming party (disbanding it if they were the leader).
    Best-effort for the caller; requires `X-Internal-Token` (FEAT-170)."""
    res = await db.execute(
        select(BattleParty)
        .join(BattlePartyMember, BattlePartyMember.party_id == BattleParty.id)
        .where(
            BattlePartyMember.character_id == character_id,
            BattleParty.status == BattlePartyStatus.forming,
        )
    )
    for party in res.scalars().unique().all():
        await _prune_party_by_location(db, party)
    return {"ok": True}


app.include_router(router)
