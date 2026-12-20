import { useCallback, useEffect, useSyncExternalStore } from 'react';
import toast from 'react-hot-toast';
import { fetchEditorColors, updateEditorColors, type EditorColorsUpdate } from '../api/editorColors';
import { apiErrorMessage } from '../api/errors';
import { useAppSelector } from '../redux/store';
import { normalizeHex, SAVED_COLORS_MAX } from '../components/CommonComponents/WysiwygEditor/colorUtils';

/*
  The player's post-editor colours (FEAT-254), stored per account in
  user-service. Several editors can be on one page (a post form plus an edit
  modal), so the state lives in one module-level store: loaded once per
  account, shared by every editor, saved to the server on change.

  Saving is optimistic: the colour works right away; if the server refuses,
  the player sees a Russian toast and the local set stays as it is.
*/

type LoadStatus = 'idle' | 'loading' | 'ready' | 'error';

interface EditorColorsState {
  userId: number | null;
  status: LoadStatus;
  savedColors: string[];
  lastColor: string | null;
  loadError: string | null;
}

/** Wait this long after the last paint before saving "last colour" to the server. */
const LAST_COLOR_SAVE_DELAY_MS = 800;

let state: EditorColorsState = {
  userId: null,
  status: 'idle',
  savedColors: [],
  lastColor: null,
  loadError: null,
};
const listeners = new Set<() => void>();
let lastColorTimer: ReturnType<typeof setTimeout> | null = null;

const setState = (patch: Partial<EditorColorsState>) => {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

const getSnapshot = () => state;

const load = async (userId: number) => {
  setState({ userId, status: 'loading', loadError: null });
  try {
    const { data } = await fetchEditorColors();
    if (state.userId !== userId) return;
    setState({
      status: 'ready',
      savedColors: data.saved_colors,
      // A colour painted locally while loading wins over the stored one.
      lastColor: state.lastColor ?? data.last_color,
    });
  } catch (error) {
    if (state.userId !== userId) return;
    setState({
      status: 'error',
      loadError: apiErrorMessage(error, 'Не удалось загрузить ваши цвета'),
    });
  }
};

const save = async (patch: EditorColorsUpdate) => {
  if (state.userId == null) return;
  try {
    await updateEditorColors(patch);
  } catch (error) {
    toast.error(apiErrorMessage(error, 'Не удалось сохранить цвета в аккаунте'));
  }
};

const useEditorColors = () => {
  const userId = useAppSelector((s) => s.user.id);
  const snap = useSyncExternalStore(subscribe, getSnapshot);

  useEffect(() => {
    if (userId == null) {
      if (state.userId !== null) {
        setState({ userId: null, status: 'idle', savedColors: [], lastColor: null, loadError: null });
      }
      return;
    }
    if (state.userId !== userId) {
      setState({ savedColors: [], lastColor: null });
      void load(userId);
    }
  }, [userId]);

  const reload = useCallback(() => {
    if (userId != null) void load(userId);
  }, [userId]);

  /** Remember the colour just painted with (saved to the account a moment later). */
  const rememberLastColor = useCallback((color: string) => {
    const hex = normalizeHex(color);
    if (!hex || hex === state.lastColor) return;
    setState({ lastColor: hex });
    if (lastColorTimer) clearTimeout(lastColorTimer);
    lastColorTimer = setTimeout(() => {
      lastColorTimer = null;
      void save({ last_color: hex });
    }, LAST_COLOR_SAVE_DELAY_MS);
  }, []);

  /** Add to the set. Returns an error text (Russian) when it cannot be added. */
  const addSavedColor = useCallback((color: string): string | null => {
    const hex = normalizeHex(color);
    if (!hex) return 'Некорректный цвет';
    // The whole set is sent on save: before it is loaded that would wipe the
    // colours stored in the account.
    if (state.status !== 'ready') return 'Свои цвета ещё не загружены — попробуйте ещё раз';
    if (state.savedColors.includes(hex)) return 'Этот цвет уже в наборе';
    if (state.savedColors.length >= SAVED_COLORS_MAX) {
      return `В наборе не больше ${SAVED_COLORS_MAX} цветов — удалите лишний`;
    }
    const next = [...state.savedColors, hex];
    setState({ savedColors: next });
    void save({ saved_colors: next });
    return null;
  }, []);

  const removeSavedColor = useCallback((color: string) => {
    const next = state.savedColors.filter((c) => c !== color);
    if (next.length === state.savedColors.length) return;
    setState({ savedColors: next });
    void save({ saved_colors: next });
  }, []);

  return {
    isLoggedIn: userId != null,
    status: snap.status,
    loadError: snap.loadError,
    savedColors: snap.savedColors,
    lastColor: snap.lastColor,
    reload,
    rememberLastColor,
    addSavedColor,
    removeSavedColor,
  };
};

export default useEditorColors;
