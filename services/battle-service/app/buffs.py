# buffs.py
"""Battle effects: application, ticks, durations, modifiers, cleanse.

FEAT-190: `apply_new_effects`, `tick_periodic_effects` and `_tick_resource`
take two optional callbacks, `absorb_fn` (shields) and `overheal_fn`
(Auromancer «Прилив»). Defaults are None and leave the behaviour unchanged.
This module only CALLS them — the logic lives in `passives.py`, because many
test suites replace `buffs` with a MagicMock and logic here would silently
become a mock.
"""
from random import choice
from typing import Dict, List, Optional

from stat_caps import effective_delta

# Stat keys the skill / item editors write → the attribute names the engine reads
# (character-attributes-service columns). The editors offer "Шанс уклонения" as
# `dodge_chance` and "Крит.урон" as `crit_damage`, but the damage formula reads
# `dodge` and `critical_damage`: without these aliases those effects were stored,
# shown on the card, and did nothing at all.
_ATTRIBUTE_ALIASES = {
    "crit_chance": "critical_hit_chance",
    "dodge_chance": "dodge",
    "crit_damage": "critical_damage",
}


def _canonical_attribute(attribute: str) -> str:
    return _ATTRIBUTE_ALIASES.get(attribute, attribute)

# ──────────────────────────────────────────────────────────
def _normalize_effect(row: Dict) -> Dict:
    """
    Разворачивает JSON-строку из БД в единый формат:
        {name, attribute, magnitude, duration}
    """
    name      = row["effect_name"]
    magnitude = row["magnitude"]
    duration  = row["duration"]

    if row.get("attribute_key"):  # StatModifier
        attribute = _canonical_attribute(row["attribute_key"])
    else:
        parts = [s.strip().lower() for s in name.split(":", 1)]
        if len(parts) == 2:
            kind, tail = parts
            if kind == "buff":
                attribute = "percent_damage" if tail == "all" else f"percent_damage_{tail}"
            elif kind == "resist":
                attribute = f"percent_resist_{tail}"
            else:
                attribute = name.replace(" ", "_").lower()
        else:
            attribute = name.replace(" ", "_").lower()

    eff = {
        "name"      : name,
        "attribute" : attribute,
        "magnitude" : magnitude,
        "duration"  : duration,
    }
    # Second strength of a complex effect (Burn: dodge reduction, percentage points).
    if row.get("secondary_magnitude") is not None:
        eff["secondary_magnitude"] = row["secondary_magnitude"]
    return eff


def normalize_source(source) -> str | None:
    """Нормализует «источник эффекта» в строку вида "item:42".

    Принимает кортеж/список `(kind, id)`, готовую строку "item:42" или None.
    Строка выбрана специально: состояние боя сериализуется в JSON и лежит в
    Redis до 48 часов, а кортеж после round-trip превратился бы в список и
    перестал совпадать сам с собой.
    Возвращает None, если источник не задан (эффекты навыков).
    """
    if source is None:
        return None
    if isinstance(source, (tuple, list)):
        if len(source) != 2:
            raise ValueError("source должен быть парой (kind, id)")
        kind, ident = source
    elif isinstance(source, str):
        text = source.strip()
        return text or None
    else:
        raise TypeError("source должен быть парой (kind, id), строкой или None")
    kind = str(kind).strip().lower()
    ident = str(ident).strip()
    if not kind or not ident:
        return None
    return f"{kind}:{ident}"


# FEAT-275: effects from ANY item share one "family" per (name, attribute,
# owner) — quality versions of one consumable (and different consumables with
# the same effect) replace each other instead of stacking.
ITEM_SOURCE_KIND = "item"


def _source_family(source_key: str) -> str:
    """"item:42" → "item"; any other source (e.g. "passive:bard") unchanged."""
    kind = source_key.split(":", 1)[0].strip().lower()
    return ITEM_SOURCE_KIND if kind == ITEM_SOURCE_KIND else source_key


