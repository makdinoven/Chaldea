import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import {
  adminCreateSiteTheme,
  adminDeleteSiteTheme,
  adminListSiteThemes,
  adminUpdateSiteTheme,
  GIFT_MAX_MARKS,
  GIFT_MAX_QUANTITY,
  THEME_NAME_MAX,
  type SiteThemeAdmin,
  type SiteThemeAdminList,
  type SiteThemeForm,
  type SiteThemeSlug,
} from '../../../api/siteTheme';
import { apiErrorMessage } from '../../../api/errors';
import ItemPicker, { type PickedItem } from '../AdminActivities/ItemPicker';
import TitlePicker, { type PickedTitle } from './TitlePicker';

/* FEAT-263 — «Оформление сайта»: seasonal themes on a schedule and their gift (Admin only: themes:manage).
   Times are Kyiv local time; the server converts them to UTC. */

const STATE_STYLE: Record<SiteThemeAdmin['state'], string> = {
  active: 'border-site-blue/60 text-site-blue',
  upcoming: 'border-white/25 text-white/70',
  ended: 'border-white/10 text-white/40',
  off: 'border-white/10 text-white/40',
};

const formatKyiv = (local: string) => {
  const [date, time] = local.split('T');
  const [y, m, d] = date.split('-');
  return `${d}.${m}.${y} ${time}`;
};

const stateLabel = (t: SiteThemeAdmin) => {
  if (t.state === 'active') return 'Сейчас активна';
  if (t.state === 'upcoming') return `Начнётся ${formatKyiv(t.starts_at_kyiv)}`;
  if (t.state === 'ended') return 'Закончилась';
  return 'Выключена';
};

interface Draft {
  slug: SiteThemeSlug;
  name: string;
  enabled: boolean;
  starts: string;
  ends: string;
  title: PickedTitle | null;
  item: PickedItem | null;
  quantity: number;
  marks: number;
}

const toDraft = (t: SiteThemeAdmin): Draft => ({
  slug: t.slug,
  name: t.name,
  enabled: t.enabled,
  starts: t.starts_at_kyiv,
  ends: t.ends_at_kyiv,
  title: t.gift_title_id ? { id: t.gift_title_id, name: t.gift_title_name ?? `Титул #${t.gift_title_id}` } : null,
  item: t.gift_item_id
    ? { id: t.gift_item_id, name: t.gift_item_name ?? `Предмет #${t.gift_item_id}`, image: t.gift_item_image }
    : null,
  quantity: t.gift_item_quantity || 1,
  marks: t.gift_marks,
});

const nextWinterDraft = (): Draft => {
  const year = new Date().getFullYear();
  return {
    slug: 'winter', name: 'Новый год', enabled: false,
    starts: `${year}-12-24T00:00`, ends: `${year + 1}-01-14T23:59`,
    title: null, item: null, quantity: 1, marks: 0,
  };
};

const toForm = (d: Draft): SiteThemeForm => ({
  slug: d.slug,
  name: d.name.trim(),
  enabled: d.enabled,
  starts_at_kyiv: d.starts,
  ends_at_kyiv: d.ends,
  gift_title_id: d.title?.id ?? null,
  gift_item_id: d.item?.id ?? null,
  gift_item_quantity: d.item ? d.quantity : 0,
  gift_marks: d.marks,
});

const clampInt = (value: string, max: number) => Math.max(0, Math.min(max, Math.floor(Number(value) || 0)));

interface EditorProps {
  theme: SiteThemeAdmin | null;
  slugs: SiteThemeAdminList['known_slugs'];
  onSaved: () => void;
  onCancel?: () => void;
}

