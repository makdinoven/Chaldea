"""FEAT-246 §3.3: the vocabulary of «цель обращения» — why a character addresses an NPC with the
``npc_dialogue`` gate. Pure constants (no imports), so ``schemas`` can validate against them without a cycle.

Order = display order (``chat`` first). Russian labels are the ones the UI shows (gate select, buttons under an
AI reply, admin log). ``ROLE_PURPOSES`` maps an ``characters.npc_role`` value to the purpose it unlocks — copied
from the role buttons of ``NpcProfileModal.tsx``.
"""

PURPOSE_CHAT = "chat"
PURPOSE_QUESTS = "quests"
PURPOSE_TRADE = "trade"
PURPOSE_QUARTERMASTER = "quartermaster"

# key -> label, in display order
NPC_PURPOSES = {
    PURPOSE_CHAT: "Просто поговорить",
    PURPOSE_QUESTS: "Запрос на задания",
    PURPOSE_TRADE: "Торговля",
    "auction": "Аукцион",
    "bank": "Банк",
    "mint": "Монетный двор",
    "fence": "Скупщик",
    "guild": "Гильдия",
    "caravan": "Караван",
    "captain": "Морской путь",
    "customs": "Таможня",
    "shipyard": "Верфь",
    "teleport": "Телепорт",
    PURPOSE_QUARTERMASTER: "Интендант",
}

# npc_role -> purpose key (role-only capabilities)
ROLE_PURPOSES = {
    "auctioneer": "auction",
    "banker": "bank",
    "minter": "mint",
    "fence": "fence",
    "guild": "guild",
    "caravaneer": "caravan",
    "captain": "captain",
    "customs": "customs",
    "port_owner": "shipyard",
    "teleport_master": "teleport",
}

PURPOSE_MAX_LEN = 20  # post_npc_purposes.purpose / npc_ai_replies.purpose VARCHAR(20)


def purpose_label(key: str) -> str:
    return NPC_PURPOSES.get(key, key)