def _effect_identity(eff: Dict, list_pid: int) -> tuple | None:
    """Ключ «то же самое применение» для обновления вместо накопления (FEAT-168).

    Ключ существует ТОЛЬКО у эффектов с известным источником (`source`), то
    есть у эффектов предметов. Эффекты навыков источника не имеют и никогда не
    объединяются: каждое применение — независимый экземпляр со своей
    длительностью и силой (кровотечение на 2 хода по 5 и кровотечение на
    3 хода по 10 тикают параллельно).

    Для эффектов предмета совпадать должны источник, имя, нормализованный
    атрибут и владелец (кастер). Записи из старого состояния Redis не имеют ни
    source, ни owner_id: source отсутствует ⇒ ключа нет ⇒ такие записи никогда
    не обновляются и не мешают (та же совместимость, что в decrement_durations).

    FEAT-275: для ПРЕДМЕТОВ в ключ идёт не «item:<id>», а только вид источника
    (`_source_family`). Обычный «Тоник силы» и «Тоник силы мастерской работы» —
    разные предметы, но эффект у них один и тот же (имя + атрибут), поэтому
    второй заменяет первый, а не складывается с ним. Пассивки ("passive:...")
    по-прежнему сравниваются по полному источнику.
    """
    src = eff.get("source")
    if not src:
        return None
    return (
        _source_family(str(src)),
        (eff.get("name") or "").strip().lower(),
        (eff.get("attribute") or "").strip().lower(),
        int(eff.get("owner_id", list_pid)),
    )


def apply_new_effects(
    state: Dict,
    pid: int,
    raw_effect_rows: List[Dict],
    is_enemy: bool = False,
    owner_pid: int | None = None,
    source=None,
    absorb_fn=None,
    overheal_fn=None,
) -> None:
    """
    • Для hp/mana/energy/stamina — применяем сразу (clamp 0..max_*); при duration > 1 —
      ещё по дозе на каждом ходу кастера (всего duration доз)
    • Для остальных — нормализуем и кладём в active_effects[pid]
    • is_enemy=True — эффекты применяются к врагу (положительные мгновенные
      значения инвертируются в урон, чтобы не лечить противника)
    • owner_pid — id участника, который КАСТанул эффект (caster). Если None,
      считаем, что владелец = target (legacy-поведение). Owner используется
      для тика длительности: эффект убывает только в конце хода владельца,
      даже если лежит в active_effects цели.
    • source — источник эффекта, пара (kind, id), например ("item", 42).
      По умолчанию None — так его передают НАВЫКИ.

    FEAT-168, правило накопления:
    • НАВЫКИ (source=None) — накапливаются как раньше: каждое применение
      добавляет отдельную запись со своей длительностью и силой, записи тикают
      независимо друг от друга.
    • ПРЕДМЕТЫ (source=("item", item_id)) — не накапливаются: повторное
      применение ТОГО ЖЕ предмета обновляет его собственную запись на месте
      (duration = max(старая, новая), magnitude = новая). Эффекты навыков
      с тем же именем не трогаются — ключ включает вид источника.
    • FEAT-275: ДРУГОЙ предмет с тем же эффектом (имя + атрибут, тот же
      владелец) — например, «Тоник силы мастерской работы» после обычного —
      ЗАМЕНЯЕТ запись целиком: новые сила, длительность и источник.

    Флаг `fresh` выставляется ТОЛЬКО у по-настоящему новой записи; при
    обновлении уже активного эффекта он не трогается, иначе эффект пропустил бы
    один тик (подновлённый яд переставал бы наносить урон на ход).

    FEAT-190, необязательные колбэки (по умолчанию None → поведение
    побайтово прежнее). Логика щитов/«Прилива» живёт в passives.py, а не
    здесь: ~30 наборов тестов подменяют `buffs` моком, и логика внутри него
    молча превратилась бы в MagicMock. buffs только вызывает колбэки:
    • absorb_fn(pid, amount) -> remaining — для каждого УМЕНЬШЕНИЯ HP
      (после инверсии is_enemy): шкала меняется на −remaining, а сохранённая
      доза `magnitude` для следующих тиков остаётся исходной (без вычета щита).
    • overheal_fn(pid, intended, applied, owner_id) — для каждой
      ПОЛОЖИТЕЛЬНОЙ дозы HP после _change_resource (intended = доза,
      applied = реальное изменение шкалы).
    """
    aid = str(pid)
    owner_id = int(owner_pid) if owner_pid is not None else int(pid)
    source_key = normalize_source(source)

    for row in raw_effect_rows:
        eff = _normalize_effect(row)
        if eff["attribute"] in RESOURCE_ATTRS:
            magnitude = eff["magnitude"]
            # Вражеские эффекты с положительной magnitude на HP/mana/etc
            # должны наносить урон, а не лечить
            if is_enemy and magnitude > 0:
                magnitude = -magnitude
            delta = magnitude
            if absorb_fn is not None and eff["attribute"] == "hp" and magnitude < 0:
                delta = -absorb_fn(int(pid), -magnitude)
            applied = _change_resource(state["participants"][aid], eff["attribute"], delta)
            if overheal_fn is not None and eff["attribute"] == "hp" and magnitude > 0:
                overheal_fn(int(pid), magnitude, applied, owner_id)
            # The first dose lands now; with a longer duration the rest arrive one
            # per caster turn (tick_periodic_effects), `duration` doses in total.
            if (eff.get("duration") or 0) <= 1:
                continue
            eff["magnitude"] = magnitude
            eff["duration"] -= 1
        elif eff["name"].lower() in _SKILL_BLOCKERS and eff["attribute"] == "random":
            # "Случайно": the blocked skill type is drawn once, when the effect lands.
            eff["attribute"] = choice(SKILL_TYPES)
        # Everything left is durable: it goes into active_effects.
        eff["owner_id"] = owner_id
        # Freshly cast: must NOT tick on the same turn it was applied, so its
        # remaining duration stays equal to the applied value until the next
        # owner turn (FEAT-143 — keeps active-effect duration == log duration).
        eff["fresh"] = True
        if source_key:
            eff["source"] = source_key
        lst = state.setdefault("active_effects", {}).setdefault(aid, [])
        key = _effect_identity(eff, int(pid))
        existing = None
        if key is not None:  # источника нет (навык) ⇒ всегда новая запись
            existing = next(
                (e for e in lst if _effect_identity(e, int(pid)) == key), None
            )
        if existing is None:
            lst.append(eff)
            continue
        if existing.get("source") != eff.get("source"):
            # FEAT-275: another item with the same effect (e.g. a better-quality
            # version of the tonic) — the newest one REPLACES the old record:
            # its own strength, its own duration, its own source. Keeping
            # max(duration) here would let a short strong potion borrow the
            # long duration of a weak one. `fresh` is kept as for a refresh.
            existing["source"] = eff["source"]
            existing["duration"] = eff.get("duration") or 0
            existing["magnitude"] = eff["magnitude"]
            if "secondary_magnitude" in eff:
                existing["secondary_magnitude"] = eff["secondary_magnitude"]
            else:
                existing.pop("secondary_magnitude", None)
            existing["owner_id"] = owner_id
            continue
        # Refresh-in-place: длительность не суммируется, а продлевается до
        # большей из двух; сила эффекта берётся новая.
        # Флаг `fresh` НЕ выставляется заново: он существует только для
        # пропуска первого тика в ход наложения. Если сбрасывать его при
        # обновлении, уже работающий DoT (например, подновлённый яд) терял
        # бы один тик урона — игрок этого не ожидает. Уже висящий эффект
        # продолжает тикать в своём ритме.
        old_duration = existing.get("duration") or 0
        new_duration = eff.get("duration") or 0
        existing["duration"] = max(old_duration, new_duration)
        existing["magnitude"] = eff["magnitude"]
        if "secondary_magnitude" in eff:
            existing["secondary_magnitude"] = eff["secondary_magnitude"]
        existing["owner_id"] = owner_id


