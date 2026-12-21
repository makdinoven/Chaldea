"""FEAT-260 — what a quest keeps secret from an NPC that takes part in it (``quests.npc_secrets``).

``[{npc_id, mode: "quest", learns_at_stage_ids: []} | {npc_id, mode: "stages", hidden_stage_ids: []}]``

* ``quest``  — the NPC does not know the quest at all until the character has REACHED one of ``learns_at_stage_ids``
  (his own path; stage ids are never compared by value: a neighbour branch may have a bigger id). Empty = never.
* ``stages`` — the NPC knows the quest, but not these stages nor the decision that leads to them.

Read only by what an NPC says by AI (`npc_ai_context`) and by rumours (`quest_leads.rumour_candidates`). Objectives,
gates, dialogue options, decisions and counting never look here: the quest works as if there were no secrets.

A deleted stage / NPC is dropped from the marks at the next save of the quest. Until then: a character who really
passed the deleted stage still counts as having reached it; an unknown NPC id matches nobody.
"""

import json
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Set

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

import crud

MODE_QUEST = "quest"
MODE_STAGES = "stages"

MSG_GIVER = ("Житель выдаёт это задание и не может о нём не знать — ему можно скрыть только отдельные этапы")
MSG_NOT_INVOLVED = "Житель не участвует в этом задании"

SQL_MARKED = text("SELECT id, npc_secrets FROM quests WHERE npc_secrets IS NOT NULL")
SQL_TAKES = text(  # oldest first: the last row of a quest is the character's newest take of it
    "SELECT quest_id, id, current_stage_id, ending_stage_id FROM character_quests "
    "WHERE character_id = :cid AND quest_id IN :ids ORDER BY id").bindparams(bindparam("ids", expanding=True))
SQL_PATH = text(
    "SELECT character_quest_id, stage_id FROM character_quest_stages WHERE character_quest_id IN :ids"
).bindparams(bindparam("ids", expanding=True))
SQL_STAGE_IDS = text("SELECT id FROM quest_stages WHERE quest_id = :q")
SQL_OBJECTIVES = text("SELECT objective_type, target_id, target_npc_id, params FROM quest_objectives WHERE quest_id = :q")
SQL_NPCS = text("SELECT id, name FROM characters WHERE is_npc = 1 AND id IN :ids ORDER BY name, id").bindparams(
    bindparam("ids", expanding=True))


def _ids(values) -> List[int]:
    return list(dict.fromkeys(int(v) for v in values or []))


def parse(raw) -> List[dict]:
    """The stored marks (a JSON string of a raw query included); anything malformed is skipped."""
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    out = []
    for entry in raw if isinstance(raw, list) else []:
        try:
            npc_id, mode = int(entry["npc_id"]), entry["mode"]
            if mode == MODE_QUEST:
                out.append({"npc_id": npc_id, "mode": mode, "learns_at_stage_ids": _ids(entry.get("learns_at_stage_ids"))})
            elif mode == MODE_STAGES:
                out.append({"npc_id": npc_id, "mode": mode, "hidden_stage_ids": _ids(entry.get("hidden_stage_ids"))})
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return out


# ------------------------------------------------------------------------------------------------- reading

@dataclass(frozen=True)
class NpcSecrets:
    """What is kept from one NPC about one character's quests now."""
    unaware: FrozenSet[int] = frozenset()                                  # quest ids he knows nothing about
    hidden: Dict[int, FrozenSet[int]] = field(default_factory=dict)        # quest id -> hidden stage ids

    def knows(self, quest_id: Optional[int]) -> bool:
        return quest_id is None or int(quest_id) not in self.unaware

    def stage_hidden(self, quest_id: Optional[int], stage_id: Optional[int]) -> bool:
        return quest_id is not None and stage_id is not None and int(stage_id) in self.hidden.get(int(quest_id), ())


NONE = NpcSecrets()


async def _reached(session: AsyncSession, character_id: int, quest_ids: Iterable[int]) -> Dict[int, Set[int]]:
    """{quest_id: every stage the character has entered in the newest take of the quest}."""
    takes = {int(r[0]): r for r in (await session.execute(
        SQL_TAKES, {"cid": int(character_id), "ids": sorted(quest_ids)})).fetchall()}
    if not takes:
        return {}
    quest_of = {int(r[1]): quest_id for quest_id, r in takes.items()}
    out = {quest_id: {int(s) for s in (r[2], r[3]) if s is not None} for quest_id, r in takes.items()}
    for cq_id, stage_id in (await session.execute(SQL_PATH, {"ids": sorted(quest_of)})).fetchall():
        out[quest_of[int(cq_id)]].add(int(stage_id))
    return out


