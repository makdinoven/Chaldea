// FEAT-249 — «Зацепки»: the character's notebook of quest leads (who / where / a hint; the quest title only in
// a source-7 «где взять — не знаю» record, where the player already read it in the «Нужно: …» line).
// One parchment sheet (design system §16) inside the profile panel (§18): «Новое с прошлого раза», then
// region → location → entries. Opening the tab marks everything read on the server; the highlights stay
// until the player leaves the tab.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';
import {
  BellRing,
  CheckCheck,
  ChevronDown,
  ClipboardList,
  Ear,
  Eye,
  EyeOff,
  FileQuestion,
  Mail,
  MailOpen,
  NotebookPen,
  Pin,
  PinOff,
  ScrollText,
  Search,
  Sparkles,
} from 'lucide-react';
import { apiErrorMessage } from '../../../api/errors';
import { fetchQuestLeads, markQuestLeadsRead, updateQuestLead } from '../../../api/questLeads';
import PanelShell, { PANEL_DESKTOP_HEIGHT_CLASS } from '../PanelShell';
import QuestLetterModal from './QuestLetterModal';
import FilterChips, { type FilterChipItem } from '../shared/FilterChips';
import EmptyState from '../shared/EmptyState';
import ErrorState from '../shared/ErrorState';
import LoadingState from '../shared/LoadingState';
import PanelScrollArea from '../shared/PanelScrollArea';
import PanelToolbar from '../shared/PanelToolbar';
import { QUEST_UPDATED_EVENT, type QuestUpdateEventDetail } from '../../../types/quests';
import type {
  QuestLeadChangeKind,
  QuestLeadCounts,
  QuestLeadEntry,
  QuestLeadRegion,
  QuestLeadView,
} from '../../../types/questLeads';

interface QuestLeadsPanelProps {
  characterId: number;
  /** The tab counter: 0 once the notebook was read */
  onUnreadChange?: (unread: number) => void;
}

const VIEW_LABELS: Record<QuestLeadView, string> = {
  active: 'Актуальные',
  archive: 'Архив',
  hidden: 'Скрытые',
};

const EMPTY_TEXT: Record<QuestLeadView, { message: string; hint?: string }> = {
  active: {
    message: 'Записей пока нет',
    hint: 'Загляните в локации, поговорите с жителями — персонаж сам запишет, у кого есть дело',
  },
  archive: { message: 'Архив пуст', hint: 'Старые записи попадают сюда сами' },
  hidden: { message: 'Скрытых записей нет' },
};

const ICON_PROPS = { size: 18, strokeWidth: 1.7, className: 'text-ink-muted shrink-0 mt-[3px]' } as const;

/** The source of a record: how the character learned about it */
const SOURCE_ICONS: Record<string, { icon: ReactNode; label: string }> = {
  seen: { icon: <Eye {...ICON_PROPS} />, label: 'Видели сами' },
  rumour: { icon: <Ear {...ICON_PROPS} />, label: 'Слух' },
  letter: { icon: <Mail {...ICON_PROPS} />, label: 'Письмо' },
  after_quest: { icon: <ScrollText {...ICON_PROPS} />, label: 'Подсказали после задания' },
  find: { icon: <Search {...ICON_PROPS} />, label: 'Находка' },
  unlock: { icon: <BellRing {...ICON_PROPS} />, label: 'Весть' },
  // source 7: «Нужно: задание «X»» of a locked card
  hint_where: { icon: <ClipboardList {...ICON_PROPS} />, label: 'Подсказка из условия' },
  hint_unknown: { icon: <FileQuestion {...ICON_PROPS} />, label: 'Подсказка из условия — где взять, неизвестно' },
};

const sourceIcon = (entry: QuestLeadEntry) => {
  if (entry.source === 'hint') return SOURCE_ICONS[entry.hint === 'where' ? 'hint_where' : 'hint_unknown'];
  return SOURCE_ICONS[entry.source] ?? SOURCE_ICONS.seen;
};

const ACTION_BUTTON =
  'w-9 h-9 inline-flex items-center justify-center rounded-full text-ink-muted hover:text-ink hover:bg-parchment-dark/60 transition-colors duration-200 ease-site disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline focus-visible:outline-2 focus-visible:outline-ink-muted';

