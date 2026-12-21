"""FEAT-261: what an AI resident knows beyond his own card — knowledge cards by layer and his acquaintances.

* Knowledge cards (``npc_knowledge_cards``): layer world (everybody) / country / region (by where the NPC stands) /
  craft / organisation (by his tags, ``npc_knowledge_tags`` → ``npc_knowledge_topics``). Only approved cards reach the
  AI. Priority = order: an auto header («Ты живёшь: край …, страна …»), region, country, world, craft, organisations
  (topic sort order), inside a layer ``sort_order, id``. A card that does not fit ``NPC_KNOWLEDGE_NPC_MAX`` is skipped
  whole, the next smaller one may still fit. A region named «… (WORK IN PROGRESS)» gives no region cards and the
  header names only the country.
* Acquaintances = ``npc_ai_pinned_facts`` rows whose ``character_id`` is another resident (not a mob): name, role
  (+craft), where he usually is, a bio clip, the newest lines. The dead stay (owner decision 2026-12-22) and are given
  as dead (how — from an applied «судьба жителя», if one killed him). ≤ ``NPC_ACQ_MAX``: if more, those named in the
  post first, then those standing nearby, then the oldest; rendered by first row id, so the same set gives the same
  text. An acquaintance standing nearby is dropped from «Жители рядом».

Both blocks go after ``</контекст>`` into the static (cached, per NPC) system block — identical for every player of
the NPC (the post decides only when there are more than ``NPC_ACQ_MAX`` acquaintances). Built only on the AI path.

Readers never raise on the reply path: an unreadable part (a test DB without the tables) is simply absent. The admin
preview calls the very same ``load`` + ``format_blocks``.
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Set, Tuple

from fastapi import HTTPException
from sqlalchemy import bindparam, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import econ_ledger
import models
import quest_secrets
import schemas
from npc_ai_prompts import ROLE_LABELS, clip, neutralize, post_plain_text

logger = logging.getLogger(__name__)

WIP_MARKER = "WORK IN PROGRESS"
ACQ_BIO_MAX = 150          # = npc_ai_context.NEARBY_BIO_MAX (not imported: npc_ai_context imports this module)
DEATH_NOTE_MAX = 200

L_WORLD = schemas.NPC_KNOWLEDGE_LAYER_WORLD
L_COUNTRY = schemas.NPC_KNOWLEDGE_LAYER_COUNTRY
L_REGION = schemas.NPC_KNOWLEDGE_LAYER_REGION
L_CRAFT = schemas.NPC_KNOWLEDGE_LAYER_CRAFT
L_ORG = schemas.NPC_KNOWLEDGE_LAYER_ORGANIZATION
LAYER_PRIORITY = {L_REGION: 0, L_COUNTRY: 1, L_WORLD: 2, L_CRAFT: 3, L_ORG: 4}
WORLD_TARGET_NAME = "Весь мир"

R_DRAFT = "черновик — ИИ его не получает"
R_TOO_LONG = f"длиннее {schemas.NPC_KNOWLEDGE_CARD_MAX} знаков"
R_BUDGET = f"не помещается в общий объём памяток ({schemas.NPC_KNOWLEDGE_NPC_MAX} знаков)"
R_WIP = "край помечен WORK IN PROGRESS — памятки края не выдаются"
R_ACQ_LIMIT = f"больше {schemas.NPC_ACQ_MAX} знакомых — в этот ответ не вошёл"
R_ACQ_BUDGET = f"не помещается в общий объём знакомых ({schemas.NPC_ACQ_TOTAL_MAX} знаков)"

NOTE_WIP = "Край «{region}» помечен WORK IN PROGRESS: его памятки не выдаются, в заголовке — только страна"
NOTE_HIDDEN = "Страна «{country}» скрыта с карты игроков — для жителя это обычная страна, её памятки выдаются"
NOTE_NO_LOCATION = "У жителя нет локации: выдаются только памятки мира, ремесла и организаций"
NOTE_NO_REGION = "Локация жителя не относится ни к одному краю: памятки края и страны не выдаются"
NOTE_BY_PREVIEW = ("Если знакомых больше {max}, в ответ идут сначала названные в посте, потом стоящие рядом, "
                   "потом самые давние; здесь — без поста")

MSG_NPC_NOT_FOUND = "Житель не найден"
MSG_NPC_IS_MOB = "Моб не может иметь ремесла и организаций"
MSG_TOPIC_NOT_FOUND = "Запись справочника не найдена"
MSG_TOPIC_DUPLICATE = "Такая запись справочника уже есть"
MSG_TOPIC_HAS_CARDS = "У этой записи есть памятки — сначала удалите их"
MSG_CARD_NOT_FOUND = "Памятка не найдена"
MSG_CARD_DUPLICATE = "Памятка с таким названием у этой цели уже есть"
MSG_TARGET = {
    L_COUNTRY: "Страна не найдена",
    L_REGION: "Край не найден",
    L_CRAFT: "Ремесло не найдено в справочнике",
    L_ORG: "Организация не найдена в справочнике",
}
MSG_TARGET_BY_NAME = {
    L_COUNTRY: "Страна «{name}» не найдена",
    L_REGION: "Край «{name}» не найден",
    L_CRAFT: "Ремесло «{name}» не найдено в справочнике",
    L_ORG: "Организация «{name}» не найдена в справочнике",
}
MSG_TARGET_AMBIGUOUS = "Название «{name}» не однозначно — укажите target_id"
MSG_TARGET_REQUIRED = "Укажите цель памятки: target_id или target_name"
MSG_CRAFT_KIND = "Ремесло выбирается из ремёсел справочника"
MSG_ORG_KIND = "Организации выбираются из организаций справочника"
MSG_ORGS_MAX = f"Не больше {schemas.NPC_ORGANIZATIONS_MAX} организаций"

SQL_PLACE = text(
    "SELECT r.id, r.name, c.id, c.name, c.is_hidden FROM Regions r JOIN Countries c ON c.id = r.country_id "
    "WHERE r.id = :r")
SQL_TAGS = text(
    "SELECT t.npc_id, p.id, p.kind, p.name FROM npc_knowledge_tags t JOIN npc_knowledge_topics p ON p.id = t.topic_id "
    "WHERE t.npc_id IN :ids ORDER BY p.sort_order, p.id").bindparams(bindparam("ids", expanding=True))
SQL_CARDS = text(
    "SELECT id, layer, target_id, title, text, approved FROM npc_knowledge_cards "
    "WHERE (layer = 'world' AND target_id = 0) OR (layer = 'country' AND target_id = :country) "
    "OR (layer = 'region' AND target_id = :region) OR (layer IN ('craft', 'organization') AND target_id IN :topics) "
    "ORDER BY sort_order, id").bindparams(bindparam("topics", expanding=True))
SQL_ACQUAINTANCES = text(
    "SELECT p.id, p.character_id, p.fact, c.name, c.sex, c.npc_role, c.biography, c.npc_status, "
    "c.current_location_id, c.unconscious_until FROM npc_ai_pinned_facts p JOIN characters c ON c.id = p.character_id "
    "WHERE p.npc_id = :npc AND p.character_id <> :npc AND c.is_npc = 1 AND (c.npc_role IS NULL OR c.npc_role <> 'mob') "
    "ORDER BY p.id")
SQL_DEATHS = text(
    "SELECT npc_id, rule FROM npc_fate_events WHERE npc_id IN :ids AND status = 'applied' ORDER BY id").bindparams(
    bindparam("ids", expanding=True))
SQL_LOCATION_NAMES = text("SELECT id, name FROM Locations WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True))
SQL_REGION_NAMES = text("SELECT id, name FROM Regions WHERE id IN :ids").bindparams(bindparam("ids", expanding=True))
SQL_NPC = text("SELECT id, name, sex, npc_role, is_npc, current_location_id FROM characters WHERE id = :id")
SQL_SECRET_QUESTS = text("SELECT id, title, npc_secrets FROM quests WHERE npc_secrets IS NOT NULL ORDER BY id")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _naive(value) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if getattr(value, "tzinfo", None) is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def is_wip_region(name: Optional[str]) -> bool:
    return WIP_MARKER in (name or "").upper()


async def _optional(session: AsyncSession, stmt, params: dict, what: str):
    """A read that may fail (a table of another service / a test DB without it): None = unreadable."""
    try:
        async with session.begin_nested():
            return (await session.execute(stmt, params)).fetchall()
    except Exception as exc:
        logger.debug("FEAT-261: %s skipped (%s)", what, type(exc).__name__)
        return None


# --------------------------------------------------------------------------------------------------- data

@dataclass
class CardPick:
    id: int
    layer: str
    title: str
    text: str
    approved: bool
    included: bool = False
    reason: Optional[str] = None

    @property
    def chars(self) -> int:
        return len(self.text)


@dataclass
class Acquaintance:
    counterpart_id: int
    name: str
    first_id: int
    sex: Optional[str] = None
    role: Optional[str] = None
    biography: str = ""
    dead: bool = False
    death_note: Optional[str] = None
    location_id: Optional[int] = None
    craft: Optional[str] = None
    lines: List[str] = field(default_factory=list)   # oldest first (all of them; the newest are rendered)
    nearby: bool = False
    mentioned: bool = False
    included: bool = False
    reason: Optional[str] = None
    entry: str = ""


@dataclass
class Knowledge:
    header: Optional[str] = None
    region_id: Optional[int] = None
    region_name: Optional[str] = None
    country_name: Optional[str] = None
    wip_region: bool = False
    hidden_country: bool = False
    craft_name: Optional[str] = None
    organization_names: List[str] = field(default_factory=list)
    cards: List[CardPick] = field(default_factory=list)
    acquaintances: List[Acquaintance] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def nearby_ids(self) -> Set[int]:
        """Included acquaintances standing on the same location — not repeated in «Жители рядом»."""
        return {a.counterpart_id for a in self.acquaintances if a.included and a.nearby}


# --------------------------------------------------------------------------------------------------- formatters

def _dead_word(sex: Optional[str], killed: bool) -> str:
    base = "погиб" if killed else "умер"
    return {"male": base, "female": base + "ла"}.get(sex or "", base + "(ла)")


def _about_word(sex: Optional[str]) -> str:
    return "о ней" if sex == "female" else "о нём"


def format_header(region_name: Optional[str], country_name: Optional[str]) -> Optional[str]:
    parts = ([f"край «{neutralize(region_name)}»"] if region_name else []) + (
        [f"страна «{neutralize(country_name)}»"] if country_name else [])
    return "Ты живёшь: " + ", ".join(parts) + "." if parts else None


def format_acquaintance(a: Acquaintance, *, location_name: Optional[str], region_name: Optional[str]) -> str:
    """One entry of <знакомые> (``region_name`` only when it differs from the holder's own region)."""
    labels = [ROLE_LABELS[a.role]] if a.role in ROLE_LABELS else []
    if a.craft and a.craft.lower() not in [x.lower() for x in labels]:
        labels.append(a.craft)
    head = f"— {neutralize(a.name)}" + (f" ({neutralize(', '.join(labels))})" if labels else "")
    if a.dead:
        head += f" — {_dead_word(a.sex, a.death_note is not None)}"
        head += f": {neutralize(a.death_note)}" if a.death_note else ""
        head += "."
    else:
        where = ", ".join(x for x in ((f"«{location_name}»" if location_name else ""), region_name or "") if x)
        head += f", обычно: {neutralize(where)}" if where else ""
        head += " — сейчас рядом." if a.nearby else "."
    bio = clip(crud.strip_html_tags(a.biography or ""), ACQ_BIO_MAX)
    if bio:
        head += f" {neutralize(bio)}"
    lines = [neutralize(clip(ln, schemas.NPC_PINNED_FACT_MAX)) for ln in a.lines[-schemas.NPC_ACQ_LINES_MAX:]]
    return head + (f"\n  Что ты {_about_word(a.sex)} знаешь: " + "; ".join(lines) if lines else "")


def knowledge_block(k: Knowledge) -> str:
    cards = [c for c in k.cards if c.included]
    if not cards:
        return ""
    lines = ([k.header] if k.header else []) + [f"— {neutralize(c.text.strip())}" for c in cards]
    return "<знания>\n" + "\n".join(lines) + "\n</знания>"


def acquaintance_block(k: Knowledge) -> str:
    entries = [a.entry for a in sorted(k.acquaintances, key=lambda a: a.first_id) if a.included]
    return "<знакомые>\n" + "\n".join(entries) + "\n</знакомые>" if entries else ""


def format_blocks(k: Knowledge) -> str:
    """What goes after ``</контекст>`` in the static system block ("" = nothing: the prompt stays as before)."""
    return "\n".join(b for b in (knowledge_block(k), acquaintance_block(k)) if b)


def append_to_static(static_text: str, k: Knowledge) -> str:
    blocks = format_blocks(k)
    return static_text + "\n" + blocks if blocks else static_text


# --------------------------------------------------------------------------------------------------- readers

async def _place(session: AsyncSession, k: Knowledge, location_id: Optional[int]) -> Tuple[Optional[int], Optional[int]]:
    """Fills the place fields; returns (region_id for cards, country_id for cards)."""
    if not location_id:
        k.notes.append(NOTE_NO_LOCATION)
        return None, None
    try:
        async with session.begin_nested():
            region_id, _country = await econ_ledger.resolve_location(session, location_id)
    except Exception as exc:
        logger.debug("FEAT-261: location %s unresolved (%s)", location_id, type(exc).__name__)
        region_id = None
    rows = await _optional(session, SQL_PLACE, {"r": int(region_id)}, "place") if region_id else None
    if not rows:
        k.notes.append(NOTE_NO_REGION)
        return None, None
    r_id, r_name, c_id, c_name, hidden = rows[0]
    k.region_id, k.country_name, k.hidden_country = int(r_id), c_name, bool(hidden)
    if k.hidden_country:
        k.notes.append(NOTE_HIDDEN.format(country=c_name))
    if is_wip_region(r_name):
        k.wip_region = True
        k.notes.append(NOTE_WIP.format(region=r_name))
        k.header = format_header(None, c_name)
    else:
        k.region_name = r_name
        k.header = format_header(r_name, c_name)
    return int(r_id), int(c_id)


async def _tags_of(session: AsyncSession, npc_ids: Iterable[int]) -> Dict[int, List[tuple]]:
    """{npc_id: [(topic_id, kind, name)]} in topic order ({} when unreadable)."""
    ids = sorted({int(i) for i in npc_ids})
    rows = await _optional(session, SQL_TAGS, {"ids": ids}, "tags") if ids else None
    out: Dict[int, List[tuple]] = {}
    for npc_id, topic_id, kind, name in rows or []:
        out.setdefault(int(npc_id), []).append((int(topic_id), kind, name))
    return out


async def _cards(session: AsyncSession, k: Knowledge, region_id, country_id, topics: List[tuple],
                 include_drafts: bool) -> None:
    allowed = {(kind, topic_id) for topic_id, kind, _n in topics}
    topic_order = {topic_id: i for i, (topic_id, _k, _n) in enumerate(topics)}
    rows = await _optional(session, SQL_CARDS, {
        "country": int(country_id) if country_id else -1, "region": int(region_id) if region_id else -1,
        "topics": [t[0] for t in topics] or [-1]}, "cards")
    picks = []
    for card_id, layer, target_id, title, body, approved in rows or []:
        if layer in (L_CRAFT, L_ORG) and (layer, int(target_id)) not in allowed:
            continue  # a topic id of the other kind
        picks.append((LAYER_PRIORITY.get(layer, 9), topic_order.get(int(target_id), 0) if layer in (L_CRAFT, L_ORG) else 0,
                      CardPick(int(card_id), layer, title or "", (body or "").strip(), bool(approved))))
    picks.sort(key=lambda p: (p[0], p[1]))  # stable: sort_order, id inside a layer (the SQL order)
    used = 0
    for _p, _t, card in picks:
        k.cards.append(card)
        if not card.approved and not include_drafts:
            card.reason = R_DRAFT
        elif card.layer == L_REGION and k.wip_region:
            card.reason = R_WIP
        elif card.chars > schemas.NPC_KNOWLEDGE_CARD_MAX:
            card.reason = R_TOO_LONG
        elif used + card.chars > schemas.NPC_KNOWLEDGE_NPC_MAX:
            card.reason = R_BUDGET
        else:
            card.included = True
            used += card.chars


async def _death_notes(session: AsyncSession, npc_ids: List[int]) -> Dict[int, Optional[str]]:
    """{npc_id: how he died} for NPCs an applied fate killed (the newest; None = killed, no text)."""
    rows = await _optional(session, SQL_DEATHS, {"ids": npc_ids}, "deaths") if npc_ids else None
    out: Dict[int, Optional[str]] = {}
    for npc_id, raw in rows or []:
        try:
            rule = json.loads(raw) if isinstance(raw, (str, bytes)) else (raw or {})
        except ValueError:
            continue
        if isinstance(rule, dict) and rule.get("die"):
            note = clip(crud.strip_html_tags(str(rule.get("bio_append") or "")), DEATH_NOTE_MAX)
            out[int(npc_id)] = note or ""
    return out


async def _acquaintances(session: AsyncSession, k: Knowledge, npc_id: int, location_id: Optional[int],
                         post_text: str) -> None:
    rows = await _optional(session, SQL_ACQUAINTANCES, {"npc": int(npc_id)}, "acquaintances")
    if not rows:
        return
    now = _utcnow()
    by_id: Dict[int, Acquaintance] = {}
    for row_id, cid, fact, name, sex, role, bio, status, loc, unconscious in rows:
        a = by_id.get(int(cid))
        if a is None:
            a = by_id[int(cid)] = Acquaintance(
                counterpart_id=int(cid), name=name or f"житель #{cid}", first_id=int(row_id), sex=sex, role=role,
                biography=bio or "", dead=(status or "alive") != "alive",
                location_id=int(loc) if loc is not None else None)
            until = _naive(unconscious)
            a.nearby = (not a.dead and location_id is not None and a.location_id == int(location_id)
                        and (until is None or until < now))
        if fact and fact.strip():
            a.lines.append(fact.strip())
    people = list(by_id.values())
    post = (post_plain_text(post_text) if post_text else "").lower()
    for a in people:
        a.mentioned = bool(post) and a.name.strip().lower() in post
    chosen = people
    if len(people) > schemas.NPC_ACQ_MAX:
        ranked = sorted(people, key=lambda a: (not a.mentioned, not a.nearby, a.first_id))
        chosen = ranked[:schemas.NPC_ACQ_MAX]
        for a in ranked[schemas.NPC_ACQ_MAX:]:
            a.reason = R_ACQ_LIMIT
    chosen = sorted(chosen, key=lambda a: a.first_id)
    ids = [a.counterpart_id for a in chosen]
    crafts = {nid: next((n for _t, kind, n in tags if kind == L_CRAFT), None)
              for nid, tags in (await _tags_of(session, ids)).items()}
    deaths = await _death_notes(session, [a.counterpart_id for a in chosen if a.dead])
    loc_ids = sorted({a.location_id for a in chosen if a.location_id is not None and not a.dead})
    loc_names = {int(r[0]): r[1] for r in (await _optional(session, SQL_LOCATION_NAMES, {"ids": loc_ids}, "locations")
                                           if loc_ids else None) or []}
    loc_regions: Dict[int, Optional[int]] = {}
    for loc in loc_ids:
        if loc == location_id:
            loc_regions[loc] = k.region_id
            continue
        try:
            async with session.begin_nested():
                loc_regions[loc] = (await econ_ledger.resolve_location(session, loc))[0]
        except Exception:
            loc_regions[loc] = None
    region_ids = sorted({r for r in loc_regions.values() if r and r != k.region_id})
    region_names = {int(r[0]): r[1] for r in (await _optional(session, SQL_REGION_NAMES, {"ids": region_ids}, "regions")
                                              if region_ids else None) or []}
    used = 0
    for a in chosen:
        a.craft = crafts.get(a.counterpart_id)
        if a.dead and a.counterpart_id in deaths:
            a.death_note = deaths[a.counterpart_id]
        region = loc_regions.get(a.location_id) if a.location_id is not None else None
        a.entry = format_acquaintance(
            a, location_name=loc_names.get(a.location_id) if a.location_id is not None else None,
            region_name=region_names.get(region) if region and region != k.region_id else None)
        size = len(a.entry) + 1
        if used + size > schemas.NPC_ACQ_TOTAL_MAX:
            a.reason = R_ACQ_BUDGET
            continue
        a.included = True
        used += size
    k.acquaintances = sorted(people, key=lambda a: a.first_id)


async def load(session: AsyncSession, npc: dict, location_id: Optional[int], post_text: str = "",
               include_drafts: bool = False) -> Knowledge:
    """Everything the NPC knows beyond his card. ``npc`` needs ``id``; ``location_id`` = where he answers (the
    reply's location); ``post_text`` = the player's post (HTML) — matters only with more than NPC_ACQ_MAX
    acquaintances. Never raises: a failure → an empty ``Knowledge`` (the prompt stays as before)."""
    k = Knowledge()
    try:
        npc_id = int(npc["id"])
        region_id, country_id = await _place(session, k, location_id)
        topics = (await _tags_of(session, [npc_id])).get(npc_id, [])
        k.craft_name = next((name for _t, kind, name in topics if kind == L_CRAFT), None)
        k.organization_names = [name for _t, kind, name in topics if kind == L_ORG]
        crafts = [t for t in topics if t[1] == L_CRAFT][:1]
        orgs = [t for t in topics if t[1] == L_ORG][:schemas.NPC_ORGANIZATIONS_MAX]
        await _cards(session, k, region_id, country_id, crafts + orgs, include_drafts)
        await _acquaintances(session, k, npc_id, location_id, post_text)
    except Exception as exc:
        logger.warning("FEAT-261: knowledge of npc %s failed: %s", npc.get("id"), type(exc).__name__)
        return Knowledge()
    return k


# --------------------------------------------------------------------------------------------------- admin

async def _npc_row(session: AsyncSession, npc_id: int):
    row = (await session.execute(SQL_NPC, {"id": int(npc_id)})).mappings().first()
    if row is None or not row["is_npc"]:
        raise HTTPException(status_code=404, detail=MSG_NPC_NOT_FOUND)
    return dict(row)


async def secret_quests_of(session: AsyncSession, npc_id: int) -> List[dict]:
    """Quests that keep something from this NPC (FEAT-260) — the author must not put their secrets in cards or
    acquaintance lines."""
    rows = await _optional(session, SQL_SECRET_QUESTS, {}, "secret quests")
    return [{"id": int(qid), "title": title or ""} for qid, title, raw in rows or []
            if any(e["npc_id"] == int(npc_id) for e in quest_secrets.parse(raw))]


async def preview(session: AsyncSession, npc_id: int, include_drafts: bool = False) -> dict:
    npc = await _npc_row(session, npc_id)
    k = await load(session, npc, npc.get("current_location_id"), "", include_drafts)
    if len(k.acquaintances) > schemas.NPC_ACQ_MAX:
        k.notes.append(NOTE_BY_PREVIEW.format(max=schemas.NPC_ACQ_MAX))
    body = format_blocks(k)
    acq = acquaintance_block(k)
    return {
        "npc_id": int(npc_id), "header": k.header, "region_name": k.region_name, "country_name": k.country_name,
        "craft_name": k.craft_name, "organization_names": k.organization_names,
        "cards": [{"id": c.id, "layer": c.layer, "title": c.title, "chars": c.chars, "approved": c.approved,
                   "included": c.included, "reason": c.reason} for c in k.cards],
        "acquaintances": [{"counterpart_id": a.counterpart_id, "name": a.name,
                           "lines": a.lines[-schemas.NPC_ACQ_LINES_MAX:], "dead": a.dead, "nearby": a.nearby,
                           "included": a.included, "reason": a.reason} for a in k.acquaintances],
        "wip_region": k.wip_region, "hidden_country": k.hidden_country, "notes": k.notes,
        "secret_quests": await secret_quests_of(session, npc_id),
        "knowledge_chars": sum(c.chars for c in k.cards if c.included), "acquaintance_chars": len(acq),
        "budget": schemas.NPC_KNOWLEDGE_NPC_MAX, "acquaintance_budget": schemas.NPC_ACQ_TOTAL_MAX,
        "est_tokens": (len(body) + schemas.NPC_KNOWLEDGE_CHARS_PER_TOKEN - 1) // schemas.NPC_KNOWLEDGE_CHARS_PER_TOKEN,
        "text": body,
    }


# ------------------------------------------------------------------------------------- topics

async def list_topics(session: AsyncSession, kind: Optional[str]) -> List[dict]:
    tag_count = (select(func.count()).select_from(models.NpcKnowledgeTag)
                 .where(models.NpcKnowledgeTag.topic_id == models.NpcKnowledgeTopic.id).scalar_subquery())
    card_count = (select(func.count()).select_from(models.NpcKnowledgeCard)
                  .where(models.NpcKnowledgeCard.layer == models.NpcKnowledgeTopic.kind,
                         models.NpcKnowledgeCard.target_id == models.NpcKnowledgeTopic.id).scalar_subquery())
    stmt = select(models.NpcKnowledgeTopic, tag_count, card_count)
    if kind:
        stmt = stmt.where(models.NpcKnowledgeTopic.kind == kind)
    rows = (await session.execute(stmt.order_by(models.NpcKnowledgeTopic.kind, models.NpcKnowledgeTopic.sort_order,
                                                models.NpcKnowledgeTopic.id))).all()
    return [_topic_view(t, int(n or 0), int(c or 0)) for t, n, c in rows]


def _topic_view(t, npc_count: int = 0, card_count: int = 0) -> dict:
    return {"id": int(t.id), "kind": t.kind, "name": t.name, "sort_order": int(t.sort_order or 0),
            "npc_count": npc_count, "card_count": card_count, "created_at": t.created_at}


async def _topic_by_name(session: AsyncSession, kind: str, name: str):
    return (await session.execute(select(models.NpcKnowledgeTopic).where(
        models.NpcKnowledgeTopic.kind == kind, models.NpcKnowledgeTopic.name == name))).scalars().first()


async def _topic_counts(session: AsyncSession, topic) -> Tuple[int, int]:
    tags = (await session.execute(select(func.count()).select_from(models.NpcKnowledgeTag).where(
        models.NpcKnowledgeTag.topic_id == topic.id))).scalar() or 0
    cards = (await session.execute(select(func.count()).select_from(models.NpcKnowledgeCard).where(
        models.NpcKnowledgeCard.layer == topic.kind, models.NpcKnowledgeCard.target_id == topic.id))).scalar() or 0
    return int(tags), int(cards)


async def create_topic(session: AsyncSession, body: schemas.NpcKnowledgeTopicCreate) -> dict:
    if await _topic_by_name(session, body.kind, body.name):
        raise HTTPException(status_code=409, detail=MSG_TOPIC_DUPLICATE)
    topic = models.NpcKnowledgeTopic(kind=body.kind, name=body.name, sort_order=body.sort_order, created_at=_utcnow())
    session.add(topic)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_TOPIC_DUPLICATE)
    return _topic_view(topic)


