import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { announceSeaNotice, buyShip, fetchShipyard, repairShip, restoreShip, seaErrorMessage } from '../../../../api/sea';
import { useCurrency } from '../../../../hooks/useCurrency';
import { useAppSelector } from '../../../../redux/store';
import type { ShipClassOffer, ShipyardShip, ShipyardView } from '../../../../types/sea';
import ModalShell from '../../../CommonComponents/ModalShell/ModalShell';
import RemainingText from '../../../CommonComponents/RemainingText';
import { NPC_DIALOGUE_HINT_PORT_OWNER, isNpcDialogueGateError } from '../npcDialogueGate';
import ShipHull from '../ShipHull';

interface ShipyardModalProps {
  npcId: number;
  npcName: string;
  npcAvatar: string | null;
  onClose: () => void;
}

/** Ship name bounds — the server cleans and re-checks (2..40, no HTML). */
const NAME_MIN = 2;
const NAME_MAX = 40;

type Pending =
  | { kind: 'buy'; offer: ShipClassOffer }
  | { kind: 'repair'; ship: ShipyardShip }
  | { kind: 'restore'; ship: ShipyardShip };

const STATUS_LABELS: Record<string, string> = {
  docked: 'у причала',
  sailing: 'в море',
  sunk: 'затонул',
};

/** One stat of a class card. */
const Stat = ({ label, value }: { label: string; value: string | number }) => (
  <div className="flex flex-col min-w-0">
    <span className="text-white/45 text-[11px] uppercase tracking-wide">{label}</span>
    <span className="text-white text-sm tabular-nums">{value}</span>
  </div>
);

/**
 * FEAT-217 — the «Владелец порта» (NPC role `port_owner`): sells ships (the port of purchase becomes the home port),
 * repairs the hull of my ship standing here and restores my sunk ship at its home port. Every write needs the
 * «Диалог с НПС» post with him.
 */
