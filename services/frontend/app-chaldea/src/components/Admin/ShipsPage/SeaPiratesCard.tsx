import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { RefreshCw } from 'lucide-react';
import { fetchSeaPirates, putSeaPirateSea, seaAdminError, seaRangeText, SEA_LIMITS } from '../../../api/seaAdmin';
import type { SeaBoardingBattleRef, SeaPirateSea, SeaPirates } from '../../../types/seaAdmin';
import { battlePath } from '../../../utils/battlePath';
import { formatServerDateTime } from '../../../utils/serverDate';
import { SearchBox, type Option } from '../DungeonsPage/editor/pickers';
import { FIELD, LABEL } from '../../pages/EpisodesPage/EpisodeFormModal';

/*
  FEAT-217 — «Пираты» (A4 / A5): NPC pirate ships per sea (chance per zone entry, mob templates, pack size)
  and the log of boardings by player pirates (NPC pirate attacks are listed on «Погода» as raids).
*/

const SEASON_LABEL: Record<string, string> = { spring: 'Весна', summer: 'Лето', autumn: 'Осень', winter: 'Зима' };

const BOARDING_STATUS: Record<string, { label: string; className: string }> = {
  starting: { label: 'Начинается', className: 'text-gold-light' },
  fighting: { label: 'Идёт бой', className: 'text-site-red' },
  won: { label: 'Пираты победили', className: 'text-site-red' },
  repelled: { label: 'Отбились', className: 'text-stat-energy' },
  aborted: { label: 'Сорвался', className: 'text-white/50' },
};

const ACTIVE = new Set(['starting', 'fighting']);

const TIME_OPTS: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' };

const CARD = 'bg-site-bg backdrop-blur-sm rounded-card border border-white/[0.07] p-4 sm:p-5 flex flex-col gap-4 min-w-0';
const H2 = 'gold-text text-lg font-medium uppercase tracking-[0.06em]';

const [TEMPLATES_MIN, TEMPLATES_MAX] = SEA_LIMITS.mob_template_ids;

type Tpl = { id: number; name: string | null };

interface Draft {
  is_enabled: boolean;
  attack: string;
  pack: string;
  templates: Tpl[];
}

const draftOf = (s: SeaPirateSea): Draft => {
  const names = new Map(s.templates.map((t) => [t.id, t.name]));
  return {
    is_enabled: s.is_enabled,
    attack: String(s.attack_pct),
    pack: String(s.pack_size),
    templates: s.mob_template_ids.map((id) => ({ id, name: names.get(id) ?? null })),
  };
};

const inRange = (raw: string, [min, max]: readonly [number, number], integer: boolean): boolean => {
  const value = Number(raw.trim());
  return raw.trim() !== '' && !Number.isNaN(value) && value >= min && value <= max && (!integer || Number.isInteger(value));
};

const battleIdOf = (b: SeaBoardingBattleRef): number | null => (typeof b === 'number' ? b : b.battle_id ?? null);

interface SeaRowProps {
  sea: SeaPirateSea;
  canUpdate: boolean;
  onSaved: (sea: SeaPirateSea) => void;
}