async def update_topic(session: AsyncSession, topic_id: int, body: schemas.NpcKnowledgeTopicUpdate) -> dict:
    topic = await session.get(models.NpcKnowledgeTopic, int(topic_id))
    if topic is None:
        raise HTTPException(status_code=404, detail=MSG_TOPIC_NOT_FOUND)
    if body.name is not None and body.name != topic.name:
        other = await _topic_by_name(session, topic.kind, body.name)
        if other is not None and other.id != topic.id:
            raise HTTPException(status_code=409, detail=MSG_TOPIC_DUPLICATE)
        topic.name = body.name
    if body.sort_order is not None:
        topic.sort_order = body.sort_order
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_TOPIC_DUPLICATE)
    return _topic_view(topic, *await _topic_counts(session, topic))


async def delete_topic(session: AsyncSession, topic_id: int) -> None:
    topic = await session.get(models.NpcKnowledgeTopic, int(topic_id))
    if topic is None:
        raise HTTPException(status_code=404, detail=MSG_TOPIC_NOT_FOUND)
    _tags, cards = await _topic_counts(session, topic)
    if cards:
        raise HTTPException(status_code=409, detail=MSG_TOPIC_HAS_CARDS)
    # the FK cascades on MySQL; deleted explicitly too (SQLite test DBs do not enforce FKs)
    await session.execute(text("DELETE FROM npc_knowledge_tags WHERE topic_id = :t"), {"t": int(topic_id)})
    await session.delete(topic)
    await session.commit()


