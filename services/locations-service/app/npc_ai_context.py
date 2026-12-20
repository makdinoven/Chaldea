"""FEAT-246 §3.6: the context of one NPC AI reply — a WHITELIST of what the NPC may know.

Readers (``load_*``) only read: raw SQL on the shared tables + read-only crud helpers. Never ``_refresh_quests``,
never the ``/dialogue`` endpoint (``talk_to``), no writes. Formatters (``format_*``) are pure.

Never included: ``characters.background``, the hidden fields of other characters, infamy for non-criminal NPCs
(§3.0-Q5), secret factions, faction-hidden / «gone» quests (already excluded by ``_quest_cards``), rewards,
later quest stages, dialogue branches other than a few sample lines, any other character's memory.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import fame_read
import npc_fates  # FEAT-252: pinned memory lines
import quest_leads
import reputation_read
from config import settings
from npc_ai_prompts import (
    CRIMINAL_ROLES, ROLE_LABELS, SEX_LABELS, clip, neutralize, post_plain_text, purpose_hint, romance_attitude,
)
from npc_purposes import purpose_label

logger = logging.getLogger(__name__)

LOCATION_DESC_MAX = 1200
NEIGHBOR_DESC_MAX = 300
NEIGHBORS_MAX = 8
NEARBY_NPCS_MAX = 8
NEARBY_BIO_MAX = 150
EXAMPLE_LINE_MAX = 300
BIO_MAX = 3000
QUEST_DESC_MAX = 700  # 300 cut «Первая смена» before its rats → the model invented boats (prod 2026-12-18)
QUEST_GOALS_MAX = 5
DONE_RECENT_DAYS = 14
DONE_MAX = 3
QUESTS_MAX = 8
RECENT_POSTS = 6
RECENT_POST_MAX = 600
SOURCE_POST_MAX = 4000
LAW_TIMEOUT_S = 3.0

SQL_NPC = text(
    "SELECT id, name, sex, age, npc_role, biography, personality, appearance, npc_status, unconscious_until, "
    "current_location_id, npc_ai_enabled, npc_romance FROM characters WHERE id = :id AND is_npc = 1")
SQL_CHARACTER = text("SELECT id, name, age, sex, user_id FROM characters WHERE id = :id")
SQL_LOCATION = text("SELECT id, name, description, region_id FROM Locations WHERE id = :id")
SQL_NEIGHBORS = text(
    "SELECT l.name, l.description FROM LocationNeighbors n JOIN Locations l ON l.id = n.neighbor_id "
    "WHERE n.location_id = :id ORDER BY l.sort_order, l.id LIMIT :lim")
SQL_NEARBY_NPCS = text(
    "SELECT name, npc_role, biography FROM characters "
    "WHERE is_npc = 1 AND current_location_id = :loc AND id <> :npc AND npc_status = 'alive' "
    "AND (npc_role IS NULL OR npc_role <> 'mob') AND (unconscious_until IS NULL OR unconscious_until < :now) "
    "ORDER BY (npc_role = 'guard'), id LIMIT :lim")
SQL_RECENT_POSTS = text(
    "SELECT p.id, p.content, c.name FROM posts p LEFT JOIN characters c ON c.id = p.character_id "
    "WHERE p.location_id = :loc AND p.id < :src ORDER BY p.id DESC LIMIT :lim")
SQL_POST = text("SELECT id, character_id, location_id, content FROM posts WHERE id = :id")
SQL_PUBLIC_FACTIONS = text(
    "SELECT f.name, r.name FROM faction_members m JOIN factions f ON f.id = m.faction_id "
    "LEFT JOIN faction_ranks r ON r.id = m.rank_id "
    "WHERE m.character_id = :cid AND m.status = 'active' AND f.is_secret = 0 ORDER BY f.id")
SQL_INFAMY = text("SELECT infamy FROM character_renown WHERE character_id = :cid")
SQL_INFAMY_TIERS = text(
    "SELECT code, name, min_value, sort_order FROM renown_tiers WHERE scale = 'infamy' ORDER BY sort_order")
SQL_MEMORY = text("SELECT note FROM npc_ai_memories WHERE character_id = :cid AND npc_id = :npc")
SQL_ACTIVE_FROM_NPC = text(
    "SELECT q.title, s.title, s.description, cq.id, q.id, cq.current_stage_id FROM character_quests cq "
    "JOIN quests q ON q.id = cq.quest_id LEFT JOIN quest_stages s ON s.id = cq.current_stage_id "
    "WHERE cq.character_id = :cid AND cq.status = 'active' AND q.npc_id = :npc ORDER BY cq.id LIMIT 5")
# goals of the CURRENT stage (or of a stageless quest) with this character's progress
SQL_ACTIVE_GOALS = text(
    "SELECT o.description, o.target_count, COALESCE(p.current_count, 0), COALESCE(p.is_completed, 0) "
    "FROM quest_objectives o LEFT JOIN character_quest_progress p "
    "ON p.objective_id = o.id AND p.character_quest_id = :cqid "
    "WHERE o.quest_id = :qid AND (o.stage_id IS NULL OR o.stage_id = :stage) ORDER BY o.sort_order, o.id")
SQL_DONE_FROM_NPC = text(
    "SELECT q.title FROM character_quests cq JOIN quests q ON q.id = cq.quest_id "
    "WHERE cq.character_id = :cid AND cq.status = 'completed' AND q.npc_id = :npc AND cq.completed_at >= :since "
    "ORDER BY cq.completed_at DESC LIMIT :lim")

DEFAULT_INFAMY_TIERS = [  # shadow_core.DEFAULT_TIERS (infamy scale): (code, name, min_value, sort_order)
    ("none", "О вас не говорят", 0, 1),
    ("whispers", "Шёпот в тавернах", 100, 2),
    ("rumored", "О вас ходят слухи", 400, 3),
    ("notorious", "Дурная слава", 1000, 4),
    ("dreaded", "Имя, которое произносят шёпотом", 2500, 5),
]
# tier names are written to the player («О вас…»); the NPC hears it in the third person
INFAMY_PHRASES = {
    "none": None,
    "whispers": "о нём шепчутся в тавернах",
    "rumored": "о нём ходят слухи",
    "notorious": "у него дурная слава",
    "dreaded": "его имя произносят шёпотом",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class OfferableQuest:
    number: int
    quest_id: int
    title: str
    description: str
    goals: List[str] = field(default_factory=list)


@dataclass
class NpcAiContext:
    npc_id: int
    npc_name: str
    location_id: int
    location_name: str
    character_name: str
    purpose: str
    static_text: str                 # system[2], cached per NPC
    user_text: str                   # the dynamic user message
    offerable: List[OfferableQuest] = field(default_factory=list)
    refused: bool = False            # the NPC's regional reputation gate refuses this character (§3.0-Q1)
    character_sex: Optional[str] = None  # 'male' / 'female' from the card; anything else = unknown
    rumours: List["quest_leads.Rumour"] = field(default_factory=list)  # FEAT-249 stage 2: the <слухи> block

    def quest_id_for(self, number: Optional[int]) -> Optional[int]:
        for q in self.offerable:
            if q.number == number:
                return q.quest_id
        return None

    def rumour_for(self, quest_id: Optional[int]) -> Optional["quest_leads.Rumour"]:
        """The rumour of a ``[зацепка N]`` tag — only an id given in THIS reply's list (anything else: None)."""
        for r in self.rumours:
            if quest_id is not None and r.quest_id == quest_id:
                return r
        return None