# Resource rows (StatModifier hp / mana / energy / stamina) change the bar
# directly instead of modifying a stat.
RESOURCE_ATTRS = ("hp", "mana", "energy", "stamina")

# Control effects that block one skill type; "random" is resolved on application.
_SKILL_BLOCKERS = ("knockdown", "windburn")
SKILL_TYPES = ("attack", "defense", "support")


def _change_resource(part: Dict, attribute: str, delta: float) -> float:
    """Adds `delta` to a resource bar, clamped to 0..max. Returns the real change."""
    old = part[attribute]
    part[attribute] = max(0, min(part[f"max_{attribute}"], old + delta))
    return part[attribute] - old


# Complex effects that deal periodic HP damage each turn (magnitude = HP/turn).
# Detected by normalized attribute or effect name; Poison only when its subtype
# (carried in `attribute` via attribute_key) is periodic_damage.
_PERIODIC_DAMAGE = {"bleeding", "burn"}


def _is_periodic_damage(eff: Dict) -> bool:
    attr = (eff.get("attribute") or "").lower()
    name = (eff.get("name") or "").lower()
    if attr in _PERIODIC_DAMAGE or name in _PERIODIC_DAMAGE:
        return True
    return name == "poison" and attr == "periodic_damage"


def evaluate_control(actor_effects: List[Dict]) -> tuple:
    """Control effects on the acting participant (FEAT-143 group B).

    Returns (full_skip_reason, blocked_skill_types):
      * full_skip_reason — "Stun" / "Poison" if the actor loses the whole turn,
        else None;
      * blocked_skill_types — set of "attack"/"defense"/"support" that Knockdown
        or Windburn block this turn.
    """
    full_skip = None
    blocked: set = set()
    for e in actor_effects or []:
        name = (e.get("name") or "").lower()
        attr = (e.get("attribute") or "").lower()
        if name == "stun":
            full_skip = full_skip or "Stun"
        elif name == "poison" and attr == "paralysis":
            full_skip = full_skip or "Poison"
        elif name in ("knockdown", "windburn") and attr in ("attack", "defense", "support"):
            blocked.add(attr)
    return full_skip, blocked


