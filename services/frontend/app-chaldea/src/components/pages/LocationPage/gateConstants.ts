/**
 * Shared post/gate constants for the location editor surfaces (FEAT-159, T5a).
 *
 * Extracted verbatim from `PostCreateForm.tsx` — **no behaviour change**. The
 * reason for the move is that `PostEditModal.tsx` has to show the very same
 * character counter, and the counter is the player's only preview of a rule the
 * server enforces (`crud.required_symbols_for_gates`,
 * `services/locations-service/app/crud.py`). Two copies of the cost table would
 * drift, and a drifted counter promises gates the server then refuses.
 *
 * Keep this file free of React and of component-specific state: it is pure data
 * plus one pure function.
 */

/** Minimum plain length of any post — mirrors `crud.MIN_POST_LENGTH`. */
export const MIN_POST_LENGTH = 300;

/**
 * Cost of a gate target whose `action_type` is not in `GATE_COST`.
 *
 * Mirrors the server's `GATE_SYMBOL_COST.get(action_type, 500)`
 * (`crud.required_symbols_for_gates`). It must NOT be 0: a post may carry a
 * gate type this table does not list (`pvp` is created by other paths, and
 * `GATED_POST_TYPES` may grow), and pricing it at 0 would let the counter say
 * «можно сохранять» on a text the server then refuses.
 */
export const DEFAULT_GATE_COST = 500;

/** FEAT-145 v2: symbol cost per gate target. Mirrors `crud.GATE_SYMBOL_COST`. */
export const GATE_COST: Record<string, number> = {
  combat: 200,
  /** FEAT-237 stage 3: attacking a player is the heaviest action. */
  pvp: 1000,
  npc_dialogue: 500,
  gathering: 500,
  dungeon: 500,
  /** FEAT-211: a raid on a physical caravan — heavy action, priced like PvP. */
  caravan: 500,
  /** FEAT-222: «Изучить доску» — targetless, one post opens every board of the location. */
  board: 500,
  /** FEAT-237 stage 3: interactions with players / NPCs (owner values). */
  trade: 400,
  duel: 500,
  party_invite: 400,
  npc_attack: 1000,
};

export const GATE_LABEL: Record<string, string> = {
  combat: 'Нападение на мобов',
  pvp: 'Нападение на игрока',
  npc_dialogue: 'Диалог с НПС',
  gathering: 'Сбор ресурсов',
  dungeon: 'Вход в подземелье',
  caravan: 'Налёт на караван',
  board: 'Изучить доску',
  trade: 'Обмен',
  duel: 'Вызов на бой',
  party_invite: 'Пригласить в отряд',
  npc_attack: 'Нападение на НПС',
};

/** FEAT-152: per-action visual accents for the gate grid (mock language). */
export const GATE_STYLE: Record<string, { icon: string; activeCls: string }> = {
  combat: { icon: '⚔', activeCls: 'border-stat-hp/40 bg-stat-hp/10 text-stat-hp' },
  npc_dialogue: { icon: '💬', activeCls: 'border-site-blue/40 bg-site-blue/10 text-site-blue' },
  gathering: { icon: '⛏', activeCls: 'border-stat-energy/40 bg-stat-energy/10 text-stat-energy' },
  dungeon: { icon: '🏰', activeCls: 'border-rarity-epic/40 bg-rarity-epic/10 text-rarity-epic' },
  pvp: { icon: '⚔', activeCls: 'border-gold/20 bg-gold/10 text-gold/90' },
  caravan: { icon: '🐫', activeCls: 'border-site-red/40 bg-site-red/10 text-site-red' },
  board: { icon: '📜', activeCls: 'border-gold/40 bg-gold/10 text-gold' },
  // FEAT-237 stage 3
  trade: { icon: '🤝', activeCls: 'border-stat-energy/40 bg-stat-energy/10 text-stat-energy' },
  duel: { icon: '🤺', activeCls: 'border-gold/40 bg-gold/10 text-gold' },
  party_invite: { icon: '🛡', activeCls: 'border-site-blue/40 bg-site-blue/10 text-site-blue' },
  npc_attack: { icon: '🗡', activeCls: 'border-site-red/40 bg-site-red/10 text-site-red' },
};

/** Style for a gate type this table does not know — never a missing lookup. */
export const FALLBACK_GATE_STYLE = {
  icon: '•',
  activeCls: 'border-gold/20 bg-gold/10 text-gold/90',
};

/**
 * FEAT-237 (stage 2): a gate type with more targets than this gets a search
 * field inside its accordion row of the post actions picker.
 */
export const GATE_SEARCH_THRESHOLD = 8;