# --------------------------------------------------------------------------------------------------- formatters

def _block(title: str, lines: List[str]) -> str:
    lines = [ln for ln in lines if ln]
    return f"{title}:\n" + "\n".join(lines) if lines else ""


def format_static(npc: dict, location: dict, neighbors: List[dict], nearby: List[dict],
                  example_lines: List[str], romance_text: str) -> str:
    """system[2]: the NPC itself and its surroundings (stable between replies → cached). Admin-written texts,
    still neutralised (a stray «<» must not open a block)."""
    role = ROLE_LABELS.get(npc.get("npc_role") or "", "")
    head = ", ".join(x for x in (SEX_LABELS.get(npc.get("sex") or "", ""),
                                 f"{npc['age']} лет" if npc.get("age") else "", role) if x)
    parts = [
        f"Ты: {neutralize(npc['name'])}" + (f" ({head})." if head else "."),
        _block("Биография", [neutralize(clip(crud.strip_html_tags(npc.get("biography") or ""), BIO_MAX))]),
        _block("Характер", [neutralize(clip(npc.get("personality"), 1500))]),
        _block("Внешность", [neutralize(clip(npc.get("appearance"), 1500))]),
        _block("Отношение к романам", [romance_text]),
        _block("Где ты сейчас", [neutralize(
            f"{location['name']}. {clip(crud.strip_html_tags(location.get('description') or ''), LOCATION_DESC_MAX)}"
        )]),
        _block("Соседние места", [neutralize(
            f"- {n['name']}: {clip(crud.strip_html_tags(n.get('description') or ''), NEIGHBOR_DESC_MAX)}")
            for n in neighbors]),
        _block("Жители рядом", [neutralize(
            f"- {n['name']}" + (f" ({ROLE_LABELS[n['npc_role']]})" if n.get("npc_role") in ROLE_LABELS else "")
            + (f": {clip(crud.strip_html_tags(n.get('biography') or ''), NEARBY_BIO_MAX)}" if n.get("biography")
               else "")) for n in nearby]),
        _block("Примеры твоих реплик (голос)", [neutralize(f"- {clip(ln, EXAMPLE_LINE_MAX)}")
                                                for ln in example_lines]),
    ]
    return "<контекст>\n" + "\n\n".join(p for p in parts if p) + "\n</контекст>"