/** One sea: NPC pirates on/off, attack chance, templates, pack size — saved per row. */
const PirateSeaRow = ({ sea, canUpdate, onSaved }: SeaRowProps) => {
  const [draft, setDraft] = useState<Draft>(() => draftOf(sea));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setDraft(draftOf(sea)), [sea]);

  const dirty =
    draft.is_enabled !== sea.is_enabled ||
    draft.attack.trim() !== String(sea.attack_pct) ||
    draft.pack.trim() !== String(sea.pack_size) ||
    draft.templates.map((t) => t.id).join(',') !== sea.mob_template_ids.join(',');

  const addTemplate = (o: Option) => {
    setError(null);
    setDraft((d) => {
      if (d.templates.some((t) => t.id === o.id)) return d;
      if (d.templates.length >= TEMPLATES_MAX) {
        toast.error(`Не больше ${TEMPLATES_MAX} шаблонов на море`);
        return d;
      }
      return { ...d, templates: [...d.templates, { id: o.id, name: o.label }] };
    });
  };

  const removeTemplate = (id: number) => setDraft((d) => ({ ...d, templates: d.templates.filter((t) => t.id !== id) }));

  const save = async () => {
    if (!inRange(draft.attack, SEA_LIMITS.attack_pct, false)) {
      setError(`Неверное значение: ${seaRangeText('attack_pct')}`);
      return;
    }
    if (!inRange(draft.pack, SEA_LIMITS.pack_size, true)) {
      setError(`Неверное значение: ${seaRangeText('pack_size')}`);
      return;
    }
    if (draft.is_enabled && draft.templates.length < TEMPLATES_MIN) {
      setError('Чтобы включить пиратов, выберите хотя бы один шаблон моба');
      return;
    }
    setError(null);
    setSaving(true);
    try {
      const saved = await putSeaPirateSea(sea.region_id, {
        is_enabled: draft.is_enabled,
        attack_pct: Number(draft.attack),
        pack_size: Number(draft.pack),
        mob_template_ids: draft.templates.map((t) => t.id),
      });
      onSaved(saved);
      toast.success(`Пираты моря «${saved.name ?? `#${saved.region_id}`}» сохранены`);
    } catch (e) {
      const message = seaAdminError(e, 'Не удалось сохранить пиратов моря');
      setError(message);
      toast.error(message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <li className="flex flex-col gap-3 rounded-card border border-white/[0.07] bg-white/[0.03] p-3 min-w-0">
      <div className="grid grid-cols-1 sm:grid-cols-[minmax(0,1.4fr)_auto_minmax(0,1fr)_minmax(0,1fr)] gap-3 sm:items-end">
        <div className="flex flex-col min-w-0">
          <span className="text-white/85 text-sm break-words">{sea.name ?? `Море #${sea.region_id}`}</span>
          <span className="text-white/40 text-xs">Морских зон: {sea.zones_count}</span>
        </div>
        <label className="flex items-center gap-2 text-sm text-white/80 cursor-pointer select-none sm:pb-2">
          <input
            type="checkbox"
            checked={draft.is_enabled}
            disabled={!canUpdate}
            onChange={(e) => setDraft((d) => ({ ...d, is_enabled: e.target.checked }))}
            className="w-4 h-4 accent-gold"
          />
          Пираты
        </label>
        <label className="flex flex-col gap-1 min-w-0">
          <span className={LABEL}>Шанс нападения, %</span>
          <input
            type="number"
            inputMode="decimal"
            min={SEA_LIMITS.attack_pct[0]}
            max={SEA_LIMITS.attack_pct[1]}
            step={0.01}
            value={draft.attack}
            disabled={!canUpdate}
            onChange={(e) => setDraft((d) => ({ ...d, attack: e.target.value }))}
            className={FIELD}
          />
        </label>
        <label className="flex flex-col gap-1 min-w-0">
          <span className={LABEL}>Пиратов в группе</span>
          <input
            type="number"
            inputMode="numeric"
            min={SEA_LIMITS.pack_size[0]}
            max={SEA_LIMITS.pack_size[1]}
            step={1}
            value={draft.pack}
            disabled={!canUpdate}
            onChange={(e) => setDraft((d) => ({ ...d, pack: e.target.value }))}
            className={FIELD}
          />
        </label>
      </div>

      <div className="flex flex-col gap-2">
        <span className={LABEL}>
          Шаблоны пиратов ({draft.templates.length} из {TEMPLATES_MAX}) — на каждое нападение берётся случайный
        </span>
        {draft.templates.length === 0 ? (
          <p className="text-white/40 text-xs italic">Шаблоны не выбраны.</p>
        ) : (
          <ul className="flex flex-wrap gap-2">
            {draft.templates.map((t) => (
              <li
                key={t.id}
                className="flex items-center gap-2 rounded-full border border-white/15 bg-white/[0.03] pl-3 pr-1.5 py-1 min-w-0"
              >
                <span className="text-sm text-white break-words">
                  {t.name ?? `Шаблон #${t.id}`}
                  <span className="text-white/40 text-xs"> · #{t.id}</span>
                </span>
                {canUpdate && (
                  <button
                    type="button"
                    aria-label="Убрать шаблон"
                    disabled={saving}
                    onClick={() => removeTemplate(t.id)}
                    className="w-6 h-6 rounded-full text-white/50 hover:text-site-red hover:bg-white/5 disabled:opacity-40 transition-colors duration-200"
                  >
                    ×
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
        {canUpdate && draft.templates.length < TEMPLATES_MAX && (
          <div className="w-full sm:max-w-[420px]">
            <SearchBox kind="mob" onPick={addTemplate} />
          </div>
        )}
      </div>

      {error && <p className="text-site-red text-xs sm:text-sm">{error}</p>}
      {canUpdate && (
        <div className="flex sm:justify-end">
          <button
            type="button"
            onClick={() => void save()}
            disabled={!dirty || saving}
            className="btn-blue !w-full sm:!w-auto !px-4"
          >
            {saving ? 'Сохранение…' : 'Сохранить'}
          </button>
        </div>
      )}
    </li>
  );
};

interface SeaPiratesCardProps {
  canUpdate: boolean;
  /** ship id → deck location id (battles of a boarding are on the victim's deck) */
  deckByShip: Map<number, number>;
}

/** Admin: NPC pirates per sea + boardings log (FEAT-217 A4 / A5). */
const SeaPiratesCard = ({ canUpdate, deckByShip }: SeaPiratesCardProps) => {
  const [data, setData] = useState<SeaPirates | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    fetchSeaPirates()
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e) => setError(seaAdminError(e, 'Не удалось загрузить пиратов')))
      .finally(() => setLoading(false));
  }, []);

  useEffect(load, [load]);

  const onSeaSaved = (saved: SeaPirateSea) =>
    setData((prev) => (prev ? { ...prev, seas: prev.seas.map((s) => (s.region_id === saved.region_id ? saved : s)) } : prev));

  if (error && !data) {
    return (
      <div className="flex flex-col items-start gap-2">
        <p className="text-site-red text-sm">{error}</p>
        <button type="button" className="btn-line !text-sm" onClick={load}>
          Повторить
        </button>
      </div>
    );
  }
  if (!data) return <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />;

  return (
    <div className="flex flex-col gap-5">
      <section className={CARD}>
        <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
          <div className="flex flex-col gap-1">
            <h2 className={H2}>НПС-пираты</h2>
            <p className="text-white/50 text-sm max-w-2xl">
              Пиратский корабль появляется в морской зоне, как монстр: при входе корабля в зону бросается шанс
              (с сезонным множителем из «Настроек моря»), пираты берут судно на абордаж и после боя уходят. В портовых
              зонах и пиратских гаванях не нападают.
              {data.season && ` Сейчас: ${SEASON_LABEL[data.season] ?? data.season}.`}
            </p>
          </div>
          <button
            type="button"
            onClick={load}
            disabled={loading}
            className="btn-line !w-full sm:!w-auto flex items-center justify-center gap-2 shrink-0"
          >
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
            Обновить
          </button>
        </div>
        {error && <p className="text-site-red text-sm">{error}</p>}
        {data.seas.length === 0 ? (
          <p className="text-white/40 text-sm italic">Морей пока нет — создайте морские зоны в скрытой стране.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {data.seas.map((s) => (
              <PirateSeaRow key={s.region_id} sea={s} canUpdate={canUpdate} onSaved={onSeaSaved} />
            ))}
          </ul>
        )}
      </section>

      <section className={CARD}>
        <h2 className={H2}>Абордажи</h2>
        {data.boardings.length === 0 ? (
          <p className="text-white/40 text-sm italic">Абордажей пока не было.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {data.boardings.map((b) => {
              const status = BOARDING_STATUS[b.status] ?? { label: b.status, className: 'text-white/60' };
              const deck = deckByShip.get(b.victim.id);
              const battleIds = b.battles.map(battleIdOf).filter((id): id is number => id != null);
              return (
                <li
                  key={b.id}
                  className={`flex flex-col gap-1 rounded-card border p-3 min-w-0 text-sm ${
                    ACTIVE.has(b.status) ? 'border-site-red/40 bg-site-red/[0.05]' : 'border-white/[0.07] bg-white/[0.03]'
                  }`}
                >
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 min-w-0">
                    <span className="text-white/85 break-words">
                      {b.attacker.name ? `«${b.attacker.name}»` : `Корабль #${b.attacker.id}`} →{' '}
                      {b.victim.name ? `«${b.victim.name}»` : `Корабль #${b.victim.id}`}
                    </span>
                    <span className={`text-xs ${status.className}`}>{status.label}</span>
                    <span className="text-white/40 text-xs">{formatServerDateTime(b.created_at, TIME_OPTS)}</span>
                  </div>
                  <span className="text-white/60 text-xs break-words">{b.zone.name ?? `зона #${b.zone.id}`}</span>
                  {battleIds.length > 0 && (
                    <div className="flex flex-wrap gap-x-3 gap-y-1">
                      {battleIds.map((id) =>
                        deck != null ? (
                          <Link key={id} to={`${battlePath(deck, id)}/spectate`} className="site-link text-xs">
                            Бой #{id}
                          </Link>
                        ) : (
                          <span key={id} className="text-white/40 text-xs">
                            Бой #{id}
                          </span>
                        ),
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
};

export default SeaPiratesCard;
