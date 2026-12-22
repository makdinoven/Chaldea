"""FEAT-246 §3.6: the context of one NPC AI reply — a WHITELIST of what the NPC may know.

Readers (``load_*``) only read: raw SQL on the shared tables + read-only crud helpers. Never ``_refresh_quests``,
never the ``/dialogue`` endpoint (``talk_to``), no writes. Formatters (``format_*``) are pure.

Never included: ``characters.background``, the hidden fields of other characters, infamy for non-criminal NPCs
(§3.0-Q5), secret factions, faction-hidden / «gone» quests (already excluded by ``_quest_cards``), rewards,
later quest stages, what a quest keeps secret from this very NPC (`quest_secrets`), dialogue branches other than a few sample lines, any other character's memory.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import httpx
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import npc_offers
import fame_read
import npc_fates  # FEAT-252: pinned memory lines
import npc_knowledge  # FEAT-261: knowledge cards + acquaintances
import quest_handover  # FEAT-259
import quest_secrets  # FEAT-260
import quest_leads
import reputation_read
from config import settings
from npc_ai_prompts import (
    BUSINESS_HINT, BUSINESS_LABEL, CRIMINAL_ROLES, ROLE_LABELS, SEX_LABELS, clip, neutralize, post_plain_text, purpose_hint, romance_attitude,
)
from npc_purposes import PURPOSE_CHAT, purpose_label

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
AFFAIRS_MAX = 3           # FEAT-257: <дела_скитальца>
AFFAIR_TEXTS_MAX = 2
AFFAIR_TEXT_MAX = 600
AFFAIR_OBJECTIVE_MAX = 160
AFFAIR_ABOUT_MAX = 700    # the quest description — the only place that says what the NPC himself did
AFFAIR_PASSED_MAX = 4     # the last passed stages of the character's own path
AFFAIR_PASSED_TEXT_MAX = 200
DECISION_ANSWER_MAX = 1500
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
    "SELECT id, name, npc_role, biography FROM characters "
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
# FEAT-257: active quests whose current stage has an objective aimed at this NPC (whoever gave the quest), or which are
# turned in to him / signed by him as the customer although somebody else handed them out
SQL_ACTIVE_ABOUT_NPC = text(
    "SELECT DISTINCT cq.quest_id FROM character_quests cq JOIN quests q ON q.id = cq.quest_id "
    "LEFT JOIN quest_objectives o ON o.quest_id = cq.quest_id "
    "  AND (o.stage_id IS NULL OR o.stage_id = cq.current_stage_id) "
    "WHERE cq.character_id = :cid AND cq.status = 'active' AND ("
    "((q.npc_id IS NULL OR q.npc_id <> :npc) AND (q.customer_npc_id = :npc "
    "  OR (q.turn_in_mode = 'npc' AND q.turn_in_npc_id = :npc))) "
    "OR ((o.objective_type = 'talk_to' AND o.target_id = :npc) "
    "  OR (o.objective_type = 'deliver' AND COALESCE(o.target_npc_id, q.npc_id) = :npc))) ORDER BY cq.quest_id")
# FEAT-257: unfinished «напиши пост» objectives of the current stages; whom they are aimed at is in the JSON `params`
# (`intent` + `intent_target_id`), read in Python — no dialect-specific JSON SQL
SQL_ACTIVE_RP_POSTS = text(
    "SELECT cq.quest_id, o.params, o.description FROM character_quest_progress cqp "
    "JOIN character_quests cq ON cq.id = cqp.character_quest_id "
    "JOIN quest_objectives o ON o.id = cqp.objective_id "
    "WHERE cq.character_id = :cid AND cq.status = 'active' AND cqp.is_completed = 0 "
    "AND o.objective_type = 'rp_post' AND o.params IS NOT NULL "
    "AND (o.stage_id IS NULL OR o.stage_id = cq.current_stage_id) "
    f"AND {crud.quest_stages.NOT_OVERDUE_SQL} ORDER BY cq.quest_id, o.id")
SQL_GIVEN_BY_NPC = text("SELECT id FROM quests WHERE npc_id = :npc AND id IN :ids").bindparams(
    bindparam("ids", expanding=True))
# who handed the quest out and what it is about — the card the player saw at accept
SQL_AFFAIR_QUEST = text(
    "SELECT q.description, q.source_type, q.npc_id, giver.name AS giver, q.customer_text, q.customer_npc_id, "
    "customer.name AS customer, q.turn_in_mode, q.turn_in_npc_id FROM quests q "
    "LEFT JOIN characters giver ON giver.id = q.npc_id LEFT JOIN characters customer ON customer.id = q.customer_npc_id "
    "WHERE q.id = :qid")
# the stages this character has really entered (his own path), the current one excluded, newest first
SQL_PASSED_STAGES = text(
    "SELECT s.title, s.description, s.id FROM character_quests cq "
    "JOIN character_quest_stages p ON p.character_quest_id = cq.id JOIN quest_stages s ON s.id = p.stage_id "
    "WHERE cq.character_id = :cid AND cq.status = 'active' AND cq.quest_id = :qid "
    "AND (cq.current_stage_id IS NULL OR p.stage_id <> cq.current_stage_id) ORDER BY p.id DESC LIMIT 12")
# who sent the player on to this NPC: the residents of the «поговорить / отнести» goals he has already done in the
# stages behind him (his own path), newest first — the stage id is checked against FEAT-260 secrets in Python
SQL_SENT_FROM = text(
    "SELECT ch.name, p.stage_id FROM character_quests cq "
    "JOIN quests q ON q.id = cq.quest_id "
    "JOIN character_quest_stages p ON p.character_quest_id = cq.id "
    "JOIN quest_objectives o ON o.quest_id = cq.quest_id AND o.stage_id = p.stage_id "
    "JOIN character_quest_progress cqp ON cqp.character_quest_id = cq.id AND cqp.objective_id = o.id "
    "JOIN characters ch ON ch.id = CASE WHEN o.objective_type = 'talk_to' THEN o.target_id "
    "  ELSE COALESCE(o.target_npc_id, q.npc_id) END "
    "WHERE cq.character_id = :cid AND cq.status = 'active' AND cq.quest_id = :qid AND cqp.is_completed = 1 "
    "AND o.objective_type IN ('talk_to', 'deliver') AND ch.id <> :npc "
    "AND (cq.current_stage_id IS NULL OR p.stage_id <> cq.current_stage_id) ORDER BY p.id DESC, o.id DESC LIMIT 5")
SQL_ACTIVE_STAGE = text(
    "SELECT q.title, s.title, s.description, cq.current_stage_id FROM character_quests cq "
    "JOIN quests q ON q.id = cq.quest_id LEFT JOIN quest_stages s ON s.id = cq.current_stage_id "
    "WHERE cq.character_id = :cid AND cq.status = 'active' AND cq.quest_id = :qid ORDER BY cq.id LIMIT 1")
SQL_OBJECTIVE_STAGES = text("SELECT id, stage_id FROM quest_objectives WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True))
SQL_STAGE = text("SELECT title, description FROM quest_stages WHERE id = :id")
# FEAT-260: matters the NPC has already taken part in — the active takes and those completed lately
SQL_PART_TAKES = text(
    "SELECT cq.id, cq.quest_id, cq.status, cq.current_stage_id, q.title, q.npc_id, q.turn_in_mode, "
    "COALESCE(q.turn_in_npc_id, q.npc_id) AS taker_id FROM character_quests cq JOIN quests q ON q.id = cq.quest_id "
    "WHERE cq.character_id = :cid AND (cq.status = 'active' OR (cq.status = 'completed' AND cq.completed_at >= :since)) "
    "ORDER BY cq.completed_at DESC, cq.id DESC")
SQL_PART_OBJECTIVES = text(
    "SELECT cq.id, o.objective_type, o.target_id, COALESCE(o.target_npc_id, q.npc_id), o.params, o.description, "
    "o.stage_id, COALESCE(p.is_completed, 0) FROM character_quests cq JOIN quests q ON q.id = cq.quest_id "
    "JOIN quest_objectives o ON o.quest_id = cq.quest_id "
    "LEFT JOIN character_quest_progress p ON p.objective_id = o.id AND p.character_quest_id = cq.id "
    "WHERE cq.id IN :ids AND o.objective_type IN ('talk_to', 'deliver', 'rp_post') "
    "ORDER BY cq.id, o.sort_order, o.id").bindparams(bindparam("ids", expanding=True))
SQL_PART_PATH = text(
    "SELECT p.character_quest_id, p.id, p.stage_id, s.title, s.description FROM character_quest_stages p "
    "JOIN quest_stages s ON s.id = p.stage_id WHERE p.character_quest_id IN :ids ORDER BY p.id").bindparams(
    bindparam("ids", expanding=True))
SQL_DONE_FROM_NPC = text(
    "SELECT q.title, q.id FROM character_quests cq JOIN quests q ON q.id = cq.quest_id "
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
    affairs_block: str = ""          # FEAT-257: <дела_скитальца> — the memory rewrite must not contradict it
    handover_block: str = ""         # FEAT-259: <передача> — the same for what he has (not) received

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
                  example_lines: List[str], romance_text: str, craft: Optional[str] = None) -> str:
    """system[2]: the NPC itself and its surroundings (stable between replies → cached). Admin-written texts,
    still neutralised (a stray «<» must not open a block). FEAT-261 ``craft``: the NPC's craft from the knowledge
    directory, added after the role label only when it differs."""
    role = ROLE_LABELS.get(npc.get("npc_role") or "", "")
    craft = neutralize(craft) if craft and craft.strip().lower() != role.lower() else ""
    head = ", ".join(x for x in (SEX_LABELS.get(npc.get("sex") or "", ""),
                                 f"{npc['age']} лет" if npc.get("age") else "", role, craft) if x)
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


def format_quests(offerable: List[OfferableQuest], active: List[str], done: Optional[List[str]] = None,
                  current: Optional[int] = None) -> str:
    """``current`` (FEAT-257) = the quest id this NPC is offering already (the only one the player can take now)."""
    lines = [_offer_line(q) for q in offerable]
    lines += [f"сейчас ты уже предлагаешь ему [З{q.number}] «{neutralize(q.title)}», он его ещё не взял"
              for q in offerable if q.quest_id == current]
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


def _stage_text(title: Optional[str], description: Optional[str]) -> str:
    about = clip(crud.strip_html_tags(description or ""), QUEST_DESC_MAX)
    return neutralize(": ".join(x for x in (title or "", about) if x))


def format_decision(*, quest_title: Optional[str], option_text: str, answer_text: Optional[str], failed: bool,
                    stage_title: Optional[str], stage_description: Optional[str], handed: Optional[str],
                    said_only: bool = False) -> str:
    """FEAT-257: the <решение> block — built only from the stored decision, no other branch is ever read.
    FEAT-260 ``said_only``: only what passed between the two of them; ``quest_title`` None = he does not know the quest."""
    lines = [f"Дело: «{neutralize(quest_title)}»"] if quest_title is not None else []
    lines.append(f"{'Что он тебе сказал' if said_only else 'Что он решил'} (своими словами): {neutralize(option_text)}")
    if answer_text and answer_text.strip():
        lines.append(f"Твой ответ: {neutralize(clip(post_plain_text(answer_text), DECISION_ANSWER_MAX))}")
    if said_only:
        pass  # what came of it is not his to know
    elif failed:
        lines.append("После этого решения дело для него провалено")
    elif stage_title or stage_description:
        lines.append(f"К чему это привело: {_stage_text(stage_title, stage_description)}")
    if handed:
        lines.append(f"Ты уже передал ему: {neutralize(handed)}")
    return "<решение>\n" + "\n".join(lines) + "\n</решение>"


def _hand_over_line(head: str, item_name: str, quantity: int, quest_title: Optional[str]) -> str:
    about = f" (дело «{neutralize(quest_title)}»)" if quest_title else ""
    return f"{head}: «{neutralize(item_name)}» — {int(quantity)} шт.{about}"


def format_hand_overs(handed: list, owed: List[dict], secrets: "quest_secrets.NpcSecrets" = quest_secrets.NONE) -> str:
    """FEAT-259: the <передача> block. ``handed`` = this post's results for this NPC (`quest_handover.HandOver`),
    ``owed`` = his open `deliver` rows. FEAT-260: about a quest he does not know he learns only the thing itself."""
    lines = []
    for status, head in ((quest_handover.RECEIVED, "Он только что отдал тебе, вещь уже у тебя"),
                         (quest_handover.FAILED, "Он хотел отдать, но ты этого НЕ получил")):
        lines += [_hand_over_line(head, h.item_name, h.quantity, h.quest_title if secrets.knows(h.quest_id) else None)
                  for h in handed if h.status == status]
    told = {h.progress_id for h in handed if h.status == quest_handover.FAILED}
    lines += [_hand_over_line("Он ещё должен тебе передать и пока не передал", quest_handover.item_label(r),
                              r["required"], r["quest_title"])
              for r in owed if r["progress_id"] not in told and secrets.knows(r["quest_id"])
              and not secrets.stage_hidden(r["quest_id"], r.get("stage_id"))]
    return "<передача>\n" + "\n".join(lines) + "\n</передача>" if lines else ""


@dataclass
class Affair:
    """FEAT-257: a quest of the character in which this NPC takes part (the giver may be somebody else)."""
    title: str
    given: str = ""                              # who handed it out
    sent_from: str = ""                          # the resident he dealt with on the last step before this NPC
    about: str = ""                              # the quest description, as on the card at accept
    passed: List[str] = field(default_factory=list)  # the last stages behind him, oldest first
    turn_in: bool = False                        # it is turned in to this NPC
    talked_objective: Optional[str] = None       # what this very post is about (its quest chip, a counted
    talked_stage: Optional[str] = None           # «поговорить») — with the stage BEFORE it
    now: str = ""
    wants: List[str] = field(default_factory=list)   # unfinished posts he still has to write to this NPC
    texts: List[str] = field(default_factory=list)
    must_decide: bool = False
    # FEAT-260: a matter he took part in earlier — nothing after his own last stage is told
    past: bool = False
    happened: List[str] = field(default_factory=list)  # his own completed objectives
    accepted: bool = False                       # completed and given / taken in by him (as in <задания>)
    unseen: bool = False                         # what came after his part is unknown to him
    quest_id: Optional[int] = None


def format_affairs(affairs: List[Affair]) -> str:
    if not affairs:
        return ""
    lines = []
    for a in affairs:
        lines.append(f"«{neutralize(a.title)}»" + (f" — {neutralize(a.given)}" if a.given else ""))
        if a.about:
            lines.append(f"  суть дела: {neutralize(a.about)}")
        if a.sent_from:
            lines.append(f"  перед тобой по этому делу он был у такого жителя: {neutralize(a.sent_from)} — "
                         "от него он к тебе и пришёл")
        if a.past:
            lines.append("  это было раньше, ты это помнишь; сегодня он пришёл не обязательно из-за этого")
        lines += [f"  уже позади: {p}" for p in a.passed]
        lines += [f"  это с тобой уже случилось: {neutralize(h)}" for h in a.happened]
        if a.accepted:
            lines.append("  он всё выполнил, работа принята, награда выдана")
        elif a.unseen:
            lines.append("  что было с этим делом дальше, ты не знаешь — не выдумывай, можешь спросить")
        if a.talked_objective is not None:
            lines.append("  за этим он сейчас и пришёл к тебе: "
                         + "; ".join(x for x in (neutralize(a.talked_objective), a.talked_stage) if x))
        if a.now:
            lines.append(f"  сейчас: {a.now}")
        lines += [f"  с чем он ещё должен к тебе обратиться: {neutralize(w)}" for w in a.wants]
        lines += [f"  что ты можешь об этом рассказать: {neutralize(t)}" for t in a.texts]
        if a.turn_in:
            lines.append("  когда всё будет сделано, сдать это дело он должен тебе")
        if a.must_decide:
            lines.append("  он должен сам принять решение по этому делу — не решай за него и не подсказывай выбор")
    lines.append("Всё это правда, и твоя часть в этих делах — тоже: не отрицай её.")
    return "<дела_скитальца>\n" + "\n".join(lines) + "\n</дела_скитальца>"


PLAYER_SEX_LABELS = {"male": "мужчина", "female": "женщина"}


def format_user(*, character_name: str, location_name: str, npc_name: str, purpose: str, memory: Optional[str],
                reputation: dict, quests_block: str, recent: List[dict], source_text: str,
                character_sex: Optional[str] = None, rumours_block: str = "",
                pinned: Optional[List[str]] = None, affairs_block: str = "", decision_block: str = "",
                handover_block: str = "",
                on_business: bool = False) -> str:
    """``on_business`` (FEAT-257): the post is about a quest — «пришёл просто поговорить» of `chat` would mislead."""
    business = on_business and purpose == PURPOSE_CHAT
    goal, hint = (BUSINESS_LABEL, BUSINESS_HINT) if business else (purpose_label(purpose), purpose_hint(purpose))
    recent_lines = [f"— {neutralize(p['author'] or 'кто-то')}: {neutralize(p['text'])}" for p in reversed(recent)]
    parts = [
        f"<собеседник>\nСкиталец «{neutralize(character_name)}»"
        + (f", {PLAYER_SEX_LABELS[character_sex]}" if character_sex in PLAYER_SEX_LABELS else "")
        + "\n</собеседник>",
        f"<цель>\n{goal}. {hint}\n</цель>",
        "<память>\n" + (neutralize(memory.strip()) if memory and memory.strip() else "вы раньше не говорили")
        + "\n</память>",
        # FEAT-252: durable facts about this player (quest outcomes / admin) — the memory rewrite never drops them
        ("<твёрдые_факты_о_собеседнике>\n" + "\n".join(f"— {neutralize(f)}" for f in pinned)
         + "\nЭто правда о вас двоих — не противоречь этому.\n</твёрдые_факты_о_собеседнике>") if pinned else "",
        format_reputation(reputation),
        quests_block,
        affairs_block,
        handover_block,
        decision_block,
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
    ``/npcs/{id}/quests`` endpoint does, without ``_refresh_quests``.
    FEAT-258: the cards carry ``stage_path`` (future stages) — it must NOT be copied into the prompt, for shown
    quests either: the resident would retell or skip steps the player has not reached."""
    cards = [c for c in await crud.get_available_quests_for_npc(session, npc_id, character_id)
             if c.get("player_status") == "available" and not c.get("locked_reason")]
    if len(cards) > QUESTS_MAX:
        # FEAT-257: one offer at a time — quests never offered to this character go first, then the longest unheard
        # (display order inside), so every quest gets its turn; the current offer always stays in the list
        history = await npc_offers.offer_history(session, npc_id, character_id)
        cards.sort(key=lambda c: history.get(int(c["id"]), 0))
        current = npc_offers.current_offer(history)
        shown = cards[:QUESTS_MAX]
        if current not in [int(c["id"]) for c in shown]:
            shown[-1:] = [c for c in cards if int(c["id"]) == current] or shown[-1:]
        cards = shown
    out: List[OfferableQuest] = []
    for card in cards:
        goals = [crud.strip_html_tags(o.get("description") or "") for o in (card.get("objectives") or [])]
        out.append(OfferableQuest(len(out) + 1, int(card["id"]), card.get("title") or "",
                                  crud.strip_html_tags(card.get("description") or ""),
                                  [g for g in goals if g][:QUEST_GOALS_MAX]))
    return out