# ------------------------------------------------------------------------------------- cards

async def target_names(session: AsyncSession, pairs: Iterable[Tuple[str, int]]) -> Dict[Tuple[str, int], str]:
    """{(layer, target_id): name} of the targets that exist (world → «Весь мир» for target 0)."""
    by_layer: Dict[str, Set[int]] = {}
    for layer, target_id in pairs:
        by_layer.setdefault(layer, set()).add(int(target_id))
    out: Dict[Tuple[str, int], str] = {}
    for layer, ids in by_layer.items():
        if layer == L_WORLD:
            if 0 in ids:
                out[(L_WORLD, 0)] = WORLD_TARGET_NAME
            continue
        if layer == L_COUNTRY:
            stmt = select(models.Country.id, models.Country.name).where(models.Country.id.in_(ids))
        elif layer == L_REGION:
            stmt = select(models.Region.id, models.Region.name).where(models.Region.id.in_(ids))
        elif layer in (L_CRAFT, L_ORG):
            stmt = select(models.NpcKnowledgeTopic.id, models.NpcKnowledgeTopic.name).where(
                models.NpcKnowledgeTopic.id.in_(ids), models.NpcKnowledgeTopic.kind == layer)
        else:
            continue
        for target_id, name in (await session.execute(stmt)).all():
            out[(layer, int(target_id))] = name
    return out