def first_cycle_limit_skills(attack_id, defense_id, support_id) -> tuple:
    """First cycle (FEAT-143): only ONE skill type may be used per turn. Keeps
    the first present one in priority order attack > defense > support and nulls
    the rest. Returns (attack_id, defense_id, support_id)."""
    kept = False
    out = []
    for sid in (attack_id, defense_id, support_id):
        if sid and not kept:
            kept = True
            out.append(sid)
        else:
            out.append(None)
    return tuple(out)


def tick_periodic_effects(
    state: Dict,
    participant_id: int | None = None,
    absorb_fn=None,
    overheal_fn=None,
) -> List[Dict]:
    """Apply periodic HP damage (bleeding / burn / periodic poison) for effects
    OWNED by `participant_id` — same ownership model as decrement_durations, so a
    DoT ticks on its caster's turn together with its duration. Freshly-cast
    effects are skipped (no tick on the turn they were applied). Returns a list
    of `effect_tick` events for the battle log. Call BEFORE decrement_durations
    (which clears the `fresh` flag).

    FEAT-190 optional callbacks (None → unchanged behaviour; the logic lives in
    passives.py because this module is MagicMock-ed in many suites):
      * absorb_fn(pid, amount) -> remaining — shields eat DoT before the HP
        bar; the event `amount` stays "HP actually lost". Also passed through
        to `_tick_resource` for negative HP doses.
      * overheal_fn(pid, intended, applied, owner_id) — passed through to
        `_tick_resource` for positive HP doses (HoT).
    """
    active = state.get("active_effects", {})
    owner_filter = int(participant_id) if participant_id is not None else None
    events: List[Dict] = []

    for pid, lst in active.items():
        for eff in lst:
            eff_owner = eff.get("owner_id", int(pid))
            if owner_filter is not None and eff_owner != owner_filter:
                continue
            if eff.get("fresh"):
                continue
            if eff.get("attribute") in RESOURCE_ATTRS:
                event = _tick_resource(
                    state, pid, eff, eff_owner,
                    absorb_fn=absorb_fn, overheal_fn=overheal_fn,
                )
                if event:
                    events.append(event)
                continue
            if not _is_periodic_damage(eff):
                continue
            amount = abs(eff.get("magnitude", 0))
            if amount <= 0:
                continue
            part = state["participants"].get(str(pid))
            if not part or part["hp"] <= 0:
                continue
            if absorb_fn is not None:
                amount = absorb_fn(int(pid), amount)
            new_hp = max(0, part["hp"] - amount)
            dealt = part["hp"] - new_hp
            part["hp"] = new_hp
            part["total_damage_received"] = part.get("total_damage_received", 0) + int(dealt)
            events.append({
                "event": "effect_tick",
                "target": int(pid),
                "source": eff_owner,
                "effect": eff.get("name"),
                "attribute": eff.get("attribute"),
                "amount": int(dealt),
            })
    return events


