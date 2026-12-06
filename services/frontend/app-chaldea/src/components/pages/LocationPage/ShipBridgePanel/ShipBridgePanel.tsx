import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { useNavigate } from 'react-router-dom';
import {
  announceSeaNotice,
  boardShip,
  departShip,
  dismissCrewMember,
  dockShip,
  fetchBridge,
  onSeaNotice,
  releaseCargo,
  seaErrorMessage,
  setShipCourse,
  takeCargo,
  updateShipSettings,
} from '../../../../api/sea';
import { useCurrency } from '../../../../hooks/useCurrency';
import type { BridgeTarget, OwnedCrewMember, ShipBridge } from '../../../../types/sea';
import { battlePath } from '../../../../utils/battlePath';
import { formatServerDateTime } from '../../../../utils/serverDate';
import RemainingText from '../../../CommonComponents/RemainingText';
import ConfirmDialog from '../ConfirmDialog';
import ShipHull from '../ShipHull';

/** `sea_ships.blocked_reason` codes (sea_core.BLOCKED_*, sea_owned_pass.OWNER_MISSING) → Russian text. */
const BLOCKED_TEXT: Record<string, string> = {
  no_path: 'Корабль стоит: нет морского пути',
  no_valid_stop: 'Корабль стоит: не осталось рабочих портов',
  no_deck: 'Корабль стоит: палуба удалена',
  owner_missing: 'Корабль стоит: владелец не найден',
};

interface ShipBridgePanelProps {
  shipId: number;
  characterId: number;
}

/** The bridge polls while open (§3.10). */
const POLL_MS = 15_000;
/** P7 bounds (server re-checks). */
const TICKET_PRICE_MAX = 100_000;
const CLOCK: Intl.DateTimeFormatOptions = { hour: '2-digit', minute: '2-digit' };

type Confirm =
  | { kind: 'depart' }
  | { kind: 'board'; target: BridgeTarget }
  | { kind: 'dismiss'; member: OwnedCrewMember };

const sectionTitle = 'text-white/70 text-xs uppercase tracking-wide font-medium';
const rowCard = 'flex flex-col sm:flex-row sm:items-center gap-2 rounded-card border border-white/10 bg-white/[0.03] px-3 py-2 min-w-0';
const smallBtn = 'btn-line w-full sm:w-auto shrink-0 !text-xs !py-1.5 !px-4 disabled:opacity-40 disabled:cursor-not-allowed';

/**
 * FEAT-217 — the owner's bridge on the deck of his own ship (collapsible): hull, crew vs the minimum, hired NPC
 * sailors and their wage, the voyage (destination + ticket price), «Отплыть»; at sea — course buttons to the
 * neighbouring zones, «Встать в порт» for the ports of the zone, the autopilot banner, the cargo and the ships around
 * with «На абордаж». Polls P6 every 15 s while open and on sea notices of this ship.
 */