async def _check_target(session: AsyncSession, layer: str, target_id: int) -> int:
    if layer == L_WORLD:
        return 0
    if (layer, int(target_id)) not in await target_names(session, [(layer, int(target_id))]):
        raise HTTPException(status_code=404, detail=MSG_TARGET[layer])
    return int(target_id)


async def _card_view(session: AsyncSession, card, names: Optional[dict] = None) -> dict:
    if names is None:
        names = await target_names(session, [(card.layer, int(card.target_id))])
    name = names.get((card.layer, int(card.target_id)))
    return {"id": int(card.id), "layer": card.layer, "target_id": int(card.target_id), "target_name": name,
            "target_missing": name is None, "title": card.title, "text": card.text, "chars": len(card.text or ""),
            "source_note": card.source_note, "approved": bool(card.approved),
            "approved_by_user_id": card.approved_by_user_id, "approved_at": card.approved_at,
            "sort_order": int(card.sort_order or 0), "updated_by_user_id": card.updated_by_user_id,
            "created_at": card.created_at, "updated_at": card.updated_at}


async def _card_by_key(session: AsyncSession, layer: str, target_id: int, title: str):
    return (await session.execute(select(models.NpcKnowledgeCard).where(
        models.NpcKnowledgeCard.layer == layer, models.NpcKnowledgeCard.target_id == int(target_id),
        models.NpcKnowledgeCard.title == title))).scalars().first()