const ThemeEditor = ({ theme, slugs, onSaved, onCancel }: EditorProps) => {
  const [draft, setDraft] = useState<Draft>(() => (theme ? toDraft(theme) : nextWinterDraft()));
  const [saving, setSaving] = useState(false);
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((d) => ({ ...d, [key]: value }));

  const validation = (() => {
    if (!draft.name.trim()) return 'Укажите название';
    if (!draft.starts || !draft.ends) return 'Укажите начало и конец';
    if (draft.ends <= draft.starts) return 'Конец должен быть позже начала';
    if (draft.item && draft.quantity < 1) return 'Укажите количество предмета';
    return null;
  })();
  const hasGift = Boolean(draft.title || draft.item || draft.marks > 0);

  const save = async () => {
    if (validation) {
      toast.error(validation);
      return;
    }
    setSaving(true);
    try {
      if (theme) await adminUpdateSiteTheme(theme.id, toForm(draft));
      else await adminCreateSiteTheme(toForm(draft));
      toast.success('Тема сохранена');
      onSaved();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить тему'));
    } finally {
      setSaving(false);
    }
  };

  const remove = async () => {
    if (!theme || !window.confirm(`Удалить тему «${theme.name}»?`)) return;
    setSaving(true);
    try {
      await adminDeleteSiteTheme(theme.id);
      toast.success('Тема удалена');
      onSaved();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось удалить тему'));
    } finally {
      setSaving(false);
    }
  };

  const label = 'block text-[11px] uppercase tracking-[0.08em] text-white/50 mb-1';

  return (
    <section className="gold-outline relative rounded-card bg-white/[0.03] p-3 sm:p-5 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2 justify-between">
        <h2 className="gold-text text-lg font-medium uppercase tracking-[0.06em] break-words min-w-0">
          {theme ? theme.name : 'Новая тема'}
        </h2>
        {theme && (
          <span className={`rounded-full border px-3 py-0.5 text-xs uppercase tracking-[0.06em] ${STATE_STYLE[theme.state]}`}>
            {stateLabel(theme)}
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <label className="min-w-0">
          <span className={label}>Название (для админки)</span>
          <input
            className="input-underline w-full"
            maxLength={THEME_NAME_MAX}
            value={draft.name}
            onChange={(e) => set('name', e.target.value)}
          />
        </label>
        <label className="min-w-0">
          <span className={label}>Оформление</span>
          <select
            className="input-underline w-full bg-transparent"
            value={draft.slug}
            onChange={(e) => set('slug', e.target.value as SiteThemeSlug)}
          >
            {slugs.map((s) => (
              <option key={s.slug} value={s.slug} className="bg-site-dark">{s.label}</option>
            ))}
          </select>
        </label>
        <label className="min-w-0">
          <span className={label}>Начало (время Киева)</span>
          <input
            type="datetime-local"
            className="input-underline w-full [color-scheme:dark]"
            value={draft.starts}
            onChange={(e) => set('starts', e.target.value)}
          />
        </label>
        <label className="min-w-0">
          <span className={label}>Конец (время Киева)</span>
          <input
            type="datetime-local"
            className="input-underline w-full [color-scheme:dark]"
            value={draft.ends}
            onChange={(e) => set('ends', e.target.value)}
          />
        </label>
      </div>

      <label className="flex items-center gap-2 text-sm text-white/80 cursor-pointer w-fit">
        <input type="checkbox" checked={draft.enabled} onChange={(e) => set('enabled', e.target.checked)} className="h-4 w-4" />
        Включена — тема сама появится в начале и пропадёт в конце
      </label>

      <div className="border-t border-white/10 pt-4 flex flex-col gap-3">
        <h3 className="text-sm uppercase tracking-[0.08em] text-white/70">Подарок «Зимний свёрток» (один раз на персонажа)</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="min-w-0">
            <span className={label}>Титул</span>
            <TitlePicker value={draft.title} onChange={(t) => set('title', t)} />
          </div>
          <div className="min-w-0">
            <span className={label}>Предмет</span>
            <ItemPicker value={draft.item} onChange={(i) => set('item', i)} />
          </div>
          <label className="min-w-0">
            <span className={label}>Количество предмета</span>
            <input
              type="number"
              min={1}
              max={GIFT_MAX_QUANTITY}
              disabled={!draft.item}
              className="input-underline w-full disabled:opacity-40"
              value={draft.item ? draft.quantity : ''}
              onChange={(e) => set('quantity', clampInt(e.target.value, GIFT_MAX_QUANTITY))}
            />
          </label>
          <label className="min-w-0">
            <span className={label}>Марки</span>
            <input
              type="number"
              min={0}
              max={GIFT_MAX_MARKS}
              className="input-underline w-full"
              value={draft.marks}
              onChange={(e) => set('marks', clampInt(e.target.value, GIFT_MAX_MARKS))}
            />
          </label>
        </div>
        {!hasGift && (
          <p className="text-xs text-white/50">Пока пусто — кнопка подарка на главной не появится.</p>
        )}
        {theme && (theme.claims_granted > 0 || theme.claims_pending > 0) && (
          <p className="text-xs text-white/50">
            Получили: {theme.claims_granted}
            {theme.claims_pending > 0 && ` · ждут выдачи: ${theme.claims_pending}`}
            . Изменение содержимого коснётся только тех, кто откроет свёрток позже.
          </p>
        )}
      </div>

      <div className="flex flex-wrap gap-3 justify-end">
        {theme && (
          <button type="button" className="btn-line" onClick={remove} disabled={saving}>
            Удалить
          </button>
        )}
        {onCancel && (
          <button type="button" className="btn-line" onClick={onCancel} disabled={saving}>
            Отмена
          </button>
        )}
        <button type="button" className="btn-blue" onClick={save} disabled={saving}>
          {saving ? 'Сохраняем…' : 'Сохранить'}
        </button>
      </div>
    </section>
  );
};

const AdminSiteThemesPage = () => {
  const [data, setData] = useState<SiteThemeAdminList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(() => {
    adminListSiteThemes()
      .then((res) => {
        setData(res);
        setError(null);
      })
      .catch((err) => {
        const msg = apiErrorMessage(err, 'Не удалось загрузить темы');
        setError(msg);
        toast.error(msg);
      });
  }, []);

  useEffect(load, [load]);

  return (
    <div className="w-full max-w-container mx-auto flex flex-col gap-5">
      <div>
        <h1 className="gold-text text-2xl sm:text-3xl font-semibold uppercase tracking-[0.06em] mb-2">Оформление сайта</h1>
        <p className="text-sm text-white/60 max-w-3xl">
          Праздничные темы включаются и выключаются сами по расписанию (время Киева). Посмотреть тему заранее можно
          на любой странице: добавьте к адресу <code className="text-white/80">?theme=winter</code>, вернуть обычный
          вид — <code className="text-white/80">?theme=none</code>, снова по расписанию — <code className="text-white/80">?theme=auto</code>.
        </p>
      </div>

      {error && !data && <p className="text-site-red text-sm">{error}</p>}
      {!data && !error && <div className="h-40 rounded-card bg-white/5 animate-pulse" />}

      {data && (
        <>
          {data.themes.map((t) => (
            <ThemeEditor key={JSON.stringify(t)} theme={t} slugs={data.known_slugs} onSaved={load} />
          ))}
          {data.themes.length === 0 && !creating && <p className="text-sm text-white/50">Тем пока нет.</p>}
          {creating ? (
            <ThemeEditor
              theme={null}
              slugs={data.known_slugs}
              onSaved={() => {
                setCreating(false);
                load();
              }}
              onCancel={() => setCreating(false)}
            />
          ) : (
            <button type="button" className="btn-line w-fit" onClick={() => setCreating(true)}>
              + Новая тема
            </button>
          )}
        </>
      )}
    </div>
  );
};

export default AdminSiteThemesPage;