def _tick_resource(
    state: Dict, pid: str, eff: Dict, owner: int, absorb_fn=None, overheal_fn=None
) -> Dict | None:
    """One dose of a resource-over-time effect (StatModifier hp/mana/... with a
    duration). Lost HP is logged like any periodic damage (`effect_tick`), so it
    counts as damage received; every other change is a `resource_tick`.

    FEAT-190 optional callbacks (None → unchanged): `absorb_fn(pid, amount) ->
    remaining` for a negative HP dose (the stored dose `magnitude` is never
    altered); `overheal_fn(pid, intended, applied, owner)` for a positive HP
    dose, called BEFORE the "nothing changed" early return so a dose on a
    full-HP target reports its whole overflow."""
    part = state["participants"].get(str(pid))
    if not part or part["hp"] <= 0:
        return None
    attribute = eff["attribute"]
    magnitude = eff.get("magnitude", 0)
    delta = magnitude
    if absorb_fn is not None and attribute == "hp" and magnitude < 0:
        delta = -absorb_fn(int(pid), -magnitude)
    change = _change_resource(part, attribute, delta)
    if overheal_fn is not None and attribute == "hp" and magnitude > 0:
        overheal_fn(int(pid), magnitude, change, owner)
    if not change:
        return None
    if attribute == "hp" and change < 0:
        part["total_damage_received"] = part.get("total_damage_received", 0) + int(-change)
        return {
            "event": "effect_tick", "target": int(pid), "source": owner,
            "effect": eff.get("name"), "attribute": attribute, "amount": int(-change),
        }
    return {
        "event": "resource_tick", "target": int(pid), "source": owner,
        "effect": eff.get("name"), "attribute": attribute, "amount": round(change, 2),
    }


def decrement_durations(state: Dict, participant_id: int | None = None) -> None:
    """
    Уменьшаем duration активных эффектов в конце хода владельца (caster).
    Если participant_id указан — тикают ТОЛЬКО эффекты, которые КАСТанул
    этот участник, независимо от того, на ком они висят. Это гарантирует,
    что дебафф, повешенный на врага, убывает на ходу кастера, а не жертвы.
    Если None — тикает у всех (legacy).
    Эффекты без owner_id считаются принадлежащими участнику, в чьём списке
    они лежат (обратная совместимость со старым state в Redis).
    Удаляем, когда duration == 0.
    """
    active = state.get("active_effects", {})
    pids = list(active.keys())
    owner_filter = int(participant_id) if participant_id is not None else None

    for pid in pids:
        lst = active.get(pid)
        if not lst:
            continue
        new_lst = []
        for eff in lst:
            eff_owner = eff.get("owner_id", int(pid))  # legacy: own list
            if owner_filter is not None and eff_owner != owner_filter:
                new_lst.append(eff)
                continue
            # Skip the very first tick — the turn the effect was cast on.
            if eff.pop("fresh", False):
                new_lst.append(eff)
                continue
            eff["duration"] -= 1
            if eff["duration"] > 0:
                new_lst.append(eff)
        active[pid] = new_lst


# Complex effects that act as stat / resist / damage modifiers, expanded onto the
# engine's existing channels (percent_damage_*, percent_resist_*, primary attrs).
# Convention: `magnitude` is the effect's positive strength; the direction is
# baked in here (debuffs contribute negative deltas, buffs positive). This mirrors
# the COMPLEX_EFFECTS descriptions in the frontend skill editor.
_PRIMARY_ATTRS = ("strength", "agility", "intelligence", "endurance")
_PHYSICAL_TYPES = ("physical", "catting", "crushing", "piercing")


def _expand_complex_effect(name: str, magnitude: float) -> Dict[str, float] | None:
    """Map a complex-effect NAME to engine modifier contributions, or None if the
    effect isn't a modifier (periodic-damage / control effects return None)."""
    n = (name or "").lower()
    m = abs(magnitude)
    if n == "armorbreak":            # −все физические сопротивления
        return {f"percent_resist_{t}": -m for t in _PHYSICAL_TYPES}
    if n == "freeze":                # −все сопротивления
        return {"percent_resist_all": -m}
    if n == "electrify":             # +весь входящий урон (= −сопротивление)
        return {"percent_resist_all": -m}
    if n == "daze":                  # −весь исходящий урон
        return {"percent_damage_all": -m}
    if n == "wet":                   # −исходящий магический урон
        return {"percent_damage_magic": -m}
    if n == "holy":                  # +все 4 первичных атрибута
        return {a: m for a in _PRIMARY_ATTRS}
    if n == "curse":                 # −все 4 первичных атрибута
        return {a: -m for a in _PRIMARY_ATTRS}
    return None


# Poison subtypes that weaken the target instead of ticking or stunning.
POISON_STAT_REDUCTION = "stat_reduction"      # like Curse: −4 primary attributes
POISON_DEFENSE_REDUCTION = "defense_reduction"  # like Freeze: −all resistances