const ShipyardModal = ({ npcId, npcName, npcAvatar, onClose }: ShipyardModalProps) => {
  const characterId = useAppSelector((s) => s.user.character?.id ?? null) as number | null;
  const { format } = useCurrency();

  const [view, setView] = useState<ShipyardView | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [shipName, setShipName] = useState('');
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [gateHint, setGateHint] = useState(false);
  const busyRef = useRef(false);

  const load = useCallback(async () => {
    if (!characterId) {
      setLoading(false);
      setLoadError('Нужен персонаж, чтобы говорить с владельцем порта');
      return;
    }
    setLoading(true);
    try {
      const res = await fetchShipyard(npcId, characterId);
      setView(res);
      setLoadError(null);
    } catch (err) {
      const text = seaErrorMessage(err, 'Не удалось поговорить с владельцем порта');
      setView(null);
      setLoadError(text);
      toast.error(text);
    } finally {
      setLoading(false);
    }
  }, [npcId, characterId]);

  useEffect(() => {
    void load();
  }, [load]);

  const trimmedName = shipName.trim();
  const nameValid = trimmedName.length >= NAME_MIN && trimmedName.length <= NAME_MAX;

  const run = async (p: Pending) => {
    if (busyRef.current || !characterId) return;
    if (p.kind === 'buy' && !nameValid) return;
    busyRef.current = true;
    setBusy(true);
    setActionError(null);
    try {
      if (p.kind === 'buy') {
        const ship = await buyShip(npcId, { character_id: characterId, class_id: p.offer.id, name: trimmedName });
        toast.success(`Корабль «${ship.name}» ваш — он у причала, поднимайтесь на палубу постом`);
        // The port page refetches: the new ship appears at the pier and the passage to its deck opens.
        announceSeaNotice({ event: 'own_ship_bought', ship_id: ship.id, character_id: characterId });
        setShipName('');
      } else if (p.kind === 'repair') {
        const ship = await repairShip(npcId, { character_id: characterId, ship_id: p.ship.id });
        toast.success(`Корабль «${ship.name}» починен`);
        announceSeaNotice({ event: 'own_ship_repaired', ship_id: ship.id, character_id: characterId });
      } else {
        const ship = await restoreShip(npcId, { character_id: characterId, ship_id: p.ship.id });
        toast.success(`Восстановление «${ship.name}» оплачено — корабль будет готов в порту приписки`);
      }
      setGateHint(false);
      setPending(null);
      await load();
    } catch (err) {
      const text = seaErrorMessage(err, 'Не удалось договориться с владельцем порта');
      setActionError(text);
      setGateHint(isNpcDialogueGateError(err));
      toast.error(text);
      setPending(null);
      void load();
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const icon = (
    <div className="gold-outline relative w-9 h-9 rounded-full overflow-hidden bg-black/40 shrink-0">
      {npcAvatar ? (
        <img src={npcAvatar} alt={npcName} className="w-full h-full object-cover" />
      ) : (
        <div className="w-full h-full flex items-center justify-center text-lg" aria-hidden>
          ⛵
        </div>
      )}
    </div>
  );

  const pendingTitle =
    pending?.kind === 'buy' ? 'Купить корабль?' : pending?.kind === 'repair' ? 'Починить корабль?' : 'Восстановить корабль?';

  return (
    <ModalShell open onClose={onClose} title={npcName} size="lg" icon={icon} dismissible={!busy}>
      {loading && !view ? (
        <div className="flex items-center justify-center py-12">
          <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
        </div>
      ) : !view ? (
        <div className="flex flex-col items-center gap-3 py-8 text-center">
          <p className="text-site-red text-sm">{loadError ?? 'Не удалось поговорить с владельцем порта'}</p>
          {characterId && (
            <button type="button" className="btn-line" onClick={() => void load()}>
              Повторить
            </button>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-4 min-w-0">
          <section className="flex flex-col gap-1 min-w-0">
            <h3 className="gold-text text-base sm:text-lg font-medium break-words">
              Верфь{view.port.name ? ` «${view.port.name}»` : ''}
            </h3>
            <p className="text-white/60 text-xs sm:text-sm">
              Купленный здесь корабль приписан к этому порту: здесь же его восстанавливают, если он затонет.
            </p>
            <p className="text-white/50 text-xs">
              У вас: <span className="text-gold">{format(view.balance)}</span>
            </p>
          </section>

          {/* Classes for sale */}
          <section className="flex flex-col gap-2">
            <h3 className="gold-text text-sm sm:text-base font-medium uppercase tracking-wide">Корабли на продажу</h3>
            {!view.can_buy && view.reason && <p className="text-white/50 text-xs sm:text-sm break-words">{view.reason}</p>}
            {view.classes.length === 0 ? (
              <p className="text-white/50 text-sm">Сейчас продавать нечего.</p>
            ) : (
              <ul className="grid grid-cols-1 md:grid-cols-2 gap-2">
                {view.classes.map((c) => (
                  <li
                    key={c.id}
                    className="flex flex-col gap-2.5 rounded-card border border-white/10 bg-white/[0.03] px-3 py-3 min-w-0"
                  >
                    <div className="flex items-baseline justify-between gap-2 min-w-0">
                      <span className="text-white text-sm sm:text-base font-medium break-words">{c.name}</span>
                      <span className="text-gold text-sm shrink-0">{format(c.price)}</span>
                    </div>
                    <div className="grid grid-cols-3 gap-x-3 gap-y-2">
                      <Stat label="Корпус" value={c.hull_max} />
                      <Stat label="Пассажиры" value={c.capacity} />
                      <Stat label="Мин. команда" value={c.min_crew} />
                      <Stat label="Мест матросам" value={c.crew_slots} />
                      <Stat label="Трюм" value={c.cargo_capacity} />
                      <Stat label="Зона за" value={`${c.zone_minutes} мин`} />
                    </div>
                    <p className="text-white/45 text-xs">
                      Без команды не меньше {c.min_crew} (с вами) корабль не выйдет из порта — нехватку закрывают
                      игроки или нанятые матросы-НПС.
                    </p>
                    <button
                      type="button"
                      className="btn-blue w-full sm:w-auto sm:self-end !px-5 disabled:opacity-40 disabled:cursor-not-allowed"
                      disabled={!view.can_buy || busy || view.balance < c.price}
                      title={view.balance < c.price ? 'Не хватает марок' : undefined}
                      onClick={() => {
                        setActionError(null);
                        setPending({ kind: 'buy', offer: c });
                      }}
                    >
                      Купить
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* My ships: repair / restore */}
          <section className="flex flex-col gap-2">
            <h3 className="gold-text text-sm sm:text-base font-medium uppercase tracking-wide">Мои корабли</h3>
            {view.my_ships.length === 0 ? (
              <p className="text-white/50 text-sm">У вас пока нет корабля.</p>
            ) : (
              <ul className="flex flex-col gap-2">
                {view.my_ships.map((s) => (
                  <li
                    key={s.id}
                    className="flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-3 rounded-card border border-gold/30 bg-gold/[0.04] px-3 py-2.5 min-w-0"
                  >
                    <div className="flex flex-col gap-1 min-w-0 flex-1">
                      <span className="text-white text-sm font-medium break-words">
                        «{s.name}»
                        <span className="text-white/50 font-normal">
                          {s.class_name ? ` · ${s.class_name}` : ''} · {STATUS_LABELS[s.status] ?? s.status}
                          {!s.here && s.status !== 'sunk' ? ', не в этом порту' : ''}
                        </span>
                      </span>
                      {s.status !== 'sunk' && <ShipHull hull={s.hull} hullMax={s.hull_max} />}
                      {s.status === 'sunk' && s.restore_ready_at && (
                        <span className="text-stat-energy text-xs">
                          <RemainingText
                            until={s.restore_ready_at}
                            prefix="Восстановление оплачено, готов через"
                            doneText="Восстановление вот-вот закончится"
                            onDone={() => void load()}
                          />
                        </span>
                      )}
                      {s.status === 'sunk' && !s.restore_ready_at && s.restore_cost == null && (
                        <span className="text-white/45 text-xs">Восстановить корабль можно только в порту приписки.</span>
                      )}
                    </div>
                    {s.repair_cost != null && (
                      <button
                        type="button"
                        className="btn-line w-full sm:w-auto shrink-0 disabled:opacity-40 disabled:cursor-not-allowed"
                        disabled={busy}
                        onClick={() => {
                          setActionError(null);
                          setPending({ kind: 'repair', ship: s });
                        }}
                      >
                        Починить · {format(s.repair_cost, true)}
                      </button>
                    )}
                    {s.restore_cost != null && (
                      <button
                        type="button"
                        className="btn-line w-full sm:w-auto shrink-0 disabled:opacity-40 disabled:cursor-not-allowed"
                        disabled={busy}
                        onClick={() => {
                          setActionError(null);
                          setPending({ kind: 'restore', ship: s });
                        }}
                      >
                        Восстановить · {format(s.restore_cost, true)}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          {actionError && <p className="text-site-red text-xs sm:text-sm break-words">{actionError}</p>}
          {gateHint && <p className="text-white/60 text-xs sm:text-sm">{NPC_DIALOGUE_HINT_PORT_OWNER}</p>}
        </div>
      )}

      <ModalShell
        open={pending !== null}
        onClose={() => !busy && setPending(null)}
        title={pendingTitle}
        size="sm"
        dismissible={!busy}
        footer={
          <>
            <button
              type="button"
              className="btn-line w-full sm:w-auto sm:max-w-[160px]"
              disabled={busy}
              onClick={() => setPending(null)}
            >
              Отмена
            </button>
            <button
              type="button"
              className="btn-blue w-full sm:w-auto disabled:opacity-40 disabled:cursor-not-allowed"
              disabled={busy || (pending?.kind === 'buy' && !nameValid)}
              onClick={() => pending && void run(pending)}
            >
              {busy ? 'Минутку...' : pending?.kind === 'buy' ? 'Купить' : pending?.kind === 'repair' ? 'Починить' : 'Оплатить'}
            </button>
          </>
        }
      >
        {pending?.kind === 'buy' && (
          <div className="flex flex-col gap-3">
            <p className="text-white/80 text-sm break-words">
              {pending.offer.name} за <span className="text-gold">{format(pending.offer.price)}</span>. Порт приписки —{' '}
              «{view?.port.name ?? 'этот порт'}».
            </p>
            <label className="flex flex-col gap-1 text-xs text-white/60">
              Название корабля
              <input
                type="text"
                className="input-underline text-sm"
                value={shipName}
                maxLength={NAME_MAX}
                placeholder="Например, «Морская дева»"
                autoFocus
                onChange={(e) => setShipName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && nameValid && !busy) void run(pending);
                }}
              />
            </label>
            {trimmedName.length > 0 && !nameValid && (
              <p className="text-site-red text-xs">Название — от {NAME_MIN} до {NAME_MAX} символов.</p>
            )}
          </div>
        )}
        {pending?.kind === 'repair' && (
          <p className="text-white/80 text-sm break-words">
            Починить «{pending.ship.name}» до полной прочности за{' '}
            <span className="text-gold">{format(pending.ship.repair_cost ?? 0)}</span>?
          </p>
        )}
        {pending?.kind === 'restore' && (
          <p className="text-white/80 text-sm break-words">
            Поднять со дна и восстановить «{pending.ship.name}» за{' '}
            <span className="text-gold">{format(pending.ship.restore_cost ?? 0)}</span>? Корабль будет готов в этом
            порту не сразу — работа займёт время.
          </p>
        )}
      </ModalShell>
    </ModalShell>
  );
};

export default ShipyardModal;
