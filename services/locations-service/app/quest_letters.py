"""FEAT-249 stage 3 — letters («письмо-зазывалка», source 3) and after-quest hints (source 4).

Content (admin quest editor / bulk endpoint, validated by ``validate_lead_content``):
* ``quests.lead_hint`` — «намёк»: the AI rumours retell it, the notebook shows it (``rumour_gist``: never the title).
* ``quests.lead_letter`` + ``quests.lead_letter_trigger`` — the letter and when it goes out:
  ``enter_region`` (an arrival in the region; also the character's current region when checked lazily; with an
  optional ``level`` (FEAT-255) only once the character is in the region AND of that level — the level part is
  lazy like ``reach_level``, so a level gained while already in the region fires at the next check),
  ``reach_level`` (checked lazily — locations-service sees no level-up), ``complete_quest`` (that quest completed).
* ``quest_after_leads`` — «после сдачи даёт зацепки»: completing the quest writes leads of the listed quests.

Letters (owner decision 2026-12-20 — letters are roleplayed):
* A letter is sent exactly once per (character, quest): the claim is ``INSERT IGNORE`` into ``quest_letters_sent``
  and only the winner (rowcount 1) writes the lead and the notification. Checked on arrival (``on_arrivals``), after
  a quest completion (``after_completion``) and when the notebook is opened (``on_journal_open``).
* It arrives SEALED: the notification «Вам письмо от <печать>», a `heard` / `letter` lead (no «!»), the notebook
  shows only the seal. Its text is never returned until opened.
* It is opened by a post with the «Вскрыть письмо» action (``open_in_post``, inside the post's own commit — the post
  and the opening succeed or fail together; +``LETTER_OPEN_SYMBOL_COST`` characters). Then the lead becomes `knows`
  (the «!» follows the stage-1 rules), the text is readable in the notebook, and other players see the plate
  «вскрыла письмо с печатью «…»» under the post (``letter_marks_for_posts``) — never the text.
* Eligibility is the shared lead predicate (``quest_leads.eligible_quests``, «рано» included): only NPC / board
  non-repeatable quests without «Скрыть, где берут»; a quest locked by sex / class / race (FEAT-251) is `never` —
  no letter; held / finished / chain-only / faction-hidden quests get none either. An ineligible letter is not
  claimed, so it may still go out later (another arrival, the next check).

After-quest hints: every completion of a quest writes `knows` / `after_quest` leads (``source_quest_id`` = the
completed quest) of its listed quests that pass the same predicate («рано» included).
"""

import json
import logging
from typing import Dict, Iterable, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import quest_lead_notify
import quest_leads
import quest_leads_text as lt
import reputation_read
import schemas

logger = logging.getLogger(__name__)

TRIGGER_ENTER_REGION = schemas.LEAD_TRIGGER_ENTER_REGION
TRIGGER_REACH_LEVEL = schemas.LEAD_TRIGGER_REACH_LEVEL
TRIGGER_COMPLETE_QUEST = schemas.LEAD_TRIGGER_COMPLETE_QUEST

LETTER_OPEN_SYMBOL_COST = 300   # «Вскрыть письмо»: like the other light post actions (a skill, a counter chip)
LETTER_EVAL_MAX = 20            # letters sent per check (eligible ones; the rest go out on the next check)
LETTER_SOURCE_TYPES = quest_leads.HINT_SOURCE_TYPES  # npc / board: a letter names a person or a board
KIND_LETTER = "letter"          # ws `quest_update` kind of the «Вам письмо от …» notification

MSG_LETTER_ARRIVED = "Вам письмо от {seal}"
MSG_LETTER_NOT_FOUND = "Письмо не найдено"
MSG_SEALED_NOT_FOUND = "Запечатанное письмо не найдено"
MSG_LETTER_ALREADY_OPENED = "Это письмо уже вскрыто"
MSG_LETTER_NEEDS_TEXT = "Укажите текст письма-зазывалки или уберите условие отправки"
MSG_LETTER_NEEDS_TRIGGER = "Выберите, когда отправить письмо-зазывалку"
MSG_LETTER_WRONG_QUEST = ("Письмо-зазывалка — только для обычного (не повторяемого) задания жителя или доски "
                          "без отметки «Скрыть, где берут»")