def _expand_poison_subtype(subtype, magnitude: float) -> Dict[str, float] | None:
    """Modifier contributions of a Poison by its subtype, or None for the
    subtypes that are not modifiers (periodic_damage, paralysis)."""
    s = (subtype or "").strip().lower()
    m = abs(magnitude or 0)
    if s == POISON_STAT_REDUCTION:
        return {a: -m for a in _PRIMARY_ATTRS}
    if s == POISON_DEFENSE_REDUCTION:
        return {"percent_resist_all": -m}
    return None


# Derived stats per EFFECTIVE point of a primary attribute — mirrors
# character-attributes-service `PRIMARY_DERIVED_EFFECTS` (constants.py there:
# STAT_BONUS_PER_POINT = 0.1, ENDURANCE_RES_EFFECTS_MULTIPLIER = 0.2). A battle
# effect that moves a primary attribute moves these with it; FEAT-195: by
# per_point * (eff(base + delta) - eff(base)) when the base value is known.
_PHYSICAL_RESISTS = ("res_physical", "res_catting", "res_crushing", "res_piercing")
_MAGICAL_RESISTS = ("res_magic", "res_fire", "res_ice", "res_watering",
                    "res_electricity", "res_wind", "res_sainting", "res_damning")
_DERIVED_PER_POINT = {
    "strength": {k: 0.1 for k in _PHYSICAL_RESISTS},
    "agility": {"dodge": 0.1},
    "intelligence": {k: 0.1 for k in _MAGICAL_RESISTS},
    "endurance": {"res_effects": 0.2},
    "luck": {"dodge": 0.1, "critical_hit_chance": 0.1, "res_effects": 0.1},
}


def aggregate_modifiers(
    effects_for_participant: List[Dict],
    base_attributes: Optional[Dict] = None,
) -> Dict[str, float]:
    """
    Складывает magnitude по движковым ключам. Сложные эффекты-модификаторы
    (ArmorBreak, Freeze, Electrify, Daze, Wet, Holy, Curse) раскрываются в
    соответствующие каналы; остальные (StatModifier / Buff: / Resist: /
    MagicImpact через attribute_key) используют свой нормализованный attribute.
    Изменение первичного атрибута тянет за собой производные (уклонение,
    сопротивления, крит, сопротивление эффектам) — так же, как в
    character-attributes-service.

    FEAT-195: base_attributes — атрибуты участника БЕЗ баффов. Если переданы,
    прирост производных = per_point * (eff(base + Δ) - eff(base)) (кап от суммы,
    порог 100/200 учитывается). Без них (только знак, `_is_stat_down`) —
    линейный per_point * Δ: знак тот же, eff монотонна.
    """
    summary: Dict[str, float] = {}
    for eff in effects_for_participant:
        name = (eff.get("name") or "").lower()
        if name == "burn":
            # The DoT itself ticks elsewhere; while it burns, the target dodges worse.
            dodge_down = abs(eff.get("secondary_magnitude") or 0)
            if dodge_down:
                summary["dodge"] = summary.get("dodge", 0.0) - dodge_down
            continue
        if name == "poison":
            # The subtype rides in `attribute`. Periodic damage ticks elsewhere and
            # paralysis is control; only the two weakening subtypes move stats.
            expanded = _expand_poison_subtype(eff.get("attribute"), eff.get("magnitude", 0))
            for key, delta in (expanded or {}).items():
                summary[key] = summary.get(key, 0.0) + delta
            continue
        expanded = _expand_complex_effect(eff.get("name", ""), eff.get("magnitude", 0))
        if expanded is not None:
            for key, delta in expanded.items():
                summary[key] = summary.get(key, 0.0) + delta
            continue
        attribute = _canonical_attribute(eff["attribute"])
        if attribute in RESOURCE_ATTRS:
            continue  # bars change per tick, not as a stat
        summary[attribute] = summary.get(attribute, 0.0) + eff["magnitude"]

    for primary, derived in _DERIVED_PER_POINT.items():
        delta = summary.get(primary)
        if not delta:
            continue
        if base_attributes is not None:
            base_value = base_attributes.get(primary, 0) or 0
            worth = effective_delta(base_value, base_value + delta)
        else:
            worth = delta
        for key, per_point in derived.items():
            summary[key] = summary.get(key, 0.0) + worth * per_point
    return summary


