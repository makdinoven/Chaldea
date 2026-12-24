import { useRef, useState } from 'react';
import toast from 'react-hot-toast';
import {
  adminPutCalendarTheme,
  THEME_FLAVOR_MAX,
  THEME_TITLE_MAX,
  uploadCalendarImage,
  type CalendarTheme,
} from '../../../api/activities';
import { apiErrorMessage } from '../../../api/errors';

/* FEAT-265 — admin: the optional theme of one calendar month (title, flavour line, illustration). */

interface Props {
  monthKey: string;
  initial: CalendarTheme | null;
  onSaved: (theme: CalendarTheme | null) => void;
}

const CalendarThemeEditor = ({ monthKey, initial, onSaved }: Props) => {
  const [title, setTitle] = useState(initial?.title ?? '');
  const [flavor, setFlavor] = useState(initial?.flavor ?? '');
  const [imageUrl, setImageUrl] = useState<string | null>(initial?.image_url ?? null);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const save = async (next: CalendarTheme) => {
    setSaving(true);
    try {
      const res = await adminPutCalendarTheme(monthKey, next);
      onSaved(res.theme);
      toast.success(res.theme ? 'Тема месяца сохранена' : 'Тема месяца убрана');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить тему месяца'));
    } finally {
      setSaving(false);
    }
  };

  const handleFile = async (file: File) => {
    setUploading(true);
    try {
      setImageUrl(await uploadCalendarImage(file));
      toast.success('Картинка загружена — не забудьте сохранить тему');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось загрузить картинку'));
    } finally {
      setUploading(false);
    }
  };

  const busy = saving || uploading;

  return (
    <section className="flex flex-col md:flex-row gap-4 rounded-card border border-gold/25 bg-white/[0.03] p-3 sm:p-4">
      <div className="flex flex-col items-center gap-2 shrink-0">
        <div className="w-full md:w-48 aspect-[16/7] rounded-[6px] overflow-hidden border border-white/10 bg-[radial-gradient(ellipse_at_50%_0%,rgba(212,175,55,0.16),transparent_70%)] flex items-center justify-center">
          {imageUrl
            ? <img src={imageUrl} alt="" className="w-full h-full object-cover" />
            : <span className="text-white/40 text-xs">Без картинки</span>}
        </div>
        <input
          ref={fileRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) handleFile(f);
            e.target.value = '';
          }}
        />
        <div className="flex gap-3">
          <button type="button" className="btn-line text-xs" disabled={busy} onClick={() => fileRef.current?.click()}>
            {uploading ? 'Загрузка…' : 'Картинка'}
          </button>
          {imageUrl && (
            <button type="button" className="text-site-red text-xs hover:underline" disabled={busy} onClick={() => setImageUrl(null)}>
              Убрать
            </button>
          )}
        </div>
      </div>

      <div className="flex flex-col gap-3 flex-1 min-w-0">
        <span className="text-white text-sm">Тема месяца (необязательно)</span>
        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-[11px]">Название, например «Месяц Инея» ({title.length}/{THEME_TITLE_MAX})</span>
          <input className="input-underline" value={title} maxLength={THEME_TITLE_MAX} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-white/50 text-[11px]">Подпись ({flavor.length}/{THEME_FLAVOR_MAX})</span>
          <textarea
            className="input-underline resize-y min-h-[48px]"
            value={flavor}
            maxLength={THEME_FLAVOR_MAX}
            rows={2}
            onChange={(e) => setFlavor(e.target.value)}
          />
        </label>
        <div className="flex flex-wrap gap-3">
          <button
            type="button"
            className="btn-blue"
            disabled={busy}
            onClick={() => save({ title: title.trim() || null, flavor: flavor.trim() || null, image_url: imageUrl })}
          >
            {saving ? 'Сохранение…' : 'Сохранить тему'}
          </button>
          {(initial || title || flavor || imageUrl) && (
            <button
              type="button"
              className="btn-line"
              disabled={busy}
              onClick={() => {
                setTitle('');
                setFlavor('');
                setImageUrl(null);
                save({ title: null, flavor: null, image_url: null });
              }}
            >
              Сбросить тему
            </button>
          )}
        </div>
      </div>
    </section>
  );
};

export default CalendarThemeEditor;