MSG_TRIGGER_REGION_NOT_FOUND = "Условие письма: край не найден"
MSG_TRIGGER_QUEST_NOT_FOUND = "Условие письма: задание не найдено"
MSG_TRIGGER_SELF = "Условие письма: нельзя ждать сдачи этого же задания"
MSG_AFTER_SELF = "«После сдачи даёт зацепки»: задание не может указывать само на себя"
MSG_AFTER_NOT_FOUND = "«После сдачи даёт зацепки»: задания не найдены — id {ids}"
MSG_AFTER_WRONG = ("«После сдачи даёт зацепки»: зацепки дают только обычные задания жителя или доски без отметки "
                   "«Скрыть, где берут» — не подходят id {ids}")

LEAD_FIELDS = ("lead_hint", "lead_letter", "lead_letter_trigger", "after_lead_quest_ids")


# ------------------------------------------------------------------------------------------------ content
def _clean_text(value: Optional[str]) -> Optional[str]:
    value = (value or "").strip()
    return value or None


def trigger_for_storage(trigger) -> Optional[dict]:
    """{kind, region_id | level | quest_id} (only the field of its kind, plus its optional fields when set — the
    `level` of `enter_region`, FEAT-255) or None. An unusable optional value is dropped (old / hand-made rows)."""
    if trigger is None:
        return None
    data = trigger if isinstance(trigger, dict) else trigger.dict()
    kind = data.get("kind")
    field = schemas.LEAD_TRIGGER_FIELD.get(kind)
    if field is None or data.get(field) is None:
        return None
    try:
        out = {"kind": kind, field: int(data[field])}
    except (TypeError, ValueError):
        return None
    for extra in schemas.LEAD_TRIGGER_OPTIONAL.get(kind, ()):
        try:
            value = schemas.lead_trigger_level(data.get(extra))
        except ValueError:
            value = None
        if value is not None:
            out[extra] = value
    return out


def parse_trigger(raw) -> Optional[dict]:
    """A stored trigger (dict, or JSON text from a raw query) -> the normalised dict; garbage -> None."""
    if isinstance(raw, (bytes, str)):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    return trigger_for_storage(raw) if isinstance(raw, dict) else None


def _letter_quest_ok(source_type: Optional[str], quest_type: Optional[str], hide_source_hint) -> bool:
    return ((source_type or schemas.QUEST_SOURCE_NPC) in LETTER_SOURCE_TYPES
            and (quest_type or quest_leads.QUEST_TYPE_STANDARD) == quest_leads.QUEST_TYPE_STANDARD
            and not hide_source_hint)


async def validate_lead_content(session: AsyncSession, quest_id: Optional[int], *, source_type: Optional[str],
                                quest_type: Optional[str], hide_source_hint, lead_letter: Optional[str],
                                trigger: Optional[dict], check_letter: bool = True,
                                after_ids: Optional[List[int]] = None) -> None:
    """422 with a Russian message when the letter / after-quest config of a quest (as it will end up) is wrong.
    `after_ids` None = not changed (not checked)."""
    if check_letter and (lead_letter or trigger):
        if not lead_letter:
            raise HTTPException(status_code=422, detail=MSG_LETTER_NEEDS_TEXT)
        if not trigger:
            raise HTTPException(status_code=422, detail=MSG_LETTER_NEEDS_TRIGGER)
        if not _letter_quest_ok(source_type, quest_type, hide_source_hint):
            raise HTTPException(status_code=422, detail=MSG_LETTER_WRONG_QUEST)
        if trigger["kind"] == TRIGGER_ENTER_REGION:
            found = (await session.execute(text("SELECT id FROM Regions WHERE id = :r"),
                                           {"r": int(trigger["region_id"])})).first()
            if found is None:
                raise HTTPException(status_code=422, detail=MSG_TRIGGER_REGION_NOT_FOUND)
        elif trigger["kind"] == TRIGGER_COMPLETE_QUEST:
            if quest_id is not None and int(trigger["quest_id"]) == int(quest_id):
                raise HTTPException(status_code=422, detail=MSG_TRIGGER_SELF)
            found = (await session.execute(text("SELECT id FROM quests WHERE id = :q"),
                                           {"q": int(trigger["quest_id"])})).first()
            if found is None:
                raise HTTPException(status_code=422, detail=MSG_TRIGGER_QUEST_NOT_FOUND)
    if after_ids:
        ids = sorted({int(i) for i in after_ids})
        if quest_id is not None and int(quest_id) in ids:
            raise HTTPException(status_code=422, detail=MSG_AFTER_SELF)
        placeholders, params = crud._in_params("al", ids)
        rows = {int(r[0]): r for r in (await session.execute(
            text(f"SELECT id, source_type, quest_type, hide_source_hint FROM quests WHERE id IN ({placeholders})"),
            params)).fetchall()}
        missing = [i for i in ids if i not in rows]
        if missing:
            raise HTTPException(status_code=422, detail=MSG_AFTER_NOT_FOUND.format(ids=", ".join(map(str, missing))))
        wrong = [i for i in ids if not _letter_quest_ok(rows[i][1], rows[i][2], rows[i][3])]
        if wrong:
            raise HTTPException(status_code=422, detail=MSG_AFTER_WRONG.format(ids=", ".join(map(str, wrong))))