async def _active_from_npc(session: AsyncSession, npc_id: int, character_id: int,
                           secrets: "quest_secrets.NpcSecrets" = quest_secrets.NONE) -> List[str]:
    rows = (await session.execute(SQL_ACTIVE_FROM_NPC, {"cid": character_id, "npc": npc_id})).fetchall()
    out = []
    for title, stage_title, stage_desc, cq_id, quest_id, stage_id in rows:
        line = f"«{title}»"
        if secrets.stage_hidden(quest_id, stage_id):  # FEAT-260: neither the stage nor its goals
            out.append(line)
            continue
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


async def _done_from_npc(session: AsyncSession, npc_id: int, character_id: int) -> List[Tuple[int, str]]:
    """[(quest_id, title)]"""
    since = _utcnow() - timedelta(days=DONE_RECENT_DAYS)
    rows = (await session.execute(SQL_DONE_FROM_NPC, {"cid": character_id, "npc": npc_id, "since": since,
                                                      "lim": DONE_MAX})).fetchall()
    return [(int(r[1]), r[0]) for r in rows]


def _objective_text(value: Optional[str]) -> str:
    return clip(crud.strip_html_tags(value or ""), AFFAIR_OBJECTIVE_MAX)


async def _posts_for_npc(session: AsyncSession, npc_id: int, character_id: int) -> Dict[int, List[str]]:
    """{quest_id: [objective text]} — the unfinished `rp_post` objectives aimed at this NPC («Диалог с НПС» + him)."""
    out: Dict[int, List[str]] = {}
    for quest_id, raw_params, description in (await session.execute(SQL_ACTIVE_RP_POSTS, {
            "cid": character_id, crud.quest_stages.DEADLINE_NOW_PARAM: _utcnow()})).fetchall():
        params = crud._objective_params(raw_params)
        if params.get("intent") == "npc_dialogue" and str(params.get("intent_target_id")) == str(npc_id):
            out.setdefault(int(quest_id), []).append(_objective_text(description))
    return out


