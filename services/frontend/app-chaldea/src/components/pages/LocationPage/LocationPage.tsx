import { useEffect, useState, useCallback, useMemo, useRef } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import axios from 'axios';
import { BASE_URL } from '../../../api/api';
import { useBodyBackground } from '../../../hooks/useBodyBackground';
import { useAppSelector, useAppDispatch } from '../../../redux/store';
import { setCharacterLocation, getMe } from '../../../redux/slices/userSlice';
import { isStaff } from '../../../utils/permissions';
import { isOwnAccount, SAME_ACCOUNT_HINT } from '../../../utils/sameAccount';
import { parseServerDate } from '../../../utils/serverDate';
import { LocationData, NeighborLocation, NpcInLocation, Post } from './types';
import type {
  HandOverResult,
  PostDeliveryOption,
  PostQuestOption,
  PostQuestOptionsResponse,
  PostSkillOptionsResponse,
  PostSkillUse,
} from './types';
import type { PostGate } from './gateConstants';
import { TARGETLESS_CHIP_ID, TARGETLESS_CHIP_LABEL } from './gateConstants';
import LocationHeader from './LocationHeader';
import LocationTopBar from './LocationTopBar';
import LocationArtView from './LocationArtView';
import PlayersSection from './PlayersSection';
import PostCard from './PostCard';
import PostCreateForm from './PostCreateForm';
import { handOverToasts } from './PostActionsPicker/deliveryChips';
import PostEditModal from './PostEditModal';
import PostVersionHistoryModal from './PostVersionHistoryModal';
import NeighborsSection from './NeighborsSection';
import LootSection from './LootSection';
import PendingInvitationsPanel from './PendingInvitationsPanel';
import PendingPartyInvitesPanel from './PendingPartyInvitesPanel';
import DiscoveriesPanel from './DiscoveriesPanel';
import EnemiesSection from './EnemiesSection';
import CaravanSection from './CaravanSection';
import type { CaravanHere } from '../../../types/caravans';
import { fetchMobsByLocation } from '../../../api/mobs';
import { fetchMobPacksByLocation } from '../../../api/mobPacks';
import { getMyParty, getPartiesOnLocation, type Party, type PartyOnLocation } from '../../../api/squads';
import { LocationInteractionContext, type LocationInteractionValue } from './LocationInteractionContext';
import { selectDungeonsAtLocation } from '../../../redux/slices/dungeonSlice';
import BattlesSection from './BattlesSection';
import useBattleLock from '../../../hooks/useBattleLock';
import useBattlePreview from '../../../hooks/useBattlePreview';
import BattleLockBanner from '../../CommonComponents/BattleLockBanner';
import DungeonEntrance from '../../DungeonPage/DungeonEntrance';
import useGatheringLock from '../../../hooks/useGatheringLock';
import useActivityLock from '../../../hooks/useActivityLock';
import GatheringLockBanner from '../../CommonComponents/GatheringLockBanner';
import GatheringSection from './GatheringSection/GatheringSection';
import HousesSection from './HousesSection';
import RemainingText from '../../CommonComponents/RemainingText';
import CaravanEscortModal from '../../CaravanEscort/CaravanEscortModal';
import { fetchLawJail, type LawJailOut } from '../../../api/law';
import { apiErrorMessage } from '../../../api/errors';
import { SEA_MOVED_EVENTS, fetchDeck, onSeaNotice } from '../../../api/sea';
import ShipDeckHeader from './ShipDeckHeader';
import DockedShips from './DockedShips';
import NpcProfileModal from './NpcProfileModal';
import { fetchLocationLastIds, onNpcAiReply } from '../../../api/npcAi';
import type { QuickMoveResponse } from '../../../types/locationMovements';
import MovementFeed from './MovementFeed';
import type {
  ChoiceGift,
  NpcPurposeIn,
  PendingQuestChoice,
  QuestChoiceIn,
  TalkProgress,
} from '../../../types/npcAi';
import usePendingQuestChoice from './usePendingQuestChoice';
import useOwnChoiceTexts from './useOwnChoiceTexts';
import useNpcTalkStates from './useNpcTalkStates';
import { fetchNpcMarkers, fetchQuestLetters } from '../../../api/questLeads';
import type { NpcMarker, QuestLetterSummary } from '../../../types/questLeads';
import {
  QUEST_UPDATED_EVENT,
  type QuestUpdateEventDetail,
  type QuestUpdateNotice,
} from '../../../types/quests';

/** FEAT-198/203: the law outcome of an entry (move_and_post PostResponse; quick_move — QuickMoveResponse). */
interface LawArrivalResponse {
  law_encounter?: unknown;
  law_slipped?: boolean | null;
}

/** Answer of `move_and_post`: FEAT-257 adds what the decision and the conversation brought. */
interface CreatePostResponse extends LawArrivalResponse {
  quest_update?: QuestUpdateNotice | null;
  choice_gift?: ChoiceGift | null;
  talk_progress?: TalkProgress[];
  /** FEAT-259: items handed over with the post; the post is published whatever they say. */
  hand_overs?: HandOverResult[];
}

/** FEAT-257: the purpose key that opens an NPC's dialogue window (`NpcProfileModal` `initialAction`). */
const DIALOGUE_ACTION = 'chat';
const CHOICE_NOT_HERE_TEXT = 'Решение можно принять, только когда вы рядом с жителем';
const CHOICE_LOCKED_TEXT = 'Сейчас вы не можете писать посты — решение придётся отложить';

const LAW_SLIPPED_TOAST = 'Вы проскользнули мимо стражи';

/** FEAT-204: how often the «НПС» list is re-read so patrolling guards come and go without a reload. */
const NPC_POLL_INTERVAL_MS = 60_000;
const NPC_POLL_ERROR_TOAST = 'Не удалось обновить список НПС';

/** FEAT-249: quest pushes come in bursts — one marker re-read per burst. */
const NPC_MARKERS_DEBOUNCE_MS = 500;
const NPC_MARKERS_ERROR_TOAST = 'Не удалось загрузить метки заданий';

/** FEAT-246: the feed checks for new posts (AI replies included) this often while the tab is visible. */
const FEED_POLL_INTERVAL_MS = 20_000;
/** FEAT-250: character-service reports a move after its commit — re-read the strip once more after this. */
const OWN_MOVE_FEED_DELAY_MS = 1_500;
const FEED_POLL_ERROR_TOAST = 'Не удалось проверить новые посты';
/** FEAT-246: «… обдумывает ответ…» disappears silently after this (failures are invisible by design). */
const AI_REPLY_WAIT_MS = 90_000;

/** FEAT-246: an addressed NPC whose AI reply is awaited after the player's post. */
interface AwaitedReply {
  npcId: number;
  /** Newest post id when the wait started — the reply is a newer post by this NPC. */
  afterPostId: number;
  /** Distinguishes waits for the same NPC (its timeout must not drop a newer one). */
  token: number;
}

/** FEAT-213: a port ↔ deck passage is walked by a post only — the move choice names the direction. */
const PASSAGE_MOVE_LABELS: Record<string, string> = {
  board: 'Подняться на борт постом',
  disembark: 'Сойти на берег постом',
};
const HTTP_NOT_FOUND = 404;

/** Mirrors party-service `PARTY_MAX_SIZE` (leader + 3); the server re-checks on invite. */
const PARTY_MAX_SIZE = 4;

