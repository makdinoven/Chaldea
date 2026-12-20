import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAppDispatch, useAppSelector } from '../redux/store';
import {
  addNotification,
  selectNotificationPreferences,
  type NotificationItem,
} from '../redux/slices/notificationSlice';
import { addMessage, removeMessage } from '../redux/slices/chatSlice';
import {
  receivePrivateMessage,
  receiveMessageDeleted,
  receiveMessageEdited,
  receiveConversationCreated,
  receiveConversationRead,
  receiveConversationPinChanged,
  receiveTyping,
  receiveReaction,
  removeOptimisticMessage,
  removeConversation,
  receiveOwnSentMessage,
} from '../redux/slices/messengerSlice';
import {
  handleAuctionOutbid,
  handleAuctionSold,
  handleAuctionWon,
  handleAuctionExpired,
} from '../redux/slices/auctionSlice';
import {
  receiveTicketReply,
  receiveTicketNewMessage,
} from '../redux/slices/ticketSlice';
import type {
  PrivateMessage,
  WsPrivateMessageData,
  WsPrivateMessageDeletedData,
  WsMessageEditedData,
  WsConversationCreatedData,
  WsConversationReadData,
  WsConversationPinChangedData,
  WsTypingData,
  WsMessageReactionData,
  WsConversationRemovedData,
} from '../types/messenger';
import type {
  WsAuctionOutbidData,
  WsAuctionSoldData,
  WsAuctionWonData,
  WsAuctionExpiredData,
} from '../types/auction';
import type { ChatMessage, ChatChannel } from '../types/chat';
import { getMe } from '../redux/slices/userSlice';
import { getAccessToken, refreshAccessToken } from '../api/authToken';
import toast from 'react-hot-toast';
import { QUEST_UPDATED_EVENT } from '../types/quests';
import { QUEST_LEADS_URL, QUEST_LEADS_WS_KIND, QUEST_LETTER_WS_KIND } from '../types/questLeads';
import { alertPlayer } from '../utils/alertPlayer';
import { battlePath } from '../utils/battlePath';
import { showBattleLinkToast } from '../utils/battleLinkToast';
import { announceSeaNotice } from '../api/sea';
import { announceNpcAiReply } from '../api/npcAi';
import type { SeaNoticeData } from '../types/sea';

/**
 * FEAT-204: law events that change the activity lock out of band (a patrol
 * encounter, a jailing, a release, an auto-resolve). Besides the bell/popup
 * they refresh `/users/me` so ActivityLockBanner / GuardEncounterModal update
 * at once.
 */
const LAW_LOCK_REFRESH_TYPES: ReadonlySet<string> = new Set([
  'law_encounter',
  'law_jailed',
  'law_released',
  'law_resolved',
  // FEAT-212: hired / released / fell out / delivered — the escort lock changes.
  'caravan_escort',
]);

/**
 * FEAT-213: tone of a `ws_type="sea"` popup by its event. `ticket` / `sailor` are the player's own purchase —
 * the Captain window already said so, the notice only goes to the bell (with the sound).
 */
const SEA_ERROR_EVENTS: ReadonlySet<string> = new Set([
  'caught',
  'burnt',
  'ashore',
  'sailor_ashore',
  // FEAT-214: storms and sea monsters
  'storm',
  'raid',
  'raid_lost',
  'drift',
  // FEAT-217: own ships, boarding, NPC pirates, sinking
  'boarding',
  'boarding_won',
  'pirates',
  'sunk',
  'depart_refused',
  'dock_refused',
  'autopilot',
  'wage_unpaid',
]);
const SEA_SUCCESS_EVENTS: ReadonlySet<string> = new Set([
  'arrived',
  'refund',
  'raid_won',
  'storm_relief',
  'raid_repelled',
  // FEAT-217
  'boarding_repelled',
  'boarding_free',
  'pirates_repelled',
  'ship_restored',
  'voyage_paid',
]);
const SEA_BELL_ONLY_EVENTS: ReadonlySet<string> = new Set(['ticket', 'sailor']);
/** Sea texts are a sentence or two — keep them on screen long enough to read. */
const SEA_TOAST_DURATION = 9000;

