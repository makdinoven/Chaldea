"""FEAT-246 §3.5: the background pipeline «житель отвечает сам».

``handle_post`` is scheduled LAST by both post-create paths (``create_new_post``, ``move_and_post``) for a post
with an ``npc_dialogue`` gate. It never raises and never touches the request session: every step opens its own
``async_session``; every failure ends as an ``npc_ai_replies`` row status + a log line.

Per (source post, NPC): claim row (UNIQUE → exactly one reply) → per-NPC lock + global semaphore →
eligibility (switch, fuse, NPC alive / here, post still there) → context (read-only) → model call (+≤1 retry on
validation) → NPC post via ``crud.create_post`` (count_as_written=False: no XP, no quest events, no gates, NPC
posts never trigger AI) → row done → bell + WS to the author → memory rewrite (second cheap call).
Every API call's cost goes to the row and the monthly counter right after the call, even if its text is then
rejected. Fuse = check-then-call (no reservation): overshoot ≤ in-flight calls × ~$0.001.

FEAT-247: ``_create`` dispatches by model id — ``claude-*`` → Anthropic SDK, ``vendor/model`` → OpenRouter
(OpenAI-compatible chat completions over httpx, own key, providers that train on data excluded, exact cost from
``usage.cost``). Both are normalised to the SDK shape the pipeline reads (``content`` / ``stop_reason`` / ``usage``).

Tests: monkeypatch ``npc_ai.get_client`` (fake with ``messages.create`` AsyncMock), ``npc_ai.get_openrouter_client``
(fake with ``post`` AsyncMock returning ``httpx.Response``) and ``npc_ai.async_session``.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Dict, List, Optional

from types import SimpleNamespace

import httpx
from sqlalchemy import bindparam, text
from sqlalchemy.exc import IntegrityError

import crud
import models
import npc_ai_context
import npc_ai_prompts as prompts
import npc_ai_state
import npc_capabilities
import npc_offers
import quest_choices
import quest_lead_notify
import quest_leads
from config import settings
from database import async_session
from npc_purposes import NPC_PURPOSES, PURPOSE_CHAT, PURPOSE_QUESTS
from rabbitmq_publisher import publish_notification
from schemas import PostCreate

logger = logging.getLogger(__name__)

NPC_AI_TIMEOUT_S = 30
NPC_AI_CALL_DEADLINE_S = 60
NPC_AI_MAX_RETRIES = 1                 # SDK-level retries (network / 5xx / 429)
NPC_AI_MAX_TOKENS = 1500
NPC_AI_MEMORY_MAX_TOKENS = 600
NPC_AI_MAX_CONCURRENCY = 3
NPC_AI_EFFORT = "low"
REASON_MAX = 255
STALE_PENDING_AFTER = timedelta(minutes=10)   # a reply takes ≤ ~2 min; older pending = lost to a restart
REASON_STALE = "stale"
MSG_TALK_UNANSWERED = "{npc} готов рассказать о деле {titles} — откройте разговор"   # FEAT-257

STATUS_PENDING, STATUS_DONE, STATUS_FAILED, STATUS_SKIPPED = "pending", "done", "failed", "skipped"

# FEAT-247: OpenRouter (DeepSeek). Reasoning tokens count against max_tokens → the cap gets a headroom on top.
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_REASONING_HEADROOM = 1500     # reply 1500 → 3000, memory 600 → 2100
OPENROUTER_FINISH = {"stop": "end_turn", "length": "max_tokens", "content_filter": "refusal"}

_client = None
_openrouter_client = None
_npc_locks: Dict[int, asyncio.Lock] = {}
_semaphore: Optional[asyncio.Semaphore] = None


def get_client():
    """Lazily created ``AsyncAnthropic`` (one per process). Tests monkeypatch this function."""
    global _client
    if _client is None:
        import anthropic  # imported lazily: the service must start even if the package is missing
        _client = anthropic.AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=float(NPC_AI_TIMEOUT_S),
                                           max_retries=NPC_AI_MAX_RETRIES)
    return _client


def get_openrouter_client() -> httpx.AsyncClient:
    """Lazily created ``httpx.AsyncClient`` for OpenRouter (one per process). Tests monkeypatch this function."""
    global _openrouter_client
    if _openrouter_client is None:
        _openrouter_client = httpx.AsyncClient(timeout=float(NPC_AI_CALL_DEADLINE_S))
    return _openrouter_client


def _npc_lock(npc_id: int) -> asyncio.Lock:
    lock = _npc_locks.get(npc_id)
    if lock is None:
        lock = _npc_locks[npc_id] = asyncio.Lock()
    return lock


def _global_semaphore() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(NPC_AI_MAX_CONCURRENCY)
    return _semaphore


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class _Fail(Exception):
    """Ends one reply with status failed / skipped and a reason (never leaves this module)."""

    def __init__(self, reason: str, status: str = STATUS_FAILED):
        super().__init__(reason)
        self.reason = reason[:REASON_MAX]
        self.status = status


# --------------------------------------------------------------------------------------------------- DB steps

SQL_AI_TARGETS = text(
    "SELECT id FROM characters WHERE id IN :ids AND is_npc = 1 AND npc_ai_enabled = 1"
).bindparams(bindparam("ids", expanding=True))


async def _ai_targets(npc_ids: List[int]) -> List[int]:
    async with async_session() as s:
        enabled = {int(r[0]) for r in (await s.execute(SQL_AI_TARGETS, {"ids": list(npc_ids)})).fetchall()}
    return [n for n in npc_ids if n in enabled]


async def _claim(*, post_id: int, npc_id: int, character_id: int, user_id: Optional[int], location_id: int,
                 purpose: str) -> Optional[int]:
    """Insert the pending row; None when another run already owns (post, NPC)."""
    async with async_session() as s:
        row = models.NpcAiReply(source_post_id=post_id, npc_id=npc_id, character_id=character_id, user_id=user_id,
                                location_id=location_id, purpose=purpose, status=STATUS_PENDING)
        s.add(row)
        try:
            await s.commit()
        except IntegrityError:
            await s.rollback()
            return None
        return int(row.id)


SQL_EXPIRE_STALE = text(
    "UPDATE npc_ai_replies SET status = :failed, reason = :reason, finished_at = :now "
    "WHERE status = :pending AND created_at < :cutoff"
)


async def expire_stale_pending(session) -> int:
    """Mark rows left ``pending`` by a restart mid-reply as failed/stale (lazy, from the admin log). The UNIQUE
    claim still blocks a second reply to that post. Uses the caller's session and commits."""
    now = _now()
    result = await session.execute(SQL_EXPIRE_STALE, {"failed": STATUS_FAILED, "reason": REASON_STALE, "now": now,
                                                      "pending": STATUS_PENDING,
                                                      "cutoff": now - STALE_PENDING_AFTER})
    await session.commit()
    return int(result.rowcount or 0)