const LocationPage = () => {
  const navigate = useNavigate();
  const dispatch = useAppDispatch();
  const { locationId } = useParams<{ locationId: string }>();
  const [location, setLocation] = useState<LocationData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [quickMoving, setQuickMoving] = useState(false);
  const [showPostForm, setShowPostForm] = useState(false);
  // FEAT-159: the post currently open in the edit modal (null = closed).
  // Held here, not inside PostCard, so the modal is a single instance that
  // survives feed re-renders.
  const [editingPost, setEditingPost] = useState<Post | null>(null);
  /**
   * FEAT-160: the post whose edit history is open (null = closed). Held here
   * for the same reason as `editingPost` — a feed refresh must not unmount the
   * modal while an admin is reading a diff. Only the id is needed; the modal
   * fetches its own data.
   */
  const [historyPostId, setHistoryPostId] = useState<number | null>(null);

  const character = useAppSelector((state) => state.user.character);
  const userId = useAppSelector((state) => state.user.id);
  const userRole = useAppSelector((state) => state.user.role);
  const userIsStaff = isStaff(userRole);
  const { inBattle, battleId } = useBattleLock(character?.id);
  // Enriched banner data (FEAT-152 A4): opponent, round, whose turn.
  // Silent-fail — the banner degrades to its generic variant on error.
  const { preview: battlePreview } = useBattlePreview(inBattle ? battleId : null);
  const { isGathering } = useGatheringLock(character?.id);
  // Combined "the character cannot take voluntary actions" flag — used to
  // gate the post form, quick-move button and neighbor links so that
  // gathering players can't bypass the lock by pressing UI shortcuts.
  // FEAT-175: in a dungeon run / knocked out after a wipe (banner lives in Layout).
  const activityLock = useActivityLock();
  /** FEAT-212: the escort panel opened from the lock block. */
  const [escortOpen, setEscortOpen] = useState(false);
  const actionsLocked = inBattle || isGathering || activityLock.locked;

  // FEAT-202: a country-prison inmate may walk and post inside the prison
  // district — the allowed location ids come from the jail details.
  const inJail = activityLock.reason === 'jail';
  const [jailInfo, setJailInfo] = useState<LawJailOut | null>(null);
  useEffect(() => {
    if (!inJail || !character?.id) {
      setJailInfo(null);
      return;
    }
    let cancelled = false;
    fetchLawJail(character.id)
      .then((data) => {
        if (!cancelled) setJailInfo(data);
      })
      .catch((err) => {
        if (!cancelled) {
          setJailInfo(null);
          toast.error(apiErrorMessage(err, 'Не удалось загрузить сведения о заключении'));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [inJail, character?.id, character?.current_location?.id]);
  const isCountryPrisoner = inJail && jailInfo?.facility === 'country';
  /** Locations a country-prison inmate may move to / post in (null = not such an inmate). */
  const prisonLocationIds = useMemo<ReadonlySet<number> | null>(
    () => (isCountryPrisoner && jailInfo ? new Set(jailInfo.allowed_location_ids) : null),
    [isCountryPrisoner, jailInfo],
  );

  // --- Travel cooldown timer ---
  const [cooldownRemaining, setCooldownRemaining] = useState<number>(0);

  // Sync from server value (getMe response)
  useEffect(() => {
    // FEAT-161: `travel_cooldown_until` is serialised without a zone. The
    // server enforces it as UTC (locations-service/app/main.py:1194 —
    // `fromisoformat` + `tzinfo is None -> utc`, compared with
    // `datetime.now(timezone.utc)`), so the client must read it the same way;
    // otherwise the timer disagrees with the 400 the server returns.
    const cooldownUntil = parseServerDate(character?.travel_cooldown_until);
    if (!cooldownUntil) return;
    const diff = cooldownUntil.getTime() - Date.now();
    const remaining = Math.max(0, Math.ceil(diff / 1000));
    if (remaining > 0) {
      setCooldownRemaining(remaining);
    }
  }, [character?.travel_cooldown_until]);

  // Tick down every second when cooldown is active
  useEffect(() => {
    if (cooldownRemaining <= 0) return;
    const interval = setInterval(() => {
      setCooldownRemaining((prev) => {
        if (prev <= 1) {
          clearInterval(interval);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [cooldownRemaining > 0]); // eslint-disable-line react-hooks/exhaustive-deps

  const isTravelOnCooldown = cooldownRemaining > 0;
  const cooldownMinutes = Math.floor(cooldownRemaining / 60);
  const cooldownSeconds = cooldownRemaining % 60;

  // The location art on its own: the page's interface put away and the background undimmed.
  const [artOnly, setArtOnly] = useState(false);
  useBodyBackground(location?.image_url, !artOnly);

  // FEAT-207: the active character makes the neighbour marks viewer-aware (closed faction territory).
  const viewerCharacterId = character?.id ?? null;
  // A refetch for the same location (the character arrived later) keeps the page instead of a spinner.
  const loadedLocationIdRef = useRef<string | null>(null);

  const fetchLocationData = useCallback(async () => {
    if (!locationId) return;
    if (loadedLocationIdRef.current !== locationId) setLoading(true);
    setError(null);
    try {
      const res = await axios.get<LocationData>(
        `${BASE_URL}/locations/${locationId}/client/details`,
        { params: viewerCharacterId ? { character_id: viewerCharacterId } : undefined },
      );
      loadedLocationIdRef.current = locationId;
      setLocation(res.data);
    } catch (err) {
      const message =
        axios.isAxiosError(err) && err.response?.status === 404
          ? 'Локация не найдена'
          : 'Не удалось загрузить данные локации';
      // A failed re-read keeps the page: an error screen would unmount the composer with its text and chips.
      if (loadedLocationIdRef.current !== locationId) setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [locationId, viewerCharacterId]);

  useEffect(() => {
    fetchLocationData();
  }, [fetchLocationData]);

  // --- FEAT-213: sea notices (departure, arrival, put ashore, own purchase) ---
  // useWebSocket has already refreshed `/users/me`; a character put ashore from the deck being viewed follows
  // himself to the port, otherwise the page just re-reads its details (passages open / close).
  const seaStateRef = useRef<{ characterId: number | null; currentId: number | null; shipId: number | null }>({
    characterId: null,
    currentId: null,
    shipId: null,
  });
  seaStateRef.current = {
    characterId: character?.id ?? null,
    currentId: character?.current_location?.id ?? null,
    shipId: location?.ship_id ?? null,
  };
  useEffect(
    () =>
      onSeaNotice((data) => {
        const st = seaStateRef.current;
        const ownMove =
          typeof data.event === 'string' &&
          SEA_MOVED_EVENTS.has(data.event) &&
          data.character_id === st.characterId &&
          st.shipId !== null &&
          data.ship_id === st.shipId;
        if (ownMove && st.currentId !== null && String(st.currentId) !== locationId) {
          navigate(`/location/${st.currentId}`);
          return;
        }
        void fetchLocationData();
      }),
    [fetchLocationData, navigate, locationId],
  );

  // --- FEAT-204: NPC list poll (patrolling guards) ---
  // Only `npcs` is merged into the location: no spinner, no full details
  // reload. Runs while the tab is visible; re-polls when it becomes visible.
  // A failing streak shows a single toast (reset on the next success).
  useEffect(() => {
    if (!locationId) return;
    let cancelled = false;
    let errorShown = false;
    const pollNpcs = async () => {
      if (document.visibilityState !== 'visible') return;
      try {
        const res = await axios.get<NpcInLocation[]>(`${BASE_URL}/characters/npcs/by_location`, {
          params: { location_id: locationId },
        });
        if (cancelled) return;
        errorShown = false;
        const npcs = Array.isArray(res.data) ? res.data : [];
        setLocation((prev) => (prev && String(prev.id) === String(locationId) ? { ...prev, npcs } : prev));
      } catch {
        if (cancelled || errorShown) return;
        errorShown = true;
        toast.error(NPC_POLL_ERROR_TOAST);
      }
    };
    const timer = window.setInterval(pollNpcs, NPC_POLL_INTERVAL_MS);
    const onVisibility = () => {
      if (document.visibilityState === 'visible') void pollNpcs();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [locationId]);

  // --- FEAT-249: quest markers «!» / «?» on the NPC cards (per character) ---
  // Read on load, after the player's own post and on every `quest_update` push (debounced).
  // A failure shows one toast per location visit; the page keeps working without markers.
  const markerCharacterId = character?.id ?? null;
  const [npcMarkers, setNpcMarkers] = useState<Record<number, NpcMarker>>({});
  const markersErrorShownRef = useRef(false);
  const loadNpcMarkers = useCallback(async () => {
    if (!locationId || markerCharacterId == null) {
      setNpcMarkers({});
      return;
    }
    try {
      const markers = await fetchNpcMarkers(Number(locationId), markerCharacterId);
      setNpcMarkers(Object.fromEntries(markers.map((m) => [m.npc_id, m])));
      markersErrorShownRef.current = false;
    } catch (err) {
      if (markersErrorShownRef.current) return;
      markersErrorShownRef.current = true;
      toast.error(apiErrorMessage(err, NPC_MARKERS_ERROR_TOAST));
    }
  }, [locationId, markerCharacterId]);

  useEffect(() => {
    markersErrorShownRef.current = false;
    setNpcMarkers({});
    void loadNpcMarkers();
  }, [loadNpcMarkers]);

  useEffect(() => {
    let timer: number | undefined;
    const onQuestUpdated = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => void loadNpcMarkers(), NPC_MARKERS_DEBOUNCE_MS);
    };
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    };
  }, [loadNpcMarkers]);

  // --- FEAT-246: live feed — AI replies (and ordinary posts) without a reload ---
  // The author is pushed over WS (`npc_ai_reply`); everyone on the page polls the cheap
  // `posts/last-id` and re-reads the details only when it changed. A re-read keeps the
  // page (no spinner) and never touches the composer, so a draft being typed survives.
  const newestPostIdRef = useRef<number | null>(null);
  newestPostIdRef.current =
    location && String(location.id) === String(locationId) && location.posts.length > 0
      ? Math.max(...location.posts.map((p) => p.post_id))
      : location && String(location.id) === String(locationId)
        ? 0
        : null;

  useEffect(
    () =>
      onNpcAiReply((data) => {
        if (typeof data.location_id === 'number' && String(data.location_id) === String(locationId)) {
          void fetchLocationData();
        }
      }),
    [fetchLocationData, locationId],
  );

  // FEAT-250: the movement strip. A quick move no longer creates a post, so the poll also
  // watches the newest movement row: a change refreshes the strip and the players list.
  const [movementRefreshKey, setMovementRefreshKey] = useState(0);
  const lastMovementIdRef = useRef<number | null | undefined>(undefined);
  const movementTimersRef = useRef<number[]>([]);
  const bumpMovements = useCallback(() => setMovementRefreshKey((k) => k + 1), []);
  /** after the player's own move: now and once more, since character-service reports it asynchronously */
  const refreshMovementsAfterOwnMove = useCallback(() => {
    bumpMovements();
    movementTimersRef.current.push(window.setTimeout(bumpMovements, OWN_MOVE_FEED_DELAY_MS));
  }, [bumpMovements]);
  useEffect(() => {
    lastMovementIdRef.current = undefined;
  }, [locationId]);
  useEffect(
    () => () => {
      movementTimersRef.current.forEach((t) => window.clearTimeout(t));
      movementTimersRef.current = [];
    },
    [],
  );

  useEffect(() => {
    if (!locationId) return;
    let cancelled = false;
    let errorShown = false;
    const pollFeed = async () => {
      if (document.visibilityState !== 'visible') return;
      const known = newestPostIdRef.current;
      if (known === null) return; // details not loaded yet — nothing to compare with
      try {
        const { lastPostId: lastId, lastMovementId } = await fetchLocationLastIds(locationId);
        if (cancelled) return;
        errorShown = false;
        const seenMovement = lastMovementIdRef.current;
        lastMovementIdRef.current = lastMovementId;
        const movementsChanged = seenMovement !== undefined && seenMovement !== lastMovementId;
        // the first poll only sets the baseline; a row written since the strip's own load still shows up
        if (movementsChanged || (seenMovement === undefined && lastMovementId !== null)) bumpMovements();
        if ((lastId ?? 0) !== known || movementsChanged) void fetchLocationData();
      } catch {
        if (cancelled || errorShown) return;
        errorShown = true;
        toast.error(FEED_POLL_ERROR_TOAST);
      }
    };
    const timer = window.setInterval(pollFeed, FEED_POLL_INTERVAL_MS);
    const onVisibility = () => {
      if (document.visibilityState === 'visible') void pollFeed();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [locationId, fetchLocationData, bumpMovements]);

  // --- FEAT-257: decisions through a post ---
  const {
    choice: pendingChoice,
    problem: pendingChoiceProblem,
    checking: pendingChoiceChecking,
    pick: pickPendingChoice,
    remove: removePendingChoice,
    settle: settlePendingChoice,
    recheck: recheckPendingChoice,
  } = usePendingQuestChoice(viewerCharacterId, locationId);
  const { texts: ownChoiceTexts, retry: retryOwnChoiceTexts } = useOwnChoiceTexts(
    location?.posts,
    viewerCharacterId,
  );
  /** Grows when the NPCs' `talk-state` may have changed (see LocationInteractionContext). */
  const [talkStateVersion, setTalkStateVersion] = useState(0);
  const bumpTalkState = useCallback(() => setTalkStateVersion((v) => v + 1), []);
  useEffect(() => {
    const offReply = onNpcAiReply(bumpTalkState);
    window.addEventListener(QUEST_UPDATED_EVENT, bumpTalkState);
    return () => {
      offReply();
      window.removeEventListener(QUEST_UPDATED_EVENT, bumpTalkState);
    };
  }, [bumpTalkState]);
  /** npc id -> post id of its newest AI reply to the active character. */
  const newestReplyByNpc = useMemo(() => {
    const newest: Record<number, number> = {};
    (location?.posts ?? []).forEach((p) => {
      if (!p.ai_reply || viewerCharacterId === null || p.ai_reply.character_id !== viewerCharacterId) return;
      newest[p.character_id] = Math.max(newest[p.character_id] ?? 0, p.post_id);
    });
    return newest;
  }, [location?.posts, viewerCharacterId]);
  // Asked only where the buttons can work: the character stands on this location.
  const characterStandsHere = location !== null && character?.current_location?.id === location.id;
  const talkNpcIds = useMemo(
    () => (characterStandsHere ? Object.keys(newestReplyByNpc).map(Number) : []),
    [characterStandsHere, newestReplyByNpc],
  );
  const { states: talkStates, retry: retryTalkState } = useNpcTalkStates(
    talkNpcIds,
    viewerCharacterId,
    talkStateVersion,
  );

  // «{Имя} обдумывает ответ…» after the player's post to NPCs that answer by themselves.
  const [awaitedReplies, setAwaitedReplies] = useState<AwaitedReply[]>([]);
  const awaitTokenRef = useRef(0);
  const awaitTimersRef = useRef<number[]>([]);
  const handleAwaitNpcReplies = useCallback((npcIds: number[]) => {
    const afterPostId = newestPostIdRef.current ?? 0;
    const added = npcIds.map((npcId) => {
      awaitTokenRef.current += 1;
      return { npcId, afterPostId, token: awaitTokenRef.current };
    });
    setAwaitedReplies((prev) => [...prev.filter((w) => !npcIds.includes(w.npcId)), ...added]);
    const tokens = added.map((w) => w.token);
    const timer = window.setTimeout(() => {
      setAwaitedReplies((prev) => prev.filter((w) => !tokens.includes(w.token)));
    }, AI_REPLY_WAIT_MS);
    awaitTimersRef.current.push(timer);
  }, []);
  // A new location (or leaving the page) forgets the waits.
  useEffect(() => {
    setAwaitedReplies([]);
    return () => {
      awaitTimersRef.current.forEach((t) => window.clearTimeout(t));
      awaitTimersRef.current = [];
    };
  }, [locationId]);
  // The reply arrived — a newer post by that NPC.
  useEffect(() => {
    if (!location || awaitedReplies.length === 0) return;
    setAwaitedReplies((prev) => {
      const next = prev.filter(
        (w) => !location.posts.some((p) => p.character_id === w.npcId && p.post_id > w.afterPostId),
      );
      return next.length === prev.length ? prev : next;
    });
  }, [location, awaitedReplies.length]);

  /** FEAT-246: the NPC window opened from a button under an AI reply. */
  const [npcAction, setNpcAction] = useState<{ npcId: number; action: string } | null>(null);
  const openNpcAction = useCallback((npcId: number, action: string) => setNpcAction({ npcId, action }), []);
  const closeNpcAction = useCallback(() => setNpcAction(null), []);
  /** NPC names of this location — «Имя — Торговля» in a post's «Диалог с НПС» chip. */
  const npcNames = useMemo(
    () => Object.fromEntries((location?.npcs ?? []).map((n) => [n.id, n.name])) as Record<number, string>,
    [location?.npcs],
  );

  // --- Squads on this location (FEAT-153 §3.5) ---
  // Lifted out of the deleted PartiesOnLocation so the players↔squads join
  // happens in one place, inside «Кто здесь». Unlike the old component, a
  // failed load is NOT swallowed — PlayersSection renders it inline with a
  // «Повторить» button while still showing the players.
  const [parties, setParties] = useState<PartyOnLocation[]>([]);
  const [partiesError, setPartiesError] = useState<string | null>(null);

  const loadParties = useCallback(() => {
    if (!locationId) return;
    setPartiesError(null);
    getPartiesOnLocation(Number(locationId))
      .then((data) => setParties(data))
      .catch(() => {
        setParties([]);
        setPartiesError('Не удалось загрузить отряды');
      });
  }, [locationId]);

  useEffect(() => {
    loadParties();
  }, [loadParties]);

  // FEAT-237 stage 3 (Q5): the current character's own squad — «Пригласить в отряд» is offered
  // only to a leader with a free slot. A failed load is shown, never swallowed.
  const [myParty, setMyParty] = useState<Party | null>(null);
  const loadMyParty = useCallback(() => {
    if (!character?.id) {
      setMyParty(null);
      return;
    }
    getMyParty(character.id)
      .then((data) => setMyParty(data))
      .catch((err: unknown) => {
        setMyParty(null);
        toast.error(
          `Не удалось загрузить ваш отряд: ${err instanceof Error ? err.message : 'ошибка запроса'}`,
        );
      });
  }, [character?.id]);
  useEffect(() => {
    loadMyParty();
  }, [loadMyParty]);

  // --- Favorite handler (optimistic) ---

  const handleToggleFavorite = useCallback(async () => {
    if (!locationId) return;

    const wasFavorited = location?.is_favorited ?? false;

    // Optimistic update
    setLocation((prev) => {
      if (!prev) return prev;
      return { ...prev, is_favorited: !wasFavorited };
    });

    try {
      if (wasFavorited) {
        await axios.delete(`${BASE_URL}/locations/${locationId}/favorite`);
      } else {
        await axios.post(`${BASE_URL}/locations/${locationId}/favorite`);
      }
    } catch {
      // Revert on error
      setLocation((prev) => {
        if (!prev) return prev;
        return { ...prev, is_favorited: wasFavorited };
      });
      toast.error('Не удалось обновить избранное');
    }
  }, [locationId, location?.is_favorited]);

  // --- Like handlers (optimistic) ---

  const handleLike = useCallback(
    async (postId: number) => {
      if (!character?.id) return;

      // Optimistic update
      setLocation((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          posts: prev.posts.map((p) =>
            p.post_id === postId
              ? {
                  ...p,
                  likes_count: p.likes_count + 1,
                  liked_by: [...p.liked_by, character.id],
                }
              : p
          ),
        };
      });

      try {
        await axios.post(`${BASE_URL}/locations/posts/${postId}/like`, {
          character_id: character.id,
        });
      } catch {
        // Revert on error
        setLocation((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            posts: prev.posts.map((p) =>
              p.post_id === postId
                ? {
                    ...p,
                    likes_count: Math.max(0, p.likes_count - 1),
                    liked_by: p.liked_by.filter((id) => id !== character.id),
                  }
                : p
            ),
          };
        });
        toast.error('Не удалось поставить лайк');
      }
    },
    [character?.id]
  );

  const handleUnlike = useCallback(
    async (postId: number) => {
      if (!character?.id) return;

      // Optimistic update
      setLocation((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          posts: prev.posts.map((p) =>
            p.post_id === postId
              ? {
                  ...p,
                  likes_count: Math.max(0, p.likes_count - 1),
                  liked_by: p.liked_by.filter((id) => id !== character.id),
                }
              : p
          ),
        };
      });

      try {
        await axios.delete(
          `${BASE_URL}/locations/posts/${postId}/like?character_id=${character.id}`
        );
      } catch {
        // Revert on error
        setLocation((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            posts: prev.posts.map((p) =>
              p.post_id === postId
                ? {
                    ...p,
                    likes_count: p.likes_count + 1,
                    liked_by: [...p.liked_by, character.id],
                  }
                : p
            ),
          };
        });
        toast.error('Не удалось убрать лайк');
      }
    },
    [character?.id]
  );

  // --- Tag player handler ---

  const handleTagPlayer = useCallback(
    async (targetUserId: number) => {
      if (!character?.id || !locationId) return;

      try {
        await axios.post(`${BASE_URL}/locations/${locationId}/tag-player`, {
          target_user_id: targetUserId,
          sender_character_id: character.id,
        });
        toast.success('Уведомление отправлено');
      } catch (err) {
        const message =
          axios.isAxiosError(err) && err.response?.data?.detail
            ? err.response.data.detail
            : 'Не удалось отправить уведомление';
        toast.error(message);
      }
    },
    [character?.id, locationId]
  );

  // --- Report handler ---

  const handleReport = useCallback(
    async (postId: number, reason: string) => {
      try {
        await axios.post(`${BASE_URL}/locations/posts/${postId}/report`, { reason });
        toast.success('Жалоба отправлена');
      } catch (err) {
        if (axios.isAxiosError(err) && err.response?.status === 409) {
          toast.error('Вы уже отправляли жалобу на этот пост');
        } else {
          toast.error('Не удалось отправить жалобу');
        }
        throw err;
      }
    },
    []
  );

  // --- Request deletion handler ---

  const handleRequestDeletion = useCallback(
    async (postId: number, reason: string) => {
      try {
        await axios.post(`${BASE_URL}/locations/posts/${postId}/request-deletion`, { reason });
        toast.success('Запрос на удаление отправлен');
      } catch (err) {
        const message =
          axios.isAxiosError(err) && err.response?.data?.detail
            ? err.response.data.detail
            : 'Не удалось отправить запрос на удаление';
        toast.error(message);
        throw err;
      }
    },
    []
  );


  // --- Post submit ---

  // Mobs on this location — offered as targets for a combat post (FEAT-145).
  const [combatTargets, setCombatTargets] = useState<{ character_id: number; name: string }[]>([]);
  useEffect(() => {
    let cancelled = false;
    // Standalone mobs + packs (a pack is named via its lead mob, FEAT-147) are both
    // offered as combat-post targets.
    Promise.all([
      fetchMobsByLocation(Number(locationId)).catch(() => []),
      fetchMobPacksByLocation(Number(locationId)).catch(() => []),
    ])
      .then(([mobs, packs]) => {
        if (cancelled) return;
        const mobTargets = mobs
          .filter((m) => m.status !== 'in_battle')
          .map((m) => ({ character_id: m.character_id, name: m.name }));
        const packTargets = packs
          .filter((p) => p.status !== 'in_battle')
          .map((p) => ({ character_id: p.lead_character_id, name: `Стая: ${p.name}` }));
        setCombatTargets([...mobTargets, ...packTargets]);
      })
      .catch(() => {
        if (!cancelled) setCombatTargets([]);
      });
    return () => {
      cancelled = true;
    };
  }, [locationId]);

  // Which gated actions the character can currently do here (FEAT-145).
  const [gateStatus, setGateStatus] = useState<Record<string, number[]>>({});
  const refetchGates = useCallback(() => {
    if (!character?.id) {
      setGateStatus({});
      return;
    }
    axios
      .get(`${BASE_URL}/locations/action-gate/status`, {
        params: { character_id: character.id, location_id: locationId },
      })
      .then((r) => setGateStatus(r.data || {}))
      .catch(() => setGateStatus({}));
  }, [character?.id, locationId]);
  useEffect(() => {
    refetchGates();
  }, [refetchGates]);

  // FEAT-237: rp_post quest objectives the post being written here can claim.
  const [questOptions, setQuestOptions] = useState<PostQuestOption[]>([]);
  const [questOptionsError, setQuestOptionsError] = useState<string | null>(null);
  // FEAT-259: items the character may hand to NPCs here together with the post.
  const [deliveryOptions, setDeliveryOptions] = useState<PostDeliveryOption[]>([]);
  /** Several triggers re-read the options — only the newest answer counts. */
  const questOptionsSeqRef = useRef(0);
  const refetchQuestOptions = useCallback(() => {
    if (!character?.id || !locationId) return;
    const seq = ++questOptionsSeqRef.current;
    axios
      .get<PostQuestOptionsResponse>(`${BASE_URL}/locations/${locationId}/post-quest-options`, {
        params: { character_id: character.id },
      })
      .then((r) => {
        if (seq !== questOptionsSeqRef.current) return;
        setQuestOptions(r.data?.options ?? []);
        setDeliveryOptions(r.data?.deliveries ?? []);
        setQuestOptionsError(null);
      })
      .catch((err) => {
        if (seq !== questOptionsSeqRef.current) return;
        // The chips read before stay: a failed re-read must not drop what is already selected.
        const message = apiErrorMessage(err, 'Не удалось загрузить задания');
        setQuestOptionsError(message);
        toast.error(`Не удалось загрузить задания для поста: ${message}`);
      });
  }, [character?.id, locationId]);
  useEffect(() => {
    // another location / character — nothing read before applies
    questOptionsSeqRef.current += 1;
    setQuestOptions([]);
    setDeliveryOptions([]);
    setQuestOptionsError(null);
    refetchQuestOptions();
  }, [refetchQuestOptions]);
  // FEAT-259: a hand-over in the dialogue window (or any quest push) changes the chips
  useEffect(() => {
    let timer: number | undefined;
    const onQuestUpdated = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(refetchQuestOptions, NPC_MARKERS_DEBOUNCE_MS);
    };
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    };
  }, [refetchQuestOptions]);

  // FEAT-238: the character's skills for the «Навыки» section of the composer.
  const [skillOptions, setSkillOptions] = useState<PostSkillOptionsResponse | null>(null);
  const [skillOptionsError, setSkillOptionsError] = useState<string | null>(null);
  const refetchSkillOptions = useCallback(() => {
    if (!character?.id || !locationId) {
      setSkillOptions(null);
      setSkillOptionsError(null);
      return;
    }
    axios
      .get<PostSkillOptionsResponse>(`${BASE_URL}/locations/${locationId}/post-skill-options`, {
        params: { character_id: character.id },
      })
      .then((r) => {
        setSkillOptions(r.data ?? null);
        setSkillOptionsError(null);
      })
      .catch((err) => {
        setSkillOptions(null);
        const message = apiErrorMessage(err, 'Не удалось загрузить навыки');
        setSkillOptionsError(message);
        toast.error(`Не удалось загрузить навыки для поста: ${message}`);
      });
  }, [character?.id, locationId]);
  useEffect(() => {
    refetchSkillOptions();
  }, [refetchSkillOptions]);

  // FEAT-249 stage 3: sealed letters for «Вскрыть письмо» in the composer.
  const [sealedLetters, setSealedLetters] = useState<QuestLetterSummary[]>([]);
  const refetchLetters = useCallback(() => {
    if (!character?.id) {
      setSealedLetters([]);
      return;
    }
    fetchQuestLetters(character.id)
      .then((letters) => setSealedLetters(letters.filter((l) => l.sealed)))
      .catch((err) => {
        setSealedLetters([]);
        toast.error(`Не удалось загрузить письма: ${apiErrorMessage(err, 'ошибка сервера')}`);
      });
  }, [character?.id]);
  useEffect(() => {
    refetchLetters();
  }, [refetchLetters]);
  // a letter may arrive while the page is open («Вам письмо от …» is a quest push)
  useEffect(() => {
    const onQuestUpdated = () => refetchLetters();
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    return () => window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
  }, [refetchLetters]);

  // --- Post edit (FEAT-159) ---

  /**
   * `PUT /locations/posts/{id}`.
   *
   * Rejects with an `Error` carrying a ready-to-show Russian message so
   * `PostEditModal` can render it inline **without closing or clearing the
   * editor**. The server's own `detail` is preferred verbatim — it names the
   * rule that was broken (not last / past the hour / not the owner / gone),
   * which a generic client message could not.
   */
  const handleEditPost = useCallback(
    async (postId: number, content: string, gates: PostGate[] = [], questObjectiveIds?: number[]) => {
      try {
        const { data } = await axios.put(`${BASE_URL}/locations/posts/${postId}`, {
          content,
          gates,
          // FEAT-243: the full chip set, sent only when the edit adds a quest chip
          ...(questObjectiveIds ? { quest_objective_ids: questObjectiveIds } : {}),
        });
        const questsAdded: number[] = data?.quest_objectives_added ?? [];
        // FEAT-159 Phase B: a retro-added gate does NOT fire. The server answers
        // with the id of the moderation request it filed, and the player is told
        // plainly that the mechanic stays locked until an admin approves it —
        // a generic «Пост изменён» would read as "the intent now works".
        if (data?.gate_request_id) {
          toast.success(
            'Пост изменён. Заявка на новое намерение отправлена администратору — ' +
              'действие станет доступно только после одобрения.',
            { duration: 7000 },
          );
        } else if (questsAdded.length > 0) {
          toast.success(questsAdded.length > 1 ? 'Пост изменён, задания засчитаны' : 'Пост изменён, задание засчитано');
        } else {
          toast.success('Пост изменён');
        }
        if (questsAdded.length > 0) refetchQuestOptions();
        await fetchLocationData();
        // A gate may have been requested; the location's gate status is what
        // unlocks the action buttons, and it must not go stale after an edit.
        refetchGates();
      } catch (err) {
        let message = 'Не удалось сохранить изменения. Текст остался в редакторе.';
        if (axios.isAxiosError(err)) {
          const detail = err.response?.data?.detail;
          if (typeof detail === 'string' && detail.trim()) {
            message = detail;
          } else if (Array.isArray(detail) && detail.length > 0) {
            // FastAPI validation shape — never expected here, but never swallowed.
            message = 'Сервер отклонил текст поста. Проверьте содержимое и попробуйте ещё раз.';
          } else if (!err.response) {
            message = 'Нет связи с сервером — изменения не сохранены. Текст остался в редакторе.';
          } else if (err.response.status === 429) {
            // Nginx rate limit (T6) answers with its own body, not a JSON detail.
            message = 'Слишком много правок подряд. Подождите немного и попробуйте снова — текст остался в редакторе.';
          } else {
            message = `Не удалось сохранить изменения (ошибка ${err.response.status}). Текст остался в редакторе.`;
          }
        }
        throw new Error(message);
      }
    },
    [fetchLocationData, refetchGates, refetchQuestOptions]
  );

  // FEAT-243: quest chips the edited post may still add — only for the own character's post.
  const editQuestOwn = editingPost !== null && editingPost.character_id === (character?.id ?? -1);
  const editPostId = editingPost?.post_id ?? null;
  const [editQuestOptions, setEditQuestOptions] = useState<PostQuestOption[]>([]);
  const [editQuestOptionsError, setEditQuestOptionsError] = useState<string | null>(null);
  const refetchEditQuestOptions = useCallback(() => {
    setEditQuestOptions([]);
    setEditQuestOptionsError(null);
    if (!editQuestOwn || editPostId === null || !character?.id || !locationId) return;
    axios
      .get<PostQuestOptionsResponse>(`${BASE_URL}/locations/${locationId}/post-quest-options`, {
        params: { character_id: character.id, post_id: editPostId },
      })
      .then((r) => setEditQuestOptions(r.data?.options ?? []))
      .catch((err) => setEditQuestOptionsError(apiErrorMessage(err, 'Не удалось загрузить задания')));
  }, [editQuestOwn, editPostId, character?.id, locationId]);
  useEffect(() => {
    refetchEditQuestOptions();
  }, [refetchEditQuestOptions]);

  // FEAT-211: physical caravans standing here (reported by CaravanSection) — «Налёт на караван» post targets.
  const [caravansHere, setCaravansHere] = useState<CaravanHere[]>([]);

  // FEAT-237 stage 3: player-interaction gate targets — everyone here except the own character.
  const otherPlayers = useMemo(
    () =>
      (location?.players ?? [])
        .filter((p) => p.id !== character?.id)
        // FEAT-239: the own account's other characters stay listed, greyed out with the reason.
        .map((p) => ({
          id: p.id,
          name: p.name,
          ...(isOwnAccount(p.user_id, userId) ? { disabledHint: SAME_ACCOUNT_HINT } : {}),
        })),
    [location?.players, character?.id, userId],
  );

  // Gate targets available on this location for the post editor (FEAT-145 v2).
  const dungeonsAtLocation = useAppSelector(selectDungeonsAtLocation);
  const gateOptions = useMemo(
    () => ({
      combat: combatTargets.map((m) => ({ id: m.character_id, name: m.name })),
      npc_dialogue: (location?.npcs ?? []).map((n) => ({ id: n.id, name: n.name })),
      gathering: (location?.gathering_nodes ?? []).map((g) => ({ id: g.id, name: g.node_name })),
      dungeon: (dungeonsAtLocation ?? []).map((d) => ({ id: d.id, name: d.name })),
      caravan: caravansHere
        .filter((c) => c.state !== 'raided')
        .map((c) => ({ id: c.id, name: `Караван: ${c.group_name || c.group_code}` })),
      // FEAT-222: targetless — one chip, offered while the location has a switched-on board
      board:
        (location?.boards?.length ?? 0) > 0
          ? [{ id: TARGETLESS_CHIP_ID, name: TARGETLESS_CHIP_LABEL.board }]
          : [],
      // FEAT-237 stage 3: interactions — other players here, non-mob NPCs here.
      // «Нападение на игрока» is never offered on a safe location (the server refuses the attack there).
      npc_attack: (location?.npcs ?? []).map((n) => ({ id: n.id, name: n.name })),
      pvp: location?.marker_type === 'safe' ? [] : otherPlayers,
      trade: otherPlayers,
      duel: otherPlayers,
      party_invite: otherPlayers,
    }),
    [combatTargets, location, dungeonsAtLocation, caravansHere, otherPlayers],
  );

  /** FEAT-257: what the published post brought — branch notice, gift, conversations that counted. */
  const announcePostResults = useCallback(
    (data: CreatePostResponse) => {
      const notice = data?.quest_update ?? null;
      const gift = data?.choice_gift ?? null;
      const talks = Array.isArray(data?.talk_progress) ? data.talk_progress : [];
      // No toast for `notice`: the server push already announces the new stage / failure.
      if (gift?.message) {
        if (gift.pending) toast(gift.message, { icon: '⏳', duration: 7000 });
        else toast.success(gift.message, { duration: 6000 });
        dispatch(getMe());
      }
      // FEAT-259: a toast per outcome; the dialogue window is not opened for a hand-over.
      const handOvers = Array.isArray(data?.hand_overs) ? data.hand_overs : [];
      const handed = handOverToasts(handOvers);
      if (handed.received) toast.success(handed.received, { duration: 6000 });
      if (handed.already) toast(handed.already, { icon: 'ℹ️', duration: 7000 });
      if (handed.failed) toast.error(handed.failed, { duration: 8000 });
      if (notice || talks.length > 0 || handOvers.some((h) => h.status !== 'failed')) {
        const detail: QuestUpdateEventDetail = {
          character_id: character?.id ?? undefined,
          ...(notice
            ? { quest_id: notice.quest_id, kind: notice.failed ? 'failed' : notice.ready ? 'ready' : 'stage' }
            : {}),
        };
        window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail }));
      }
      // NPCs with AI answer by a post; the others tell their part in the dialogue window.
      const silent = talks.filter((t) => !t.ai_replies);
      if (silent.length === 0) return;
      const openedId = silent[0].npc_id;
      openNpcAction(openedId, DIALOGUE_ACTION);
      silent
        .filter((t) => t.npc_id !== openedId)
        .forEach((t) =>
          toast(`${t.npc_name ?? 'Житель'} готов рассказать о деле «${t.quest_title}» — откройте разговор`, {
            icon: '💬',
            duration: 7000,
          }),
        );
    },
    [character?.id, dispatch, openNpcAction],
  );

  const handleSubmitPost = useCallback(
    async (
      content: string,
      gates: { action_type: string; targets: number[] }[] = [],
      questObjectiveIds: number[] = [],
      skillUses: PostSkillUse[] = [],
      npcPurposes: NpcPurposeIn[] = [],
      openLetterQuestId: number | null = null,
      questChoice: PendingQuestChoice | null = null,
      deliverProgressIds: number[] = [],
    ) => {
      const choiceBody: QuestChoiceIn | null = questChoice && {
        npc_id: questChoice.npcId,
        quest_id: questChoice.questId,
        option_key: questChoice.optionKey,
      };
      try {
        const { data } = await axios.post<CreatePostResponse>(
          `${BASE_URL}/locations/${locationId}/move_and_post`,
          {
            character_id: character?.id,
            location_id: locationId,
            content,
            gates,
            quest_objective_ids: questObjectiveIds,
            skill_uses: skillUses,
            // FEAT-246: «Цель обращения» per addressed NPC
            npc_purposes: npcPurposes,
            // FEAT-249 stage 3: «Вскрыть письмо»
            ...(openLetterQuestId !== null ? { open_letter_quest_id: openLetterQuestId } : {}),
            // FEAT-257: «Решение: <имя>»
            ...(choiceBody ? { quest_choice: choiceBody } : {}),
            // FEAT-259: «Передать: <предмет>»
            ...(deliverProgressIds.length > 0 ? { deliver_progress_ids: deliverProgressIds } : {}),
          },
        );
        // FEAT-198: the guards met the character on arrival — the refreshed
        // activity lock opens GuardEncounterModal (ActivityLockBanner).
        const stopped = Boolean(data?.law_encounter);
        if (stopped) {
          toast('Стража остановила вас!', { icon: '🛡️' });
          dispatch(getMe());
        }
        // FEAT-203: the guards did not notice the character on arrival.
        if (data?.law_slipped === true) toast(LAW_SLIPPED_TOAST, { icon: '🕶️' });
        // If character moved to this location, update Redux state + refresh cooldown
        if (character?.current_location?.id !== Number(locationId) && location) {
          dispatch(setCharacterLocation({ id: location.id, name: location.name }));
          // Set cooldown immediately so timer appears without waiting for getMe()
          if (neighborEntry?.energy_cost) {
            setCooldownRemaining(neighborEntry.energy_cost * 60);
          }
          if (!stopped) dispatch(getMe());
        }
        toast.success('Пост отправлен');
        if (questChoice) settlePendingChoice(questChoice);
        announcePostResults(data);
        bumpTalkState();
        await fetchLocationData();
        refreshMovementsAfterOwnMove(); // FEAT-250
        refetchGates();
        refetchQuestOptions();
        refetchSkillOptions();
        if (openLetterQuestId !== null) refetchLetters();
        void loadNpcMarkers(); // FEAT-249: the post may have made a giver «known» here
      } catch (err) {
        toast.error(apiErrorMessage(err, 'Не удалось отправить пост'));
        // A quest may have changed stage / expired while the post was written —
        // refresh the chips so the next attempt offers only what is still valid.
        if (questObjectiveIds.length > 0 || deliverProgressIds.length > 0) refetchQuestOptions();
        // FEAT-238: mana / cooldown / targets may have changed — refresh the skill chips.
        if (skillUses.length > 0) refetchSkillOptions();
        if (openLetterQuestId !== null) refetchLetters();
        // FEAT-257: is the decision still offered? The feed is re-read too — the answer may have been
        // lost after the post was saved. The chip itself stays; it only turns red.
        if (questChoice) void recheckPendingChoice();
        // FEAT-259: the same for a hand-over — the item may already have left the bag.
        if (questChoice || deliverProgressIds.length > 0) {
          void fetchLocationData();
          refetchGates();
          bumpTalkState();
        }
        // Rethrow so PostCreateForm can tell failure from success and keep the text.
        throw err;
      }
    },
    [locationId, character?.id, character?.current_location?.id, location, dispatch, fetchLocationData, refetchGates, refetchQuestOptions, refetchSkillOptions, refetchLetters, loadNpcMarkers, refreshMovementsAfterOwnMove, settlePendingChoice, recheckPendingChoice, announcePostResults, bumpTalkState]
  );

  // --- NPC post submit (admin only) ---

  const handleSubmitNpcPost = useCallback(
    async (npcId: number, content: string) => {
      if (!locationId) return;
      try {
        await axios.post(`${BASE_URL}/locations/posts/as-npc`, {
          npc_id: npcId,
          location_id: Number(locationId),
          content,
        });
        toast.success('Пост от НПС отправлен');
        await fetchLocationData();
      } catch (err) {
        const message =
          axios.isAxiosError(err) && err.response?.data?.detail
            ? err.response.data.detail
            : 'Не удалось отправить пост от НПС';
        toast.error(message);
        // Rethrow so PostCreateForm can tell failure from success and keep the text.
        throw err;
      }
    },
    [locationId, fetchLocationData]
  );

  // --- Loot pickup ---

  const handlePickupLoot = useCallback(
    async (lootId: number) => {
      if (!character?.id || !locationId) return;
      try {
        await axios.post(
          `${BASE_URL}/locations/${locationId}/loot/${lootId}/pickup`,
          { character_id: character.id }
        );
        toast.success('Предмет подобран');
        await fetchLocationData();
      } catch (err) {
        const message =
          axios.isAxiosError(err) && err.response?.data?.detail
            ? err.response.data.detail
            : 'Не удалось подобрать предмет';
        toast.error(message);
      }
    },
    [character?.id, locationId, fetchLocationData]
  );

  // Reset post form choice when character arrives at location
  useEffect(() => {
    setShowPostForm(false);
  }, [character?.current_location?.id]);

  // --- Quick move ---

  const handleQuickMove = useCallback(async () => {
    if (!character?.id || !location) return;
    const cost = neighborEntry?.energy_cost ? neighborEntry.energy_cost * 2 : 0;
    if (!window.confirm(`Быстрое перемещение в "${location.name}" стоит ${cost} выносливости. Продолжить?`)) return;
    setQuickMoving(true);
    try {
      const { data } = await axios.post<QuickMoveResponse>(
        `${BASE_URL}/locations/${location.id}/quick_move`,
        { character_id: character.id },
      );
      dispatch(setCharacterLocation({ id: location.id, name: location.name }));
      // Set cooldown immediately so timer appears without waiting for getMe()
      if (neighborEntry?.energy_cost) {
        setCooldownRemaining(neighborEntry.energy_cost * 60);
      }
      // FEAT-198: a guard encounter on arrival comes with the refreshed activity lock.
      dispatch(getMe());
      toast.success(`Вы переместились в ${location.name}`);
      if (data?.law_encounter) toast('Стража остановила вас!', { icon: '🛡️' });
      if (data?.law_slipped === true) toast(LAW_SLIPPED_TOAST, { icon: '🕶️' });
      await fetchLocationData();
      refreshMovementsAfterOwnMove(); // FEAT-250: the move goes to the strip, not the chronicle
    } catch (err) {
      const message =
        axios.isAxiosError(err) && err.response?.data?.detail
          ? err.response.data.detail
          : 'Не удалось выполнить быстрое перемещение';
      toast.error(message);
    } finally {
      setQuickMoving(false);
    }
  }, [character?.id, location, dispatch, fetchLocationData, refreshMovementsAfterOwnMove]);

  const isCharacterHere = character?.current_location?.id === location?.id;
  // FEAT-198: a prisoner may still write posts in the jail location itself
  // (the server allows exactly this; everything else stays locked).
  // FEAT-202: a country-prison inmate may also move to (and post in) any
  // location of the prison district; the server re-checks every move.
  const prisonMoveAllowed =
    !inBattle && !isGathering && prisonLocationIds !== null && location !== null &&
    prisonLocationIds.has(location.id);
  const jailPostingAllowed =
    inJail && !inBattle && !isGathering && (isCharacterHere || prisonMoveAllowed);
  /**
   * FEAT-257: a decision from the dialogue window / an AI reply goes into the composer.
   * `false` = there is no composer to put it into; the reason is shown.
   */
  const choiceRefusal =
    actionsLocked && !jailPostingAllowed ? CHOICE_LOCKED_TEXT : !isCharacterHere ? CHOICE_NOT_HERE_TEXT : null;
  const pickQuestChoice = useCallback(
    (choice: PendingQuestChoice): boolean => {
      if (choiceRefusal) {
        toast.error(choiceRefusal);
        return false;
      }
      pickPendingChoice(choice);
      return true;
    },
    [choiceRefusal, pickPendingChoice],
  );
  /** The neighbour move UI (post-to-move / quick move) is usable. */
  const moveUiAllowed = !actionsLocked || (inJail && prisonMoveAllowed);

  // FEAT-213: a port page lists the «board» passage only for a pass holder, so a character on the deck of a ship
  // docked here (maybe without a pass any more) learns his way ashore from the deck header (S5).
  const [deckDisembark, setDeckDisembark] = useState<NeighborLocation | null>(null);
  const currentLocationId = character?.current_location?.id ?? null;
  const currentLocationName = character?.current_location?.name ?? '';
  const dockedHere = (location?.docked_ships ?? []).length > 0;
  const currentIsListed = Boolean(location?.neighbors.some((n) => n.id === currentLocationId));
  useEffect(() => {
    setDeckDisembark(null);
    if (!character?.id || !location || !dockedHere || !currentLocationId) return;
    if (isCharacterHere || currentIsListed) return;
    let cancelled = false;
    fetchDeck(currentLocationId, character.id)
      .then((deck) => {
        if (cancelled) return;
        if (deck.ship.status === 'docked' && deck.ship.docked_port?.id === location.id) {
          setDeckDisembark({
            id: currentLocationId,
            name: currentLocationName,
            energy_cost: 0,
            image_url: null,
            recommended_level: 0,
            passage: 'disembark',
            ship_id: deck.ship.id,
          });
        }
      })
      .catch((err) => {
        // 404 = the character's location is not a deck — nothing to offer.
        if (cancelled || (axios.isAxiosError(err) && err.response?.status === HTTP_NOT_FOUND)) return;
        toast.error(apiErrorMessage(err, 'Не удалось проверить, стоит ли здесь ваш корабль'));
      });
    return () => {
      cancelled = true;
    };
  }, [character?.id, location?.id, dockedHere, currentLocationId, currentLocationName, isCharacterHere, currentIsListed]); // eslint-disable-line react-hooks/exhaustive-deps

  // Neighbor links are bidirectional with the same energy_cost.
  // If the character's current location appears in this location's neighbor list,
  // then this location is reachable from the character's current location.
  // FEAT-213: a deck → port passage is missing on the port page for a character without a pass — see above.
  const neighborEntry = useMemo(() => {
    if (!character?.current_location?.id || isCharacterHere || !location) return null;
    return location.neighbors.find((n) => n.id === character.current_location!.id) ?? deckDisembark;
  }, [character?.current_location?.id, isCharacterHere, location, deckDisembark]);
  /**
   * FEAT-213: this move is a port ↔ deck passage (by post only, no quick move). The entry describes the way back
   * (the deck page lists «disembark» to the port), so the move itself is the opposite direction.
   */
  const passageMove: 'board' | 'disembark' | null = neighborEntry?.passage
    ? neighborEntry.passage === 'disembark' && location?.ship_id != null
      ? 'board'
      : 'disembark'
    : null;

  const isNeighborLocation = neighborEntry !== null;

  // FEAT-237 stage 3: gate / squad state for the deep action buttons (PlayerActionsMenu, NPC «Напасть»).
  const squadInvitePartyId =
    myParty &&
    character?.id != null &&
    myParty.leader_character_id === character.id &&
    myParty.members.length < PARTY_MAX_SIZE
      ? myParty.id
      : null;
  const squadMemberIds = useMemo(
    () => new Set(parties.flatMap((p) => p.members.map((m) => m.character_id))),
    [parties],
  );
  const onSquadChanged = useCallback(() => {
    loadParties();
    loadMyParty();
  }, [loadParties, loadMyParty]);
  const interaction = useMemo<LocationInteractionValue>(
    () => ({
      gateStatus: gateStatus as Record<string, (number | null)[]>,
      refetchGates,
      squadInvitePartyId,
      squadMemberIds,
      onSquadChanged,
      pickQuestChoice,
      talkStateVersion,
    }),
    [gateStatus, refetchGates, squadInvitePartyId, squadMemberIds, onSquadChanged, pickQuestChoice, talkStateVersion],
  );

  // --- Loading state ---
  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-[60vh]">
        <div className="w-10 h-10 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
      </div>
    );
  }

  // --- Error state ---
  if (error || !location) {
    return (
      <div className="flex items-center justify-center min-h-[60vh] px-4">
        <div className="bg-site-bg backdrop-blur-sm rounded-card border border-white/10 shadow-card p-6 sm:p-8 flex flex-col items-center gap-4 max-w-sm w-full text-center">
          <svg xmlns="http://www.w3.org/2000/svg" className="w-8 h-8 text-white/30" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
            <path strokeLinecap="round" strokeLinejoin="round" d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z" />
            <path strokeLinecap="round" strokeLinejoin="round" d="M15 11a3 3 0 11-6 0 3 3 0 016 0z" />
          </svg>
          <p className="text-white/60 text-base">{error || 'Локация не найдена'}</p>
          <button
            onClick={() => navigate(-1)}
            className="btn-blue text-sm px-6 py-2"
          >
            Назад
          </button>
        </div>
      </div>
    );
  }

  // FEAT-153 §3.6 — row 3 drops its third track when the location has no
  // gathering nodes (GatheringSection returns null in that case), so the row
  // never carries an empty column.
  const hasGathering = (location.gathering_nodes ?? []).length > 0;
  // FEAT-153 §3.7 — ground loot is the ONLY remaining sidebar block. When there
  // is none, the body grid must collapse to a single track: hiding just the
  // children would leave the hardcoded 400px gutter and keep posts narrow.
  // Anything added back to the sidebar must be OR-ed into this flag.
  const hasSidebar = (location.loot ?? []).length > 0;

  // Interface put away: only the location art, under the site header.
  if (artOnly) return <LocationArtView onClose={() => setArtOnly(false)} />;

  return (
    <LocationInteractionContext.Provider value={interaction}>
    <div className="flex flex-col gap-4 sm:gap-6 pb-10">
      {/* Top bar: back, breadcrumb, labeled favorite (FEAT-152 A1/A8) */}
      <LocationTopBar
        location={location}
        isFavorited={location.is_favorited ?? false}
        onToggleFavorite={handleToggleFavorite}
        onBack={() => navigate(-1)}
        onHideInterface={location.image_url ? () => setArtOnly(true) : undefined}
      />


      {/* Battle lock banner — full mock version (A4): opponent, round,
          whose turn, «Вернуться к бою»; degrades gracefully without preview */}
      {inBattle && (
        <BattleLockBanner
          title="Вы в бою!"
          message="Пока бой не завершён, перемещение, добыча и написание постов недоступны."
          battleId={battleId}
          preview={battlePreview}
          currentCharacterId={character?.id ?? null}
          fallbackLocationId={location.id}
        />
      )}

      {/* Gathering lock banner — shown while a resource-gathering session
          is active. Mirrors BattleLockBanner placement so the player
          always sees what is blocking actions on this page. */}
      {character?.id && isGathering && (
        <GatheringLockBanner characterId={character.id} />
      )}

      {/* Time-sensitive alerts next to banners (§3.5 B6) — hidden when empty */}
      {isCharacterHere && character?.id && (
        <PendingInvitationsPanel locationId={location.id} />
      )}
      {isCharacterHere && character?.id && (
        <PendingPartyInvitesPanel characterId={character.id} locationId={location.id} />
      )}
      {/* FEAT-223: «Вы замечаете…» — place discoveries for the character standing here (hidden when empty) */}
      {isCharacterHere && character?.id && (
        <DiscoveriesPanel key={location.id} locationId={location.id} characterId={character.id} />
      )}

      {/* Hero banner — «Соседние локации» now live inside it (§3.2).
          The dimming wrapper carries the panel's own sizing classes: it is the
          flex child of the hero body, so without them `lg:self-stretch` would
          apply to the wrapper while the panel collapsed to content height. */}
      {/* FEAT-213: the deck of a ship — where it is, the Captain, ships nearby, my place aboard */}
      {location.ship_id != null && character?.id && (
        <ShipDeckHeader
          locationId={location.id}
          shipId={location.ship_id}
          characterId={character.id}
          isCharacterHere={isCharacterHere}
          onShipStatusChange={() => void fetchLocationData()}
        />
      )}
      {/* FEAT-213: ships at the pier of this port */}
      <DockedShips
        ships={location.docked_ships ?? []}
        seaUnrest={Boolean(location.sea_unrest)}
        characterHere={isCharacterHere}
      />

      <LocationHeader
        location={location}
        aside={
          <div
            className={`flex min-h-0 w-full lg:w-[330px] lg:shrink-0 lg:self-stretch ${
              actionsLocked && !(inJail && prisonLocationIds !== null && !inBattle && !isGathering)
                ? 'pointer-events-none opacity-50'
                : ''
            }`}
          >
            <NeighborsSection
              neighbors={location.neighbors}
              enabledIds={inJail && !inBattle && !isGathering ? prisonLocationIds : null}
            />
          </div>
        }
      />

      {/* Row 3 (§3.1/§3.6): Кто здесь | Противники | Добыча ресурсов.
          Equal-height columns; the third track exists only when there are
          gathering nodes. Both templates are written out in full so Tailwind's
          JIT scanner emits them. */}
      <div
        className={`grid grid-cols-1 gap-4 sm:gap-6 items-stretch ${
          hasGathering ? 'lg:grid-cols-[1.5fr_1fr_1fr]' : 'lg:grid-cols-[1.5fr_1fr]'
        }`}
      >
        {/* Players + NPCs + squads — NOT dimmed in battle (A10) */}
        <div className="min-w-0">
          <PlayersSection
            players={location.players}
            npcs={location.npcs ?? []}
            npcMarkers={npcMarkers}
            currentUserId={userId}
            currentCharacterId={character?.id ?? null}
            currentCharacterLevel={Number(character?.level) || 0}
            locationId={location.id}
            locationMarkerType={location.marker_type}
            isCharacterHere={isCharacterHere}
            talkableNpcIds={(gateStatus.npc_dialogue as number[]) ?? []}
            boards={location.boards ?? []}
            boardGateOpen={(gateStatus.board?.length ?? 0) > 0}
            onBoardGatesStale={refetchGates}
            parties={parties}
            partiesError={partiesError}
            onRetryParties={loadParties}
          />
        </div>

        {/* Enemies — single mobs AND packs (§3.4); dimmed while locked */}
        <div className={`min-w-0 ${actionsLocked ? 'pointer-events-none opacity-50' : ''}`}>
          <EnemiesSection
            locationId={location.id}
            characterId={isCharacterHere ? (character?.id ?? null) : null}
            gatedMobIds={(gateStatus.combat as number[]) ?? []}
          />
        </div>

        {/* Resource gathering — moved out of the sidebar (§3.3) */}
        {hasGathering && (
          <div className="min-w-0">
            <GatheringSection
              locationId={location.id}
              characterId={character?.id ?? null}
              inventoryId={character?.id ?? null}
              isCharacterHere={isCharacterHere}
              actionsLocked={actionsLocked}
              nodes={location.gathering_nodes ?? []}
              onGatherSucceeded={fetchLocationData}
            />
          </div>
        )}
      </div>

      {/* FEAT-211: physical trade caravans standing here — only group and guards, never the route.
          Hidden when there are none; dimmed while the character is locked. */}
      <CaravanSection
        locationId={location.id}
        characterId={isCharacterHere ? (character?.id ?? null) : null}
        gatedCaravanIds={(gateStatus.caravan as number[]) ?? []}
        locked={actionsLocked}
        onCaravansChange={setCaravansHere}
        onGatesStale={refetchGates}
      />

      {/* Active battles — full width. Rendered unconditionally on purpose:
          the visibility guard lives inside the component, which owns the 10s
          poll that discovers battles (§3.9). */}
      <BattlesSection
        locationId={location.id}
        characterId={character?.id ?? null}
        inBattle={inBattle}
        players={location.players}
      />

      {/* Dungeon entrance — shown when dungeons exist at this location */}
      {isCharacterHere && !actionsLocked && (
        <DungeonEntrance
          locationId={location.id}
          currentCharacterId={character?.id ?? null}
        />
      )}

      {/* FEAT-180: plots and houses of this location — hidden when none */}
      <HousesSection
        locationId={location.id}
        characterId={character?.id ?? null}
        isCharacterHere={isCharacterHere}
      />

      {/* Body grid: chronicle (posts) + sidebar; sidebar above posts on <lg.
          Both the track template and the sidebar wrapper are conditional (§3.7)
          — with no ground loot the posts span the full container width. */}
      <div
        className={`grid grid-cols-1 gap-4 sm:gap-6 items-start ${
          hasSidebar ? 'lg:grid-cols-[1fr_400px]' : 'lg:grid-cols-1'
        }`}
      >
        {/* LEFT: movement, chronicle heading, post form, posts feed */}
        <div className="order-2 lg:order-1 flex flex-col gap-4 min-w-0">
          {/* Movement choice UI for neighbor locations (B1) */}
          {(character || userIsStaff) &&
            !isCharacterHere && isNeighborLocation && moveUiAllowed && neighborEntry && (
            isTravelOnCooldown ? (
              /* Cooldown timer */
              <div className="bg-site-bg backdrop-blur-sm rounded-card border border-gold-dark/30 p-4 flex items-center gap-3.5">
                <span className="w-10 h-10 shrink-0 flex items-center justify-center rounded-[10px] bg-gold/10 border border-gold-dark/30 text-gold">
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                </span>
                <p className="text-gold-light text-sm">
                  Перемещение будет доступно через{' '}
                  <span className="font-mono font-bold">
                    {cooldownMinutes > 0
                      ? `${cooldownMinutes} мин ${String(cooldownSeconds).padStart(2, '0')} сек`
                      : `${cooldownSeconds} сек`}
                  </span>
                </p>
              </div>
            ) : (
              <div className="flex flex-col sm:flex-row gap-3">
                {/* Option 1: Write post to move */}
                <button
                  onClick={() => setShowPostForm(true)}
                  className={`flex-1 bg-site-bg backdrop-blur-sm rounded-card border p-4 text-left transition-colors duration-200 ease-site ${
                    showPostForm
                      ? 'border-stat-energy bg-stat-energy/10'
                      : 'border-white/10 hover:border-gold-dark/40'
                  }`}
                >
                  <p className="text-white text-sm font-medium mb-1">
                    {passageMove ? PASSAGE_MOVE_LABELS[passageMove] : 'Написать пост для перемещения'}
                  </p>
                  {passageMove ? (
                    <p className="text-site-blue text-xs flex items-center gap-1">
                      <span aria-hidden>⚓</span>
                      Без затрат выносливости; быстрого перемещения нет
                    </p>
                  ) : (
                    <p className="text-stat-energy text-xs flex items-center gap-1">
                      <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                        <path strokeLinecap="round" strokeLinejoin="round" d="M13 10V3L4 14h7v7l9-11h-7z" />
                      </svg>
                      {neighborEntry.energy_cost} выносливости
                    </p>
                  )}
                </button>

                {/* Option 2: Quick move — never for a port ↔ deck passage (FEAT-213: the server refuses it too) */}
                {!location.no_quick_move && !passageMove && (
                  <button
                    onClick={handleQuickMove}
                    disabled={quickMoving}
                    className="flex-1 bg-site-bg backdrop-blur-sm rounded-card border border-white/10 hover:border-gold-dark/40 p-4 text-left transition-colors duration-200 ease-site disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    <p className="text-white text-sm font-medium mb-1">
                      {quickMoving ? 'Перемещение...' : 'Быстрое перемещение'}
                    </p>
                    <p className="text-stat-energy text-xs flex items-center gap-1">
                      <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                        <path strokeLinecap="round" strokeLinejoin="round" d="M13 10V3L4 14h7v7l9-11h-7z" />
                      </svg>
                      {neighborEntry.energy_cost * 2} выносливости
                    </p>
                    <p className="text-white/40 text-xs mt-1">Без написания поста</p>
                  </button>
                )}
              </div>
            )
          )}

          {/* Chronicle heading */}
          <div className="flex items-center gap-3 sm:gap-4">
            <span className="gold-text text-xs sm:text-sm font-medium uppercase tracking-[0.2em] shrink-0">
              Хроника локации
            </span>
            <span className="flex-1 h-px bg-gradient-to-r from-gold-dark/50 to-transparent" />
            <span className="text-white/40 text-xs shrink-0">
              {location.posts.length} постов
            </span>
          </div>

          {/* Create form — shown if character exists or user is staff.
              While the character is locked (battle / gathering), the form is
              replaced by a mock-style hint card (B16). */}
          {(character || userIsStaff) && (
            inBattle ? (
              <div className="bg-site-bg backdrop-blur-sm rounded-card border border-stat-hp/30 flex items-center gap-3.5 p-4 sm:px-5">
                <span className="w-11 h-11 shrink-0 flex items-center justify-center rounded-[11px] bg-stat-hp/15 border border-stat-hp/35 text-stat-hp">
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-[22px] h-[22px]" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M14.5 17.5 3 6V3h3l11.5 11.5" />
                    <path strokeLinecap="round" strokeLinejoin="round" d="m13 19 6-6" />
                    <path strokeLinecap="round" strokeLinejoin="round" d="m16 16 4 4" />
                    <path strokeLinecap="round" strokeLinejoin="round" d="m19 21 2-2" />
                  </svg>
                </span>
                <div className="flex flex-col gap-0.5 min-w-0">
                  <span className="text-stat-hp text-sm font-medium">Вы в бою</span>
                  <span className="text-white/55 text-xs">
                    Написание постов будет доступно после завершения боя.
                  </span>
                </div>
              </div>
            ) : isGathering ? (
              <div className="bg-site-bg backdrop-blur-sm rounded-card border border-stat-energy/30 flex items-center gap-3.5 p-4 sm:px-5">
                <span className="w-11 h-11 shrink-0 flex items-center justify-center rounded-[11px] bg-stat-energy/15 border border-stat-energy/35 text-stat-energy">
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-[22px] h-[22px]" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M11 20A7 7 0 019.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10z" />
                    <path strokeLinecap="round" strokeLinejoin="round" d="M2 21c0-3 1.85-5.36 5.08-6" />
                  </svg>
                </span>
                <div className="flex flex-col gap-0.5 min-w-0">
                  <span className="text-stat-energy text-sm font-medium">Идёт добыча</span>
                  <span className="text-white/55 text-xs">
                    Написание постов будет доступно после завершения добычи.
                  </span>
                </div>
              </div>
            ) : activityLock.locked && !jailPostingAllowed ? (
              <div className="bg-site-bg backdrop-blur-sm rounded-card border border-rarity-epic/30 flex items-center gap-3.5 p-4 sm:px-5">
                <span className="w-11 h-11 shrink-0 flex items-center justify-center rounded-[11px] bg-rarity-epic/15 border border-rarity-epic/35 text-xl" aria-hidden>
                  {activityLock.reason === 'dungeon'
                    ? '🏰'
                    : activityLock.reason === 'asleep'
                      ? '💤'
                      : activityLock.reason === 'reading'
                        ? '📖'
                        : activityLock.reason === 'jail'
                          ? '⛓️'
                          : activityLock.reason === 'law_encounter'
                            ? '🛡️'
                            : activityLock.reason === 'caravan_escort'
                              ? '🐫'
                              : '💫'}
                </span>
                <div className="flex flex-col gap-0.5 min-w-0">
                  <span className="text-white text-sm font-medium">
                    {activityLock.message}
                    {activityLock.until && (
                      <>
                        {' — '}
                        <RemainingText until={activityLock.until} />
                      </>
                    )}
                  </span>
                  <span className="text-white/55 text-xs">
                    {activityLock.reason === 'dungeon'
                      ? 'Написание постов будет доступно после выхода из подземелья.'
                      : activityLock.reason === 'asleep'
                        ? 'Написание постов будет доступно, когда персонаж проснётся.'
                        : activityLock.reason === 'reading'
                          ? 'Написание постов будет доступно, когда персонаж закончит чтение.'
                          : activityLock.reason === 'jail'
                            ? isCountryPrisoner
                              ? 'Вы в тюрьме страны: можно ходить и писать посты только в её локациях.'
                              : 'Из отделения стражи можно писать посты только в самой его локации.'
                            : activityLock.reason === 'law_encounter'
                              ? 'Сначала ответьте страже.'
                              : activityLock.reason === 'caravan_escort'
                                ? 'Вы едете с караваном: ходить, писать посты и торговать нельзя, пока не сойдёте.'
                                : 'Написание постов будет доступно, когда персонаж очнётся.'}
                  </span>
                  {activityLock.reason === 'caravan_escort' && character?.id != null && (
                    <button
                      type="button"
                      onClick={() => setEscortOpen(true)}
                      className="btn-blue self-start mt-1.5 text-xs sm:text-sm !px-4 !py-1.5"
                    >
                      Караван
                    </button>
                  )}
                </div>
              </div>
            ) : (
              /* Post form: shown if at current location, staff (always), or user
                 chose "write post" on a neighbor (not during cooldown). */
              (isCharacterHere || userIsStaff || (isNeighborLocation && showPostForm && !isTravelOnCooldown)) && (
                <PostCreateForm
                  onSubmit={handleSubmitPost}
                  onSubmitAsNpc={userIsStaff ? handleSubmitNpcPost : undefined}
                  gateOptions={gateOptions}
                  questOptions={questOptions}
                  questOptionsError={questOptionsError}
                  onRetryQuestOptions={refetchQuestOptions}
                  deliveries={deliveryOptions}
                  onActionsPanelOpen={refetchQuestOptions}
                  skillOptions={skillOptions?.skills ?? []}
                  skillTargets={skillOptions?.targets ?? []}
                  currentMana={skillOptions?.current_mana ?? null}
                  currentEnergy={skillOptions?.current_energy ?? null}
                  skillOptionsError={skillOptionsError}
                  onRetrySkillOptions={refetchSkillOptions}
                  sealedLetters={sealedLetters}
                  questChoice={pendingChoice}
                  questChoiceProblem={pendingChoiceProblem}
                  questChoiceChecking={pendingChoiceChecking}
                  onRemoveQuestChoice={removePendingChoice}
                  onRecheckQuestChoice={() => void recheckPendingChoice()}
                  openDialogueNpcIds={gateStatus.npc_dialogue ?? []}
                  onAwaitNpcReplies={handleAwaitNpcReplies}
                  disabled={
                    (actionsLocked && !jailPostingAllowed) ||
                    (!isCharacterHere && !isNeighborLocation && !userIsStaff)
                  }
                  isStaff={userIsStaff}
                  npcs={location.npcs ?? []}
                  locationName={location.name}
                />
              )
            )
          )}

          {/* FEAT-246: the addressed NPCs that answer by themselves are «thinking». */}
          {awaitedReplies.length > 0 && (
            <div className="flex flex-col gap-1 px-1" aria-live="polite">
              {awaitedReplies.map((w) => {
                const name = location.npcs?.find((n) => n.id === w.npcId)?.name ?? 'Житель';
                return (
                  <span key={w.token} className="text-white/50 text-xs italic animate-pulse break-words">
                    {name} обдумывает ответ…
                  </span>
                );
              })}
            </div>
          )}

          {/* FEAT-250: who came and went (between the composer and the chronicle) */}
          <MovementFeed locationId={location.id} refreshKey={movementRefreshKey} />

          {/* Posts feed */}
          {location.posts.length === 0 ? (
            <div className="bg-site-bg backdrop-blur-sm rounded-card border border-white/[0.07] p-6 text-center">
              <p className="text-white/50 text-sm">
                Здесь пока нет постов — станьте первым, кто опишет свои действия.
              </p>
            </div>
          ) : (
            <div className="flex flex-col gap-3">
              {location.posts.map((post) => (
                <PostCard
                  key={post.post_id}
                  post={post}
                  currentCharacterId={character?.id ?? null}
                  currentCharacterLevel={Number(character?.level) || 0}
                  currentUserId={userId}
                  players={location.players}
                  locationId={location.id}
                  locationMarkerType={location.marker_type}
                  isCharacterHere={isCharacterHere}
                  onLike={handleLike}
                  onUnlike={handleUnlike}
                  onTagPlayer={handleTagPlayer}
                  onReport={handleReport}
                  onRequestDeletion={handleRequestDeletion}
                  isLatestPostInLocation={post.post_id === location.posts[0]?.post_id}
                  currentUserRole={userRole}
                  onEdit={setEditingPost}
                  onShowHistory={(p) => setHistoryPostId(p.post_id)}
                  npcNames={npcNames}
                  onOpenNpcAction={openNpcAction}
                  ownChoice={ownChoiceTexts[post.post_id]}
                  onRetryOwnChoice={retryOwnChoiceTexts}
                  npcTalk={characterStandsHere ? talkStates[post.character_id] : undefined}
                  onRetryNpcTalk={retryTalkState}
                  isNewestNpcReply={newestReplyByNpc[post.character_id] === post.post_id}
                />
              ))}
            </div>
          )}
        </div>

        {/* RIGHT: sidebar — «На земле» only; gathering moved to row 3 (§3.3)
            and squads into «Кто здесь» (§3.5). Above posts on <lg. */}
        {hasSidebar && (
          <div className="order-1 lg:order-2 flex flex-col gap-4 sm:gap-6 min-w-0">
            <LootSection
              loot={location.loot}
              currentCharacterId={isCharacterHere ? (character?.id ?? null) : null}
              locationId={location.id}
              onPickup={handlePickupLoot}
            />
          </div>
        )}
      </div>

      {/* FEAT-159: post editor. Rendered at page level so a feed re-render
          cannot unmount it mid-edit; it closes only on «Отмена» or a 200. */}
      {editingPost && (
        <PostEditModal
          post={editingPost}
          gateOptions={gateOptions}
          /* The server demands the post's character still stand in the post's
             location before it accepts a gate request (403). Only the author
             can satisfy that, so an admin editing someone else's post is not
             offered the picker. */
          canAddGates={isCharacterHere && editingPost.character_id === (character?.id ?? -1)}
          onSave={handleEditPost}
          onClose={() => setEditingPost(null)}
          questOptions={editQuestOwn ? editQuestOptions : undefined}
          questOptionsError={editQuestOptionsError}
          onRetryQuestOptions={refetchEditQuestOptions}
        />
      )}

      {/* FEAT-246: the NPC window opened from a button under an AI reply. */}
      {npcAction !== null && (
        <NpcProfileModal
          key={`${npcAction.npcId}-${npcAction.action}`}
          npcId={npcAction.npcId}
          onClose={closeNpcAction}
          isCharacterHere={isCharacterHere}
          initialAction={npcAction.action}
        />
      )}

      {/* FEAT-160: post edit history. The kebab entry that opens it is gated on
          the `posts:history` permission (PostCard), and the endpoint behind it
          is guarded by the same permission server-side. */}
      {historyPostId !== null && (
        <PostVersionHistoryModal
          postId={historyPostId}
          onClose={() => setHistoryPostId(null)}
        />
      )}

      {/* FEAT-212: the escort panel, opened from the «Вы в охране каравана» lock block. */}
      {escortOpen && character?.id != null && (
        <CaravanEscortModal characterId={character.id} onClose={() => setEscortOpen(false)} />
      )}
    </div>
    </LocationInteractionContext.Provider>
  );
};

export default LocationPage;