const MAX_RECONNECT_DELAY = 30000;
const INITIAL_RECONNECT_DELAY = 1000;
const UNAUTHORIZED_RECONNECT_DELAY = 30000;
const WS_CLOSE_NORMAL = 1000;
const WS_CLOSE_UNAUTHORIZED = 4001;

interface WebSocketMessage {
  type: string;
  data?: unknown;
}

/** Fields the notification consumer adds to every bell event it pushes. */
interface BellEventData {
  notification_id?: number;
  message?: string;
  category?: string;
  /** The player chose «только колокольчик» for this kind. */
  silent?: boolean;
  [key: string]: unknown;
}

/** Where a bell entry leads, for events that carry enough to know. */
const bellLink = (type: string, data: BellEventData): string | undefined => {
  switch (type) {
    case 'friend_request':
    case 'wall_post':
      return '/user-profile';
    case 'friend_accepted':
      return typeof data.user_id === 'number' ? `/user-profile/${data.user_id}` : undefined;
    case 'character_request_rejected':
      return '/my-requests';
    // FEAT-216: a customs officer noticed a suspicious caravan — «Досмотреть» waits in that location.
    case 'customs_alert':
      return typeof data.location_id === 'number' ? `/location/${data.location_id}` : undefined;
    // FEAT-219: objective done / quest ready / new quest unlocked — the journal
    // FEAT-223: «В локации «…» вы что-то заметили» — the «Вы замечаете…» block waits in that location
    // FEAT-224: «Летописец предлагает / выдал…» (kind offered / assigned) — the journal («Предложенные задания»)
    // FEAT-249: «В записной книжке новая запись» (kind 'leads') — the «Зацепки» tab
    case 'quest_update':
      if (data.kind === 'discovered' && typeof data.location_id === 'number') return `/location/${data.location_id}`;
      if (data.kind === QUEST_LEADS_WS_KIND || data.kind === QUEST_LETTER_WS_KIND) return QUEST_LEADS_URL;
      return '/profile?tab=quests';
    // FEAT-231: staff alert «край: закрыто «…» / убит уникальный «…»» — that region's quest page
    // FEAT-246: «Житель X отвечает вам в «…»» — the location with the reply
    case 'npc_ai_reply':
      return typeof data.location_id === 'number' ? `/location/${data.location_id}` : undefined;
    case 'world_admin_alert':
      return `/admin/region-quests?region=${typeof data.region_id === 'number' ? data.region_id : 'none'}`;
    // FEAT-252: «судьба «…» ждёт подтверждения / не применилась» — the «Судьбы жителей» tab
    case 'npc_fate_pending':
      return '/admin/region-quests?tab=fates';
    default:
      return undefined;
  }
};

/** Events about fighting get the battle sound (FEAT-216: the customs alert calls the officer to a fight). */
const isBattleEvent = (type: string) =>
  type.startsWith('pvp_') || type.startsWith('battle_') || type === 'customs_alert';

interface UseWebSocketReturn {
  connected: boolean;
}

// Module-level WebSocket reference for sendWsMessage
let activeWs: WebSocket | null = null;

// Outbound frames produced while the socket is briefly reconnecting
// (e.g. right after a production deploy restarts notification-service).
// They are flushed on reconnect, so a transient drop doesn't surface an error.
interface QueuedFrame {
  frame: string;
  ts: number;
}
let outboundQueue: QueuedFrame[] = [];
const OUTBOUND_QUEUE_MAX = 50;
const OUTBOUND_TTL_MS = 30000;

/** Flush queued frames once the socket is open again, dropping stale ones. */
const flushOutboundQueue = (): void => {
  if (!activeWs || activeWs.readyState !== WebSocket.OPEN) return;
  const now = Date.now();
  const pending = outboundQueue;
  outboundQueue = [];
  for (const item of pending) {
    if (now - item.ts > OUTBOUND_TTL_MS) continue; // too old — drop
    try {
      activeWs.send(item.frame);
    } catch {
      // Socket died again mid-flush — keep it for the next reconnect.
      outboundQueue.push(item);
    }
  }
};