async def _finish(row_id: int, status: str, reason: Optional[str] = None, **fields) -> None:
    async with async_session() as s:
        row = await s.get(models.NpcAiReply, row_id)
        if row is None:
            return
        row.status = status
        row.reason = (reason or None) and reason[:REASON_MAX]
        for key, value in fields.items():
            setattr(row, key, value)
        row.finished_at = _now()
        await s.commit()


async def _account(row_id: int, model: str, usage) -> Decimal:
    """Add one API call's tokens/cost to the row and to this month's counter (one commit)."""
    tin = int(getattr(usage, "input_tokens", 0) or 0)
    tout = int(getattr(usage, "output_tokens", 0) or 0)
    tread = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    twrite = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    reported = getattr(usage, "cost_usd", None)   # FEAT-247: OpenRouter reports the exact cost
    cost = reported if isinstance(reported, Decimal) else prompts.call_cost(model, tin, tout, tread, twrite)
    async with async_session() as s:
        await s.execute(text(
            "UPDATE npc_ai_replies SET input_tokens = input_tokens + :i, output_tokens = output_tokens + :o, "
            "cache_read_tokens = cache_read_tokens + :r, cache_write_tokens = cache_write_tokens + :w, "
            "cost_usd = cost_usd + :c, model = :m WHERE id = :id"),
            {"i": tin, "o": tout, "r": tread, "w": twrite, "c": str(cost), "m": model[:40], "id": row_id})
        await npc_ai_state.add_spend(s, cost)
        await s.commit()
    return cost