export const GATE_ORDER = [
  'combat', 'npc_dialogue', 'gathering', 'dungeon', 'caravan', 'board',
  // FEAT-237 stage 3: player / NPC interactions (`pvp` gets targets only on a non-safe location)
  'npc_attack', 'pvp', 'trade', 'duel', 'party_invite',
] as const;

/** FEAT-237 stage 3: gate types whose targets are the OTHER players standing on the location. */
export const PLAYER_GATE_TYPES = ['pvp', 'trade', 'duel', 'party_invite'] as const;

/**
 * FEAT-237 stage 3: does the open-gate map (`GET /locations/action-gate/status`) hold a gate of
 * `actionType` naming `targetId`? A `null` target is a wildcard (mirrors `crud._gate_match_clause`).
 */
export const hasOpenGate = (
  gateStatus: Record<string, (number | null)[] | undefined>,
  actionType: string,
  targetId: number,
): boolean => {
  const targets = gateStatus[actionType] ?? [];
  return targets.some((t) => t === null || Number(t) === targetId);
};

/** FEAT-237 stage 3 (Q6): the hint on an interaction that is locked until the post. */
export const gateNeededHint = (actionType: string): string =>
  `Нужен пост с действием «${GATE_LABEL[actionType] ?? actionType}» с этим персонажем ` +
  `(${GATE_COST[actionType] ?? DEFAULT_GATE_COST} симв.)`;

/**
 * FEAT-222: intents without a target (`crud.TARGETLESS_GATE_TYPES`). The form shows ONE toggle chip for them
 * (`gateOptions[type]` non-empty = available here) and sends `{action_type, targets: []}`; the server stores one
 * row with `target_ref NULL` and charges `GATE_COST × max(1, 0)` — the counter below agrees.
 */
export const TARGETLESS_GATES: ReadonlySet<string> = new Set(['board']);

/** Pseudo target id of the single chip of a targetless intent (never sent to the server). */
export const TARGETLESS_CHIP_ID = 0;

/** Text of the single chip of a targetless intent. */
export const TARGETLESS_CHIP_LABEL: Record<string, string> = {
  board: 'Изучить доски этой локации',
};

/** Selection → wire gates: a targetless intent goes out with `targets: []`. */
export const toWireGate = (actionType: string, targets: number[]): PostGate => ({
  action_type: actionType,
  targets: TARGETLESS_GATES.has(actionType) ? [] : targets,
});

export interface GateOption {
  id: number;
  name: string;
  /** FEAT-239: listed but not selectable (e.g. another character of the own account) — the reason. */
  disabledHint?: string;
}

export type GateOptions = Partial<Record<string, GateOption[]>>;

export interface PostGate {
  action_type: string;
  targets: number[];
}

/**
 * Plain length of the post **exactly as the backend counts it**.
 *
 * This deliberately mirrors `crud.strip_html_tags`
 * (`services/locations-service/app/crud.py`) byte-for-byte, including its two
 * known defects: no separator at block boundaries (`<p>Один</p><p>Два</p>` ->
 * `"ОдинДва"`) and no entity decoding. It feeds `charCount`, which drives the
 * minimum-length and gate thresholds, so if it stopped matching the server the
 * UI would promise gates the server then refuses.
 *
 * Do NOT "fix" it and do NOT replace it with `htmlToSpellText` — that walker is
 * the correct model and is used only for spell-checking (FEAT-157, section 3.3).
 * Correcting the backend twin changes post XP and every gate threshold, i.e. it
 * is a balance decision; it is tracked in `docs/ISSUES.md`.
 */
export const stripHtmlTags = (html: string) => html.replace(/<[^>]*>/g, '').trim();

/** True when the editor holds nothing but markup. */
export const isContentEmpty = (html: string) => stripHtmlTags(html).length === 0;

/**
 * Symbols the server will demand for this text + gate selection.
 *
 * Mirror of `crud.required_symbols_for_gates`: the floor is `MIN_POST_LENGTH`,
 * and every gate costs `GATE_COST[action_type] * max(1, targets)`, with an
 * unknown type falling back to `DEFAULT_GATE_COST` exactly as the server's
 * `GATE_SYMBOL_COST.get(action_type, 500)` does.
 *
 * `GATE_ORDER` is the *create* form's menu, not this function's domain: the
 * edit modal prices gate types the form never offers (a post can hold a `pvp`
 * gate), so every type reaching here is priced, none is silently free.
 */
export const requiredSymbolsForGates = (gates: PostGate[]): number =>
  Math.max(
    MIN_POST_LENGTH,
    gates.reduce(
      (sum, g) =>
        sum + (GATE_COST[g.action_type] ?? DEFAULT_GATE_COST) * Math.max(1, g.targets.length),
      0,
    ),
  );