async def list_cards(session: AsyncSession, *, layer: Optional[str], target_id: Optional[int],
                     approved: Optional[bool], q: Optional[str], page: int, page_size: int) -> dict:
    cond = []
    if layer:
        cond.append(models.NpcKnowledgeCard.layer == layer)
    if target_id is not None:
        cond.append(models.NpcKnowledgeCard.target_id == int(target_id))
    if approved is not None:
        cond.append(models.NpcKnowledgeCard.approved == bool(approved))
    if q and q.strip():
        like = f"%{q.strip()}%"
        cond.append(or_(models.NpcKnowledgeCard.title.like(like), models.NpcKnowledgeCard.text.like(like)))
    total = int((await session.execute(select(func.count()).select_from(models.NpcKnowledgeCard).where(*cond)))
                .scalar() or 0)
    cards = (await session.execute(select(models.NpcKnowledgeCard).where(*cond).order_by(
        models.NpcKnowledgeCard.layer, models.NpcKnowledgeCard.target_id, models.NpcKnowledgeCard.sort_order,
        models.NpcKnowledgeCard.id).limit(page_size).offset((page - 1) * page_size))).scalars().all()
    names = await target_names(session, [(c.layer, int(c.target_id)) for c in cards])
    return {"items": [await _card_view(session, c, names) for c in cards], "total": total, "page": page,
            "page_size": page_size}


