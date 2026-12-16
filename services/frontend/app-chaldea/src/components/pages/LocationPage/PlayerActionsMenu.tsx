import { useState, useRef, useEffect, type CSSProperties, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { motion } from 'motion/react';
import toast from 'react-hot-toast';
import axios from 'axios';
import { attackPlayer } from '../../../api/pvp';
import { proposeTrade } from '../../../api/trade';
import { invitePlayer } from '../../../api/squads';
import DuelInviteModal from './DuelInviteModal';
import DeathDuelConfirmModal from './DeathDuelConfirmModal';
import TradeModal from './TradeModal';
import { gateNeededHint, hasOpenGate } from './gateConstants';
import { useLocationInteraction } from './LocationInteractionContext';

const DEATH_DUEL_MIN_LEVEL = 30;
/** Tailwind `sm` — below it the menu is a bottom sheet. */
const SM_BREAKPOINT_PX = 640;
/** `w-64` */
const MENU_WIDTH_PX = 256;
const MENU_EDGE_GAP_PX = 8;
/** Room above the button needed to open the menu upwards. */
const MENU_MIN_ROOM_PX = 320;

interface PlayerActionsMenuProps {
  targetCharacterId: number;
  targetUserId: number;
  targetName: string;
  targetLevel: number;
  currentCharacterId: number;
  currentCharacterLevel: number;
  locationId: number;
  locationMarkerType: string;
  isCharacterHere?: boolean;
  onActionComplete?: () => void;
}

const errorDetail = (err: unknown, fallback: string): string => {
  if (axios.isAxiosError(err)) {
    const detail = err.response?.data?.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
    if (!err.response) return `${fallback}: нет связи с сервером`;
    return `${fallback} (ошибка ${err.response.status})`;
  }
  if (err instanceof Error && err.message) return err.message;
  return fallback;
};

const Spinner = ({ red = false }: { red?: boolean }) => (
  <div
    className={`w-3.5 h-3.5 border-2 rounded-full animate-spin shrink-0 ${
      red ? 'border-site-red/30 border-t-site-red' : 'border-white/30 border-t-white'
    }`}
  />
);

const Icon = ({ d }: { d: string }) => (
  <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
    <path strokeLinecap="round" strokeLinejoin="round" d={d} />
  </svg>
);

const ICON_TRADE = 'M8 7h12m0 0l-4-4m4 4l-4 4m0 6H4m0 0l4 4m-4-4l4-4';
const ICON_DUEL =
  'M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z';
const ICON_DEATH = 'M12 9v2m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z';
const ICON_ATTACK = 'M13 10V3L4 14h7v7l9-11h-7z';
const ICON_SQUAD = 'M18 9v3m0 0v3m0-3h3m-3 0h-3m-2-5a4 4 0 11-8 0 4 4 0 018 0zM3 20a6 6 0 0112 0v1H3v-1z';

interface MenuItemProps {
  label: string;
  icon: ReactNode;
  onClick: () => void;
  /** Q6: a locked item stays visible, greyed out, with the reason under it. */
  lockedHint?: string | null;
  busy?: boolean;
  danger?: boolean;
}

const MenuItem = ({ label, icon, onClick, lockedHint = null, busy = false, danger = false }: MenuItemProps) => {
  const locked = Boolean(lockedHint);
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={locked || busy}
      title={lockedHint ?? undefined}
      className={`dropdown-item w-full text-left min-h-[40px] disabled:cursor-not-allowed ${
        danger && !locked ? 'text-site-red hover:text-site-red' : ''
      } ${locked ? 'opacity-60 hover:bg-transparent' : ''}`}
    >
      <span className="flex items-center gap-2">
        {icon}
        <span className="min-w-0">{label}</span>
      </span>
      {lockedHint && (
        <span className="block mt-0.5 pl-[22px] text-[11px] leading-snug text-gold/80 whitespace-normal break-words">
          {lockedHint}
        </span>
      )}
    </button>
  );
};

/**
 * «Действие» on another player (FEAT-237 stage 3): every interaction needs the
 * initiator's post naming this player — «Обмен» / «Пригласить в отряд» stay open
 * while the character is on the location, «Вызов на бой» / «Нападение на игрока»
 * are spent on use. Items without the gate are shown disabled with a hint (Q6).
 */