async def after_lead_ids(session: AsyncSession, quest_ids: Iterable[int]) -> Dict[int, List[int]]:
    """{quest_id: [lead_quest_id, ...]} (ascending)."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = crud._in_params("aq", ids)
    out: Dict[int, List[int]] = {}
    for qid, lead in (await session.execute(
            text(f"SELECT quest_id, lead_quest_id FROM quest_after_leads WHERE quest_id IN ({placeholders}) "
                 f"ORDER BY lead_quest_id"), params)).fetchall():
        out.setdefault(int(qid), []).append(int(lead))
    return out


async def set_after_leads(session: AsyncSession, quest_id: int, ids: List[int]) -> None:
    """Replace the «после сдачи даёт зацепки» list (no commit)."""
    await session.execute(text("DELETE FROM quest_after_leads WHERE quest_id = :q"), {"q": int(quest_id)})
    for lead in sorted({int(i) for i in ids or []}):
        await session.execute(text("INSERT INTO quest_after_leads (quest_id, lead_quest_id) VALUES (:q, :l)"),
                              {"q": int(quest_id), "l": lead})


async def apply_lead_content(session: AsyncSession, quest, data: dict, *, validate: bool = True) -> None:
    """Validate + set the stage-3 fields present in `data` on an ORM quest (absent = unchanged; null / '' clears;
    `after_lead_quest_ids` null = unchanged, [] clears). The quest must have an id. No commit."""
    present = {k: data[k] for k in LEAD_FIELDS if k in data}
    letter = _clean_text(present["lead_letter"]) if "lead_letter" in present else getattr(quest, "lead_letter", None)
    trigger = trigger_for_storage(present["lead_letter_trigger"]) if "lead_letter_trigger" in present \
        else parse_trigger(getattr(quest, "lead_letter_trigger", None))
    after_ids = present.get("after_lead_quest_ids")
    if validate:
        letter_touched = "lead_letter" in present or "lead_letter_trigger" in present or any(
            k in data for k in ("source_type", "quest_type", "hide_source_hint"))
        await validate_lead_content(
            session, quest.id, source_type=getattr(quest, "source_type", None),
            quest_type=getattr(quest, "quest_type", None), hide_source_hint=getattr(quest, "hide_source_hint", False),
            lead_letter=letter, trigger=trigger, check_letter=letter_touched, after_ids=after_ids)
    if "lead_hint" in present:
        quest.lead_hint = _clean_text(present["lead_hint"])
    if "lead_letter" in present:
        quest.lead_letter = letter
    if "lead_letter_trigger" in present:
        quest.lead_letter_trigger = trigger
    if after_ids is not None:
        await set_after_leads(session, int(quest.id), after_ids)


async def bulk_apply(session: AsyncSession, items: List[dict]) -> dict:
    """`PUT /locations/admin/quests/lead-content`: the stage-3 fields of many quests in ONE transaction
    (all-or-nothing; the first invalid item answers 404 / 422 naming its quest). Commits."""
    import models  # local: models is heavy and only needed here
    from sqlalchemy.future import select
    ids = [int(i["quest_id"]) for i in items]
    quests = {int(q.id): q for q in (await session.execute(
        select(models.Quest).where(models.Quest.id.in_(ids)))).scalars().all()}
    for item in items:
        quest = quests.get(int(item["quest_id"]))
        if quest is None:
            raise HTTPException(status_code=404, detail=f"Задание #{int(item['quest_id'])} не найдено")
        try:
            await apply_lead_content(session, quest, item)
        except HTTPException as exc:
            raise HTTPException(status_code=exc.status_code, detail=f"Задание #{int(quest.id)}: {exc.detail}")
    await session.commit()
    return {"updated": len(items), "quest_ids": ids}


# ------------------------------------------------------------------------------------------------ sending
SQL_LETTER_CANDIDATES = f"""
    SELECT q.id, q.lead_letter_trigger FROM quests q
    LEFT JOIN quest_letters_sent s ON s.character_id = :c AND s.quest_id = q.id
    WHERE s.quest_id IS NULL AND q.lead_letter IS NOT NULL AND q.lead_letter_trigger IS NOT NULL
      AND q.source_type IN ('npc', 'board') AND {quest_leads.PREFILTER_SQL}
      AND NOT EXISTS (SELECT 1 FROM character_quests cq WHERE cq.character_id = :c AND cq.quest_id = q.id)
    ORDER BY q.id