async def _quests_about(session: AsyncSession, npc_id: int, character_id: int, posts: Dict[int, List[str]]) -> List[int]:
    """Active quests with an objective aimed at this NPC; his own go last — <задания> tells them already."""
    ids = {int(r[0]) for r in (await session.execute(
        SQL_ACTIVE_ABOUT_NPC, {"cid": character_id, "npc": npc_id})).fetchall()} | set(posts)
    if not ids:
        return []
    own = {int(r[0]) for r in (await session.execute(SQL_GIVEN_BY_NPC, {"npc": npc_id, "ids": sorted(ids)})).fetchall()}
    return sorted(ids, key=lambda quest_id: (quest_id in own, quest_id))


@dataclass
class PastMatter:
    """FEAT-260: one take of a quest in which the NPC has already played his part."""
    quest_id: int
    title: str
    own: bool                       # he gave the quest out
    finished: bool
    accepted: bool
    whole: bool                     # it was turned in to him: he saw the end
    path: List[tuple]               # (title, description, stage_id) up to his own last stage, newest first
    happened: List[str]
    order: tuple


async def _past_matters(session: AsyncSession, npc_id: int, character_id: int,
                        secrets: "quest_secrets.NpcSecrets") -> List[PastMatter]:
    """Quests where an objective aimed at this NPC (talk_to, deliver, rp_post «Диалог с НПС») belongs to a stage the
    character has left, or is completed already; plus finished quests turned in to him. The active ones first (his own
    last, the latest contact first), then those completed within DONE_RECENT_DAYS. A stage hidden from him doesn't count
    and isn't shown."""
    takes, seen = [], set()
    for t in (await session.execute(SQL_PART_TAKES, {
            "cid": character_id, "since": _utcnow() - timedelta(days=DONE_RECENT_DAYS)})).mappings().fetchall():
        key = (int(t["quest_id"]), t["status"])
        if secrets.knows(key[0]) and key not in seen:  # the newest completion of a repeatable
            seen.add(key)
            takes.append(t)
    if not takes:
        return []
    ids = {"ids": sorted(int(t["id"]) for t in takes)}
    objectives: Dict[int, list] = {}
    for cq_id, kind, target_id, recipient_id, raw, description, stage_id, completed in (await session.execute(
            SQL_PART_OBJECTIVES, ids)).fetchall():
        if kind == "rp_post":
            params = crud._objective_params(raw)
            aimed = params.get("intent") == "npc_dialogue" and str(params.get("intent_target_id")) == str(npc_id)
        else:
            aimed = (target_id if kind == "talk_to" else recipient_id) == npc_id
        if aimed:
            objectives.setdefault(int(cq_id), []).append((description, stage_id, bool(completed)))
    paths: Dict[int, list] = {}
    for cq_id, *row in (await session.execute(SQL_PART_PATH, ids)).fetchall():
        paths.setdefault(int(cq_id), []).append(row)

    out: List[PastMatter] = []
    for t in takes:
        quest_id, finished = int(t["quest_id"]), t["status"] == "completed"
        path = paths.get(int(t["id"]), [])
        left = {int(p[1]) for p in path if finished or p[1] != t["current_stage_id"]}
        mine = [(description, stage_id, completed) for description, stage_id, completed in objectives.get(int(t["id"]), [])
                if (completed or (stage_id is not None and int(stage_id) in left))
                and not secrets.stage_hidden(quest_id, stage_id)]
        whole = finished and t["turn_in_mode"] == "npc" and t["taker_id"] == npc_id
        if not mine and not whole:
            continue
        stages = {int(stage_id) for _d, stage_id, _c in mine if stage_id is not None}
        last = len(path) if whole else max((i + 1 for i, p in enumerate(path) if int(p[1]) in stages), default=0)
        own = t["npc_id"] == npc_id
        out.append(PastMatter(
            quest_id=quest_id, title=t["title"] or "", own=own, finished=finished, whole=whole,
            accepted=finished and (own or whole), path=[(p[2], p[3], p[1]) for p in path[:last]][::-1],
            happened=[o for o in dict.fromkeys(_objective_text(d) for d, _s, completed in mine if completed) if o],
            order=(finished, False, 0) if finished else (finished, own, -int(path[last - 1][0]) if last else 0)))
    return sorted(out, key=lambda m: m.order)  # stable: the finished ones stay newest first