async def _upsert_memory(character_id: int, npc_id: int, note: str) -> None:
    async with async_session() as s:
        await s.execute(text(
            "INSERT INTO npc_ai_memories (character_id, npc_id, note, updated_by_user_id) "
            "VALUES (:c, :n, :note, NULL) "
            "ON DUPLICATE KEY UPDATE note = VALUES(note), updated_by_user_id = NULL, updated_at = NOW()"),
            {"c": character_id, "n": npc_id, "note": note})
        await s.commit()


# --------------------------------------------------------------------------------------------------- model calls

def _response_text(resp) -> str:
    return "\n".join(getattr(b, "text", "") for b in (resp.content or []) if getattr(b, "type", "") == "text").strip()


async def _create(model: str, max_tokens: int, system, messages):
    """One model call (FEAT-247 dispatch): ``vendor/model`` → OpenRouter, otherwise the Anthropic SDK."""
    if prompts.is_openrouter_model(model):
        call = _openrouter_create(model, max_tokens, system, messages)
    else:
        call = get_client().messages.create(model=model, max_tokens=max_tokens,
                                            output_config={"effort": NPC_AI_EFFORT}, system=system,
                                            messages=messages)
    return await asyncio.wait_for(call, timeout=NPC_AI_CALL_DEADLINE_S)


def openrouter_body(model: str, max_tokens: int, system, messages) -> dict:
    """Chat-completions request: one system message (the system blocks joined) + the conversation as is.
    Nothing but the prompt itself — no user / character identifiers."""
    system_text = "\n\n".join(b["text"] for b in system if b.get("text"))
    return {
        "model": model,
        "messages": [{"role": "system", "content": system_text}]
                    + [{"role": m["role"], "content": m["content"]} for m in messages],
        "max_tokens": int(max_tokens) + OPENROUTER_REASONING_HEADROOM,
        "reasoning": {"effort": NPC_AI_EFFORT, "exclude": True},
        "usage": {"include": True},
        "provider": {"data_collection": "deny"},
    }