/**
 * Send a message through the shared WebSocket connection.
 * If the socket is momentarily reconnecting, the frame is queued and flushed
 * once the connection is back. Returns true if the frame was sent or queued,
 * false only if the queue is full (a genuine inability to deliver).
 */
export const sendWsMessage = (action: string, data: Record<string, unknown>): boolean => {
  const frame = JSON.stringify({ action, data });
  if (activeWs && activeWs.readyState === WebSocket.OPEN) {
    activeWs.send(frame);
    return true;
  }
  if (outboundQueue.length < OUTBOUND_QUEUE_MAX) {
    outboundQueue.push({ frame, ts: Date.now() });
    return true;
  }
  return false;
};

const useWebSocket = (): UseWebSocketReturn => {
  const [connected, setConnected] = useState(false);
  const dispatch = useAppDispatch();
  // FEAT-214: the «К бою» popup navigates inside the app (the Toaster itself is outside the Router).
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const currentUserId = useAppSelector((state) => state.user.id);
  const currentUserIdRef = useRef(currentUserId);
  useEffect(() => {
    currentUserIdRef.current = currentUserId;
  }, [currentUserId]);
  // Messenger events are not filtered by the server; the «Сообщения» setting is applied here.
  const notificationPrefs = useAppSelector(selectNotificationPreferences);
  const messagesModeRef = useRef(notificationPrefs.messages);
  useEffect(() => {
    messagesModeRef.current = notificationPrefs.messages;
  }, [notificationPrefs.messages]);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectDelayRef = useRef(INITIAL_RECONNECT_DELAY);
  const reconnectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;

    const connect = () => {
      // Re-read on every (re)connect so a token refreshed by the HTTP layer
      // (or another tab) is picked up instead of a stale captured one.
      const token = getAccessToken();
      if (!token) {
        setConnected(false);
        return;
      }

      // Close any existing connection
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.onerror = null;
        wsRef.current.onmessage = null;
        wsRef.current.close(WS_CLOSE_NORMAL);
        wsRef.current = null;
        activeWs = null;
      }

      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${protocol}//${window.location.host}/notifications/ws?token=${token}`;

      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;
      activeWs = ws;

      ws.onopen = () => {
        if (!mountedRef.current) return;
        setConnected(true);
        reconnectDelayRef.current = INITIAL_RECONNECT_DELAY;
        // Deliver anything queued while we were reconnecting.
        flushOutboundQueue();
      };

      ws.onmessage = (event: MessageEvent) => {
        if (!mountedRef.current) return;

        try {
          const parsed = JSON.parse(event.data as string) as WebSocketMessage;

          switch (parsed.type) {
            case 'notification': {
              const notification = parsed.data as NotificationItem & { silent?: boolean };
              dispatch(addNotification(notification));
              if (notification.message) {
                alertPlayer({ text: notification.message, silent: notification.silent });
              }
              break;
            }
            case 'chat_message': {
              dispatch(addMessage(parsed.data as ChatMessage));
              break;
            }
            case 'chat_message_deleted': {
              dispatch(
                removeMessage(parsed.data as { id: number; channel: ChatChannel }),
              );
              break;
            }
            case 'pvp_battle_start': {
              const pvpData = parsed.data as {
                battle_id: number;
                location_id?: number;
                attacker_name?: string;
                battle_type?: string;
                notification_id?: number;
              };
              const battleType = pvpData.battle_type;
              const pvpMessage = battleType === 'pvp_attack'
                ? `${pvpData.attacker_name ?? 'Кто-то'} напал на вас! Бой #${pvpData.battle_id} начинается.`
                : `Бой #${pvpData.battle_id} начинается!`;
              alertPlayer({
                text: pvpMessage,
                tone: battleType === 'pvp_attack' ? 'error' : 'success',
                duration: battleType === 'pvp_attack' ? 8000 : 6000,
                sound: 'battle',
              });
              dispatch(addNotification({
                id: pvpData.notification_id ?? Date.now(),
                user_id: 0,
                message: pvpMessage,
                status: 'unread',
                created_at: new Date().toISOString(),
                // Route needs both ids (location/:locationId/battle/:battleId);
                // fall back gracefully if location_id is somehow absent.
                link: pvpData.location_id != null
                  ? battlePath(pvpData.location_id, pvpData.battle_id)
                  : undefined,
              } as NotificationItem));
              break;
            }
            case 'party_invitation': {
              const inv = parsed.data as BellEventData & { leader_name?: string };
              const text = `${inv.leader_name ?? 'Игрок'} приглашает вас в группу`;
              if (inv.notification_id) {
                dispatch(addNotification({
                  id: inv.notification_id,
                  user_id: 0,
                  message: inv.message ?? text,
                  status: 'unread',
                  created_at: new Date().toISOString(),
                } as NotificationItem));
              }
              alertPlayer({ text, duration: 7000, silent: inv.silent });
              break;
            }
            case 'party_started': {
              const ps = parsed.data as {
                battle_id: number;
                battle_url?: string;
              };
              alertPlayer({
                text: `Бой #${ps.battle_id} начинается!`,
                tone: 'success',
                duration: 6000,
                sound: 'battle',
              });
              dispatch(addNotification({
                id: Date.now(),
                user_id: 0,
                message: `Бой #${ps.battle_id} начинается!`,
                status: 'unread',
                created_at: new Date().toISOString(),
                link: ps.battle_url ?? `/battle/${ps.battle_id}`,
              } as NotificationItem));
              break;
            }
            case 'private_message': {
              const pm = parsed.data as WsPrivateMessageData;
              dispatch(receivePrivateMessage(pm));
              // A sound and, in the background, a system notification — no popup:
              // the unread counter already shows it. Not for one's own messages
              // echoed from another device.
              if (pm.sender_id !== currentUserIdRef.current && messagesModeRef.current === 'all') {
                alertPlayer({
                  title: pm.sender_username || 'Новое сообщение',
                  text: pm.content || '📷 Изображение',
                  sound: 'message',
                  noToast: true,
                });
              }
              break;
            }
            case 'private_message_deleted': {
              dispatch(receiveMessageDeleted(parsed.data as WsPrivateMessageDeletedData));
              break;
            }
            case 'private_message_edited': {
              dispatch(receiveMessageEdited(parsed.data as WsMessageEditedData));
              break;
            }
            case 'conversation_created': {
              dispatch(receiveConversationCreated(parsed.data as WsConversationCreatedData));
              break;
            }
            case 'conversation_read': {
              dispatch(receiveConversationRead(parsed.data as WsConversationReadData));
              break;
            }
            case 'conversation_pin_changed': {
              dispatch(receiveConversationPinChanged(parsed.data as WsConversationPinChangedData));
              break;
            }
            case 'conversation_removed': {
              const data = parsed.data as WsConversationRemovedData;
              dispatch(removeConversation(data.conversation_id));
              toast('Вас исключили из беседы');
              break;
            }
            case 'messenger_typing': {
              dispatch(receiveTyping(parsed.data as WsTypingData));
              break;
            }
            case 'message_reaction': {
              const r = parsed.data as WsMessageReactionData;
              dispatch(receiveReaction({ ...r, is_self: r.user_id === currentUserIdRef.current }));
              break;
            }
            case 'messenger_send_ok': {
              dispatch(receiveOwnSentMessage(parsed.data as PrivateMessage));
              break;
            }
            case 'messenger_edit_ok':
            case 'messenger_delete_ok':
            case 'messenger_mark_read_ok':
              // Success confirmations — state already updated via WS broadcast events
              break;
            case 'messenger_error': {
              const errData = parsed.data as { detail?: string; temp_id?: number };
              if (errData.temp_id != null) {
                dispatch(removeOptimisticMessage({ tempId: errData.temp_id }));
              }
              toast.error(errData.detail ?? 'Ошибка мессенджера');
              break;
            }
            case 'messenger_mention': {
              const m = parsed.data as { from_username?: string };
              const text = `${m.from_username ?? 'Кто-то'} упомянул вас`;
              const mode = messagesModeRef.current;
              if (mode === 'off') break;
              alertPlayer({ text, sound: 'message', silent: mode === 'bell' });
              dispatch(addNotification({
                id: Date.now(),
                user_id: 0,
                message: text,
                status: 'unread',
                created_at: new Date().toISOString(),
              } as NotificationItem));
              break;
            }
            case 'auction_outbid': {
              const outbidData = parsed.data as WsAuctionOutbidData;
              dispatch(handleAuctionOutbid(outbidData));
              if (outbidData.message) {
                alertPlayer({ text: outbidData.message, silent: (outbidData as { silent?: boolean }).silent });
                dispatch(addNotification({
                  id: outbidData.notification_id,
                  user_id: 0,
                  message: outbidData.message,
                  status: 'unread',
                  created_at: new Date().toISOString(),
                } as NotificationItem));
              }
              break;
            }
            case 'auction_sold': {
              const soldData = parsed.data as WsAuctionSoldData;
              dispatch(handleAuctionSold(soldData));
              if (soldData.message) {
                alertPlayer({ text: soldData.message, silent: (soldData as { silent?: boolean }).silent });
                dispatch(addNotification({
                  id: soldData.notification_id,
                  user_id: 0,
                  message: soldData.message,
                  status: 'unread',
                  created_at: new Date().toISOString(),
                } as NotificationItem));
              }
              break;
            }
            case 'auction_won': {
              const wonData = parsed.data as WsAuctionWonData;
              dispatch(handleAuctionWon(wonData));
              if (wonData.message) {
                alertPlayer({ text: wonData.message, silent: (wonData as { silent?: boolean }).silent });
                dispatch(addNotification({
                  id: wonData.notification_id,
                  user_id: 0,
                  message: wonData.message,
                  status: 'unread',
                  created_at: new Date().toISOString(),
                } as NotificationItem));
              }
              break;
            }
            case 'auction_expired': {
              const expiredData = parsed.data as WsAuctionExpiredData;
              dispatch(handleAuctionExpired(expiredData));
              if (expiredData.message) {
                alertPlayer({ text: expiredData.message, silent: (expiredData as { silent?: boolean }).silent });
                dispatch(addNotification({
                  id: expiredData.notification_id,
                  user_id: 0,
                  message: expiredData.message,
                  status: 'unread',
                  created_at: new Date().toISOString(),
                } as NotificationItem));
              }
              break;
            }
            case 'ticket_reply': {
              const ticketReplyData = parsed.data as {
                ticket_id: number;
                notification_id?: number;
                message?: string;
              };
              dispatch(receiveTicketReply(ticketReplyData));
              if (ticketReplyData.notification_id && ticketReplyData.message) {
                dispatch(addNotification({
                  id: ticketReplyData.notification_id,
                  user_id: 0,
                  message: ticketReplyData.message,
                  status: 'unread',
                  created_at: new Date().toISOString(),
                } as NotificationItem));
                alertPlayer({ text: ticketReplyData.message });
              }
              break;
            }
            case 'ticket_new_message': {
              const ticketNewMsgData = parsed.data as { ticket_id: number };
              dispatch(receiveTicketNewMessage(ticketNewMsgData));
              break;
            }
            case 'sea': {
              // FEAT-213: departures, arrivals, put ashore, burnt tickets, refunds… The position may have
              // changed (put ashore): refresh `/users/me` first, then tell the open location page / deck header.
              const sea = (parsed.data ?? {}) as SeaNoticeData;
              const event = typeof sea.event === 'string' ? sea.event : '';
              // FEAT-214: a deck battle with sea monsters — the popup and the bell lead to it.
              const seaBattle =
                typeof sea.battle_id === 'number' && typeof sea.location_id === 'number'
                  ? battlePath(sea.location_id, sea.battle_id)
                  : undefined;
              // FEAT-217: a sunk ship threw the deck ashore — the bell leads to that port.
              const seaShore =
                !seaBattle && event === 'sunk' && typeof sea.location_id === 'number'
                  ? `/location/${sea.location_id}`
                  : undefined;
              if (sea.notification_id && typeof sea.message === 'string') {
                dispatch(addNotification({
                  id: sea.notification_id,
                  user_id: 0,
                  message: sea.message,
                  status: 'unread',
                  created_at: new Date().toISOString(),
                  link: seaBattle ?? seaShore,
                } as NotificationItem));
                const tone = SEA_ERROR_EVENTS.has(event) ? 'error' : SEA_SUCCESS_EVENTS.has(event) ? 'success' : 'default';
                alertPlayer({
                  text: sea.message,
                  silent: sea.silent,
                  tone,
                  duration: SEA_TOAST_DURATION,
                  sound: seaBattle ? 'battle' : undefined,
                  noToast: SEA_BELL_ONLY_EVENTS.has(event) || Boolean(seaBattle),
                });
                if (seaBattle && !sea.silent) {
                  showBattleLinkToast({
                    text: sea.message,
                    path: seaBattle,
                    onGo: (path) => navigateRef.current(path),
                    tone: tone === 'error' ? 'error' : 'default',
                    duration: SEA_TOAST_DURATION,
                  });
                }
              }
              void dispatch(getMe()).finally(() => announceSeaNotice(sea));
              break;
            }
            case 'ping':
              // Keepalive — ignore
              break;
            default: {
              // Any other bell event (friends, duels, character requests,
              // battle groups…): into the bell, and a popup unless quietened.
              const data = parsed.data as BellEventData | undefined;
              if (data?.notification_id && typeof data.message === 'string') {
                dispatch(addNotification({
                  id: data.notification_id,
                  user_id: 0,
                  message: data.message,
                  status: 'unread',
                  created_at: new Date().toISOString(),
                  link: bellLink(parsed.type, data),
                } as NotificationItem));
                alertPlayer({
                  text: data.message,
                  silent: data.silent,
                  sound: isBattleEvent(parsed.type) ? 'battle' : 'notification',
                });
              }
              // FEAT-219: an open journal re-fetches its quests
              // (FEAT-223: and an open location page its «Вы замечаете…» block — kind 'discovered')
              if (parsed.type === 'quest_update') {
                window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail: data ?? {} }));
              }
              // FEAT-246: an open location page re-reads its feed (the NPC's reply appears)
              if (parsed.type === 'npc_ai_reply') announceNpcAiReply(data ?? {});
              if (LAW_LOCK_REFRESH_TYPES.has(parsed.type)) {
                void dispatch(getMe());
              }
              break;
            }
          }
        } catch {
          // Non-JSON or malformed message — ignore
        }
      };

      ws.onclose = (event: CloseEvent) => {
        if (!mountedRef.current) return;
        setConnected(false);

        if (event.code === WS_CLOSE_UNAUTHORIZED) {
          // Token invalid/expired — use longer delay, refresh the token first
          // so the reconnect uses a fresh one instead of retrying a dead one.
          // WS failures never clear tokens or trigger logout (FEAT-150):
          // a fatal refresh is resolved by the HTTP layer's handleAuthFailure.
          reconnectDelayRef.current = UNAUTHORIZED_RECONNECT_DELAY;
          void refreshAccessToken(token).finally(() => {
            scheduleReconnect();
          });
          return;
        }

        scheduleReconnect();
      };

      ws.onerror = () => {
        // onclose will fire after onerror, reconnect is handled there
      };
    };

    const scheduleReconnect = () => {
      if (!mountedRef.current) return;

      const delay = reconnectDelayRef.current;
      reconnectDelayRef.current = Math.min(delay * 2, MAX_RECONNECT_DELAY);

      reconnectTimeoutRef.current = setTimeout(() => {
        if (mountedRef.current) {
          connect();
        }
      }, delay);
    };

    connect();

    return () => {
      mountedRef.current = false;

      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current);
        reconnectTimeoutRef.current = null;
      }

      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.onerror = null;
        wsRef.current.onmessage = null;
        wsRef.current.close(WS_CLOSE_NORMAL);
        wsRef.current = null;
        activeWs = null;
      }

      setConnected(false);
    };
  }, [dispatch]);

  return { connected };
};

export { useWebSocket };
export default useWebSocket;