def _offer_line(q: OfferableQuest) -> str:
    line = f"[З{q.number}] «{neutralize(q.title)}»: {neutralize(clip(q.description, QUEST_DESC_MAX))}"
    if q.goals:
        line += "\n   Что сделать: " + "; ".join(neutralize(g) for g in q.goals)
    return line


def format_quests(offerable: List[OfferableQuest], active: List[str], done: Optional[List[str]] = None) -> str:
    lines = [_offer_line(q) for q in offerable]
    lines += [f"в работе у скитальца: {neutralize(a)}" for a in active]
    lines += [f"уже выполнил и сдал тебе (работа принята, награда выдана): «{neutralize(t)}»" for t in (done or [])]
    if not lines:
        return "<задания>\nсейчас тебе нечего ему поручить\n</задания>"
    head = ("Можно предложить (номер для строки [задание N] — число после З):\n" if offerable
            else "Новых поручений для него у тебя сейчас нет, работу не придумывай. Он уже взял у тебя:\n")
    return "<задания>\n" + head + "\n".join(lines) + "\n</задания>"


RUMOUR_DISTANCE_LABELS = {
    quest_leads.DIST_HERE: "здесь же",
    quest_leads.DIST_NEIGHBOUR: "по соседству",
    quest_leads.DIST_REGION: "в этом краю",
}
RUMOUR_DEFAULT_GIST = "подробностей ты не знаешь"


def format_rumours(rumours: List["quest_leads.Rumour"]) -> str:
    """FEAT-249 stage 2: the <слухи> block — who, where, a neutral hint; never a quest title (the gist has it
    cut out). The tag number is the quest id."""
    if not rumours:
        return "<слухи>\nо чужой работе ты ничего не слышал — других работников и поручений не выдумывай\n</слухи>"
    lines = [f"[зацепка {r.quest_id}] {neutralize(r.npc_name)} — {neutralize(r.location_name)} "
             f"({RUMOUR_DISTANCE_LABELS.get(r.distance, 'в этом краю')}) ищет помощи. "
             f"Суть, своими словами: {neutralize(r.gist or RUMOUR_DEFAULT_GIST)}"
             for r in rumours]
    return ("<слухи>\nЧто ты слышал о работе у других жителей (пересказывай своими словами, не больше одного "
            "слуха за пост):\n" + "\n".join(lines) + "\n</слухи>")


async def load_rumours(session: AsyncSession, character_id: int, npc: dict) -> List["quest_leads.Rumour"]:
    """The rumours of this NPC for this character (read-only). Never raises: any failure → no rumours."""
    try:
        return await quest_leads.rumour_candidates(session, character_id, npc)
    except Exception as exc:
        logger.warning("npc_ai rumours failed (character %s, npc %s): %s", character_id, npc.get("id"),
                       type(exc).__name__)
        return []


