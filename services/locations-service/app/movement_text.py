"""FEAT-250 §3.5 — the sentence of one movement-feed row, rendered at read time.

Pure functions, no DB access. Dry wording (owner decision): only «со стороны X» for an arrival and «в сторону X» for
a departure, 4 variants each, in the character's grammatical gender (``male`` / ``female``; ``genderless`` or unknown
→ the neutral variant in the present tense, no gendered past-tense verb). Exotic moves (teleport, jail, flee, eject,
put ashore, first placement, …) have no direction: «появился» / «исчез».

The location slot always follows «со стороны» / «в сторону», so only the genitive is needed: the admin field
``name_genitive`` → ``location_cases.genitive`` → the case-free «локации «X»» (grammatical: «локации» itself is the
genitive).

The variant is ``crc32("mv:{row id}") % len(pool)`` — stable per row, so the feed never flickers on refresh.

The result is a list of ``parts`` the client renders: ``{"type": "character", "text": name}`` (a profile link),
``{"type": "text", "text": …}`` and ``{"type": "location", "text": …}`` (a link to the other location).
"""

import re
import zlib
from typing import Dict, List, Optional

import location_cases

SEX_MALE = "male"
SEX_FEMALE = "female"
NEUTRAL = "neutral"

DIRECTION_ARRIVE = "arrive"
DIRECTION_LEAVE = "leave"
DIRECTIONS = (DIRECTION_ARRIVE, DIRECTION_LEAVE)

KIND_WALK = "walk"
KIND_TELEPORT = "teleport"
KIND_JAIL = "jail"
KIND_FLEE = "flee"
KIND_EJECT = "eject"
KIND_ASHORE = "ashore"
KIND_APPEAR = "appear"   # an untagged change (first placement, dungeon-wipe return, anything added later)
KINDS = (KIND_WALK, KIND_TELEPORT, KIND_JAIL, KIND_FLEE, KIND_EJECT, KIND_ASHORE, KIND_APPEAR)

PART_CHARACTER = "character"
PART_TEXT = "text"
PART_LOCATION = "location"

FALLBACK_NAME = "Кто-то"

# placeholders: {name} (the character) and {loc} (the other location, genitive)
Variant = Dict[str, str]


def _v(male: str, female: str, neutral: str) -> Variant:
    return {SEX_MALE: male, SEX_FEMALE: female, NEUTRAL: neutral}


WALK_ARRIVE = (
    _v("{name} пришёл со стороны {loc}", "{name} пришла со стороны {loc}", "{name} приходит со стороны {loc}"),
    _v("Со стороны {loc} показался силуэт — это был {name}", "Со стороны {loc} показался силуэт — это была {name}",
       "Со стороны {loc} показался силуэт: {name}"),
    _v("Со стороны {loc} пришёл {name}", "Со стороны {loc} пришла {name}", "Со стороны {loc} приходит {name}"),
    _v("{name} прибыл со стороны {loc}", "{name} прибыла со стороны {loc}", "{name} прибывает со стороны {loc}"),
)

WALK_LEAVE = (
    _v("{name} ушёл в сторону {loc}", "{name} ушла в сторону {loc}", "{name} уходит в сторону {loc}"),
    _v("{name} отправился в сторону {loc}", "{name} отправилась в сторону {loc}",
       "{name} отправляется в сторону {loc}"),
    _v("В сторону {loc} ушёл {name}", "В сторону {loc} ушла {name}", "В сторону {loc} уходит {name}"),
    _v("{name} двинулся в сторону {loc}", "{name} двинулась в сторону {loc}", "{name} движется в сторону {loc}"),
)

EXOTIC_ARRIVE = (
    _v("{name} появился", "{name} появилась", "{name} появляется"),
    _v("Откуда-то появился {name}", "Откуда-то появилась {name}", "Откуда-то появляется {name}"),
    _v("Здесь показался {name}", "Здесь показалась {name}", "Здесь показывается {name}"),
)

EXOTIC_LEAVE = (
    _v("{name} исчез", "{name} исчезла", "{name} исчезает"),
    _v("{name} пропал из виду", "{name} пропала из виду", "{name} пропадает из виду"),
    _v("{name} покинул это место", "{name} покинула это место", "{name} покидает это место"),
)

POOLS = {
    (KIND_WALK, DIRECTION_ARRIVE): WALK_ARRIVE,
    (KIND_WALK, DIRECTION_LEAVE): WALK_LEAVE,
    ("exotic", DIRECTION_ARRIVE): EXOTIC_ARRIVE,
    ("exotic", DIRECTION_LEAVE): EXOTIC_LEAVE,
}

_PLACEHOLDER = re.compile(r"\{(name|loc)\}")


def normalize_kind(kind: Optional[str]) -> str:
    """An unknown kind is stored / rendered as ``appear`` (the safe, no-direction default)."""
    return kind if kind in KINDS else KIND_APPEAR


def gender_key(sex: Optional[str]) -> str:
    return sex if sex in (SEX_MALE, SEX_FEMALE) else NEUTRAL


def variant_index(row_id: int, pool_size: int) -> int:
    return zlib.crc32(f"mv:{int(row_id)}".encode()) % pool_size if pool_size else 0


def location_slot(name: Optional[str], name_genitive: Optional[str]) -> List[dict]:
    """The parts of the location slot: the admin genitive → the auto genitive → «локации «X»»."""
    admin = (name_genitive or "").strip()
    if admin:
        return [{"type": PART_LOCATION, "text": admin}]
    auto = location_cases.genitive(name)
    if auto:
        return [{"type": PART_LOCATION, "text": auto}]
    return [{"type": PART_TEXT, "text": "локации «"}, {"type": PART_LOCATION, "text": str(name)},
            {"type": PART_TEXT, "text": "»"}]


def _merge_text(parts: List[dict]) -> List[dict]:
    out: List[dict] = []
    for part in parts:
        if part["type"] == PART_TEXT:
            if not part["text"]:
                continue
            if out and out[-1]["type"] == PART_TEXT:
                out[-1] = {"type": PART_TEXT, "text": out[-1]["text"] + part["text"]}
                continue
        out.append(part)
    return out


def render_parts(row_id: int, direction: str, kind: Optional[str], character_name: Optional[str],
                 sex: Optional[str], other_name: Optional[str] = None,
                 other_genitive: Optional[str] = None) -> List[dict]:
    """The sentence of one row as parts. A walk whose other location is gone (``other_name`` is None) renders as an
    exotic move; an unknown direction renders as an arrival."""
    direction = direction if direction in DIRECTIONS else DIRECTION_ARRIVE
    directed = normalize_kind(kind) == KIND_WALK and bool(other_name)
    pool = POOLS[(KIND_WALK if directed else "exotic", direction)]
    template = pool[variant_index(row_id, len(pool))][gender_key(sex)]
    name = (character_name or "").strip() or FALLBACK_NAME
    parts: List[dict] = []
    pos = 0
    for match in _PLACEHOLDER.finditer(template):
        parts.append({"type": PART_TEXT, "text": template[pos:match.start()]})
        if match.group(1) == "name":
            parts.append({"type": PART_CHARACTER, "text": name})
        else:
            parts.extend(location_slot(other_name, other_genitive))
        pos = match.end()
    parts.append({"type": PART_TEXT, "text": template[pos:]})
    return _merge_text(parts)


def plain_text(parts: List[dict]) -> str:
    """The sentence as plain text (logs, tests)."""
    return "".join(p.get("text", "") for p in parts)