/** The notebook counts as read once it stayed open this long (a profile that remounts while loading reads nothing) */
const MARK_READ_DELAY_MS = 1500;

const ZERO_COUNTS: QuestLeadCounts = { active: 0, archive: 0, hidden: 0, unread: 0 };

/** «1 новая», «3 новые», «5 новых» */
const newCountText = (n: number): string => {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return `${n} новая`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${n} новые`;
  return `${n} новых`;
};

/** What the highlight of an unread record remembers (the server forgets it once the notebook is read) */
interface Highlight {
  kind: QuestLeadChangeKind;
  note: string | null;
}

interface EntryRowProps {
  entry: QuestLeadEntry;
  highlight?: Highlight;
  /** «Новое с прошлого раза»: the location is named in the row */
  placeName?: string | null;
  busy: boolean;
  onChange: (entry: QuestLeadEntry, change: { pinned?: boolean; hidden?: boolean }) => void;
  /** FEAT-249 stage 3: open the letter (sealed = how to open it; opened = its text) */
  onOpenLetter: (entry: QuestLeadEntry) => void;
}

const EntryRow = ({ entry, highlight, placeName, busy, onChange, onOpenLetter }: EntryRowProps) => {
  const source = sourceIcon(entry);
  const letter = entry.letter ?? null;
  const taken = entry.status === 'taken';
  const done = entry.status === 'done';
  // gone for good: failed without a second try, or somebody else was faster
  const lost = entry.status === 'failed' || entry.status === 'missed';
  return (
    <li
      className={`relative flex flex-wrap items-start gap-x-3 gap-y-1 py-2.5 ${
        highlight ? 'bg-gold/[0.10] -mx-2 px-2 rounded-md' : ''
      }`}
    >
      {highlight && (
        <span className="absolute -top-1.5 right-1 px-1.5 py-px rounded-sm bg-gold text-[10px] font-semibold uppercase tracking-wide text-black shadow-sm">
          {highlight.kind === 'new' ? 'новое' : 'обновлено'}
        </span>
      )}
      <div className="flex items-start gap-2.5 sm:gap-3 flex-1 min-w-[11rem]">
        <span title={source.label} aria-label={source.label} role="img" className="shrink-0">
          {source.icon}
        </span>
        <div className="flex-1 min-w-0">
          {placeName && <p className="font-lore text-ink-muted text-xs break-words">{placeName}</p>}
          <p
            className={`lore-body text-[15px] sm:text-base break-words ${done ? 'line-through' : ''} ${
              lost ? 'opacity-50' : ''
            }`}
          >
            {entry.text}
          </p>
          {entry.gist && <p className="font-lore italic text-ink-muted text-sm mt-0.5 break-words">{entry.gist}</p>}
          {highlight?.note && <p className="font-lore italic text-ink-muted text-sm mt-0.5">— {highlight.note}</p>}
          <div className="flex flex-wrap gap-1.5 mt-1 empty:hidden">
            {letter?.sealed && <span className="lore-badge">запечатано</span>}
            {entry.status === 'early' && !letter?.sealed && <span className="lore-badge lore-badge-warn">рано</span>}
            {taken && entry.status_note && <span className="lore-badge">{entry.status_note}</span>}
            {done && entry.status_note && <span className="lore-badge lore-badge-ok">{entry.status_note}</span>}
            {lost && entry.status_note && (
              <span className="lore-badge lore-badge-danger">{entry.status_note}</span>
            )}
            {entry.source === 'hint' && entry.hint === 'unknown' && <span className="lore-badge">не знаю где</span>}
            {entry.knowledge === 'heard' && entry.source !== 'hint' && !letter && (
              <span className="lore-badge">слух</span>
            )}
            {entry.pinned && <span className="lore-badge">закреплено</span>}
          </div>
        </div>
      </div>
      <div className="flex gap-1 shrink-0 ml-auto">
        {letter && (
          <button
            type="button"
            className={ACTION_BUTTON}
            onClick={() => onOpenLetter(entry)}
            aria-label={letter.sealed ? `Запечатанное письмо от ${letter.seal_name}` : `Прочесть письмо от ${letter.seal_name}`}
            title={letter.sealed ? 'Запечатанное письмо' : 'Прочесть письмо'}
          >
            {letter.sealed ? <Mail size={17} strokeWidth={1.8} /> : <MailOpen size={17} strokeWidth={1.8} />}
          </button>
        )}
        <button
          type="button"
          className={ACTION_BUTTON}
          disabled={busy}
          onClick={() => onChange(entry, { pinned: !entry.pinned })}
          aria-label={entry.pinned ? 'Открепить запись' : 'Закрепить запись'}
          title={entry.pinned ? 'Открепить' : 'Закрепить'}
        >
          {entry.pinned ? <PinOff size={17} strokeWidth={1.8} /> : <Pin size={17} strokeWidth={1.8} />}
        </button>
        <button
          type="button"
          className={ACTION_BUTTON}
          disabled={busy}
          onClick={() => onChange(entry, { hidden: !entry.hidden })}
          aria-label={entry.hidden ? 'Вернуть запись' : 'Скрыть запись'}
          title={entry.hidden ? 'Вернуть' : 'Скрыть'}
        >
          {entry.hidden ? <Eye size={17} strokeWidth={1.8} /> : <EyeOff size={17} strokeWidth={1.8} />}
        </button>
      </div>
    </li>
  );
};

const regionKey = (region: QuestLeadRegion, index: number) =>
  region.region_id != null ? `r${region.region_id}` : `other-${index}`;

const QuestLeadsPanel = ({ characterId, onUnreadChange }: QuestLeadsPanelProps) => {
  const [view, setView] = useState<QuestLeadView>('active');
  const [regions, setRegions] = useState<QuestLeadRegion[]>([]);
  const [counts, setCounts] = useState<QuestLeadCounts>(ZERO_COUNTS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  // Unread records seen while the tab is open: quest_id -> what changed (kept until the tab is left)
  const [highlights, setHighlights] = useState<Map<number, Highlight>>(() => new Map());
  const [onlyNew, setOnlyNew] = useState(false);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [marking, setMarking] = useState(false);
  const [letterOf, setLetterOf] = useState<QuestLeadEntry | null>(null);
  const markErrorShown = useRef(false);
  const markTimer = useRef<number | null>(null);

  const cancelAutoMark = () => {
    if (markTimer.current != null) {
      window.clearTimeout(markTimer.current);
      markTimer.current = null;
    }
  };

  const markRead = useCallback(
    async (manual: boolean) => {
      try {
        await markQuestLeadsRead(characterId);
        onUnreadChange?.(0);
        setCounts((c) => ({ ...c, unread: 0 }));
      } catch (err) {
        // the automatic mark is quiet after the first failure; the button always reports
        if (manual || !markErrorShown.current) {
          markErrorShown.current = true;
          toast.error(apiErrorMessage(err, 'Не удалось отметить записи прочитанными'));
        }
      }
    },
    [characterId, onUnreadChange],
  );

  const load = useCallback(async () => {
    try {
      const data = await fetchQuestLeads(characterId, view);
      const nextRegions = Array.isArray(data?.regions) ? data.regions : [];
      setRegions(nextRegions);
      setCounts(data?.counts ?? ZERO_COUNTS);
      setError(null);
      const fresh: [number, Highlight][] = [];
      for (const region of nextRegions) {
        for (const loc of region.locations) {
          for (const entry of loc.entries) {
            if (entry.unread) fresh.push([entry.quest_id, { kind: entry.change_kind ?? 'new', note: entry.change_note ?? null }]);
          }
        }
      }
      if (fresh.length > 0 || (data?.counts?.unread ?? 0) > 0) {
        if (fresh.length > 0) {
          setHighlights((prev) => {
            const next = new Map(prev);
            fresh.forEach(([id, h]) => next.set(id, h));
            return next;
          });
        }
        // opening the tab reads everything; the highlights stay
        cancelAutoMark();
        markTimer.current = window.setTimeout(() => {
          markTimer.current = null;
          void markRead(false);
        }, MARK_READ_DELAY_MS);
      }
    } catch (err) {
      const message = apiErrorMessage(err, 'Не удалось загрузить зацепки');
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [characterId, view, markRead]);

  useEffect(() => {
    setLoading(true);
    void load();
  }, [load]);

  useEffect(() => cancelAutoMark, []);

  // A solo turn-in sends no push: a notebook left open in another browser tab catches up when it is shown again
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === 'visible') void load();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [load]);

  // A quest push (taken / unlocked / discovered / the batched «В записной книжке…») may change the notebook
  useEffect(() => {
    const onQuestUpdated = (e: Event) => {
      const detail = (e as CustomEvent<QuestUpdateEventDetail>).detail;
      if (detail?.character_id != null && detail.character_id !== characterId) return;
      void load();
    };
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    return () => window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
  }, [characterId, load]);

  const handleChange = async (entry: QuestLeadEntry, change: { pinned?: boolean; hidden?: boolean }) => {
    setBusyId(entry.quest_id);
    try {
      await updateQuestLead(entry.quest_id, characterId, change);
      if (change.hidden === true) toast.success('Запись скрыта');
      else if (change.hidden === false) toast.success('Запись возвращена');
      await load();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось обновить зацепку'));
    } finally {
      setBusyId(null);
    }
  };

  const handleMarkAll = async () => {
    cancelAutoMark();
    setMarking(true);
    await markRead(true);
    setHighlights(new Map());
    setOnlyNew(false);
    setMarking(false);
  };

  const toggleRegion = (key: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  // the regions as shown: «только новое» keeps the highlighted records only
  const shownRegions = useMemo(() => {
    if (!onlyNew) return regions;
    return regions
      .map((region) => ({
        ...region,
        locations: region.locations
          .map((loc) => ({ ...loc, entries: loc.entries.filter((e) => highlights.has(e.quest_id)) }))
          .filter((loc) => loc.entries.length > 0),
      }))
      .filter((region) => region.locations.length > 0);
  }, [regions, onlyNew, highlights]);

  // «Новое с прошлого раза»: the highlighted records of this view, with their place
  const recent = useMemo(() => {
    const out: { entry: QuestLeadEntry; place: string | null }[] = [];
    for (const region of regions) {
      for (const loc of region.locations) {
        for (const entry of loc.entries) {
          if (highlights.has(entry.quest_id)) out.push({ entry, place: loc.location_name });
        }
      }
    }
    return out;
  }, [regions, highlights]);

  const regionNewCount = (region: QuestLeadRegion) =>
    region.locations.reduce((n, loc) => n + loc.entries.filter((e) => highlights.has(e.quest_id)).length, 0);

  const chips: FilterChipItem[] = (Object.keys(VIEW_LABELS) as QuestLeadView[]).map((key) => ({
    key,
    label: VIEW_LABELS[key],
    count: counts[key],
  }));

  const renderEntries = (entries: QuestLeadEntry[]) => (
    <ul className="flex flex-col divide-y divide-parchment-dark/70">
      {entries.map((entry) => (
        <EntryRow
          key={entry.quest_id}
          entry={entry}
          highlight={highlights.get(entry.quest_id)}
          busy={busyId === entry.quest_id}
          onChange={(e, c) => void handleChange(e, c)}
          onOpenLetter={setLetterOf}
        />
      ))}
    </ul>
  );

  const renderBody = () => {
    if (loading) return <LoadingState />;
    if (error && regions.length === 0) return <ErrorState message={error} onRetry={() => void load()} />;
    if (shownRegions.length === 0) {
      if (onlyNew) {
        return (
          <EmptyState
            icon={<Sparkles size={36} strokeWidth={1.3} className="text-white/20" />}
            message="Нового нет"
            hint="Все записи уже прочитаны"
          />
        );
      }
      return (
        <EmptyState
          icon={<NotebookPen size={36} strokeWidth={1.3} className="text-white/20" />}
          message={EMPTY_TEXT[view].message}
          hint={EMPTY_TEXT[view].hint}
        />
      );
    }
    return (
      <article className="book-page rounded-card shadow-page p-4 sm:p-6 flex flex-col gap-5">
        {!onlyNew && recent.length > 0 && (
          <section className="flex flex-col gap-2" aria-label="Новое с прошлого раза">
            <h3 className="lore-heading text-lg flex items-center gap-2">
              <Sparkles size={18} strokeWidth={1.7} className="text-ink-muted shrink-0" />
              Новое с прошлого раза
            </h3>
            <div className="lore-divider" />
            <ul className="flex flex-col divide-y divide-parchment-dark/70">
              {recent.map(({ entry, place }) => (
                <EntryRow
                  key={`recent-${entry.quest_id}`}
                  entry={entry}
                  highlight={highlights.get(entry.quest_id)}
                  placeName={place}
                  busy={busyId === entry.quest_id}
                  onChange={(e, c) => void handleChange(e, c)}
                  onOpenLetter={setLetterOf}
                />
              ))}
            </ul>
          </section>
        )}
        {shownRegions.map((region, ri) => {
          const key = regionKey(region, ri);
          const isCollapsed = collapsed.has(key);
          const fresh = regionNewCount(region);
          return (
            <section key={key} className="flex flex-col gap-2">
              <button
                type="button"
                onClick={() => toggleRegion(key)}
                aria-expanded={!isCollapsed}
                className="flex items-center gap-2 text-left min-h-[36px] rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-ink-muted"
              >
                <ChevronDown
                  size={18}
                  strokeWidth={1.8}
                  className={`text-ink-muted shrink-0 transition-transform duration-200 ease-site ${
                    isCollapsed ? '-rotate-90' : ''
                  }`}
                />
                <span className="lore-heading text-lg break-words min-w-0">
                  {region.region_name}
                  {fresh > 0 && (
                    <span className="font-lore text-sm text-ink-muted whitespace-nowrap"> · {newCountText(fresh)}</span>
                  )}
                </span>
              </button>
              <div className="lore-divider" />
              {!isCollapsed &&
                region.locations.map((loc, li) => (
                  <div key={loc.location_id ?? `nowhere-${li}`} className="flex flex-col">
                    <h4 className="font-lore text-ink-muted text-sm mt-1 break-words">
                      {loc.location_name || 'Без названия'}
                    </h4>
                    {renderEntries(loc.entries)}
                  </div>
                ))}
            </section>
          );
        })}
      </article>
    );
  };

  const hasNew = highlights.size > 0 || (counts.unread ?? 0) > 0;

  return (
    <PanelShell
      title="Зацепки"
      icon={<NotebookPen size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
      className={`${PANEL_DESKTOP_HEIGHT_CLASS} lg:col-span-2`}
      bodyClassName="flex-1 min-h-0 flex flex-col"
    >
      <PanelToolbar>
        <div className="flex flex-col gap-2 w-full min-w-0">
          <FilterChips
            items={chips}
            active={view}
            onChange={(key) => setView(key as QuestLeadView)}
            className="w-full min-w-0"
          />
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              aria-pressed={onlyNew}
              onClick={() => setOnlyNew((v) => !v)}
              disabled={!onlyNew && highlights.size === 0}
              className={`min-h-[36px] px-3 rounded-full border text-xs font-medium transition-colors duration-200 ease-site disabled:opacity-40 disabled:cursor-not-allowed ${
                onlyNew
                  ? 'border-gold/60 bg-gold/[0.12] text-gold'
                  : 'border-white/15 text-white/60 hover:text-white hover:border-white/35'
              }`}
            >
              Только новое{highlights.size > 0 ? ` · ${highlights.size}` : ''}
            </button>
            <button
              type="button"
              onClick={() => void handleMarkAll()}
              disabled={!hasNew || marking}
              className="min-h-[36px] px-3 inline-flex items-center gap-1.5 rounded-full border border-white/15 text-xs font-medium text-white/60 hover:text-white hover:border-white/35 transition-colors duration-200 ease-site disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <CheckCheck size={15} strokeWidth={1.8} />
              Отметить всё прочитанным
            </button>
          </div>
        </div>
      </PanelToolbar>
      <PanelScrollArea>{renderBody()}</PanelScrollArea>
      <QuestLetterModal
        characterId={characterId}
        questId={letterOf?.quest_id ?? null}
        sealName={letterOf?.letter?.seal_name}
        onClose={() => setLetterOf(null)}
      />
    </PanelShell>
  );
};

export default QuestLeadsPanel;