def format_reputation(rep: dict) -> str:
    lines = []
    if rep.get("region_tier"):
        lines.append(f"Репутация в твоём краю: {rep['region_tier']}")
    if rep.get("refused"):
        lines.append("Ты не желаешь иметь с ним дел из-за его дурной славы в краю — отвечай холодно, "
                     "ничего не предлагай.")
    if rep.get("fame"):
        lines.append(f"Слава: {rep['fame']}")
    for name, rank in rep.get("factions") or []:
        lines.append(f"Состоит во фракции «{name}»" + (f", звание «{rank}»" if rank else ""))
    if rep.get("jailed"):
        lines.append("Сейчас отбывает заключение")
    elif rep.get("wanted_label"):
        lines.append(f"Разыскивается в этом краю: {rep['wanted_label']}")
    if rep.get("infamy"):
        lines.append(f"Что о нём знает преступный мир: {rep['infamy']}")
    body = "\n".join(neutralize(ln) for ln in lines) or "ничего особенного о нём не слышно"
    return "<репутация>\n" + body + "\n</репутация>"


PLAYER_SEX_LABELS = {"male": "мужчина", "female": "женщина"}


def format_user(*, character_name: str, location_name: str, npc_name: str, purpose: str, memory: Optional[str],
                reputation: dict, quests_block: str, recent: List[dict], source_text: str,
                character_sex: Optional[str] = None, rumours_block: str = "",
                pinned: Optional[List[str]] = None) -> str:
    recent_lines = [f"— {neutralize(p['author'] or 'кто-то')}: {neutralize(p['text'])}" for p in reversed(recent)]
    parts = [
        f"<собеседник>\nСкиталец «{neutralize(character_name)}»"
        + (f", {PLAYER_SEX_LABELS[character_sex]}" if character_sex in PLAYER_SEX_LABELS else "")
        + "\n</собеседник>",
        f"<цель>\n{purpose_label(purpose)}. {purpose_hint(purpose)}\n</цель>",
        "<память>\n" + (neutralize(memory.strip()) if memory and memory.strip() else "вы раньше не говорили")
        + "\n</память>",
        # FEAT-252: durable facts about this player (quest outcomes / admin) — the memory rewrite never drops them
        ("<твёрдые_факты_о_собеседнике>\n" + "\n".join(f"— {neutralize(f)}" for f in pinned)
         + "\nЭто правда о вас двоих — не противоречь этому.\n</твёрдые_факты_о_собеседнике>") if pinned else "",
        format_reputation(reputation),
        quests_block,
        rumours_block,
        "<недавние_посты>\n" + ("\n".join(recent_lines) or "тихо, никто ничего не писал") + "\n</недавние_посты>",
        f"Пост скитальца «{neutralize(character_name)}» на локации «{neutralize(location_name)}»:\n"
        f"<пост>\n{neutralize(source_text)}\n</пост>",
        f"Ответь постом от лица {neutralize(npc_name)}.",
    ]
    return "\n\n".join(p for p in parts if p)


# --------------------------------------------------------------------------------------------------- readers

async def load_npc(session: AsyncSession, npc_id: int) -> Optional[dict]:
    row = (await session.execute(SQL_NPC, {"id": int(npc_id)})).mappings().first()
    return dict(row) if row else None


async def load_post(session: AsyncSession, post_id: int) -> Optional[dict]:
    row = (await session.execute(SQL_POST, {"id": int(post_id)})).mappings().first()
    return dict(row) if row else None


def npc_unavailable(npc: dict, now: Optional[datetime] = None) -> bool:
    if (npc.get("npc_status") or "alive") != "alive":
        return True
    until = npc.get("unconscious_until")
    if until is not None:
        if getattr(until, "tzinfo", None) is not None:
            until = until.astimezone(timezone.utc).replace(tzinfo=None)
        return until > (now or _utcnow())
    return False


async def _example_lines(session: AsyncSession, npc_id: int) -> List[str]:
    """A sample of the NPC's voice: ONLY the root greeting of its active tree. Non-root nodes are never read —
    any of them may sit inside a branch (fork outcome, after-quest reveal), and other branches must never reach
    the prompt (the reply is a public post). Read via crud (never the /dialogue endpoint)."""
    root = await crud.get_active_dialogue_for_npc(session, npc_id)
    if not root:
        return []
    line = crud.strip_html_tags(root.get("npc_text") or "").strip()
    return [line] if line else []