def build_percent_damage_buffs(mods: Dict[str, float]) -> Dict[str, float]:
    """
    Из aggregated modifiers достаёт только percent_damage*.
    """
    out: Dict[str, float] = {}
    for k, v in mods.items():
        if k == "percent_damage":
            out["all"] = v
        elif k.startswith("percent_damage_"):
            out[k[len("percent_damage_"):]] = v
    return out


# Типы урона, у которых есть парная колонка сопротивления `res_<тип>`
# в character-attributes-service. Тип, которого здесь нет, режется только баффами.
RESISTED_DAMAGE_TYPES = (
    "physical", "catting", "crushing", "piercing",
    "magic", "fire", "ice", "watering", "electricity", "wind",
    "sainting", "damning",
)


def net_resist(attributes: Dict[str, float], kind: str) -> float:
    """Protection against `kind` (a damage type or "effects"): `res_<kind>`
    minus `vul_<kind>`. Below zero the hit (or the effect) gets through harder.

    The `vul_*` columns have always been summed from gear into the character's
    attributes, but nothing in battle read them — a vulnerability on an item
    was only text. Everything that defends now goes through here.
    """
    return float(attributes.get(f"res_{kind}") or 0.0) - float(attributes.get(f"vul_{kind}") or 0.0)


def build_percent_resist_buffs(
    mods: Dict[str, float], attributes: Dict[str, float] | None = None
) -> Dict[str, float]:
    """Сопротивления защищающегося: боевые плюс, если переданы, постоянные.

    `mods` — временные `percent_resist*` от навыков и предметов.
    `attributes` — атрибуты бойца; из них берутся колонки `res_<тип>` за вычетом
    `vul_<тип>` (net_resist), то есть сила, интеллект и модификаторы снаряжения.

    Раньше функция знала только про баффы, и колонки `res_*` не читались в
    battle-service ни разу: сила и интеллект не давали защиты, а броня с
    сопротивлениями была украшением. Складываем оба источника в один процент —
    отрицательная сумма по-прежнему означает уязвимость, ровно как у Armorbreak
    и Freeze.

    Имя оставлено прежним намеренно: несколько наборов тестов подменяют модуль
    `buffs` моком и настраивают функции поимённо, поэтому новое экспортируемое
    имя в `main` осталось бы неинициализированным моком.
    """
    out: Dict[str, float] = {}
    if attributes:
        for dmg_type in RESISTED_DAMAGE_TYPES:
            value = net_resist(attributes, dmg_type)
            if value:
                out[dmg_type] = value
    for k, v in mods.items():
        if k == "percent_resist":
            out["all"] = out.get("all", 0.0) + v
        elif k.startswith("percent_resist_"):
            key = k[len("percent_resist_"):]
            out[key] = out.get(key, 0.0) + v
    return out


# ──────────────────────────────────────────────────────────
# FEAT-168: снятие эффектов (противоядия, свитки очищения)
#
# Селектор приходит из строки предмета (item_effects.attribute_key у строки
# с effect_name="Cleanse") — то есть настраивается админом. Что бы админ ни
# настроил, полный контроль с пропуском хода снять нельзя: это правило движка.

SELECTOR_DEBUFF = "debuff"                  # всё, что повесил кто-то другой
SELECTOR_PERIODIC_DAMAGE = "periodic_damage"  # только DoT
SELECTOR_CONTROL_PARTIAL = "control_partial"  # Knockdown / Windburn
SELECTOR_STAT_DOWN = "stat_down"            # эффекты с отрицательным вкладом
SELECTOR_ALL = "all"                        # всё снимаемое, включая свои баффы

# Набор именованных селекторов; любое другое значение трактуется как имя
# конкретного эффекта (например "Bleeding").
CLEANSE_SELECTORS = frozenset({
    SELECTOR_DEBUFF,
    SELECTOR_PERIODIC_DAMAGE,
    SELECTOR_CONTROL_PARTIAL,
    SELECTOR_STAT_DOWN,
    SELECTOR_ALL,
})

# Селектор по умолчанию, если у строки Cleanse не задан attribute_key —
# поведение обычного противоядия.
DEFAULT_CLEANSE_SELECTOR = SELECTOR_DEBUFF