def _given_text(quest, npc_id: int) -> str:
    """Who handed the quest out, addressed to the NPC who reads it."""
    source = quest["source_type"]
    if source == crud.schemas.QUEST_SOURCE_NPC:
        if quest["npc_id"] == npc_id:
            return "это дело ты поручил ему сам"
        return f"это дело ему передал другой житель — {quest['giver']}" if quest["giver"] else ""
    given = {crud.schemas.QUEST_SOURCE_BOARD: "он взял это дело с доски объявлений",
             crud.schemas.QUEST_SOURCE_ITEM: "он узнал об этом деле из найденной вещи или записки",
             crud.schemas.QUEST_SOURCE_PLACE: "он наткнулся на это дело сам, в пути"}.get(source, "")
    customer = "ты сам" if quest["customer_npc_id"] == npc_id else (quest["customer_text"] or quest["customer"])
    return f"{given}; заказчик — {clip(customer, AFFAIR_OBJECTIVE_MAX)}" if given and customer else given


async def _affair_facts(session: AsyncSession, npc_id: int, character_id: int, quest_id: int, told: set,
                        secrets: "quest_secrets.NpcSecrets" = quest_secrets.NONE,
                        path: Optional[List[tuple]] = None) -> dict:
    """What makes the NPC recognise his part: the card of the quest and the stages already behind this character
    (``told`` = stage texts shown elsewhere in the block; ``path`` = the stages to tell instead of the active take's,
    newest first). Never a future stage or an option."""
    quest = (await session.execute(SQL_AFFAIR_QUEST, {"qid": quest_id})).mappings().first()
    if quest is None:
        return {}
    passed: List[str] = []
    sent_from = ""
    if path is None:
        path = (await session.execute(SQL_PASSED_STAGES, {"cid": character_id, "qid": quest_id})).fetchall()
        # an active quest: the resident of his last done «поговорить / отнести» goal sent him on (not the giver
        # himself — he is named above; not a stage hidden from this NPC)
        for name, stage_id in (await session.execute(
                SQL_SENT_FROM, {"cid": character_id, "qid": quest_id, "npc": npc_id})).fetchall():
            if name and not secrets.stage_hidden(quest_id, stage_id):
                sent_from = "" if name == quest["giver"] else name
                break
    for title, description, stage_id in path:
        if secrets.stage_hidden(quest_id, stage_id):
            continue
        full = _stage_text(title, description)
        line = clip(full, AFFAIR_PASSED_TEXT_MAX)
        if line and full not in told and line not in passed and len(passed) < AFFAIR_PASSED_MAX:
            passed.append(line)
    return {"given": _given_text(quest, npc_id),
            "sent_from": sent_from,
            "about": clip(post_plain_text(quest["description"]), AFFAIR_ABOUT_MAX),
            "passed": passed[::-1],
            "turn_in": quest["turn_in_mode"] == "npc" and (quest["turn_in_npc_id"] or quest["npc_id"]) == npc_id}