def _to_draft(card) -> None:
    card.approved = False
    card.approved_by_user_id = None
    card.approved_at = None


async def create_card(session: AsyncSession, body: schemas.NpcKnowledgeCardCreate, user_id: int) -> dict:
    target_id = await _check_target(session, body.layer, body.target_id)
    if await _card_by_key(session, body.layer, target_id, body.title):
        raise HTTPException(status_code=409, detail=MSG_CARD_DUPLICATE)
    now = _utcnow()
    card = models.NpcKnowledgeCard(layer=body.layer, target_id=target_id, title=body.title, text=body.text,
                                   source_note=(body.source_note or "").strip() or None, approved=False,
                                   sort_order=body.sort_order, updated_by_user_id=user_id, created_at=now,
                                   updated_at=now)
    session.add(card)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_CARD_DUPLICATE)
    return await _card_view(session, card)


async def update_card(session: AsyncSession, card_id: int, body: schemas.NpcKnowledgeCardUpdate, user_id: int) -> dict:
    card = await session.get(models.NpcKnowledgeCard, int(card_id))
    if card is None:
        raise HTTPException(status_code=404, detail=MSG_CARD_NOT_FOUND)
    layer = body.layer or card.layer
    if layer != card.layer and body.target_id is None and layer != L_WORLD:
        raise HTTPException(status_code=400, detail=MSG_TARGET_REQUIRED)  # a new layer needs its own target
    target_id = await _check_target(session, layer,
                                    body.target_id if body.target_id is not None else int(card.target_id))
    title = body.title if body.title is not None else card.title
    if (layer, target_id, title) != (card.layer, int(card.target_id), card.title):
        other = await _card_by_key(session, layer, target_id, title)
        if other is not None and other.id != card.id:
            raise HTTPException(status_code=409, detail=MSG_CARD_DUPLICATE)
    if (body.text is not None and body.text != card.text) or layer != card.layer or target_id != int(card.target_id):
        _to_draft(card)
    card.layer, card.target_id, card.title = layer, target_id, title
    if body.text is not None:
        card.text = body.text
    if body.source_note is not None:
        card.source_note = body.source_note.strip() or None
    if body.sort_order is not None:
        card.sort_order = body.sort_order
    card.updated_by_user_id, card.updated_at = user_id, _utcnow()
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_CARD_DUPLICATE)
    return await _card_view(session, card)


