import { useEffect, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../../api/api';
import { NPC_ROLE_LABELS } from '../../../constants/npc';
import { useAppSelector } from '../../../redux/store';
import useNpcAttack from '../../../hooks/useNpcAttack';
import NpcDialogueModal from './NpcDialogueModal';
import NpcShopModal from './NpcShopModal';
import NpcQuestsModal from './NpcQuestsModal';
import NpcAuctionModal from './NpcAuctionModal';
import BankModal from './BankModal/BankModal';
import MintModal from './MintModal/MintModal';
import FenceModal from './FenceModal/FenceModal';
import GuildModal from './GuildModal/GuildModal';
import CaravaneerModal from './CaravaneerModal/CaravaneerModal';
import CaptainModal from './CaptainModal/CaptainModal';
import CustomsOfficerModal from './CustomsOfficerModal/CustomsOfficerModal';
import ShipyardModal from './ShipyardModal/ShipyardModal';
import QuartermasterModal from './QuartermasterModal/QuartermasterModal';
import { QM_SILENT_TEXT, probeQuartermaster, type QuartermasterProbeState } from '../../../api/factions';
import TeleportMenu from './TeleportMenu';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';

interface NpcDetail {
  id: number;
  name: string;
  avatar: string | null;
  level: number;
  class_name: string | null;
  race_name: string | null;
  npc_role: string | null;
  biography: string | null;
  personality: string | null;
  sex: string | null;
  age: number | null;
}

interface NpcProfileModalProps {
  npcId: number;
  onClose: () => void;
  isCharacterHere?: boolean;
}

const NpcProfileModal = ({ npcId, onClose, isCharacterHere = false }: NpcProfileModalProps) => {
  const [npc, setNpc] = useState<NpcDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [hasDialogue, setHasDialogue] = useState(false);
  const [dialogueOpen, setDialogueOpen] = useState(false);
  const [hasShop, setHasShop] = useState(false);
  const [shopOpen, setShopOpen] = useState(false);
  const [hasQuests, setHasQuests] = useState(false);
  const [questsOpen, setQuestsOpen] = useState(false);
  const [auctionOpen, setAuctionOpen] = useState(false);
  const [bankOpen, setBankOpen] = useState(false);
  const [mintOpen, setMintOpen] = useState(false);
  const [fenceOpen, setFenceOpen] = useState(false);
  const [guildOpen, setGuildOpen] = useState(false);
  /** FEAT-212: «Караванщик» — hiring on as a caravan escort. */
  const [caravaneerOpen, setCaravaneerOpen] = useState(false);
  const [captainOpen, setCaptainOpen] = useState(false);
  const [customsOpen, setCustomsOpen] = useState(false);
  /** FEAT-217: «Владелец порта» — the shipyard (buy / repair / restore own ships). */
  const [shipyardOpen, setShipyardOpen] = useState(false);
  /** FEAT-206: faction quartermaster binding as seen by this character (none / silent / open). */
  const [qmState, setQmState] = useState<QuartermasterProbeState>('none');
  const [qmOpen, setQmOpen] = useState(false);
  const [qmSilentShown, setQmSilentShown] = useState(false);
  /** The teleport dialog sits on top of this one and owns Escape while open. */
  const [teleportOpen, setTeleportOpen] = useState(false);
  const characterId = useAppSelector((state) => state.user.character?.id) as number | null;
  const [npcNameForAttack, setNpcNameForAttack] = useState('');
  const { attacking, handleAttack, lockedHint: attackLockedHint } = useNpcAttack({
    npcId,
    npcName: npcNameForAttack,
    currentCharacterId: characterId,
  });

  useEffect(() => {
    const fetchNpc = async () => {
      try {
        const res = await axios.get<NpcDetail>(`${BASE_URL}/characters/${npcId}/short_info`);
        setNpc(res.data);
        setNpcNameForAttack(res.data.name);
      } catch {
        toast.error('Не удалось загрузить данные НПС');
        onClose();
      } finally {
        setLoading(false);
      }
    };
    fetchNpc();
  }, [npcId, onClose]);

  // Check if NPC has a dialogue tree
  useEffect(() => {
    const checkDialogue = async () => {
      try {
        await axios.get(`${BASE_URL}/locations/npcs/${npcId}/dialogue`);
        setHasDialogue(true);
      } catch {
        setHasDialogue(false);
      }
    };
    checkDialogue();
  }, [npcId]);

  // Check if NPC has a shop
  useEffect(() => {
    const checkShop = async () => {
      try {
        const res = await axios.get(`${BASE_URL}/locations/npcs/${npcId}/shop`);
        setHasShop(Array.isArray(res.data) && res.data.length > 0);
      } catch {
        setHasShop(false);
      }
    };
    checkShop();
  }, [npcId]);

  // Check if NPC has quests (available OR dialogue-only)
  useEffect(() => {
    const checkQuests = async () => {
      try {
        const [questsRes, dqRes, turnInsRes] = await Promise.allSettled([
          characterId
            ? axios.get(`${BASE_URL}/locations/npcs/${npcId}/quests`, { params: { character_id: characterId } })
            : Promise.resolve({ data: [] }),
          axios.get<number[]>(`${BASE_URL}/locations/npcs/${npcId}/dialogue-quest-ids`),
          // FEAT-219: an NPC that only takes quests back still needs the «Задания» button
          characterId
            ? axios.get(`${BASE_URL}/locations/npcs/${npcId}/turn-ins`, { params: { character_id: characterId } })
            : Promise.resolve({ data: [] }),
        ]);
        const hasAvailable = questsRes.status === 'fulfilled' && Array.isArray(questsRes.value.data) && questsRes.value.data.length > 0;
        const hasDialogueQuests = dqRes.status === 'fulfilled' && Array.isArray(dqRes.value.data) && dqRes.value.data.length > 0;
        const hasTurnIns = turnInsRes.status === 'fulfilled' && Array.isArray(turnInsRes.value.data) && turnInsRes.value.data.length > 0;
        setHasQuests(hasAvailable || hasDialogueQuests || hasTurnIns);
      } catch {
        setHasQuests(false);
      }
    };
    checkQuests();
  }, [npcId, characterId]);

  // FEAT-206: is this NPC a faction quartermaster for this character? (secret factions answer «silent» or «none»)
  useEffect(() => {
    if (!characterId) {
      setQmState('none');
      return;
    }
    let alive = true;
    probeQuartermaster(npcId, characterId)
      .then((state) => {
        if (alive) setQmState(state);
      })
      .catch(() => {
        // No quartermaster button when the check fails — same as the other capability checks above.
        if (alive) setQmState('none');
      });
    return () => {
      alive = false;
    };
  }, [npcId, characterId]);

  const roleLabel = npc?.npc_role ? (NPC_ROLE_LABELS[npc.npc_role] || npc.npc_role) : null;

  if (bankOpen && npc) {
    return (
      <BankModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setBankOpen(false)}
      />
    );
  }

  if (mintOpen && npc) {
    return (
      <MintModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setMintOpen(false)}
      />
    );
  }

  if (fenceOpen && npc) {
    return (
      <FenceModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setFenceOpen(false)}
      />
    );
  }

  if (guildOpen && npc) {
    return (
      <GuildModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setGuildOpen(false)}
      />
    );
  }

  if (caravaneerOpen && npc) {
    return (
      <CaravaneerModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setCaravaneerOpen(false)}
      />
    );
  }

  if (captainOpen && npc) {
    return (
      <CaptainModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setCaptainOpen(false)}
      />
    );
  }

  if (customsOpen && npc) {
    return (
      <CustomsOfficerModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setCustomsOpen(false)}
      />
    );
  }

  if (shipyardOpen && npc) {
    return (
      <ShipyardModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setShipyardOpen(false)}
      />
    );
  }

  if (qmOpen && npc) {
    return (
      <QuartermasterModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setQmOpen(false)}
      />
    );
  }

  if (auctionOpen && npc) {
    return (
      <NpcAuctionModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setAuctionOpen(false)}
      />
    );
  }

  if (questsOpen && npc) {
    return (
      <NpcQuestsModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setQuestsOpen(false)}
      />
    );
  }

  if (shopOpen && npc) {
    return (
      <NpcShopModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setShopOpen(false)}
      />
    );
  }

  if (dialogueOpen && npc) {
    return (
      <NpcDialogueModal
        npcId={npc.id}
        npcName={npc.name}
        npcAvatar={npc.avatar}
        onClose={() => setDialogueOpen(false)}
        // FEAT-218: the dialogue action «Открыть магазин» swaps the dialogue for this NPC's shop
        onOpenShop={() => {
          setDialogueOpen(false);
          setShopOpen(true);
        }}
      />
    );
  }

  return (
    <ModalShell open onClose={onClose} title={npc?.name} size="md" dismissible={!teleportOpen}>
      {loading ? (
        <div className="flex items-center justify-center py-12">
          <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
        </div>
      ) : npc ? (
        <div className="flex flex-col items-center gap-4">
          {/* Avatar */}
          <div className="gold-outline relative w-28 h-28 sm:w-32 sm:h-32 rounded-full overflow-hidden bg-black/40 shrink-0">
            {npc.avatar ? (
              <img src={npc.avatar} alt={npc.name} className="w-full h-full object-cover" />
            ) : (
              <div className="w-full h-full flex items-center justify-center text-white/20">
                <svg xmlns="http://www.w3.org/2000/svg" className="w-12 h-12" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
                </svg>
              </div>
            )}
          </div>

          {/* Role badge */}
          {roleLabel && (
            <span className="px-3 py-1 rounded-full bg-gold/20 text-gold text-xs sm:text-sm font-medium uppercase tracking-wide">
              {roleLabel}
            </span>
          )}

          {/* Info grid */}
          <div className="w-full grid grid-cols-2 sm:grid-cols-3 gap-3 mt-2">
            <div className="flex flex-col items-center gap-1 bg-white/5 rounded-card p-3">
              <span className="text-white/50 text-xs uppercase">Уровень</span>
              <span className="text-white text-sm font-medium">{npc.level}</span>
            </div>
            {npc.class_name && (
              <div className="flex flex-col items-center gap-1 bg-white/5 rounded-card p-3">
                <span className="text-white/50 text-xs uppercase">Класс</span>
                <span className="text-white text-sm font-medium">{npc.class_name}</span>
              </div>
            )}
            {npc.race_name && (
              <div className="flex flex-col items-center gap-1 bg-white/5 rounded-card p-3">
                <span className="text-white/50 text-xs uppercase">Раса</span>
                <span className="text-white text-sm font-medium">{npc.race_name}</span>
              </div>
            )}
            {npc.sex && (
              <div className="flex flex-col items-center gap-1 bg-white/5 rounded-card p-3">
                <span className="text-white/50 text-xs uppercase">Пол</span>
                <span className="text-white text-sm font-medium">
                  {npc.sex === 'male' ? 'Мужской' : npc.sex === 'female' ? 'Женский' : 'Бесполый'}
                </span>
              </div>
            )}
            {npc.age !== null && npc.age !== undefined && (
              <div className="flex flex-col items-center gap-1 bg-white/5 rounded-card p-3">
                <span className="text-white/50 text-xs uppercase">Возраст</span>
                <span className="text-white text-sm font-medium">{npc.age}</span>
              </div>
            )}
          </div>

          {/* Biography */}
          {npc.biography && (
            <div className="w-full mt-2">
              <h3 className="text-white/50 text-xs font-medium uppercase tracking-wide mb-2">Биография</h3>
              <p className="text-white/80 text-sm leading-relaxed">{npc.biography}</p>
            </div>
          )}

          {/* Personality */}
          {npc.personality && (
            <div className="w-full mt-2">
              <h3 className="text-white/50 text-xs font-medium uppercase tracking-wide mb-2">Характер</h3>
              <p className="text-white/80 text-sm leading-relaxed">{npc.personality}</p>
            </div>
          )}

          {/* Talk button */}
          {hasDialogue && isCharacterHere && (
            <button
              onClick={() => setDialogueOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
              </svg>
              Поговорить
            </button>
          )}

          {/* Trade button */}
          {hasShop && isCharacterHere && (
            <button
              onClick={() => setShopOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M3 3h2l.4 2M7 13h10l4-8H5.4M7 13L5.4 5M7 13l-2.293 2.293c-.63.63-.184 1.707.707 1.707H17m0 0a2 2 0 100 4 2 2 0 000-4zm-8 2a2 2 0 100 4 2 2 0 000-4z" />
              </svg>
              Торговля
            </button>
          )}

          {/* Auction button */}
          {npc.npc_role === 'auctioneer' && isCharacterHere && (
            <button
              onClick={() => setAuctionOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M3 6l3 1m0 0l-3 9a5.002 5.002 0 006.001 0M6 7l3 9M6 7l6-2m6 2l3-1m-3 1l3 9a5.002 5.002 0 01-6.001 0M18 7l-3 9m-3-6v10" />
              </svg>
              Аукцион
            </button>
          )}

          {/* Bank button — banker NPCs, character in the same location (FEAT-184) */}
          {npc.npc_role === 'banker' && isCharacterHere && characterId && (
            <button
              onClick={() => setBankOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M3 10l9-6 9 6M5 10v8m4-8v8m6-8v8m4-8v8M3 20h18" />
              </svg>
              Банк
            </button>
          )}

          {/* Mint button — minter NPCs (capital only, checked by the server), character in the same location (FEAT-191) */}
          {npc.npc_role === 'minter' && isCharacterHere && characterId && (
            <button
              onClick={() => setMintOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <circle cx="12" cy="12" r="8" />
                <path strokeLinecap="round" strokeLinejoin="round" d="M12 8v8m-2.5-6.5h3.75a1.75 1.75 0 010 3.5h-2.5a1.75 1.75 0 000 3.5H14.5" />
              </svg>
              Монетный двор
            </button>
          )}

          {/* Fence button — «Скупщик» NPCs buy stolen bales, character in the same location (FEAT-211) */}
          {npc.npc_role === 'fence' && isCharacterHere && characterId && (
            <button
              onClick={() => setFenceOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M4 8l8-4 8 4v8l-8 4-8-4V8zm0 0l8 4m0 0l8-4m-8 4v8" />
              </svg>
              Сбыть краденое
            </button>
          )}

          {/* Guild button — «Гильдия торговцев» NPCs, character in the same location (FEAT-193) */}
          {npc.npc_role === 'guild' && isCharacterHere && characterId && (
            <button
              onClick={() => setGuildOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4" />
              </svg>
              Гильдия торговцев
            </button>
          )}

          {/* Caravans button — «Караванщик» NPCs hire caravan escorts, character in the same location (FEAT-212) */}
          {npc.npc_role === 'caravaneer' && isCharacterHere && characterId && (
            <button
              onClick={() => setCaravaneerOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M3 17h2m14 0h2M5 17a2 2 0 104 0m-4 0a2 2 0 114 0m6 0a2 2 0 104 0m-4 0a2 2 0 114 0M9 17h6M3 13h18M5 13V8a2 2 0 012-2h10a2 2 0 012 2v5" />
              </svg>
              Караваны
            </button>
          )}

          {/* Ship button — a «Капитан» NPC sells passage on his ship, in the port or on the deck (FEAT-213) */}
          {npc.npc_role === 'captain' && isCharacterHere && characterId && (
            <button
              onClick={() => setCaptainOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <span aria-hidden className="text-lg leading-none">⚓</span>
              Корабль
            </button>
          )}

          {/* Customs button — a «Таможенник» NPC at a customs post takes on customs officers (FEAT-216) */}
          {npc.npc_role === 'customs' && isCharacterHere && characterId && (
            <button
              onClick={() => setCustomsOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <span aria-hidden className="text-lg leading-none">🛃</span>
              Таможня
            </button>
          )}

          {/* Shipyard button — a «Владелец порта» NPC sells, repairs and restores own ships (FEAT-217) */}
          {npc.npc_role === 'port_owner' && isCharacterHere && characterId && (
            <button
              onClick={() => setShipyardOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <span aria-hidden className="text-lg leading-none">⛵</span>
              Верфь
            </button>
          )}

          {/* Quartermaster — a faction NPC (FEAT-206); a secret faction's one is silent to outsiders */}
          {qmState !== 'none' && isCharacterHere && characterId && (
            <>
              <button
                onClick={() => (qmState === 'open' ? setQmOpen(true) : setQmSilentShown(true))}
                className="
                  mt-2 w-full px-6 py-3 rounded-card
                  border border-gold/50 bg-gold/10
                  text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                  hover:bg-gold/20 hover:border-gold/80
                  transition-all duration-200
                  flex items-center justify-center gap-2
                "
              >
                <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M5 21V4m0 0h11l-2 4 2 4H5" />
                </svg>
                Интендант
              </button>
              {qmState === 'silent' && qmSilentShown && (
                <p className="w-full -mt-1 text-center text-white/60 text-sm italic">{QM_SILENT_TEXT}</p>
              )}
            </>
          )}

          {/* Teleport button — only for teleport_master NPCs and present characters */}
          {npc.npc_role === 'teleport_master' && isCharacterHere && (
            <TeleportMenu npcId={npc.id} npcName={npc.name} onOpenChange={setTeleportOpen} />
          )}

          {/* Quests button */}
          {hasQuests && isCharacterHere && (
            <button
              onClick={() => setQuestsOpen(true)}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-gold/50 bg-gold/10
                text-gold text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-gold/20 hover:border-gold/80
                transition-all duration-200
                flex items-center justify-center gap-2
              "
            >
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4" />
              </svg>
              Задания
            </button>
          )}

          {/* Attack button */}
          {characterId && isCharacterHere && attackLockedHint && (
            /* FEAT-237 stage 3 (Q6): the attack is locked until an «Нападение на НПС» post */
            <p className="mt-2 text-center text-xs text-gold/80 leading-snug">{attackLockedHint}</p>
          )}
          {characterId && isCharacterHere && (
            <button
              onClick={handleAttack}
              disabled={attacking || attackLockedHint !== null}
              className="
                mt-2 w-full px-6 py-3 rounded-card
                border border-site-red/50 bg-site-red/10
                text-site-red text-sm sm:text-base font-medium uppercase tracking-wide
                hover:bg-site-red/20 hover:border-site-red/80
                transition-all duration-200
                flex items-center justify-center gap-2
                disabled:opacity-50 disabled:cursor-not-allowed
              "
            >
              {attacking ? (
                <div className="w-5 h-5 border-2 border-site-red/30 border-t-site-red rounded-full animate-spin" />
              ) : (
                <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M13 10V3L4 14h7v7l9-11h-7z" />
                </svg>
              )}
              {attacking ? 'Атака...' : 'Напасть'}
            </button>
          )}
        </div>
      ) : null}
    </ModalShell>
  );
};

export default NpcProfileModal;