def _reported_cost(value) -> Optional[Decimal]:
    """OpenRouter ``usage.cost`` (USD) or None (missing / garbage → ``_account`` falls back to the price table)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return prompts.quantize_cost(value)
    except (ValueError, ArithmeticError):
        return None


async def _openrouter_create(model: str, max_tokens: int, system, messages):
    """POST to OpenRouter and normalise to the Anthropic SDK shape. Errors → ``_Fail`` with a short reason
    (never the key, never the response body: it may echo player text)."""
    headers = {"Authorization": f"Bearer {settings.OPENROUTER_API_KEY}", "Content-Type": "application/json"}
    try:
        response = await get_openrouter_client().post(OPENROUTER_URL, headers=headers,
                                                      json=openrouter_body(model, max_tokens, system, messages))
    except httpx.TimeoutException:
        raise _Fail("timeout")
    except httpx.HTTPError as exc:
        raise _Fail(f"openrouter: {type(exc).__name__}")
    if response.status_code >= 400:
        raise _Fail(f"openrouter: http {response.status_code}")
    try:
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("not an object")
        if data.get("error"):
            raise _Fail(f"openrouter: error {str((data['error'] or {}).get('code', ''))[:20]}".rstrip())
        choice = data["choices"][0]
        text_ = (choice.get("message") or {}).get("content") or ""
        finish = choice.get("finish_reason")
        if finish == "error":
            raise _Fail("openrouter: error")
        usage = data.get("usage") or {}
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=str(text_))],
            stop_reason=OPENROUTER_FINISH.get(finish, finish or "end_turn"),
            usage=SimpleNamespace(input_tokens=int(usage.get("prompt_tokens") or 0),
                                  output_tokens=int(usage.get("completion_tokens") or 0),
                                  cache_read_input_tokens=0, cache_creation_input_tokens=0,
                                  cost_usd=_reported_cost(usage.get("cost"))))
    except _Fail:
        raise
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, ArithmeticError):
        raise _Fail("openrouter: bad response")


def build_system(static_text: str, style: Optional[str] = None) -> list:
    """RULES + STYLE (cache breakpoint, identical for all NPCs) + the NPC's static context (cache breakpoint).
    FEAT-247: ``style`` = the effective style from the admin settings (default: ``prompts.STYLE``)."""
    return [
        {"type": "text", "text": prompts.RULES},
        {"type": "text", "text": style or prompts.STYLE, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": static_text, "cache_control": {"type": "ephemeral"}},
    ]


async def generate_reply(row_id: int, model: str, ctx: npc_ai_context.NpcAiContext, style: Optional[str] = None):
    """(text without the tags, quest number or None, retried problem or None, rumour quest id or None, untagged).
    Raises ``_Fail``. FEAT-249 stage 2: ``[зацепка N]`` is stripped like ``[задание N]``; N is NOT validated
    here (the caller maps it through ``ctx.rumour_for``).
    FEAT-257: with quests to offer the last line must name the offered one (0 = none). The one retry covers all
    problems together; if only that line stays wrong, the good text is published anyway with ``untagged`` = True
    (which quest it means is unknown, so the player gets the full list)."""
    system = build_system(ctx.static_text, style)
    messages = [{"role": "user", "content": ctx.user_text}]
    retried = None
    kept = None  # (text, rumour) of a reply that is fine except for its quest line
    titles = {q.number: q.title for q in ctx.offerable}
    for attempt in range(2):
        try:
            resp = await _create(model, NPC_AI_MAX_TOKENS, system, messages)
        except Exception:
            if kept is None:
                raise
            logger.warning("npc_ai: row %s — the retry failed, the first text is published", row_id)
            return kept[0], None, retried, kept[1], True
        await _account(row_id, model, resp.usage)
        if resp.stop_reason in ("refusal", "max_tokens"):
            if kept is not None:
                return kept[0], None, retried, kept[1], True
            raise _Fail(resp.stop_reason)
        raw = _response_text(resp)
        body, number, rumour = prompts.split_tags(raw)
        body = prompts.strip_markup(prompts.strip_stray_quest_tags(body))
        text_problem = prompts.validate(body, ctx.character_sex)
        tag_problem = prompts.offer_tag_problem(number, titles, body, ctx.purpose == PURPOSE_QUESTS)
        if not text_problem and not tag_problem:
            return body, number, retried, rumour, False
        if not text_problem and kept is None:
            kept = (body, rumour)
        problem = "; ".join(p for p in (text_problem, tag_problem) if p)
        if attempt == 1:
            if kept is not None:
                return kept[0], None, retried, kept[1], True
            raise _Fail(f"validation: {problem}")
        retried = problem[:120]
        messages = messages + [{"role": "assistant", "content": raw},
                               {"role": "user", "content": prompts.RETRY_INSTRUCTION.format(problem=problem)}]
    raise _Fail("validation")  # unreachable


async def rewrite_memory(row_id: int, model: str, ctx: npc_ai_context.NpcAiContext, old_note: Optional[str],
                         source_text: str, reply_text: str) -> Optional[str]:
    """The new note (validated) or None (keep the old one). Never raises."""
    try:
        user = (f"Житель: {prompts.neutralize(ctx.npc_name)}. Скиталец: «{prompts.neutralize(ctx.character_name)}».\n\n"
                f"<старая_заметка>\n{prompts.neutralize(old_note or 'пусто')}\n</старая_заметка>\n\n"
                f"<пост_скитальца>\n{prompts.neutralize(source_text)}\n</пост_скитальца>\n\n"
                f"<ответ_жителя>\n{prompts.neutralize(reply_text)}\n</ответ_жителя>\n\n"
                + (f"{ctx.affairs_block}\n\n" if ctx.affairs_block else "")
                + (f"{ctx.handover_block}\n\n" if ctx.handover_block else "") +
                "Напиши новую заметку целиком.")
        resp = await _create(model, NPC_AI_MEMORY_MAX_TOKENS, [{"type": "text", "text": prompts.MEMORY_RULES}],
                             [{"role": "user", "content": user}])
        await _account(row_id, model, resp.usage)
        if resp.stop_reason != "end_turn":
            logger.info("npc_ai memory: row %s stop_reason %s — old note kept", row_id, resp.stop_reason)
            return None
        note = _response_text(resp)
        problem = prompts.validate_memory(note)
        if problem:
            logger.info("npc_ai memory: row %s rejected (%s) — old note kept", row_id, problem)
            return None
        return note
    except Exception as exc:
        logger.warning("npc_ai memory: row %s failed (%s) — old note kept", row_id, type(exc).__name__)
        return None


# --------------------------------------------------------------------------------------------------- one reply

async def _reply_one(*, post_id: int, npc_id: int, character_id: int, user_id: Optional[int], location_id: int,
                     purpose: str, authorization: Optional[str], decision=None,
                     talked: Optional[list] = None, came_for: Optional[list] = None,
                     handed: Optional[list] = None) -> bool:
    """One NPC's reply. True = its post is published (or another run owns this reply); False = there is none, and the
    caller falls back (FEAT-257: the ready line of a decision, the «откройте разговор» notice of a counted talk)."""
    purpose = purpose if purpose in NPC_PURPOSES else PURPOSE_CHAT
    row_id = await _claim(post_id=post_id, npc_id=npc_id, character_id=character_id, user_id=user_id,
                          location_id=location_id, purpose=purpose)
    if row_id is None:
        return True
    outcome: dict = {}
    try:
        async with _npc_lock(npc_id), _global_semaphore():
            await _reply_locked(row_id=row_id, post_id=post_id, npc_id=npc_id, character_id=character_id,
                                user_id=user_id, location_id=location_id, purpose=purpose,
                                authorization=authorization, decision=decision, talked=talked, came_for=came_for,
                                handed=handed, outcome=outcome)
    except _Fail as fail:
        logger.info("npc_ai: post %s npc %s → %s (%s)", post_id, npc_id, fail.status, fail.reason)
        await _safe_finish(row_id, fail.status, fail.reason)
    except asyncio.TimeoutError:
        logger.warning("npc_ai: post %s npc %s → timeout", post_id, npc_id)
        await _safe_finish(row_id, STATUS_FAILED, "timeout")
    except Exception as exc:  # API errors, DB errors — never propagate
        logger.exception("npc_ai: post %s npc %s failed", post_id, npc_id)
        await _safe_finish(row_id, STATUS_FAILED, f"error: {type(exc).__name__}")
    return bool(outcome.get("published"))


async def _safe_finish(row_id: int, status: str, reason: str) -> None:
    try:
        await _finish(row_id, status, reason)
    except Exception:
        logger.exception("npc_ai: could not mark row %s %s", row_id, status)


async def _reply_locked(*, row_id: int, post_id: int, npc_id: int, character_id: int, user_id: Optional[int],
                        location_id: int, purpose: str, authorization: Optional[str], decision=None,
                        talked: Optional[list] = None, came_for: Optional[list] = None,
                        handed: Optional[list] = None, outcome: Optional[dict] = None) -> None:
    async with async_session() as s:
        status = await npc_ai_state.get_status(s)
        if not status.api_key_configured:
            raise _Fail("no_key", STATUS_SKIPPED)
        if not status.settings.enabled:
            raise _Fail("disabled", STATUS_SKIPPED)
        if status.fuse_tripped:
            raise _Fail("fuse", STATUS_SKIPPED)
        npc = await npc_ai_context.load_npc(s, npc_id)
        if npc is None or not npc.get("npc_ai_enabled"):
            raise _Fail("npc_off", STATUS_SKIPPED)
        if npc_ai_context.npc_unavailable(npc):
            raise _Fail("npc_unavailable", STATUS_SKIPPED)
        if int(npc.get("current_location_id") or 0) != int(location_id):
            raise _Fail("npc_elsewhere", STATUS_SKIPPED)
        source = await npc_ai_context.load_post(s, post_id)
        if source is None:
            raise _Fail("post_gone", STATUS_SKIPPED)
        if decision is not None:  # FEAT-257: re-read — the gift may be given, the sweep may have answered already
            decision = await quest_choices.load_row(s, post_id)
            if decision is None or decision.reaction_state != quest_choices.REACTION_PENDING:
                raise _Fail("reaction_taken", STATUS_SKIPPED)
        caps = await npc_capabilities.build(s, npc_id, character_id, authorization)
        if purpose not in caps.purposes:  # stale UI / crafted request → just a talk
            purpose = PURPOSE_CHAT
        ctx = await npc_ai_context.build(s, npc=npc, character_id=character_id, location_id=location_id,
                                         source_post=source, purpose=purpose, decision=decision, talked=talked,
                                         came_for=came_for, handed=handed)
        model = status.settings.model
        style = status.settings.style
        old_note = (await s.execute(npc_ai_context.SQL_MEMORY, {"cid": character_id, "npc": npc_id})).scalar()

    body, number, retried, rumour_id, untagged = await generate_reply(row_id, model, ctx, style)
    offered = None if ctx.refused else ctx.quest_id_for(number)
    rumour = None if ctx.refused else ctx.rumour_for(rumour_id)  # an id outside this reply's list is ignored
    actions = [] if ctx.refused else caps.actions(purpose, offered=offered is not None)

    async with async_session() as s:
        if await npc_ai_context.load_post(s, post_id) is None:  # deleted while we were thinking
            raise _Fail("post_gone", STATUS_SKIPPED)
        try:
            reply = await crud.create_post(
                s, PostCreate(character_id=npc_id, location_id=location_id, content=prompts.reply_to_html(body),
                              post_type="regular"),
                count_as_written=False,
                # FEAT-257: one public reaction per decision — a reply later than the ready line is dropped
                before_commit=quest_choices.reaction_claim(post_id, quest_choices.REACTION_AI)
                if decision is not None else None)
        except quest_choices.ReactionTaken:
            raise _Fail("reaction_taken", STATUS_SKIPPED)
        reply_post_id = int(reply.id)
    if outcome is not None:
        outcome["published"] = True
    await _finish(row_id, STATUS_DONE, npc_offers.REASON_OFFER_UNTAGGED if untagged else None, reply_post_id=reply_post_id, offered_quest_id=offered,
                  actions=actions, purpose=purpose, retried=retried)
    logger.info("npc_ai: post %s npc %s → done, reply %s, quest %s, rumour %s, retried=%s", post_id, npc_id,
                reply_post_id, offered, rumour.quest_id if rumour else None, bool(retried))
    if rumour is not None:
        await _record_rumour_lead(character_id, rumour, npc_id, row_id)

    if user_id:
        try:
            await publish_notification(
                int(user_id), f"{ctx.npc_name} отвечает вам в «{ctx.location_name}»", category="world",
                ws_type="npc_ai_reply",
                ws_data={"location_id": location_id, "post_id": reply_post_id, "npc_id": npc_id})
        except Exception as exc:
            logger.warning("npc_ai: notify failed for row %s (%s)", row_id, type(exc).__name__)

    source_text = prompts.post_plain_text(source.get("content"))
    note = await rewrite_memory(row_id, model, ctx, old_note, prompts.clip(source_text, 4000), body)
    if note:
        try:
            await _upsert_memory(character_id, npc_id, note)
        except Exception:
            logger.exception("npc_ai: memory upsert failed for row %s", row_id)


async def _record_rumour_lead(character_id: int, rumour, npc_id: int, row_id: int) -> None:
    """FEAT-249 stage 2: the NPC retold a rumour → a `heard` lead + the batched «Зацепки» notification. Own
    session, best-effort (the reply is already published)."""
    try:
        async with async_session() as s:
            written = await quest_leads.record_rumour(s, character_id, rumour, npc_id)
            await s.commit()
        if written:
            quest_lead_notify.schedule([character_id])
    except Exception as exc:
        logger.warning("npc_ai: rumour lead failed for row %s (%s)", row_id, type(exc).__name__)


# --------------------------------------------------------------------------------------------------- entry point

async def handle_post(*, post_id: int, character_id: int, user_id: Optional[int], location_id: int,
                      npc_ids: List[int], purposes: Optional[Dict[int, str]] = None,
                      authorization: Optional[str] = None, choice_post_id: Optional[int] = None,
                      talked: Optional[list] = None, came_for: Optional[list] = None,
                      handed: Optional[list] = None) -> None:
    """Background task (added LAST after a post with an ``npc_dialogue`` gate or a decision). Never raises.

    FEAT-257: ``choice_post_id`` = this post made a decision (its NPC is among ``npc_ids``): that NPC reacts exactly
    once — by an AI reply, else (no AI, no key, any failure) by the ready line of the chosen branch. ``talked`` = the
    counted `talk_to` objectives: if an NPC that answers by AI stays silent, the author is told to open the window.
    ``came_for`` = the quest chips of the post (`quest_choices.chips_for_post`): what the traveller came to him for.
    ``handed`` = FEAT-259: the hand-overs of the post (`quest_handover.HandOver`); each NPC sees only its own."""
    if not npc_ids:
        return
    try:
        decision = None
        if choice_post_id is not None:
            async with async_session() as s:
                decision = await quest_choices.load_row(s, choice_post_id)
        # feature off: no reply rows at all
        enabled = set(await _ai_targets(npc_ids)) if npc_ai_state.api_key_configured() else set()
        purposes = purposes or {}
    except Exception:
        logger.exception("npc_ai: handle_post %s failed", post_id)
        return  # the sweep gives the ready line of a decision
    for npc_id in npc_ids:  # sequential, in target order
        try:
            own_decision = decision if decision is not None and decision.npc_id == int(npc_id) else None
            own_talks = [t for t in talked or [] if int(t.npc_id) == int(npc_id)]
            published = False
            if npc_id in enabled:
                published = await _reply_one(
                    post_id=post_id, npc_id=npc_id, character_id=character_id, user_id=user_id,
                    location_id=location_id, purpose=purposes.get(npc_id) or PURPOSE_CHAT,
                    authorization=authorization, decision=own_decision, talked=own_talks,
                    came_for=[t for t in came_for or [] if int(t.npc_id) == int(npc_id)],
                    handed=[h for h in handed or [] if int(h.npc_id) == int(npc_id)])
            if published:
                continue
            if own_decision is not None:
                await quest_choices.ready_reaction(int(choice_post_id))
            if own_talks and npc_id in enabled:
                await _notify_talk_unanswered(user_id, own_talks)
        except Exception:
            logger.exception("npc_ai: handle_post %s npc %s failed", post_id, npc_id)


async def _notify_talk_unanswered(user_id: Optional[int], talks: list) -> None:
    """FEAT-257: the conversation counted, but the NPC could not answer — its text is in the dialogue window. Silent
    when the whole feature is off: the page has opened the window itself then (`talk_progress.ai_replies` false)."""
    if not user_id:
        return
    async with async_session() as s:
        if not await npc_ai_state.feature_available(s):
            return
    titles = ", ".join(f"«{t}»" for t in dict.fromkeys(t.quest_title for t in talks))
    try:
        await publish_notification(int(user_id), MSG_TALK_UNANSWERED.format(npc=talks[0].npc_name, titles=titles),
                                   category="world")
    except Exception as exc:
        logger.warning("npc_ai: talk notice failed (%s)", type(exc).__name__)