async def approve_card(session: AsyncSession, card_id: int, approved: bool, user_id: int) -> dict:
    card = await session.get(models.NpcKnowledgeCard, int(card_id))
    if card is None:
        raise HTTPException(status_code=404, detail=MSG_CARD_NOT_FOUND)
    if approved:
        card.approved, card.approved_by_user_id, card.approved_at = True, user_id, _utcnow()
    else:
        _to_draft(card)
    await session.commit()
    return await _card_view(session, card)


async def delete_card(session: AsyncSession, card_id: int) -> None:
    card = await session.get(models.NpcKnowledgeCard, int(card_id))
    if card is None:
        raise HTTPException(status_code=404, detail=MSG_CARD_NOT_FOUND)
    await session.delete(card)
    await session.commit()


# ------------------------------------------------------------------------------------- NPC tags

async def get_tags(session: AsyncSession, npc_id: int) -> dict:
    await _npc_row(session, npc_id)
    topics = (await _tags_of(session, [int(npc_id)])).get(int(npc_id), [])
    craft = next(((t, n) for t, kind, n in topics if kind == L_CRAFT), (None, None))
    orgs = [(t, n) for t, kind, n in topics if kind == L_ORG]
    return {"npc_id": int(npc_id), "craft_topic_id": craft[0], "craft_name": craft[1],
            "organization_topic_ids": [t for t, _n in orgs], "organization_names": [n for _t, n in orgs]}


async def _write_tags(session: AsyncSession, npc_id: int, craft_id: Optional[int], org_ids: List[int]) -> None:
    """Validate and replace the NPC's tags (no commit). Raises HTTPException with a Russian message."""
    npc = await _npc_row(session, npc_id)
    if (npc.get("npc_role") or "") == "mob":
        raise HTTPException(status_code=400, detail=MSG_NPC_IS_MOB)
    org_ids = list(dict.fromkeys(int(i) for i in org_ids or []))
    if len(org_ids) > schemas.NPC_ORGANIZATIONS_MAX:
        raise HTTPException(status_code=400, detail=MSG_ORGS_MAX)
    wanted = ([int(craft_id)] if craft_id else []) + org_ids
    kinds = {int(t.id): t.kind for t in (await session.execute(select(models.NpcKnowledgeTopic).where(
        models.NpcKnowledgeTopic.id.in_(wanted or [-1])))).scalars().all()}
    if craft_id and kinds.get(int(craft_id)) != L_CRAFT:
        raise HTTPException(status_code=400, detail=MSG_CRAFT_KIND)
    if any(kinds.get(i) != L_ORG for i in org_ids):
        raise HTTPException(status_code=400, detail=MSG_ORG_KIND)
    await session.execute(text("DELETE FROM npc_knowledge_tags WHERE npc_id = :n"), {"n": int(npc_id)})
    for topic_id in wanted:
        session.add(models.NpcKnowledgeTag(npc_id=int(npc_id), topic_id=topic_id))
    await session.flush()


