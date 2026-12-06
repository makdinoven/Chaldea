import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import {
  announceSeaNotice,
  buyOwnedTicket,
  fetchOwnedCard,
  joinOwnedCrew,
  leaveOwnedCrew,
  seaErrorMessage,
} from '../../../../api/sea';
import { useCurrency } from '../../../../hooks/useCurrency';
import { useAppSelector } from '../../../../redux/store';
import type { OwnedShipCard } from '../../../../types/sea';
import ModalShell from '../../../CommonComponents/ModalShell/ModalShell';
import ShipHull from '../ShipHull';

interface OwnedShipModalProps {
  shipId: number;
  /** Shown while the card loads. */
  shipName: string;
  onClose: () => void;
}

type Pending = 'ticket' | 'join' | 'leave';

const PASS_LABELS: Record<string, string> = {
  ticket: 'У вас билет на этот рейс',
  sailor: 'Вы в команде этого корабля',
  stowaway: 'Вы пытаетесь пробраться на борт зайцем',
};

/**
 * FEAT-217 — a player's own ship at the pier (opened from «У причала»): the owner, the hull, the declared voyage and
 * the ticket price; buy a ticket (the fare is held until arrival), join / leave the crew. Boarding is by a post from
 * the port, like on line ships.
 */
const OwnedShipModal = ({ shipId, shipName, onClose }: OwnedShipModalProps) => {
  const characterId = useAppSelector((s) => s.user.character?.id ?? null) as number | null;
  const { format } = useCurrency();

  const [card, setCard] = useState<OwnedShipCard | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const busyRef = useRef(false);

  const load = useCallback(async () => {
    if (!characterId) {
      setLoading(false);
      setLoadError('Нужен персонаж, чтобы подойти к кораблю');
      return;
    }
    setLoading(true);
    try {
      const res = await fetchOwnedCard(shipId, characterId);
      setCard(res);
      setLoadError(null);
    } catch (err) {
      const text = seaErrorMessage(err, 'Не удалось узнать о корабле');
      setCard(null);
      setLoadError(text);
      toast.error(text);
    } finally {
      setLoading(false);
    }
  }, [shipId, characterId]);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (p: Pending) => {
    if (busyRef.current || !characterId) return;
    busyRef.current = true;
    setBusy(true);
    setActionError(null);
    try {
      if (p === 'ticket') {
        await buyOwnedTicket(shipId, characterId);
        toast.success('Билет куплен — поднимитесь на борт постом до отплытия');
      } else if (p === 'join') {
        await joinOwnedCrew(shipId, characterId);
        toast.success('Вы в команде — поднимитесь на палубу постом до отплытия');
      } else {
        await leaveOwnedCrew(shipId, characterId);
        toast.success('Вы ушли из команды');
      }
      setPending(null);
      // The port page refetches: the passage to the deck opens / closes.
      announceSeaNotice({ event: `own_${p}`, ship_id: shipId, character_id: characterId });
      await load();
    } catch (err) {
      const text = seaErrorMessage(err, 'Не удалось договориться с капитаном');
      setActionError(text);
      toast.error(text);
      setPending(null);
      void load();
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const icon = (
    <div className="gold-outline w-9 h-9 rounded-full bg-black/40 shrink-0 flex items-center justify-center text-lg" aria-hidden>
      ⛵
    </div>
  );
  const inCrew = card?.my_pass?.kind === 'sailor';

  return (
    <ModalShell open onClose={onClose} title={`Корабль «${card?.name ?? shipName}»`} size="md" icon={icon} dismissible={!busy}>
      {loading && !card ? (
        <div className="flex items-center justify-center py-12">
          <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
        </div>
      ) : !card ? (
        <div className="flex flex-col items-center gap-3 py-8 text-center">
          <p className="text-site-red text-sm">{loadError ?? 'Не удалось узнать о корабле'}</p>
          {characterId && (
            <button type="button" className="btn-line" onClick={() => void load()}>
              Повторить
            </button>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-4 min-w-0">
          <section className="flex flex-col gap-1.5 min-w-0 text-xs sm:text-sm">
            <p className="text-white/80 break-words">
              {card.class_name ?? 'Корабль'} · капитан и владелец:{' '}
              <span className="text-white">{card.owner_name ?? '—'}</span>
            </p>
            <ShipHull hull={card.hull} hullMax={card.hull_max} />
            <p className="text-white/80 break-words">
              {card.voyage_port ? (
                <>
                  Рейс: «{card.docked_port?.name ?? 'здесь'}» → <span className="text-gold">«{card.voyage_port.name}»</span>
                </>
              ) : (
                <span className="text-white/50">Капитан ещё не объявил рейс.</span>
              )}
            </p>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-white/60 text-xs">
              {card.voyage_port && (
                <span>
                  Билет: <span className="text-gold">{card.ticket_price > 0 ? format(card.ticket_price) : 'бесплатно'}</span>
                </span>
              )}
              <span className={card.seats_left > 0 ? 'text-stat-energy' : 'text-site-red'}>
                {card.seats_left > 0 ? `Мест: ${card.seats_left}` : 'Мест нет'}
              </span>
              <span>Мест в команде: {card.crew_slots_left}</span>
              <span>
                У вас: <span className="text-gold">{format(card.balance)}</span>
              </span>
            </div>
          </section>

          {card.is_owner ? (
            <p className="text-site-blue text-sm">Это ваш корабль — управлять им можно с палубы, на мостике.</p>
          ) : (
            <>
              {card.my_pass && (
                <p className="text-stat-energy text-sm break-words">{PASS_LABELS[card.my_pass.kind] ?? 'У вас есть место на борту'}</p>
              )}
              <section className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div className="flex flex-col gap-2 rounded-card border border-white/10 bg-white/[0.03] px-3 py-2.5 min-w-0">
                  <span className="text-white text-sm font-medium">Билет на рейс</span>
                  <span className="text-white/60 text-xs">
                    Деньги ждут прибытия: дошли до порта назначения — их получает капитан, не дошли (корабль затонул
                    или сменил рейс) — вернутся вам.
                  </span>
                  {!card.can_buy && card.reason && <span className="text-white/45 text-xs break-words">{card.reason}</span>}
                  <button
                    type="button"
                    className="btn-blue w-full mt-auto disabled:opacity-40 disabled:cursor-not-allowed"
                    disabled={!card.can_buy || busy}
                    onClick={() => {
                      setActionError(null);
                      setPending('ticket');
                    }}
                  >
                    Купить билет
                  </button>
                </div>
                <div className="flex flex-col gap-2 rounded-card border border-white/10 bg-white/[0.03] px-3 py-2.5 min-w-0">
                  <span className="text-white text-sm font-medium">Команда</span>
                  <span className="text-white/60 text-xs">
                    Матрос плывёт бесплатно, пока не уйдёт из команды или капитан его не спишет. В абордаже команда
                    дерётся вместе с капитаном.
                  </span>
                  {!inCrew && !card.can_join && card.join_reason && (
                    <span className="text-white/45 text-xs break-words">{card.join_reason}</span>
                  )}
                  {inCrew ? (
                    <button
                      type="button"
                      className="btn-line w-full mt-auto disabled:opacity-40 disabled:cursor-not-allowed"
                      disabled={busy}
                      onClick={() => {
                        setActionError(null);
                        setPending('leave');
                      }}
                    >
                      Уйти из команды
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="btn-line w-full mt-auto disabled:opacity-40 disabled:cursor-not-allowed"
                      disabled={!card.can_join || busy}
                      onClick={() => {
                        setActionError(null);
                        setPending('join');
                      }}
                    >
                      Вступить в команду
                    </button>
                  )}
                </div>
              </section>
              <p className="text-white/45 text-xs">
                На борт поднимаются постом из порта. Не успели до отплытия — билет сгорает, деньги получает капитан.
              </p>
            </>
          )}

          {actionError && <p className="text-site-red text-xs sm:text-sm break-words">{actionError}</p>}
        </div>
      )}

      <ModalShell
        open={pending !== null}
        onClose={() => !busy && setPending(null)}
        title={pending === 'ticket' ? 'Купить билет?' : pending === 'join' ? 'Вступить в команду?' : 'Уйти из команды?'}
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
              className="btn-blue w-full sm:w-auto"
              disabled={busy}
              onClick={() => pending && void run(pending)}
            >
              {busy ? 'Минутку...' : pending === 'ticket' ? 'Купить' : pending === 'join' ? 'Вступить' : 'Уйти'}
            </button>
          </>
        }
      >
        {pending === 'ticket' && card && (
          <ul className="flex flex-col gap-1.5 text-white/80 text-sm list-disc pl-5">
            <li>
              Билет до «{card.voyage_port?.name ?? 'порта назначения'}» стоит{' '}
              <span className="text-gold">{format(card.ticket_price)}</span>.
            </li>
            <li>Поднимитесь на борт постом до отплытия — опоздавший теряет билет.</li>
            <li>Корабль не дошёл до порта назначения — деньги вернутся.</li>
          </ul>
        )}
        {pending === 'join' && (
          <ul className="flex flex-col gap-1.5 text-white/80 text-sm list-disc pl-5">
            <li>Вы плывёте бесплатно, пока остаётесь в команде.</li>
            <li>Если капитан пойдёт на абордаж, вы будете драться вместе с ним — пиратство преступление.</li>
          </ul>
        )}
        {pending === 'leave' && (
          <p className="text-white/80 text-sm">Если вы на палубе, вас высадят на берег в этом порту.</p>
        )}
      </ModalShell>
    </ModalShell>
  );
};

export default OwnedShipModal;