async def load(session: AsyncSession, npc_id: int, character_id: int) -> NpcSecrets:
    """Errors are NOT swallowed: without this answer the NPC could tell what he must not know."""
    learns: Dict[int, List[int]] = {}
    hidden: Dict[int, FrozenSet[int]] = {}
    for quest_id, raw in (await session.execute(SQL_MARKED)).fetchall():
        for entry in parse(raw):
            if entry["npc_id"] != int(npc_id):
                continue
            if entry["mode"] == MODE_QUEST:
                learns[int(quest_id)] = entry["learns_at_stage_ids"]
            else:
                hidden[int(quest_id)] = frozenset(entry["hidden_stage_ids"])
    with_moment = [q for q, stages in learns.items() if stages]
    reached = await _reached(session, character_id, with_moment) if with_moment else {}
    return NpcSecrets(frozenset(q for q, stages in learns.items() if not reached.get(q, set()) & set(stages)), hidden)


# ------------------------------------------------------------------------------------------------- admin

async def involved_npcs(session: AsyncSession, quest) -> List[dict]:
    """The NPCs that take part in the quest ([{npc_id, npc_name, is_giver}], by name): the giver, the customer, the
    turn-in NPC, the targets of the objectives, «судьба жителя», and those whose dialogue has an answer about it."""
    import npc_fates
    quest_id = int(quest.id)
    ids = {quest.npc_id, quest.customer_npc_id, quest.turn_in_npc_id}
    for objective_type, target_id, target_npc_id, raw in (await session.execute(
            SQL_OBJECTIVES, {"q": quest_id})).fetchall():
        ids.add(target_npc_id)
        if objective_type in ("talk_to", "defeat_npc"):
            ids.add(target_id)
        params = crud._objective_params(raw)
        if params.get("intent") == "npc_dialogue":
            ids.add(crud._int_or_none(params.get("intent_target_id")))
    stage_rules = [r[0] for r in (await session.execute(
        text("SELECT npc_fates FROM quest_stages WHERE quest_id = :q AND npc_fates IS NOT NULL"),
        {"q": quest_id})).fetchall()]
    for raw in [quest.npc_fates, *stage_rules]:
        ids.update(rule.get("npc_id") for rule in npc_fates.normalize_rules(raw))
    ids.update(ref["npc_id"] for ref in await crud.dialogue_quest_references(session)
               if quest_id in crud.ref_quest_ids(ref))
    ids = sorted({int(i) for i in ids if i})
    if not ids:
        return []
    return [{"npc_id": int(r[0]), "npc_name": r[1], "is_giver": int(r[0]) == quest.npc_id}
            for r in (await session.execute(SQL_NPCS, {"ids": ids})).fetchall()]


async def admin_view(session: AsyncSession, quest) -> dict:
    """`npc_secrets` (with names; None = the NPC is gone) and `npc_secret_candidates` of the admin quest answer."""
    candidates = await involved_npcs(session, quest)
    entries = parse(quest.npc_secrets)
    names = {c["npc_id"]: c["npc_name"] for c in candidates}
    missing = sorted({e["npc_id"] for e in entries} - set(names))
    if missing:
        names.update({int(r[0]): r[1] for r in (await session.execute(SQL_NPCS, {"ids": missing})).fetchall()})
    return {"npc_secrets": [{**e, "npc_name": names.get(e["npc_id"])} for e in entries],
            "npc_secret_candidates": candidates}


def _refuse(loc: list, message: str) -> HTTPException:
    return crud._fail_422(["npc_secrets"] + loc, message)


async def apply(session: AsyncSession, quest, payload: Optional[List[dict]]) -> None:
    """Validate and store the marks of a quest being saved (its objectives and stages are flushed already). No commit.
    ``payload`` None = unchanged, [] = clear. What the stored marks already name is tolerated: a stage or an NPC
    that is gone is dropped, an NPC no longer involved is kept."""
    stored = parse(quest.npc_secrets)
    if not stored and not payload:
        return
    await session.flush()
    entries = stored if payload is None else parse(payload)
    known_npcs = {e["npc_id"] for e in stored}
    known_stages = {s for e in stored for key in ("learns_at_stage_ids", "hidden_stage_ids") for s in e.get(key, [])}
    stages = {int(r[0]) for r in (await session.execute(SQL_STAGE_IDS, {"q": int(quest.id)})).fetchall()}
    alive = {int(r[0]) for r in (await session.execute(
        SQL_NPCS, {"ids": sorted({e["npc_id"] for e in entries}) or [0]})).fetchall()}
    involved = {c["npc_id"] for c in await involved_npcs(session, quest)} \
        if any(e["npc_id"] not in known_npcs for e in entries) else set()
    out = []
    for i, entry in enumerate(entries):
        npc_id = entry["npc_id"]
        if entry["mode"] == MODE_QUEST and npc_id == quest.npc_id:
            raise _refuse([i, "npc_id"], MSG_GIVER)
        if npc_id not in known_npcs and npc_id not in involved:
            raise _refuse([i, "npc_id"], MSG_NOT_INVOLVED)
        key = "learns_at_stage_ids" if entry["mode"] == MODE_QUEST else "hidden_stage_ids"
        if any(s not in stages and s not in known_stages for s in entry[key]):
            raise _refuse([i, key], crud.MSG_COND_STAGE_NOT_OF_QUEST)
        entry = {**entry, key: [s for s in entry[key] if s in stages]}
        if npc_id in alive and (entry["mode"] == MODE_QUEST or entry[key]):
            out.append(entry)
    quest.npc_secrets = out or None