async def set_tags(session: AsyncSession, npc_id: int, body: schemas.NpcKnowledgeTagsUpdate) -> dict:
    try:
        await _write_tags(session, npc_id, body.craft_topic_id, list(body.organization_topic_ids or []))
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    return await get_tags(session, npc_id)


# ------------------------------------------------------------------------------------- bulk

async def _ids_by_name(session: AsyncSession, layer: str, name: str) -> List[int]:
    if layer == L_COUNTRY:
        stmt = select(models.Country.id).where(models.Country.name == name)
    elif layer == L_REGION:
        stmt = select(models.Region.id).where(models.Region.name == name)
    else:
        stmt = select(models.NpcKnowledgeTopic.id).where(models.NpcKnowledgeTopic.kind == layer,
                                                         models.NpcKnowledgeTopic.name == name)
    return [int(r[0]) for r in (await session.execute(stmt)).all()]


async def _bulk_target(session: AsyncSession, c: schemas.NpcKnowledgeBulkCard) -> int:
    if c.layer == L_WORLD:
        return 0
    if c.target_id is not None:
        return await _check_target(session, c.layer, c.target_id)
    if not c.target_name:
        raise HTTPException(status_code=400, detail=MSG_TARGET_REQUIRED)
    ids = await _ids_by_name(session, c.layer, c.target_name)
    if not ids:
        raise HTTPException(status_code=404, detail=MSG_TARGET_BY_NAME[c.layer].format(name=c.target_name))
    if len(ids) > 1:
        raise HTTPException(status_code=400, detail=MSG_TARGET_AMBIGUOUS.format(name=c.target_name))
    return ids[0]


async def _bulk_topic_id(session: AsyncSession, kind: str, topic_id: Optional[int], name: Optional[str]) -> Optional[int]:
    if topic_id:
        return int(topic_id)
    if not name:
        return None
    ids = await _ids_by_name(session, kind, name)
    if not ids:
        raise HTTPException(status_code=404, detail=MSG_TARGET_BY_NAME[kind].format(name=name))
    return ids[0]


async def bulk(session: AsyncSession, body: schemas.NpcKnowledgeBulkRequest, user_id: int) -> dict:
    """Upload topics, cards (always drafts; an approved card keeps its approval only if its text is unchanged) and
    NPC tags. All-or-nothing: any error row → nothing written; ``dry_run`` → nothing written either."""
    counts = {"created": 0, "updated": 0, "unchanged": 0}
    errors: List[dict] = []
    now = _utcnow()
    try:
        for i, t in enumerate(body.topics):
            topic = await _topic_by_name(session, t.kind, t.name)
            if topic is None:
                session.add(models.NpcKnowledgeTopic(kind=t.kind, name=t.name, sort_order=t.sort_order or 0,
                                                     created_at=now))
                await session.flush()
                counts["created"] += 1
            elif t.sort_order is not None and t.sort_order != topic.sort_order:
                topic.sort_order = t.sort_order
                counts["updated"] += 1
            else:
                counts["unchanged"] += 1
        for i, c in enumerate(body.cards):
            try:
                target_id = await _bulk_target(session, c)
            except HTTPException as exc:
                errors.append({"section": "cards", "index": i, "message": str(exc.detail)})
                continue
            note = (c.source_note or "").strip() or None
            card = await _card_by_key(session, c.layer, target_id, c.title)
            if card is None:
                session.add(models.NpcKnowledgeCard(
                    layer=c.layer, target_id=target_id, title=c.title, text=c.text, source_note=note, approved=False,
                    sort_order=c.sort_order or 0, updated_by_user_id=user_id, created_at=now, updated_at=now))
                await session.flush()
                counts["created"] += 1
                continue
            changed = False
            if c.text != card.text:
                card.text = c.text
                _to_draft(card)
                changed = True
            if c.source_note is not None and note != card.source_note:
                card.source_note, changed = note, True
            if c.sort_order is not None and c.sort_order != card.sort_order:
                card.sort_order, changed = c.sort_order, True
            if changed:
                card.updated_by_user_id, card.updated_at = user_id, now
                counts["updated"] += 1
            else:
                counts["unchanged"] += 1
        for i, n in enumerate(body.npc_tags):
            try:
                craft = await _bulk_topic_id(session, L_CRAFT, n.craft_topic_id, n.craft_name)
                orgs = list(n.organization_topic_ids or [])
                for name in n.organization_names or []:
                    orgs.append(await _bulk_topic_id(session, L_ORG, None, name))
                before = (await _tags_of(session, [int(n.npc_id)])).get(int(n.npc_id), [])
                await _write_tags(session, n.npc_id, craft, orgs)
                after = (await _tags_of(session, [int(n.npc_id)])).get(int(n.npc_id), [])
                if sorted(t[0] for t in before) == sorted(t[0] for t in after):
                    counts["unchanged"] += 1
                elif before:
                    counts["updated"] += 1
                else:
                    counts["created"] += 1
            except HTTPException as exc:
                errors.append({"section": "npc_tags", "index": i, "message": str(exc.detail)})
        written = not errors and not body.dry_run
        if written:
            await session.commit()
        else:
            await session.rollback()
    except Exception:
        await session.rollback()
        raise
    return {"dry_run": body.dry_run, "written": written, **counts, "errors": errors}
