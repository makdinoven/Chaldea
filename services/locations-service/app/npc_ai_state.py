"""FEAT-246: state of the NPC AI-replies feature — settings singleton, monthly spend fuse, «is it on».

Shared by the capability builder (``ai_replies`` flag), the background pipeline (eligibility + spend accounting)
and the admin endpoints. Read-only helpers except ``add_spend`` (atomic upsert, MySQL).

The feature is ON when all of: the key of the selected model is set (FEAT-247: ``ANTHROPIC_API_KEY`` for
``claude-*``, ``OPENROUTER_API_KEY`` for ``vendor/model`` ids), ``npc_ai_settings.enabled`` and the fuse is not
tripped (this UTC month's spend < ``monthly_limit_usd``). Per-NPC toggle ``characters.npc_ai_enabled`` is on
top of that (checked by the callers).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import models
import npc_ai_prompts
from config import settings

SETTINGS_ID = 1
DEFAULT_ENABLED = True
DEFAULT_MONTHLY_LIMIT_USD = Decimal("25.00")
DEFAULT_MODEL = npc_ai_prompts.MODEL_HAIKU


@dataclass(frozen=True)
class AiSettings:
    enabled: bool
    monthly_limit_usd: Decimal
    model: str
    style_text: Optional[str] = None        # FEAT-247: NULL = default style rules
    reply_examples: Optional[str] = None    # FEAT-247: NULL = player-post fragments

    @property
    def style(self) -> str:
        """The effective STYLE system block."""
        return npc_ai_prompts.build_style(self.style_text, self.reply_examples)


@dataclass(frozen=True)
class AiStatus:
    api_key_configured: bool
    settings: AiSettings
    month: str
    spent_usd: Decimal
    calls: int

    @property
    def fuse_tripped(self) -> bool:
        return self.spent_usd >= self.settings.monthly_limit_usd

    @property
    def available(self) -> bool:
        """The feature may call the API right now (selected model's key set, switched on, fuse not tripped)."""
        return self.api_key_configured and self.settings.enabled and not self.fuse_tripped


def anthropic_key_configured() -> bool:
    return bool((settings.ANTHROPIC_API_KEY or "").strip())


def openrouter_key_configured() -> bool:
    return bool((settings.OPENROUTER_API_KEY or "").strip())


def api_key_configured(model: Optional[str] = None) -> bool:
    """FEAT-247: the key of ``model`` (OpenRouter for ``vendor/model`` ids, Anthropic otherwise).
    Without a model: is ANY key set (cheap «can the feature be on at all» check, no DB read)."""
    if model is None:
        return anthropic_key_configured() or openrouter_key_configured()
    if npc_ai_prompts.is_openrouter_model(model):
        return openrouter_key_configured()
    return anthropic_key_configured()


def current_month(now: Optional[datetime] = None) -> str:
    """UTC ``YYYY-MM`` — the key of ``npc_ai_spend``."""
    now = now or datetime.now(timezone.utc)
    return now.strftime("%Y-%m")


async def get_settings(session: AsyncSession) -> AiSettings:
    row = await session.get(models.NpcAiSettings, SETTINGS_ID)
    if row is None:
        return AiSettings(DEFAULT_ENABLED, DEFAULT_MONTHLY_LIMIT_USD, DEFAULT_MODEL)
    return AiSettings(
        enabled=bool(row.enabled),
        monthly_limit_usd=Decimal(str(row.monthly_limit_usd if row.monthly_limit_usd is not None
                                      else DEFAULT_MONTHLY_LIMIT_USD)),
        model=row.model or DEFAULT_MODEL,
        style_text=getattr(row, "style_text", None) or None,
        reply_examples=getattr(row, "reply_examples", None) or None,
    )


async def get_status(session: AsyncSession, now: Optional[datetime] = None) -> AiStatus:
    month = current_month(now)
    cfg = await get_settings(session)
    spend = await session.get(models.NpcAiSpend, month)
    spent = Decimal(str(spend.usd)) if spend is not None and spend.usd is not None else Decimal("0")
    calls = int(spend.calls or 0) if spend is not None else 0
    return AiStatus(api_key_configured(cfg.model), cfg, month, spent, calls)


async def feature_available(session: AsyncSession) -> bool:
    """Cheap «is the feature on» — no DB read at all when no key is set."""
    if not api_key_configured():
        return False
    return (await get_status(session)).available


async def add_spend(session: AsyncSession, cost_usd: Decimal, calls: int = 1,
                    now: Optional[datetime] = None) -> None:
    """Atomic ``usd += cost, calls += n`` for this UTC month (MySQL upsert; no read-modify-write).
    The caller commits."""
    await session.execute(
        text("INSERT INTO npc_ai_spend (month, usd, calls) VALUES (:m, :c, :n) "
             "ON DUPLICATE KEY UPDATE usd = usd + VALUES(usd), calls = calls + VALUES(calls)"),
        {"m": current_month(now), "c": str(cost_usd), "n": int(calls)},
    )