"""


def trigger_fired(trigger: Optional[dict], *, level: int, regions: Iterable[int], completed: Iterable[int]) -> bool:
    """Pure: has this trigger fired for a character of `level`, standing in / arriving at `regions`, who completed
    `completed`?"""
    if not trigger:
        return False
    kind = trigger.get("kind")
    if kind == TRIGGER_REACH_LEVEL:
        return int(level or 0) >= int(trigger["level"])
    if kind == TRIGGER_ENTER_REGION:
        if int(trigger["region_id"]) not in {int(r) for r in regions}:
            return False
        need = trigger.get("level")  # FEAT-255: «в крае и с N уровня» (absent = any level, the old format)
        return need is None or int(level or 0) >= int(need)
    if kind == TRIGGER_COMPLETE_QUEST:
        return int(trigger["quest_id"]) in {int(q) for q in completed}
    return False


async def due_letters(session: AsyncSession, character_id: int, location_ids: Iterable[int] = ()) -> List[int]:
    """The quest ids whose letter is not sent to the character yet and whose trigger has fired (the character's
    current location counts as «in the region», plus `location_ids` = fresh arrivals). Read-only."""
    rows = (await session.execute(text(SQL_LETTER_CANDIDATES), {"c": int(character_id)})).fetchall()
    triggers = {int(r[0]): parse_trigger(r[1]) for r in rows}
    triggers = {q: t for q, t in triggers.items() if t}
    if not triggers:
        return []
    me = (await session.execute(text("SELECT level, current_location_id FROM characters WHERE id = :c"),
                                {"c": int(character_id)})).first()
    level = int(me[0] or 0) if me else 0
    regions = set()
    if any(t["kind"] == TRIGGER_ENTER_REGION for t in triggers.values()):
        places = {int(l) for l in location_ids if l is not None}
        if me and me[1] is not None:
            places.add(int(me[1]))
        for loc in sorted(places):
            region = await reputation_read.location_region(session, loc)
            if region:
                regions.add(int(region))
    completed = set()
    wanted = sorted({int(t["quest_id"]) for t in triggers.values() if t["kind"] == TRIGGER_COMPLETE_QUEST})
    if wanted:
        placeholders, params = crud._in_params("lc", wanted)
        completed = {int(r[0]) for r in (await session.execute(
            text(f"SELECT DISTINCT quest_id FROM character_quests WHERE character_id = :c "
                 f"AND status = 'completed' AND quest_id IN ({placeholders})"),
            {**params, "c": int(character_id)})).fetchall()}
    return [q for q, t in sorted(triggers.items())
            if trigger_fired(t, level=level, regions=regions, completed=completed)]


async def giver_places(session: AsyncSession, quests) -> Dict[int, Tuple[Optional[int], Optional[int], str]]:
    """{quest_id: (npc_id, location_id, seal)} — the giver NPC (its current location, its name as the seal) or the
    board (its location; the customer signature or the board's name as the seal)."""
    quests = list(quests)
    npcs = await quest_leads._characters(session, [q.npc_id for q in quests
                                                   if q.source_type == schemas.QUEST_SOURCE_NPC and q.npc_id])
    boards = await crud.board_rows(session, [q.board_id for q in quests
                                             if q.source_type == schemas.QUEST_SOURCE_BOARD and q.board_id])
    out = {}
    for q in quests:
        if q.source_type == schemas.QUEST_SOURCE_BOARD:
            board = boards.get(int(q.board_id)) if q.board_id else None
            seal = (getattr(q, "customer_text", None) or "").strip() or (board or {}).get("name") or ""
            out[int(q.id)] = (None, (board or {}).get("location_id"), seal)
        else:
            npc = npcs.get(int(q.npc_id)) if q.npc_id else None
            location = (npc or {}).get("location_id")
            out[int(q.id)] = (q.npc_id, int(location) if location is not None else None, (npc or {}).get("name") or "")
    return out


def _insert_ignore(session: AsyncSession) -> str:
    return "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"


async def send_due_letters(session: AsyncSession, character_id: int, location_ids: Iterable[int] = ()) -> List[dict]:
    """Send every due, eligible letter exactly once: claim -> `heard` / `letter` lead -> commit. Returns the
    notification dicts (the `quest_notify` shape) of the letters THIS call won. Player characters only."""
    owner = (await session.execute(text("SELECT user_id, is_npc FROM characters WHERE id = :c"),
                                   {"c": int(character_id)})).first()
    if owner is None or owner[0] is None or owner[1]:
        return []
    fired = await due_letters(session, character_id, location_ids)
    if not fired:
        return []
    # Eligibility first, the cap second: a fired letter the character can never take (sex / class / race, ...)
    # is never sent, so capping before the check would let such letters block every later one for good.
    eligible = []
    for start in range(0, len(fired), LETTER_EVAL_MAX):
        chunk = fired[start:start + LETTER_EVAL_MAX]
        quests = [q for q in await quest_leads.load_lead_quests(session, chunk)
                  if q.source_type in LETTER_SOURCE_TYPES and _clean_text(q.lead_letter)]
        verdicts = await quest_leads.eligible_quests(session, character_id, quests, include_early=True)
        eligible.extend(sorted((q for q in quests if int(q.id) in verdicts), key=lambda q: int(q.id)))
        if len(eligible) >= LETTER_EVAL_MAX:
            break
    eligible = eligible[:LETTER_EVAL_MAX]
    if not eligible:
        return []
    places = await giver_places(session, eligible)
    now = crud._utcnow()
    messages: List[dict] = []
    for q in eligible:
        npc_id, location_id, seal = places[int(q.id)]
        claim = await session.execute(text(
            f"{_insert_ignore(session)} INTO quest_letters_sent (character_id, quest_id, seal_name, sent_at) "
            f"VALUES (:c, :q, :s, :now)"), {"c": int(character_id), "q": int(q.id), "s": seal[:255] or None,
                                             "now": now})
        if claim.rowcount != 1:
            continue  # another check won this letter
        await quest_leads.upsert_leads(session, character_id, [{
            "quest_id": int(q.id), "npc_id": npc_id, "location_id": location_id,
            "source": quest_leads.SOURCE_LETTER, "knowledge": quest_leads.KNOWLEDGE_HEARD}])
        messages.append({"user_id": int(owner[0]), "message": MSG_LETTER_ARRIVED.format(seal=seal or lt.FALLBACK_SEAL),
                         "character_id": int(character_id), "quest_id": int(q.id), "kind": KIND_LETTER})
    await session.commit()
    return messages


async def _send_safely(session: AsyncSession, character_id: int, location_ids: Iterable[int] = ()) -> List[dict]:
    try:
        return await send_due_letters(session, character_id, location_ids)
    except Exception as exc:
        logger.warning("Письма-зазывалки персонажа %s не отправлены: %s", character_id, exc)
        try:
            await session.rollback()
        except Exception:
            pass
        return []


async def record_after_quest(session: AsyncSession, character_id: int, quest_id: int) -> int:
    """Source 4: the quest was completed — `knows` / `after_quest` leads of its listed quests that pass the lead
    predicate («рано» included; never / chain-only / held excluded). No commit. Returns rows written."""
    targets = (await after_lead_ids(session, [quest_id])).get(int(quest_id), [])
    if not targets:
        return 0
    quests = [q for q in await quest_leads.load_lead_quests(session, targets)
              if q.source_type in LETTER_SOURCE_TYPES]
    verdicts = await quest_leads.eligible_quests(session, character_id, quests, include_early=True)
    eligible = [q for q in quests if int(q.id) in verdicts]
    if not eligible:
        return 0
    places = await giver_places(session, eligible)
    return await quest_leads.upsert_leads(session, character_id, [{
        "quest_id": int(q.id), "npc_id": places[int(q.id)][0], "location_id": places[int(q.id)][1],
        "source": quest_leads.SOURCE_AFTER_QUEST, "knowledge": quest_leads.KNOWLEDGE_KNOWS,
        "source_quest_id": int(quest_id)} for q in eligible])


async def after_completion(session: AsyncSession, character_id: int, quest_id: int,
                           unlocked: bool = False) -> List[dict]:
    """After a turn-in (inside `quest_notify.notify_unlocks`): the after-quest hints (committed, the batched
    notebook notification), then the due letters (a `complete_quest` trigger). When this completion gave nothing
    new — no hint, no letter, no announced quest (`unlocked`) — the giver mentions one job nearby
    (`quest_leads.record_follow_up`). Errors are logged and swallowed."""
    nothing_new = not unlocked
    try:
        if await record_after_quest(session, character_id, quest_id):
            nothing_new = False
            await session.commit()
            quest_lead_notify.schedule([int(character_id)])
    except Exception as exc:
        logger.warning("Подсказки после задания %s (персонаж %s) не записаны: %s", quest_id, character_id, exc)
        nothing_new = False  # unknown what it would have given
        try:
            await session.rollback()
        except Exception:
            pass
    messages = await _send_safely(session, character_id)
    if nothing_new and not messages:
        await _follow_up_safely(session, character_id, quest_id)
    return messages


async def _follow_up_safely(session: AsyncSession, character_id: int, quest_id: int) -> None:
    try:
        if await quest_leads.record_follow_up(session, character_id, quest_id):
            await session.commit()
            quest_lead_notify.schedule([int(character_id)])
    except Exception as exc:
        logger.warning("Слух на прощание после задания %s (персонаж %s) не записан: %s", quest_id, character_id, exc)
        try:
            await session.rollback()
        except Exception:
            pass


async def on_arrivals(session: AsyncSession, arrivals) -> List[dict]:
    """After a `visit_location` batch: the due letters of every arriving character (enter_region [+ level] /
    reach_level)."""
    by_character: Dict[int, List[int]] = {}
    for character_id, location_id in arrivals or []:
        by_character.setdefault(int(character_id), []).append(int(location_id))
    messages: List[dict] = []
    for character_id, locations in sorted(by_character.items()):
        messages.extend(await _send_safely(session, character_id, locations))
    return messages


async def on_journal_open(session: AsyncSession, character_id: int) -> List[dict]:
    """The notebook was opened: the lazy check (reach_level, the current region [+ its level], completed quests)."""
    return await _send_safely(session, character_id)


# ------------------------------------------------------------------------------------------------ reading
async def letters_of(session: AsyncSession, character_id: int) -> List[dict]:
    """`GET /locations/quest-letters`: the character's letters, newest first — the seal, sealed / opened; never the
    text (it is read one by one, `letter_view`)."""
    rows = (await session.execute(text(
        "SELECT s.quest_id, s.seal_name, s.sent_at, s.opened_at FROM quest_letters_sent s "
        "WHERE s.character_id = :c ORDER BY s.sent_at DESC, s.quest_id DESC"), {"c": int(character_id)})).fetchall()
    return [{"quest_id": int(r[0]), "seal_name": r[1] or lt.FALLBACK_SEAL, "sent_at": crud._as_datetime(r[2]),
             "opened_at": crud._as_datetime(r[3]), "sealed": r[3] is None} for r in rows]


async def letter_view(session: AsyncSession, character_id: int, quest_id: int) -> dict:
    """`GET /locations/quest-leads/{quest_id}/letter`: one letter of the character. Sealed -> no text (it is opened
    only by a post with «Вскрыть письмо»). 404 «Письмо не найдено» for a letter the character has not got (the same
    answer for any foreign / unknown quest)."""
    row = (await session.execute(text(
        "SELECT s.seal_name, s.sent_at, s.opened_at, q.lead_letter, q.source_type, q.npc_id, q.board_id "
        "FROM quest_letters_sent s JOIN quests q ON q.id = s.quest_id "
        "WHERE s.character_id = :c AND s.quest_id = :q"), {"c": int(character_id), "q": int(quest_id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_LETTER_NOT_FOUND)
    sealed = row[2] is None
    avatar = None
    if row[4] == schemas.QUEST_SOURCE_NPC and row[5]:
        avatar = ((await quest_leads._characters(session, [row[5]])).get(int(row[5])) or {}).get("avatar")
    return {"quest_id": int(quest_id), "seal_name": row[0] or lt.FALLBACK_SEAL, "sender_avatar": avatar,
            "sent_at": crud._as_datetime(row[1]), "opened_at": crud._as_datetime(row[2]), "sealed": sealed,
            "text": None if sealed else (row[3] or "")}


# ------------------------------------------------------------------------------------------------ opening
async def check_sealed(session: AsyncSession, character_id: int, quest_id: Optional[int]) -> Optional[int]:
    """The «Вскрыть письмо» action of a new post, before anything is spent: the character's own letter, still sealed.
    None = no action. 400 «Запечатанное письмо не найдено» / 409 «Это письмо уже вскрыто»."""
    if quest_id is None:
        return None
    row = (await session.execute(text(
        "SELECT opened_at FROM quest_letters_sent WHERE character_id = :c AND quest_id = :q"),
        {"c": int(character_id), "q": int(quest_id)})).first()
    if row is None:
        raise HTTPException(status_code=400, detail=MSG_SEALED_NOT_FOUND)
    if row[0] is not None:
        raise HTTPException(status_code=409, detail=MSG_LETTER_ALREADY_OPENED)
    return int(quest_id)


async def open_in_post(session: AsyncSession, character_id: int, quest_id: int, post_id: int) -> None:
    """Inside the post's transaction (after its flush, before its commit): mark the letter opened by this post — a
    concurrent opening loses (409, the post is rolled back with it) — then upgrade the lead to `knows` / `letter`
    (in a SAVEPOINT: a failure there never fails the post). No commit."""
    now = crud._utcnow()
    result = await session.execute(text(
        "UPDATE quest_letters_sent SET opened_at = :now, opened_post_id = :p "
        "WHERE character_id = :c AND quest_id = :q AND opened_at IS NULL"),
        {"now": now, "p": int(post_id), "c": int(character_id), "q": int(quest_id)})
    if result.rowcount != 1:
        raise HTTPException(status_code=409, detail=MSG_LETTER_ALREADY_OPENED)
    try:
        async with session.begin_nested():
            quests = await quest_leads.load_lead_quests(session, [quest_id])
            if quests:
                npc_id, location_id, _seal = (await giver_places(session, quests))[int(quest_id)]
                await quest_leads.upsert_leads(session, character_id, [{
                    "quest_id": int(quest_id), "npc_id": npc_id, "location_id": location_id,
                    "source": quest_leads.SOURCE_LETTER, "knowledge": quest_leads.KNOWLEDGE_KNOWS}])
    except Exception as exc:
        logger.warning("Зацепка вскрытого письма %s (персонаж %s) не обновлена: %s", quest_id, character_id, exc)


def opener(character_id: int, quest_id: Optional[int]):
    """The `crud.create_post` hook of a post with «Вскрыть письмо» (None without the action)."""
    if quest_id is None:
        return None

    async def _open(session: AsyncSession, post_id: int) -> None:
        await open_in_post(session, character_id, quest_id, post_id)
    return _open


async def letter_marks_for_posts(session: AsyncSession, post_ids: Iterable[int]) -> Dict[int, List[dict]]:
    """{post_id: [{seal_name, text}]} — the plate «вскрыла письмо с печатью «…»» (gendered by the author's sex)."""
    ids = sorted({int(p) for p in post_ids if p})
    if not ids:
        return {}
    placeholders, params = crud._in_params("lm", ids)
    out: Dict[int, List[dict]] = {}
    for post_id, seal, sex in (await session.execute(text(
            f"SELECT s.opened_post_id, s.seal_name, c.sex FROM quest_letters_sent s "
            f"LEFT JOIN characters c ON c.id = s.character_id "
            f"WHERE s.opened_post_id IN ({placeholders}) ORDER BY s.quest_id"), params)).fetchall():
        out.setdefault(int(post_id), []).append({
            "seal_name": seal or lt.FALLBACK_SEAL, "text": lt.letter_opened_plate(seal, sex)})
    return out