async def load_affairs(session: AsyncSession, npc_id: int, character_id: int, talked: list,
                       came_for: Optional[list] = None,
                       secrets: "quest_secrets.NpcSecrets" = quest_secrets.NONE) -> List[Affair]:
    """FEAT-257: at most AFFAIRS_MAX active quests that concern this NPC — those of this post's quest chips
    (``came_for``) and those it has just talked about (``talked``; both `quest_choices.Talk` rows, the stage as it was
    before the post), those with an objective aimed at him, those his dialogue tree speaks of. Never raises (a
    failure → no block). Each one carries the quest's own card and the passed stages, so the NPC recognises his own part
    in a quest somebody else handed out. FEAT-260 ``secrets``: a quest he does not know is absent, whatever leads to
    him; a stage hidden from him leaves no trace (its text, goals, the chips and talks of it).
    After the current matters come the past ones (`_past_matters`): his part in them, nothing that came later."""
    try:
        import quest_choices  # lazy: quest_choices imports crud, not this module — kept out of the import cycle
        walk = await quest_choices.walk_tree(session, npc_id, character_id)
        texts = walk.quest_texts if walk is not None else {}
        deciding = {c.quest_id for c in walk.choices} if walk is not None else set()
        by_quest: Dict[int, list] = {}  # one entry per quest: a chip and a talk of the same quest go together
        visits = [t for t in [*(came_for or []), *(talked or [])] if secrets.knows(t.quest_id)]
        if any(int(t.quest_id) in secrets.hidden for t in visits):
            stage_of = {int(r[0]): r[1] for r in (await session.execute(
                SQL_OBJECTIVE_STAGES, {"ids": sorted({int(t.objective_id) for t in visits})})).fetchall()}
            visits = [t for t in visits if not secrets.stage_hidden(t.quest_id, stage_of.get(int(t.objective_id)))]
        for t in visits:
            by_quest.setdefault(int(t.quest_id), []).append(t)
        posts = await _posts_for_npc(session, npc_id, character_id)
        aimed = await _quests_about(session, npc_id, character_id, posts)
        past = await _past_matters(session, npc_id, character_id, secrets)
        # his tree still speaks of a quest that has moved on without him: his lines stay, the current stage is not told
        moved_on = {m.quest_id for m in past if not m.finished} - set(by_quest) - set(aimed) - deciding
        order: List[int] = []
        for quest_id in [*by_quest, *aimed, *(q for q in texts if q not in moved_on), *sorted(deciding)]:
            if quest_id not in order and secrets.knows(quest_id):
                order.append(quest_id)
        out: List[Affair] = []
        for quest_id in order:
            row = (await session.execute(SQL_ACTIVE_STAGE, {"cid": character_id, "qid": quest_id})).first()
            about = by_quest.get(quest_id) or []
            talk = about[0] if about else None
            objectives = list(dict.fromkeys(_objective_text(t.objective_text) for t in about))
            if row is None and talk is None:
                continue  # completed / failed: its answers are not about a current affair
            hidden_now = row is not None and secrets.stage_hidden(quest_id, row[3])
            now = _stage_text(row[1], row[2]) if row is not None and not hidden_now else ""
            before = _stage_text(talk.stage_title, talk.stage_description) if talk is not None else None
            out.append(Affair(
                **await _affair_facts(session, npc_id, character_id, quest_id, {now, before}, secrets),
                title=(row[0] if row is not None else talk.quest_title) or "",
                talked_objective="; ".join(o for o in objectives if o) if talk is not None else None,
                talked_stage=before, now=now,
                wants=[w for w in dict.fromkeys([] if hidden_now else posts.get(quest_id, [])) if w and w not in objectives][:AFFAIR_TEXTS_MAX],
                texts=[clip(post_plain_text(t), AFFAIR_TEXT_MAX) for t in texts.get(quest_id, [])[:AFFAIR_TEXTS_MAX]],
                must_decide=quest_id in deciding and not hidden_now))
            if len(out) >= AFFAIRS_MAX:
                break
        shown = set(order)
        for m in past:
            if len(out) >= AFFAIRS_MAX:
                break
            if m.quest_id in shown:
                continue
            shown.add(m.quest_id)
            facts = await _affair_facts(session, npc_id, character_id, m.quest_id, set(), secrets, m.path)
            if m.finished:
                facts["turn_in"] = False
            out.append(Affair(
                **facts, title=m.title, past=True, happened=m.happened[:AFFAIR_TEXTS_MAX], accepted=m.accepted,
                unseen=not m.own and not m.whole, quest_id=m.quest_id,
                texts=[] if m.finished else [clip(post_plain_text(t), AFFAIR_TEXT_MAX)
                                             for t in texts.get(m.quest_id, [])[:AFFAIR_TEXTS_MAX]]))
        return out
    except Exception as exc:
        logger.warning("npc_ai affairs failed (character %s, npc %s): %s", character_id, npc_id, type(exc).__name__)
        return []