const ShipBridgePanel = ({ shipId, characterId }: ShipBridgePanelProps) => {
  const { format } = useCurrency();
  const navigate = useNavigate();
  const [open, setOpen] = useState(true);
  const [bridge, setBridge] = useState<ShipBridge | null>(null);
  const [error, setError] = useState<string | null>(null);
  const errorShownRef = useRef(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const busyRef = useRef(false);
  const [confirm, setConfirm] = useState<Confirm | null>(null);

  // Voyage form (docked); re-synced from the server unless the owner is editing it.
  const [dirty, setDirty] = useState(false);
  const [voyagePortId, setVoyagePortId] = useState<number | null>(null);
  const [ticketPrice, setTicketPrice] = useState('0');
  const [npcSailors, setNpcSailors] = useState(0);

  const load = useCallback(async () => {
    try {
      const res = await fetchBridge(shipId, characterId);
      setBridge(res);
      setError(null);
      errorShownRef.current = false;
    } catch (err) {
      const text = seaErrorMessage(err, 'Не удалось открыть мостик');
      setError(text);
      if (!errorShownRef.current) {
        errorShownRef.current = true;
        toast.error(text);
      }
    }
  }, [shipId, characterId]);

  useEffect(() => {
    if (!open) return;
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [load, open]);

  useEffect(
    () =>
      onSeaNotice((data) => {
        if (open && (data.ship_id == null || data.ship_id === shipId)) void load();
      }),
    [load, open, shipId],
  );

  useEffect(() => {
    if (!bridge || dirty) return;
    setVoyagePortId(bridge.voyage_port?.id ?? null);
    setTicketPrice(String(bridge.ticket_price));
    setNpcSailors(bridge.npc_sailors);
  }, [bridge, dirty]);

  /** Runs one order; refreshes the bridge and the deck header after it. */
  const act = async (key: string, fn: () => Promise<unknown>, success: string | null, fallback: string) => {
    if (busyRef.current) return false;
    busyRef.current = true;
    setBusyKey(key);
    try {
      await fn();
      if (success) toast.success(success);
      // The deck header, the location page and this bridge (its own listener) re-read the ship.
      announceSeaNotice({ event: 'own_order', ship_id: shipId, character_id: characterId, silent: true });
      return true;
    } catch (err) {
      toast.error(seaErrorMessage(err, fallback));
      void load();
      return false;
    } finally {
      busyRef.current = false;
      setBusyKey(null);
    }
  };

  const priceNum = Number(ticketPrice);
  const priceValid = ticketPrice.trim() !== '' && Number.isInteger(priceNum) && priceNum >= 0 && priceNum <= TICKET_PRICE_MAX;

  const saveSettings = async () => {
    if (!priceValid || !bridge) return;
    const ok = await act(
      'settings',
      () =>
        updateShipSettings(shipId, {
          character_id: characterId,
          voyage_port_id: voyagePortId,
          ticket_price: priceNum,
          npc_sailors: npcSailors,
        }),
      'Рейс сохранён',
      'Не удалось сохранить рейс',
    );
    if (ok) setDirty(false);
  };

  const runConfirm = async (c: Confirm) => {
    if (c.kind === 'depart') {
      await act('depart', () => departShip(shipId, characterId), 'Отдан приказ отплывать — корабль выходит в море', 'Не удалось отплыть');
    } else if (c.kind === 'dismiss') {
      await act(
        `dismiss-${c.member.character_id}`,
        () => dismissCrewMember(shipId, c.member.character_id, characterId),
        `${c.member.name ?? 'Матрос'} списан на берег`,
        'Не удалось списать матроса',
      );
    } else {
      if (busyRef.current) return;
      busyRef.current = true;
      setBusyKey(`board-${c.target.ship_id}`);
      try {
        const res = await boardShip(shipId, characterId, c.target.ship_id);
        announceSeaNotice({ event: 'own_board', ship_id: shipId, character_id: characterId, silent: true });
        if (res.free_win) {
          toast.success(`Палубу «${c.target.name}» некому защищать — абордаж удался без боя`);
        } else if (res.battles.length > 0) {
          toast.success('На абордаж! Бой начался');
          navigate(battlePath(bridge?.deck_location_id ?? 0, res.battles[0].battle_id));
        } else {
          toast.success('На абордаж! Бой вот-вот начнётся');
        }
      } catch (err) {
        toast.error(seaErrorMessage(err, 'Абордаж не удался'));
        void load();
      } finally {
        busyRef.current = false;
        setBusyKey(null);
      }
    }
    setConfirm(null);
  };

  const busy = busyKey !== null;

  if (!bridge) {
    return (
      <div className="flex flex-col sm:flex-row sm:items-center gap-2 rounded-card border border-gold/30 bg-gold/[0.04] px-3 py-2.5">
        <p className={`text-sm flex-1 ${error ? 'text-site-red' : 'text-white/60'}`}>{error ?? 'Поднимаемся на мостик...'}</p>
        {error && (
          <button type="button" className="btn-line w-full sm:w-auto" onClick={() => void load()}>
            Повторить
          </button>
        )}
      </div>
    );
  }

  const docked = bridge.status === 'docked';
  const sailing = bridge.status === 'sailing';
  const sunk = bridge.status === 'sunk';
  const crewAboard = bridge.crew.filter((m) => m.aboard).length;
  const crewCount = bridge.crew_count ?? null;
  const ports = bridge.ports_reachable ?? (bridge.voyage_port ? [bridge.voyage_port] : []);
  const voyageLocked = bridge.departs_requested;
  const departDisabled =
    busy || bridge.partial || voyageLocked || !bridge.is_active || bridge.crew_ok === false || bridge.owner_aboard === false;
  const holdUntil = bridge.hold_until ?? null;

  return (
    <section className="flex flex-col gap-3 rounded-card border border-gold/30 bg-gold/[0.04] px-3 py-2.5 min-w-0">
      <button
        type="button"
        className="flex items-center gap-2 text-left min-w-0"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span aria-hidden className="text-lg leading-none">🧭</span>
        <span className="gold-text text-sm sm:text-base font-medium uppercase tracking-wide flex-1">Мостик</span>
        <span className="text-white/50 text-xs shrink-0">{open ? 'Свернуть ▲' : 'Развернуть ▼'}</span>
      </button>

      {open && (
        <div className="flex flex-col gap-3 min-w-0 text-xs sm:text-sm">
          <ShipHull hull={bridge.hull} hullMax={bridge.hull_max} />
          {bridge.blocked_reason && <p className="text-gold-light break-words">{BLOCKED_TEXT[bridge.blocked_reason] ?? 'Корабль стоит'}</p>}
          {bridge.partial && (
            <p className="text-white/50 break-words">
              Управление в море пока недоступно — сейчас можно настроить рейс и команду.
            </p>
          )}

          {sunk && (
            <div className="flex flex-col gap-1 text-white/80">
              <p className="break-words">
                Корабль затонул. Восстановить его можно у Владельца порта в порту приписки
                {bridge.home_port?.name ? ` «${bridge.home_port.name}»` : ''}.
              </p>
              {bridge.restore_ready_at && (
                <RemainingText
                  until={bridge.restore_ready_at}
                  prefix="Восстановление оплачено, готов через"
                  doneText="Восстановление вот-вот закончится"
                  className="text-stat-energy"
                  onDone={() => void load()}
                />
              )}
            </div>
          )}

          {sailing && bridge.autopilot && (
            <p className="rounded-card border border-site-blue/40 bg-site-blue/[0.06] px-3 py-2 text-site-blue break-words">
              Корабль ведёт команда — в ближайший порт, медленнее обычного. Дайте курс, чтобы снова взять управление.
            </p>
          )}
          {holdUntil && (
            <p className="text-white/60 break-words">Корабль стоит, пока идёт бой (до {formatServerDateTime(holdUntil, CLOCK)}).</p>
          )}

          {/* Crew */}
          {!sunk && (
            <div className="flex flex-col gap-1.5">
              <span className={sectionTitle}>Команда</span>
              <p className={bridge.crew_ok === false ? 'text-site-red' : 'text-white/80'}>
                {crewCount != null ? `На палубе ${crewCount} из ${bridge.min_crew} нужных` : `Нужно не меньше ${bridge.min_crew}`}
                {' · '}
                матросов-игроков: {bridge.crew.length} из {bridge.crew_slots} (на палубе {crewAboard})
                {bridge.npc_sailors > 0 ? ` · матросов-НПС: ${bridge.npc_sailors}` : ''}
              </p>
              {bridge.owner_aboard === false && (
                <p className="text-site-red">Капитан должен быть на палубе — без вас корабль не выйдет из порта.</p>
              )}
              {bridge.crew.length > 0 && (
                <ul className="flex flex-col gap-1">
                  {bridge.crew.map((m) => (
                    <li key={m.character_id} className={rowCard}>
                      <span className="flex-1 min-w-0 break-words text-white">
                        {m.name ?? `Персонаж #${m.character_id}`}
                        <span className={m.aboard ? 'text-stat-energy' : 'text-white/45'}>
                          {m.aboard ? ' · на палубе' : ' · на берегу'}
                        </span>
                      </span>
                      {docked && (
                        <button
                          type="button"
                          className={smallBtn}
                          disabled={busy}
                          onClick={() => setConfirm({ kind: 'dismiss', member: m })}
                        >
                          Списать
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {/* Voyage settings + departure (docked) */}
          {docked && (
            <div className="flex flex-col gap-2">
              <span className={sectionTitle}>Рейс</span>
              {voyageLocked && <p className="text-gold-light">Отплытие объявлено — рейс уже не изменить.</p>}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <label className="flex flex-col gap-1 text-xs text-white/60 min-w-0">
                  Порт назначения
                  <select
                    className="input-underline text-sm bg-transparent"
                    value={voyagePortId ?? ''}
                    disabled={voyageLocked || busy}
                    onChange={(e) => {
                      setDirty(true);
                      setVoyagePortId(e.target.value ? Number(e.target.value) : null);
                    }}
                  >
                    <option value="" className="bg-site-dark">Без рейса (свободное плавание)</option>
                    {ports.map((p) => (
                      <option key={p.id} value={p.id} className="bg-site-dark">
                        {p.name ?? `Порт #${p.id}`}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex flex-col gap-1 text-xs text-white/60 min-w-0">
                  Цена билета
                  <input
                    type="number"
                    inputMode="numeric"
                    min={0}
                    max={TICKET_PRICE_MAX}
                    className="input-underline text-sm"
                    value={ticketPrice}
                    disabled={voyageLocked || busy}
                    onChange={(e) => {
                      setDirty(true);
                      setTicketPrice(e.target.value);
                    }}
                  />
                </label>
                <div className="flex flex-col gap-1 text-xs text-white/60 min-w-0">
                  Матросы-НПС (до {bridge.npc_sailors_max})
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      className="chip-outline rounded-full w-9 h-9 text-base disabled:opacity-40"
                      aria-label="Меньше матросов"
                      disabled={voyageLocked || busy || npcSailors <= 0}
                      onClick={() => {
                        setDirty(true);
                        setNpcSailors((n) => Math.max(0, n - 1));
                      }}
                    >
                      −
                    </button>
                    <span className="text-white text-sm tabular-nums w-6 text-center">{npcSailors}</span>
                    <button
                      type="button"
                      className="chip-outline rounded-full w-9 h-9 text-base disabled:opacity-40"
                      aria-label="Больше матросов"
                      disabled={voyageLocked || busy || npcSailors >= bridge.npc_sailors_max}
                      onClick={() => {
                        setDirty(true);
                        setNpcSailors((n) => Math.min(bridge.npc_sailors_max, n + 1));
                      }}
                    >
                      +
                    </button>
                  </div>
                </div>
              </div>
              {!priceValid && <p className="text-site-red text-xs">Цена билета — целое число от 0 до {TICKET_PRICE_MAX}.</p>}
              <p className="text-white/50 text-xs break-words">
                Билетов продано: {bridge.tickets_sold} из {bridge.seats}. Матросы-НПС не дерутся, им платят за рейс при
                отплытии
                {bridge.wage_total != null ? ` — сейчас ${format(bridge.wage_total)}` : ''}. Смена порта назначения
                возвращает деньги за проданные билеты.
              </p>
              <div className="flex flex-col sm:flex-row gap-2">
                {dirty && (
                  <button
                    type="button"
                    className="btn-line w-full sm:w-auto"
                    disabled={busy}
                    onClick={() => setDirty(false)}
                  >
                    Сбросить
                  </button>
                )}
                <button
                  type="button"
                  className="btn-line w-full sm:w-auto disabled:opacity-40 disabled:cursor-not-allowed"
                  disabled={!dirty || !priceValid || busy || voyageLocked}
                  onClick={() => void saveSettings()}
                >
                  {busyKey === 'settings' ? 'Сохраняем...' : 'Сохранить рейс'}
                </button>
                <button
                  type="button"
                  className="btn-blue w-full sm:w-auto sm:ml-auto disabled:opacity-40 disabled:cursor-not-allowed"
                  disabled={departDisabled || dirty}
                  title={dirty ? 'Сначала сохраните рейс' : undefined}
                  onClick={() => setConfirm({ kind: 'depart' })}
                >
                  {voyageLocked ? 'Отчаливаем...' : 'Отплыть'}
                </button>
              </div>
            </div>
          )}

          {/* Hold */}
          {!sunk && (bridge.cargo_capacity > 0 || (bridge.cargo?.length ?? 0) > 0) && (
            <div className="flex flex-col gap-1.5">
              <span className={sectionTitle}>
                Трюм: {bridge.cargo_aboard} из {bridge.cargo_capacity}
              </span>
              {(bridge.cargo ?? []).map((c) => (
                <div key={c.caravan_id} className={rowCard}>
                  <span className="flex-1 min-w-0 break-words text-white">
                    Караван{c.group_name ? ` «${c.group_name}»` : ''}
                    <span className="text-white/50"> → «{c.alight_port?.name ?? '?'}»</span>
                  </span>
                  {docked && !voyageLocked && (
                    <button
                      type="button"
                      className={smallBtn}
                      disabled={busy}
                      onClick={() =>
                        void act(`release-${c.caravan_id}`, () => releaseCargo(shipId, c.caravan_id, characterId), 'Караван снова ждёт на берегу', 'Не удалось выгрузить караван')
                      }
                    >
                      Выгрузить
                    </button>
                  )}
                </div>
              ))}
              {docked && (bridge.cargo_waiting?.length ?? 0) > 0 && (
                <>
                  <span className="text-white/50 text-xs">Ждут корабля в этом порту (по вашему рейсу):</span>
                  {(bridge.cargo_waiting ?? []).map((c) => (
                    <div key={c.caravan_id} className={rowCard}>
                      <span className="flex-1 min-w-0 break-words text-white">
                        Караван{c.group_name ? ` «${c.group_name}»` : ''}
                        <span className="text-white/50"> → «{c.alight_port?.name ?? '?'}»</span>
                      </span>
                      <button
                        type="button"
                        className={smallBtn}
                        disabled={busy || voyageLocked || bridge.cargo_aboard >= bridge.cargo_capacity}
                        onClick={() =>
                          void act(`take-${c.caravan_id}`, () => takeCargo(shipId, c.caravan_id, characterId), 'Караван в трюме — фрахт получите в порту назначения', 'Не удалось взять караван')
                        }
                      >
                        Взять в трюм
                      </button>
                    </div>
                  ))}
                </>
              )}
              {docked && !bridge.voyage_port && !bridge.partial && (
                <p className="text-white/45 text-xs">Караваны можно брать только после объявления рейса.</p>
              )}
            </div>
          )}

          {/* At sea: course and docking */}
          {sailing && !bridge.partial && (
            <>
              <div className="flex flex-col gap-1.5">
                <span className={sectionTitle}>
                  Курс{bridge.zone?.name ? ` · сейчас «${bridge.zone.name}»` : ''}
                </span>
                {(bridge.neighbours ?? []).length === 0 ? (
                  <p className="text-white/50">Отсюда некуда плыть.</p>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {(bridge.neighbours ?? []).map((z) => (
                      <button
                        key={z.zone_id}
                        type="button"
                        className="chip-outline rounded-card px-3 py-2 text-xs sm:text-sm break-words disabled:opacity-40"
                        disabled={busy || holdUntil != null}
                        title={z.storm ? 'Над зоной шторм' : undefined}
                        onClick={() =>
                          void act(`course-${z.zone_id}`, () => setShipCourse(shipId, characterId, z.zone_id), `Курс на «${z.name ?? 'зону'}»`, 'Не удалось сменить курс')
                        }
                      >
                        {z.storm && <span aria-hidden>⛈️ </span>}
                        {z.name ?? `Зона #${z.zone_id}`}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {(bridge.ports_here ?? []).length > 0 && (
                <div className="flex flex-col gap-1.5">
                  <span className={sectionTitle}>Порты рядом</span>
                  {(bridge.ports_here ?? []).map((p) => (
                    <div key={p.id} className={rowCard}>
                      <span className="flex-1 min-w-0 break-words text-white">
                        «{p.name ?? `Порт #${p.id}`}»
                        {p.haven && <span className="text-gold"> · пиратская гавань</span>}
                        {p.refused && <span className="text-site-red"> · не примет: капитан в розыске</span>}
                      </span>
                      <button
                        type="button"
                        className={smallBtn}
                        disabled={busy || p.refused || holdUntil != null}
                        onClick={() =>
                          void act(`dock-${p.id}`, () => dockShip(shipId, characterId, p.id), `Корабль заходит в «${p.name ?? 'порт'}»`, 'Не удалось встать в порт')
                        }
                      >
                        Встать в порт
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {/* Ships around: boarding */}
              {(bridge.targets ?? []).length > 0 && (
                <div className="flex flex-col gap-1.5">
                  <span className={sectionTitle}>Корабли рядом</span>
                  {(bridge.targets ?? []).map((t) => (
                    <div key={t.ship_id} className={rowCard}>
                      <span className="flex-1 min-w-0 break-words text-white">
                        «{t.name}»
                        <span className="text-white/50">{t.kind === 'owned' ? ' · корабль игрока' : ' · торговый корабль'}</span>
                        {!t.can_board && t.reason && <span className="block text-white/45 text-xs">{t.reason}</span>}
                      </span>
                      <button
                        type="button"
                        className="w-full sm:w-auto shrink-0 px-4 py-1.5 rounded-[10px] border border-site-red/60 text-site-red text-xs font-medium hover:bg-site-red/10 transition-colors duration-200 ease-site disabled:opacity-40 disabled:cursor-not-allowed"
                        disabled={busy || !t.can_board}
                        onClick={() => setConfirm({ kind: 'board', target: t })}
                      >
                        На абордаж
                      </button>
                    </div>
                  ))}
                </div>
              )}

            </>
          )}
        </div>
      )}

      {confirm?.kind === 'depart' && (
        <ConfirmDialog
          title="Отплыть?"
          message={`Корабль выйдет в море${bridge.voyage_port?.name ? ` рейсом в «${bridge.voyage_port.name}»` : ' без рейса'}.${
            bridge.wage_total ? ` Матросам-НПС заплатите ${format(bridge.wage_total)}.` : ''
          } Пассажиры без места на палубе останутся на берегу, их билеты сгорят. Уйдёте с палубы в море — корабль поведёт команда в ближайший порт.`}
          confirmLabel={busy ? 'Минутку...' : 'Отплыть'}
          onConfirm={() => void runConfirm(confirm)}
          onCancel={() => !busy && setConfirm(null)}
        />
      )}
      {confirm?.kind === 'dismiss' && (
        <ConfirmDialog
          title="Списать матроса?"
          message={`${confirm.member.name ?? 'Матрос'} уйдёт из команды; если он на палубе — его высадят на берег.`}
          confirmLabel={busy ? 'Минутку...' : 'Списать'}
          danger
          onConfirm={() => void runConfirm(confirm)}
          onCancel={() => !busy && setConfirm(null)}
        />
      )}
      {confirm?.kind === 'board' && (
        <ConfirmDialog
          title="На абордаж?"
          message={`Ваша команда пойдёт на палубу «${confirm.target.name}» и будет драться со всеми, кто там есть. Это преступление по закону порта отплытия жертвы: в его стране вас объявят в розыск, и её порты перестанут принимать ваш корабль.`}
          confirmLabel={busy ? 'Минутку...' : 'На абордаж'}
          danger
          onConfirm={() => void runConfirm(confirm)}
          onCancel={() => !busy && setConfirm(null)}
        />
      )}
    </section>
  );
};

export default ShipBridgePanel;