async def _offerable_quests(session: AsyncSession, npc_id: int, character_id: int) -> List[OfferableQuest]:
    """Quests this NPC can give this character NOW (status available, no locked reason) — the read the
    ``/npcs/{id}/quests`` endpoint does, without ``_refresh_quests``."""
    cards = await crud.get_available_quests_for_npc(session, npc_id, character_id)
    out: List[OfferableQuest] = []
    for card in cards:
        if card.get("player_status") == "available" and not card.get("locked_reason"):
            goals = [crud.strip_html_tags(o.get("description") or "") for o in (card.get("objectives") or [])]
            out.append(OfferableQuest(len(out) + 1, int(card["id"]), card.get("title") or "",
                                      crud.strip_html_tags(card.get("description") or ""),
                                      [g for g in goals if g][:QUEST_GOALS_MAX]))
            if len(out) >= QUESTS_MAX:
                break
    return out


async def _active_from_npc(session: AsyncSession, npc_id: int, character_id: int) -> List[str]:
    rows = (await session.execute(SQL_ACTIVE_FROM_NPC, {"cid": character_id, "npc": npc_id})).fetchall()
    out = []
    for title, stage_title, stage_desc, cq_id, quest_id, stage_id in rows:
        line = f"«{title}»"
        if stage_title:  # FEAT-220: only the CURRENT stage, later stages stay hidden
            line += f", сейчас: {stage_title}"
            if stage_desc:
                line += f" — {clip(crud.strip_html_tags(stage_desc), 200)}"
        goals = (await session.execute(SQL_ACTIVE_GOALS, {"cqid": cq_id, "qid": quest_id, "stage": stage_id})).fetchall()
        if goals:
            parts = [f"{clip(crud.strip_html_tags(d or ''), 160)} — {min(int(cur), int(cnt or 1))}/{int(cnt or 1)}"
                     + (" (готово)" if done else "") for d, cnt, cur, done in goals[:QUEST_GOALS_MAX]]
            line += "; цели: " + "; ".join(parts)
            if all(bool(g[3]) for g in goals):
                line += ". Все цели выполнены — осталось сдать задание (сдача — в окне заданий под твоим постом)"
        out.append(line)
    return out


async def _done_from_npc(session: AsyncSession, npc_id: int, character_id: int) -> List[str]:
    since = _utcnow() - timedelta(days=DONE_RECENT_DAYS)
    rows = (await session.execute(SQL_DONE_FROM_NPC, {"cid": character_id, "npc": npc_id, "since": since,
                                                      "lim": DONE_MAX})).fetchall()
    return [r[0] for r in rows]


async def fetch_law_summary(character_id: int, region_id: Optional[int]) -> Optional[dict]:
    """character-service internal law summary (B2). Any failure → None (law omitted from the context)."""
    if not region_id:
        return None
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{int(character_id)}/law-summary"
    try:
        async with httpx.AsyncClient(timeout=LAW_TIMEOUT_S) as client:
            resp = await client.get(url, params={"region_id": int(region_id)},
                                    headers=crud._internal_token_headers())
        if resp.status_code != 200:
            logger.warning("npc_ai law summary: HTTP %s for character %s", resp.status_code, character_id)
            return None
        return resp.json()
    except Exception:
        logger.warning("npc_ai law summary failed for character %s", character_id)
        return None


async def _infamy_name(session: AsyncSession, character_id: int) -> Optional[str]:
    row = (await session.execute(SQL_INFAMY, {"cid": character_id})).first()
    value = int(row[0] or 0) if row else 0
    tiers = [tuple(r) for r in (await session.execute(SQL_INFAMY_TIERS)).fetchall()] or DEFAULT_INFAMY_TIERS
    tiers = sorted(tiers, key=lambda t: (int(t[2] or 0), int(t[3] or 0)))
    current = tiers[0]
    for tier in tiers:
        if value >= int(tier[2] or 0):
            current = tier
    code = str(current[0])
    return INFAMY_PHRASES[code] if code in INFAMY_PHRASES else str(current[1])