async def _handed_over(session: AsyncSession, decision) -> Optional[str]:
    """What the NPC gave with the answer (delivered or on its way)."""
    data = decision.action_data or {}
    if decision.action_state not in ("done", "pending"):
        return None
    if decision.action_type == "give_item":
        item_id = int(data["item_id"])
        name = (await crud.get_item_infos(session, [item_id])).get(item_id, (None, None))[0]
        return f"«{name}»" if name else None
    if decision.action_type == "give_gold":
        return "деньги"
    return None


async def decision_block(session: AsyncSession, decision,
                         secrets: "quest_secrets.NpcSecrets" = quest_secrets.NONE) -> str:
    """The <решение> block of a stored decision (`quest_choices.ChoiceRow`), "" without one. FEAT-260: the decision was
    told to this very NPC, so he always gets the words, his answer and his gift; the title only if he knows the quest,
    what it led to only if that stage is not hidden from him."""
    if decision is None:
        return ""
    aware = secrets.knows(decision.quest_id)
    said_only = not aware or secrets.stage_hidden(decision.quest_id, decision.to_stage_id)
    title = (await session.execute(text("SELECT title FROM quests WHERE id = :q"), {"q": decision.quest_id})).scalar()
    stage = None
    if decision.to_stage_id is not None and not said_only:
        stage = (await session.execute(SQL_STAGE, {"id": decision.to_stage_id})).first()
    return format_decision(
        quest_title=(title or "") if aware else None, said_only=said_only, option_text=decision.option_text, answer_text=decision.answer_text,
        failed=decision.effect == "quest_fail", stage_title=stage[0] if stage else None,
        stage_description=stage[1] if stage else None, handed=await _handed_over(session, decision))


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
                purpose: str, decision=None, talked: Optional[list] = None,
                came_for: Optional[list] = None, handed: Optional[list] = None) -> NpcAiContext:
    """Assemble the whole context of one reply. ``npc`` = :func:`load_npc` row. FEAT-257: ``decision`` = the stored
    decision this post told THIS NPC (`quest_choices.ChoiceRow`), ``talked`` = the `talk_to` objectives it counted,
    ``came_for`` = its quest chips aimed at this NPC. FEAT-259: ``handed`` = what this post handed (or failed to hand)
    to this NPC."""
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
    # FEAT-261: knowledge cards + acquaintances — per NPC, the same for every player (the post matters only with
    # more than NPC_ACQ_MAX acquaintances); an acquaintance standing nearby is not repeated in «Жители рядом»
    knowledge = await npc_knowledge.load(session, npc, location_id, source_post.get("content") or "")
    nearby = [n for n in nearby if int(n["id"]) not in knowledge.nearby_ids]
    static_text = npc_knowledge.append_to_static(
        format_static(npc, location, neighbors, nearby, examples, romance_text, craft=knowledge.craft_name), knowledge)

    secrets = await quest_secrets.load(session, npc_id, character_id)  # FEAT-260
    region_id = await reputation_read.location_region(session, location_id)
    reputation = await load_reputation(session, character_id, npc, region_id)
    refused = bool(reputation.get("refused"))
    offerable = [] if refused else await _offerable_quests(session, npc_id, character_id)
    current = npc_offers.current_offer(  # FEAT-257: the offer the player still sees as the only one
        await npc_offers.offer_history(session, npc_id, character_id)) if offerable else None
    rumours = [] if refused else await load_rumours(session, character_id, npc)
    active = await _active_from_npc(session, npc_id, character_id, secrets)
    done = await _done_from_npc(session, npc_id, character_id)
    if decision is not None:  # <решение> tells what he came with in that quest
        came_for = [t for t in came_for or [] if int(t.quest_id) != int(decision.quest_id)]
    affairs = await load_affairs(session, npc_id, character_id, talked or [], came_for, secrets)  # FEAT-257
    affairs_block = format_affairs(affairs)
    told = {a.quest_id for a in affairs if a.accepted}  # the same finished work isn't listed twice
    done = [title for quest_id, title in done if quest_id not in told]
    decided = await decision_block(session, decision, secrets)
    handed = list(handed or [])
    handover_block = format_hand_overs(handed, await quest_handover.owed_to(session, character_id, npc_id), secrets)
    memory_row = (await session.execute(SQL_MEMORY, {"cid": character_id, "npc": npc_id})).first()
    pinned = await npc_fates.pinned_facts_for(session, character_id, npc_id, secrets)  # FEAT-252
    recent_rows = (await session.execute(SQL_RECENT_POSTS, {
        "loc": location_id, "src": int(source_post["id"]), "lim": RECENT_POSTS})).fetchall()
    recent = [{"author": r[2], "text": clip(post_plain_text(r[1]), RECENT_POST_MAX)} for r in recent_rows]
    character_name = character.get("name") or "скиталец"
    character_sex = character.get("sex") if character.get("sex") in PLAYER_SEX_LABELS else None
    user_text = format_user(
        character_sex=character_sex,
        character_name=character_name, location_name=location["name"], npc_name=npc["name"], purpose=purpose,
        memory=memory_row[0] if memory_row else None, reputation=reputation,
        quests_block=format_quests(offerable, active, done, current), recent=recent,
        rumours_block=format_rumours(rumours), pinned=pinned,
        affairs_block=affairs_block, decision_block=decided, handover_block=handover_block,
        # FEAT-260: about a quest he does not know he was simply spoken to
        on_business=(bool(decided) and secrets.knows(decision.quest_id))
        or any(secrets.knows(h.quest_id) for h in handed) or any(a.talked_objective is not None for a in affairs),
        source_text=clip(post_plain_text(source_post.get("content")), SOURCE_POST_MAX))
    return NpcAiContext(npc_id=npc_id, npc_name=npc["name"], location_id=location_id,
                        location_name=location["name"], character_name=character_name, purpose=purpose,
                        character_sex=character_sex, static_text=static_text, user_text=user_text, offerable=offerable, refused=refused,
                        rumours=rumours, affairs_block=affairs_block, handover_block=handover_block)