/** FEAT-238: characters every skill used in a post adds to its minimum (server `SKILL_GATE_SYMBOL_COST`). */
export const SKILL_GATE_COST = 300;

/** FEAT-238: at most this many skills per post (server `POST_SKILLS_MAX`). */
export const POST_SKILLS_MAX = 10;

/** FEAT-244: what `questGateOverlap` reads of a quest chip (a composer option or a post's quest mark). */
export interface QuestGateChip {
  objective_type?: string | null;
  min_chars?: number | null;
  intent?: string | null;
  intent_target_id?: number | null;
}

/**
 * FEAT-244: characters a quest chip and the gate it REQUIRES share. Mirror of
 * `crud.quest_gate_overlap`: an `rp_post` chip with an `intent` requires one
 * unit of that gate — `(intent, intent_target_id)`, or `(intent, any)` for a
 * targetless intent / no target. Chips requiring the same unit form a group,
 * covered once by its largest minimum: overlap = Σ min(unit cost, max min_chars).
 * Independently chosen gates, counters and skills stay additive.
 *
 * `targetsKnown = false` (edit modal): the targets of the post's held gates are
 * not on the wire (synthetic ids) — a recorded / added chip was validated by
 * the server against them, so its unit is taken as present when the gate type is.
 */
export const questGateOverlap = (
  gates: PostGate[],
  chips: QuestGateChip[],
  targetsKnown = true,
): number => {
  const byType: Record<string, number[]> = {};
  gates.forEach((g) => {
    const cur = byType[g.action_type] ?? [];
    g.targets.forEach((t) => {
      if (!cur.includes(t)) cur.push(t);
    });
    byType[g.action_type] = cur;
  });
  const groups = new Map<string, { intent: string; target: number | null; need: number }>();
  chips.forEach((c) => {
    if ((c.objective_type ?? 'rp_post') !== 'rp_post') return;
    const intent = c.intent;
    if (!intent || !(intent in byType)) return;
    const t = c.intent_target_id ?? null;
    let target: number | null = null;
    if (!TARGETLESS_GATES.has(intent) && t !== null) {
      if (targetsKnown && !byType[intent].includes(t)) return;
      target = t;
    }
    const key = `${intent}:${target ?? '*'}`;
    const need = Math.max(0, c.min_chars ?? 0);
    const prev = groups.get(key);
    groups.set(key, { intent, target, need: Math.max(prev?.need ?? 0, need) });
  });
  // An «any target» group whose every unit is claimed by specific-target chips joins the first of them.
  Array.from(groups.entries()).forEach(([key, grp]) => {
    if (grp.target !== null || TARGETLESS_GATES.has(grp.intent)) return;
    const specific = Array.from(groups.values())
      .filter((g) => g.intent === grp.intent && g.target !== null)
      .sort((a, b) => (a.target as number) - (b.target as number));
    if (specific.length > 0 && specific.length >= Math.max(1, byType[grp.intent].length)) {
      specific[0].need = Math.max(specific[0].need, grp.need);
      groups.delete(key);
    }
  });
  let overlap = 0;
  groups.forEach((g) => {
    overlap += Math.min(GATE_COST[g.intent] ?? DEFAULT_GATE_COST, g.need);
  });
  return overlap;
};

/**
 * FEAT-237: symbols the server demands for a post with gates AND selected quest
 * chips. Mirror of `crud.required_symbols_for_post`:
 * `max(MIN_POST_LENGTH, Σ gate costs + Σ min_chars of the selected objectives)`.
 * Two 1000-chip objectives → 2000; a 1000 chip + one mob (200) → 1200.
 * Stage 1b: a counter chip (write_posts / write_chars …) comes with `min_chars` 300.
 * FEAT-238: each selected skill is passed in `questMinChars` as SKILL_GATE_COST.
 * FEAT-244: `questChips` (the selected chips) — a gate a chip requires is inside
 * that chip's minimum: `questGateOverlap` is subtracted (500 chip + its 500
 * dialogue gate → 500, not 1000).
 */
export const requiredSymbolsForPost = (
  gates: PostGate[],
  questMinChars: number[] = [],
  questChips: QuestGateChip[] = [],
  targetsKnown = true,
): number =>
  Math.max(
    MIN_POST_LENGTH,
    gates.reduce(
      (sum, g) =>
        sum + (GATE_COST[g.action_type] ?? DEFAULT_GATE_COST) * Math.max(1, g.targets.length),
      0,
    ) +
      questMinChars.reduce((sum, n) => sum + n, 0) -
      questGateOverlap(gates, questChips, targetsKnown),
  );