const PlayerActionsMenu = ({
  targetCharacterId,
  targetName,
  targetLevel,
  currentCharacterId,
  currentCharacterLevel,
  locationMarkerType,
  isCharacterHere = false,
  onActionComplete,
}: PlayerActionsMenuProps) => {
  const { gateStatus, refetchGates, squadInvitePartyId, squadMemberIds, onSquadChanged } =
    useLocationInteraction();
  const [open, setOpen] = useState(false);
  const [duelModalOpen, setDuelModalOpen] = useState(false);
  const [deathDuelModalOpen, setDeathDuelModalOpen] = useState(false);
  const [attacking, setAttacking] = useState(false);
  const [tradeModalOpen, setTradeModalOpen] = useState(false);
  const [tradeId, setTradeId] = useState<number | null>(null);
  const [proposingTrade, setProposingTrade] = useState(false);
  const [invitingSquad, setInvitingSquad] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const sheetRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  const isSafe = locationMarkerType === 'safe';
  const canDeathDuel =
    !isSafe &&
    currentCharacterLevel >= DEATH_DUEL_MIN_LEVEL &&
    targetLevel >= DEATH_DUEL_MIN_LEVEL;
  // Q5: only a squad leader with a free slot, and only for a player outside any squad.
  const canOfferSquad = squadInvitePartyId !== null && !squadMemberIds.has(targetCharacterId);

  const lockFor = (actionType: string): string | null =>
    hasOpenGate(gateStatus, actionType, targetCharacterId) ? null : gateNeededHint(actionType);

  // Where the menu sits: null = mobile bottom sheet; otherwise fixed coordinates next to the button.
  const [anchor, setAnchor] = useState<CSSProperties | null>(null);
  const toggleMenu = () => {
    if (open) {
      setOpen(false);
      return;
    }
    const rect = buttonRef.current?.getBoundingClientRect();
    if (!rect || window.innerWidth < SM_BREAKPOINT_PX) {
      setAnchor(null);
    } else {
      const left = Math.min(
        Math.max(MENU_EDGE_GAP_PX, rect.left + rect.width / 2 - MENU_WIDTH_PX / 2),
        window.innerWidth - MENU_WIDTH_PX - MENU_EDGE_GAP_PX,
      );
      // Open upwards when there is room above the button, otherwise downwards.
      setAnchor(
        rect.top > MENU_MIN_ROOM_PX
          ? { left, bottom: window.innerHeight - rect.top + MENU_EDGE_GAP_PX }
          : { left, top: rect.bottom + MENU_EDGE_GAP_PX },
      );
    }
    setOpen(true);
  };

  // A fixed menu would drift away from its button on scroll / resize — close it instead.
  useEffect(() => {
    if (!open || anchor === null) return;
    const close = (e: Event) => {
      if (e.target instanceof Node && sheetRef.current?.contains(e.target)) return; // scrolling the menu itself
      setOpen(false);
    };
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => {
      window.removeEventListener('scroll', close, true);
      window.removeEventListener('resize', close);
    };
  }, [open, anchor]);

  // Re-read the gates whenever the menu opens — a post may have just been written.
  useEffect(() => {
    if (open) refetchGates();
  }, [open, refetchGates]);

  // Close dropdown on outside click (inline menu on desktop, bottom sheet on mobile)
  useEffect(() => {
    if (!open) return;
    const handleClickOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (menuRef.current?.contains(target) || sheetRef.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [open]);

  const handleTradeClick = async () => {
    setOpen(false);
    setProposingTrade(true);
    try {
      const result = await proposeTrade(currentCharacterId, targetCharacterId);
      setTradeId(result.trade_id);
      setTradeModalOpen(true);
    } catch (err) {
      toast.error(errorDetail(err, 'Не удалось предложить обмен'));
      refetchGates();
    } finally {
      setProposingTrade(false);
    }
  };

  const handleTradeClose = () => {
    setTradeModalOpen(false);
    setTradeId(null);
    onActionComplete?.();
  };

  const handleAttack = async () => {
    setAttacking(true);
    try {
      await attackPlayer(currentCharacterId, targetCharacterId);
      toast.success(`Заявка на нападение на ${targetName} отправлена — ждём одобрения администратора`);
      setOpen(false);
      onActionComplete?.();
    } catch (err) {
      toast.error(errorDetail(err, 'Не удалось подать заявку на нападение'));
    } finally {
      setAttacking(false);
      refetchGates(); // the pvp gate is spent on a filed request
    }
  };

  const handleSquadInvite = async () => {
    if (squadInvitePartyId === null) return;
    setInvitingSquad(true);
    try {
      await invitePlayer(squadInvitePartyId, targetCharacterId);
      toast.success(`${targetName} приглашён(а) в отряд`);
      setOpen(false);
      onSquadChanged();
      onActionComplete?.();
    } catch (err) {
      toast.error(errorDetail(err, 'Не удалось пригласить в отряд'));
      refetchGates();
    } finally {
      setInvitingSquad(false);
    }
  };

  const handleDuelClick = () => {
    setOpen(false);
    setDuelModalOpen(true);
  };

  const handleDuelComplete = () => {
    setDuelModalOpen(false);
    refetchGates(); // the duel gate is spent on a sent challenge
    onActionComplete?.();
  };

  const handleDeathDuelClick = () => {
    setOpen(false);
    setDeathDuelModalOpen(true);
  };

  const handleDeathDuelComplete = () => {
    setDeathDuelModalOpen(false);
    refetchGates();
    onActionComplete?.();
  };

  const items = isCharacterHere ? (
    <>
      <MenuItem
        label={proposingTrade ? 'Предложение...' : 'Предложить обмен'}
        icon={proposingTrade ? <Spinner /> : <Icon d={ICON_TRADE} />}
        onClick={handleTradeClick}
        lockedHint={lockFor('trade')}
        busy={proposingTrade}
      />
      <MenuItem
        label="Вызвать на тренировочный бой"
        icon={<Icon d={ICON_DUEL} />}
        onClick={handleDuelClick}
        lockedHint={lockFor('duel')}
      />
      {canDeathDuel && (
        <MenuItem
          label="Вызвать на смертельный бой"
          icon={<Icon d={ICON_DEATH} />}
          onClick={handleDeathDuelClick}
          lockedHint={lockFor('duel')}
          danger
        />
      )}
      {!isSafe && (
        <MenuItem
          label={attacking ? 'Атака...' : 'Напасть'}
          icon={attacking ? <Spinner red /> : <Icon d={ICON_ATTACK} />}
          onClick={handleAttack}
          lockedHint={lockFor('pvp')}
          busy={attacking}
          danger
        />
      )}
      {canOfferSquad && (
        <MenuItem
          label={invitingSquad ? 'Приглашение...' : 'Пригласить в отряд'}
          icon={invitingSquad ? <Spinner /> : <Icon d={ICON_SQUAD} />}
          onClick={handleSquadInvite}
          lockedHint={lockFor('party_invite')}
          busy={invitingSquad}
        />
      )}
    </>
  ) : (
    <p className="px-4 py-2 text-xs text-white/60 leading-snug">
      Действия доступны, только когда ваш персонаж находится на этой локации
    </p>
  );

  return (
    <div className="relative" ref={menuRef}>
      <button
        ref={buttonRef}
        onClick={toggleMenu}
        className="btn-line text-[10px] sm:text-xs px-2 py-0.5 sm:px-3 sm:py-1"
      >
        Действие
      </button>

      {/* Rendered into <body>: the «Кто здесь» card clips overflow and its backdrop-filter would
          trap a fixed child. ≥ sm — anchored to the button; < sm (360px+) — a bottom sheet. */}
      {open &&
        createPortal(
          <motion.div
            ref={sheetRef}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.15 }}
            style={anchor ?? undefined}
            className={`dropdown-menu fixed z-[60] max-h-[70vh] overflow-y-auto gold-scrollbar ${
              anchor ? 'w-64' : 'inset-x-2 bottom-2'
            }`}
          >
            <p className="px-4 pt-1 pb-2 text-xs text-white/50 truncate">{targetName}</p>
            {items}
          </motion.div>,
          document.body,
        )}

      {/* Duel Invite Modal */}
      {duelModalOpen && (
        <DuelInviteModal
          targetName={targetName}
          targetLevel={targetLevel}
          battleType="pvp_training"
          initiatorCharacterId={currentCharacterId}
          targetCharacterId={targetCharacterId}
          onComplete={handleDuelComplete}
          onCancel={() => setDuelModalOpen(false)}
        />
      )}

      {/* Death Duel Confirm Modal */}
      {deathDuelModalOpen && (
        <DeathDuelConfirmModal
          targetName={targetName}
          targetLevel={targetLevel}
          targetCharacterId={targetCharacterId}
          currentCharacterId={currentCharacterId}
          onClose={() => setDeathDuelModalOpen(false)}
          onSuccess={handleDeathDuelComplete}
        />
      )}

      {/* Trade Modal */}
      {tradeModalOpen && tradeId !== null && (
        <TradeModal
          tradeId={tradeId}
          currentCharacterId={currentCharacterId}
          targetCharacterName={targetName}
          onClose={handleTradeClose}
        />
      )}
    </div>
  );
};

export default PlayerActionsMenu;