def is_unremovable(eff: Dict) -> bool:
    """True для эффектов, дающих полный пропуск хода (Stun, Poison:paralysis).

    Такие эффекты не снимаются НИКАКИМ очищением, включая селектор "all".
    Правило движка, а не настройка предмета (FEAT-168 §3.2).
    Список полного контроля берётся из evaluate_control, чтобы две функции
    не разъезжались.
    """
    full_skip, _ = evaluate_control([eff])
    return full_skip is not None


def _is_partial_control(eff: Dict) -> bool:
    _, blocked = evaluate_control([eff])
    return bool(blocked)


def _is_stat_down(eff: Dict) -> bool:
    """Эффект уменьшает характеристики/сопротивления/урон цели."""
    # aggregate_modifiers ожидает нормализованный attribute; у записей из
    # старого состояния он всегда есть, но подстрахуемся без глотания ошибки.
    probe = dict(eff)
    if not probe.get("attribute"):
        probe["attribute"] = (probe.get("name") or "").replace(" ", "_").lower()
    probe.setdefault("magnitude", 0)
    mods = aggregate_modifiers([probe])
    return any((value or 0) < 0 for value in mods.values())


def _is_hostile_effect(eff: Dict, list_pid: int, participants: Dict) -> bool:
    """A cleanse-able "debuff" = an effect laid by an ENEMY. Buffs from allies
    (ally skills, «Вдохновение», «Шёпот духов») are not debuffs. Own effects
    and legacy rows without owner_id are not debuffs either. An owner missing
    from `participants` keeps the old rule (any foreign owner = debuff)."""
    owner = int(eff.get("owner_id", list_pid))
    if owner == list_pid:
        return False
    me = participants.get(str(list_pid)) if isinstance(participants, dict) else None
    them = participants.get(str(owner)) if isinstance(participants, dict) else None
    if isinstance(me, dict) and isinstance(them, dict):
        return me.get("team") != them.get("team")
    return True


def _matches_selector(eff: Dict, selector: str, list_pid: int,
                      participants: Dict | None = None) -> bool:
    if selector == SELECTOR_ALL:
        return True
    if selector == SELECTOR_DEBUFF:
        return _is_hostile_effect(eff, list_pid, participants)
    if selector == SELECTOR_PERIODIC_DAMAGE:
        return _is_periodic_damage(eff)
    if selector == SELECTOR_CONTROL_PARTIAL:
        return _is_partial_control(eff)
    if selector == SELECTOR_STAT_DOWN:
        return _is_stat_down(eff)
    # Конкретный эффект по имени (или по нормализованному атрибуту —
    # админ может указать и то, и другое, например "Bleeding"/"bleeding").
    name = (eff.get("name") or "").strip().lower()
    attribute = (eff.get("attribute") or "").strip().lower()
    return selector in (name, attribute)


def remove_effects(
    state: Dict,
    pid: int,
    *,
    selector: str,
    limit: int = 0,
) -> List[Dict]:
    """Снимает с участника `pid` эффекты, подходящие под `selector`.

    selector: debuff | periodic_damage | control_partial | stat_down | all
              либо имя конкретного эффекта ("Bleeding").
              Пустое значение трактуется как "debuff" (обычное противоядие).
    limit:    сколько эффектов снять; 0 (и любое значение <= 0) — снять все
              подходящие. Снимаются самые старые записи из списка.

    Возвращает список снятых эффектов (как они лежали в состоянии) — для
    события `effects_removed` в журнале боя.

    НИКОГДА не снимает полный контроль с пропуском хода (Stun, Poison с
    атрибутом 'paralysis'), даже при selector="all" — правило движка.

    Записи из старого состояния Redis (без owner_id / fresh) обрабатываются
    так же, как в decrement_durations: владельцем считается участник, в чьём
    списке лежит эффект.
    """
    active = state.get("active_effects", {})
    aid = str(pid)
    lst = active.get(aid)
    if not lst:
        return []

    sel = (selector or "").strip().lower() or DEFAULT_CLEANSE_SELECTOR
    participants = state.get("participants") or {}
    max_removals = int(limit or 0)
    list_pid = int(pid)

    kept: List[Dict] = []
    removed: List[Dict] = []
    for eff in lst:
        if is_unremovable(eff):
            kept.append(eff)
            continue
        if max_removals > 0 and len(removed) >= max_removals:
            kept.append(eff)
            continue
        if _matches_selector(eff, sel, list_pid, participants):
            removed.append(eff)
        else:
            kept.append(eff)

    if removed:
        active[aid] = kept
    return removed