async def load_reputation(session: AsyncSession, character_id: int, npc: dict, region_id: Optional[int]) -> dict:
    rep: dict = {}
    try:
        if region_id:
            rep["region_tier"] = (await reputation_read.get_tier(session, character_id, region_id)).name
        rep["refused"] = bool(await reputation_read.npc_gate_failure(session, character_id, int(npc["id"])))
        rep["fame"] = (await fame_read.fame_tier(session, character_id)).name
        rep["factions"] = [(r[0], r[1]) for r in
                           (await session.execute(SQL_PUBLIC_FACTIONS, {"cid": character_id})).fetchall()]
        if (npc.get("npc_role") or "") in CRIMINAL_ROLES:  # §3.0-Q5: infamy only for criminal roles
            rep["infamy"] = await _infamy_name(session, character_id)
    except Exception:
        logger.warning("npc_ai reputation read failed (character %s, npc %s)", character_id, npc.get("id"))
    law = await fetch_law_summary(character_id, region_id)
    if law:
        rep["jailed"] = bool(law.get("jailed"))
        if int(law.get("wanted_level") or 0) > 0:
            rep["wanted_label"] = law.get("wanted_label") or "да"
    return rep


async def build(session: AsyncSession, *, npc: dict, character_id: int, location_id: int, source_post: dict,
                purpose: str) -> NpcAiContext:
    """Assemble the whole context of one reply. ``npc`` = :func:`load_npc` row."""
    npc_id = int(npc["id"])
    now = _utcnow()
    character = (await session.execute(SQL_CHARACTER, {"id": character_id})).mappings().first() or {}
    location = dict((await session.execute(SQL_LOCATION, {"id": location_id})).mappings().first()
                    or {"name": f"локация #{location_id}", "description": "", "region_id": None})
    neighbors = [dict(r) for r in (await session.execute(
        SQL_NEIGHBORS, {"id": location_id, "lim": NEIGHBORS_MAX})).mappings().all()]
    nearby = [dict(r) for r in (await session.execute(
        SQL_NEARBY_NPCS, {"loc": location_id, "npc": npc_id, "now": now, "lim": NEARBY_NPCS_MAX})).mappings().all()]
    examples = await _example_lines(session, npc_id)
    _key, romance_text = romance_attitude(npc.get("npc_romance"), npc.get("age"), character.get("age"))
    static_text = format_static(npc, location, neighbors, nearby, examples, romance_text)

    region_id = await reputation_read.location_region(session, location_id)
    reputation = await load_reputation(session, character_id, npc, region_id)
    refused = bool(reputation.get("refused"))
    offerable = [] if refused else await _offerable_quests(session, npc_id, character_id)
    rumours = [] if refused else await load_rumours(session, character_id, npc)
    active = await _active_from_npc(session, npc_id, character_id)
    done = await _done_from_npc(session, npc_id, character_id)
    memory_row = (await session.execute(SQL_MEMORY, {"cid": character_id, "npc": npc_id})).first()
    pinned = await npc_fates.pinned_facts_for(session, character_id, npc_id)  # FEAT-252
    recent_rows = (await session.execute(SQL_RECENT_POSTS, {
        "loc": location_id, "src": int(source_post["id"]), "lim": RECENT_POSTS})).fetchall()
    recent = [{"author": r[2], "text": clip(post_plain_text(r[1]), RECENT_POST_MAX)} for r in recent_rows]
    character_name = character.get("name") or "скиталец"
    character_sex = character.get("sex") if character.get("sex") in PLAYER_SEX_LABELS else None
    user_text = format_user(
        character_sex=character_sex,
        character_name=character_name, location_name=location["name"], npc_name=npc["name"], purpose=purpose,
        memory=memory_row[0] if memory_row else None, reputation=reputation,
        quests_block=format_quests(offerable, active, done), recent=recent,
        rumours_block=format_rumours(rumours), pinned=pinned,
        source_text=clip(post_plain_text(source_post.get("content")), SOURCE_POST_MAX))
    return NpcAiContext(npc_id=npc_id, npc_name=npc["name"], location_id=location_id,
                        location_name=location["name"], character_name=character_name, purpose=purpose,
                        character_sex=character_sex, static_text=static_text, user_text=user_text, offerable=offerable, refused=refused,
                        rumours=rumours)
