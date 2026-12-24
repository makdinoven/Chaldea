import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import {
  adminGetTarot,
  adminSetTarotBack,
  adminUpdateTarotCard,
  DONATE_COINS_LABEL,
  TAROT_MAX_AMOUNT,
  TAROT_MAX_REWARDS,
  TAROT_MAX_WEIGHT,
  uploadTarotImage,
  type AdminTarot,
  type AdminTarotCard,
  type TarotRewardKind,
} from '../../../api/activities';
import { apiErrorMessage } from '../../../api/errors';
import { useCurrency } from '../../../hooks/useCurrency';
import { TarotBack, TarotFace } from '../../Events/Activities/TarotArt';
import ItemPicker, { type PickedItem } from './ItemPicker';

/* FEAT-265 — admin: the 22 major arcana (name, weight, face art, reward set) and the card back. */

interface RewardRow {
  key: number;
  kind: TarotRewardKind;
  item: PickedItem | null;
  amount: number;
}

interface CardDraft {
  name: string;
  weight: number;
  image_url: string | null;
  rewards: RewardRow[];
}

let rowSeq = 0;

const draftOf = (card: AdminTarotCard): CardDraft => ({
  name: card.name,
  weight: card.weight,
  image_url: card.image_url,
  rewards: card.rewards.map((r) => ({
    key: ++rowSeq,
    kind: r.kind,
    item: r.kind === 'item' && r.item_id ? { id: r.item_id, name: r.item_name ?? `#${r.item_id}`, image: r.item_image } : null,
    amount: r.amount,
  })),
});

/** Client-side check mirroring the backend validation; returns an RU message or null. */
const draftError = (d: CardDraft): string | null => {
  if (!d.name.trim() || d.name.trim().length > 64) return 'Название — от 1 до 64 символов';
  if (!Number.isInteger(d.weight) || d.weight < 0 || d.weight > TAROT_MAX_WEIGHT) return `Вес — от 0 до ${TAROT_MAX_WEIGHT}`;
  if (d.rewards.length > TAROT_MAX_REWARDS) return `Не больше ${TAROT_MAX_REWARDS} наград на карту`;
  for (const r of d.rewards) {
    if (r.kind === 'item' && !r.item) return 'Выберите предмет в каждой строке с предметом';
    const cap = TAROT_MAX_AMOUNT[r.kind];
    if (!Number.isInteger(r.amount) || r.amount < 1 || r.amount > cap) return `Количество — от 1 до ${cap}`;
  }
  return null;
};

const ImageUpload = ({ label, busy, onFile }: { label: string; busy: boolean; onFile: (f: File) => void }) => {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={ref}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = '';
        }}
      />
      <button type="button" className="btn-line text-xs" disabled={busy} onClick={() => ref.current?.click()}>
        {busy ? 'Загрузка…' : label}
      </button>
    </>
  );
};

const CardEditor = ({ card, onSaved }: { card: AdminTarotCard; onSaved: (c: AdminTarotCard) => void }) => {
  const { forms } = useCurrency();
  const [draft, setDraft] = useState<CardDraft>(() => draftOf(card));
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);

  useEffect(() => setDraft(draftOf(card)), [card]);

  const KIND_LABEL: Record<TarotRewardKind, string> = {
    item: 'Предмет',
    active_xp: 'Активный опыт',
    marks: forms.name,
    donate_coins: DONATE_COINS_LABEL,
  };

  const setRow = (key: number, patch: Partial<RewardRow>) =>
    setDraft((d) => ({ ...d, rewards: d.rewards.map((r) => (r.key === key ? { ...r, ...patch } : r)) }));

  const save = async (next: CardDraft = draft) => {
    const err = draftError(next);
    if (err) {
      toast.error(err);
      return;
    }
    setSaving(true);
    try {
      const saved = await adminUpdateTarotCard(card.id, {
        name: next.name.trim(),
        weight: next.weight,
        image_url: next.image_url,
        rewards: next.rewards.map((r) => ({
          kind: r.kind,
          item_id: r.kind === 'item' ? r.item?.id ?? null : null,
          amount: r.amount,
        })),
      });
      onSaved(saved);
      toast.success(`«${saved.name}» сохранена`);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось сохранить карту'));
    } finally {
      setSaving(false);
    }
  };

  const upload = async (file: File) => {
    setUploading(true);
    try {
      const url = await uploadTarotImage(file, 'face', card.id);
      const next = { ...draft, image_url: url };
      setDraft(next);
      await save(next);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось загрузить изображение'));
    } finally {
      setUploading(false);
    }
  };

  const summary = card.rewards.length
    ? card.rewards.map((r) => (r.kind === 'item' ? `${r.item_name ?? 'предмет'} ×${r.amount}` : `${KIND_LABEL[r.kind]} ${r.amount}`)).join(', ')
    : 'без наград — не выпадает';

  return (
    <div className="rounded-card border border-white/10 bg-white/[0.04]">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="w-full flex items-center gap-3 p-3 text-left"
        aria-expanded={open}
      >
        <div className="w-10 shrink-0 aspect-[7/12]">
          <TarotFace numeral={card.numeral} name="" imageUrl={card.image_url} />
        </div>
        <div className="flex flex-col min-w-0 flex-1">
          <span className="text-white text-sm sm:text-base">
            <span className="gold-text mr-2">{card.numeral}</span>{card.name}
          </span>
          <span className="text-white/50 text-xs truncate">Вес {card.weight} · {summary}</span>
        </div>
        <span className="text-white/50 text-sm">{open ? '▲' : '▼'}</span>
      </button>

      {open && (
        <div className="flex flex-col md:flex-row gap-5 p-3 pt-0">
          <div className="flex flex-col items-center gap-2 shrink-0">
            <div className="w-32 aspect-[7/12]">
              <TarotFace numeral={card.numeral} name={draft.name} imageUrl={draft.image_url} />
            </div>
            <ImageUpload label="Загрузить лицо" busy={uploading} onFile={upload} />
            {draft.image_url && (
              <button
                type="button"
                className="text-site-red text-xs hover:underline"
                onClick={() => setDraft((d) => ({ ...d, image_url: null }))}
              >
                Убрать изображение
              </button>
            )}
          </div>

          <div className="flex flex-col gap-4 flex-1 min-w-0">
            <div className="flex flex-col sm:flex-row gap-4">
              <label className="flex flex-col gap-1 flex-1">
                <span className="text-white/50 text-[11px]">Название</span>
                <input
                  className="input-underline"
                  value={draft.name}
                  maxLength={64}
                  onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-white/50 text-[11px]">Вес (0 — не выпадает)</span>
                <input
                  type="number"
                  min={0}
                  max={TAROT_MAX_WEIGHT}
                  className="input-underline w-28 text-center"
                  value={draft.weight}
                  onChange={(e) => setDraft((d) => ({ ...d, weight: Number(e.target.value) }))}
                />
              </label>
            </div>

            <div className="flex flex-col gap-2">
              <span className="text-white/60 text-xs">Награды карты</span>
              {draft.rewards.length === 0 && (
                <span className="text-white/40 text-xs">Пусто — карта без наград не попадает в расклад.</span>
              )}
              {draft.rewards.map((r) => (
                <div key={r.key} className="flex flex-col sm:flex-row sm:items-end gap-3 rounded-card border border-white/10 p-2">
                  <label className="flex flex-col gap-1">
                    <span className="text-white/50 text-[11px]">Тип</span>
                    <select
                      className="input-underline bg-transparent"
                      value={r.kind}
                      onChange={(e) => setRow(r.key, { kind: e.target.value as TarotRewardKind, item: null })}
                    >
                      {(Object.keys(KIND_LABEL) as TarotRewardKind[]).map((k) => (
                        <option key={k} value={k} className="bg-site-bg">{KIND_LABEL[k]}</option>
                      ))}
                    </select>
                  </label>
                  {r.kind === 'item' && (
                    <label className="flex flex-col gap-1 flex-1 min-w-0">
                      <span className="text-white/50 text-[11px]">Предмет</span>
                      <ItemPicker value={r.item} onChange={(item) => setRow(r.key, { item })} />
                    </label>
                  )}
                  <label className="flex flex-col gap-1">
                    <span className="text-white/50 text-[11px]">{r.kind === 'item' ? 'Кол-во' : 'Сколько'}</span>
                    <input
                      type="number"
                      min={1}
                      max={TAROT_MAX_AMOUNT[r.kind]}
                      className="input-underline w-24 text-center"
                      value={r.amount}
                      onChange={(e) => setRow(r.key, { amount: Number(e.target.value) })}
                    />
                  </label>
                  <button
                    type="button"
                    className="text-site-red text-xs hover:underline self-start sm:self-end pb-1"
                    onClick={() => setDraft((d) => ({ ...d, rewards: d.rewards.filter((x) => x.key !== r.key) }))}
                  >
                    Удалить
                  </button>
                </div>
              ))}
              {draft.rewards.length < TAROT_MAX_REWARDS && (
                <button
                  type="button"
                  className="btn-line text-xs self-start"
                  onClick={() => setDraft((d) => ({
                    ...d, rewards: [...d.rewards, { key: ++rowSeq, kind: 'marks', item: null, amount: 1 }],
                  }))}
                >
                  + Награда
                </button>
              )}
            </div>

            <div className="flex flex-wrap gap-3">
              <button type="button" className="btn-blue" disabled={saving} onClick={() => save()}>
                {saving ? 'Сохранение…' : 'Сохранить'}
              </button>
              <button type="button" className="btn-line" disabled={saving} onClick={() => setDraft(draftOf(card))}>
                Отменить
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

const TarotCardsTab = () => {
  const [data, setData] = useState<AdminTarot | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [backBusy, setBackBusy] = useState(false);

  const load = useCallback(() => {
    adminGetTarot()
      .then((d) => {
        setData(d);
        setLoadError(null);
      })
      .catch((e) => setLoadError(apiErrorMessage(e, 'Не удалось загрузить карты Таро')));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const setBack = async (url: string | null) => {
    setBackBusy(true);
    try {
      const res = await adminSetTarotBack(url);
      setData((d) => (d ? { ...d, back_image_url: res.back_image_url } : d));
      toast.success(url ? 'Рубашка обновлена' : 'Рубашка сброшена');
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось сохранить рубашку'));
    } finally {
      setBackBusy(false);
    }
  };

  const uploadBack = async (file: File) => {
    setBackBusy(true);
    try {
      await setBack(await uploadTarotImage(file, 'back'));
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось загрузить изображение'));
      setBackBusy(false);
    }
  };

  const onSaved = (saved: AdminTarotCard) =>
    setData((d) => {
      if (!d) return d;
      const cards = d.cards.map((c) => (c.id === saved.id ? saved : c));
      return { ...d, cards, eligible_count: cards.filter((c) => c.weight > 0 && c.rewards.length > 0).length };
    });

  if (loadError && !data) {
    return (
      <div className="flex flex-col items-start gap-3">
        <span className="text-site-red text-sm">{loadError}</span>
        <button type="button" className="btn-line" onClick={load}>Повторить</button>
      </div>
    );
  }
  if (!data) return <span className="text-white/60 text-sm">Загрузка…</span>;

  const short = data.eligible_count < data.hand_size;

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col sm:flex-row gap-4 sm:items-center rounded-card border border-white/10 bg-white/[0.04] p-3">
        <div className="w-20 shrink-0 aspect-[7/12] self-center sm:self-auto">
          <TarotBack imageUrl={data.back_image_url} />
        </div>
        <div className="flex flex-col gap-2">
          <span className="text-white text-sm">Рубашка карт (одна для всех, портрет 7:12)</span>
          <div className="flex flex-wrap gap-3 items-center">
            <ImageUpload label="Загрузить рубашку" busy={backBusy} onFile={uploadBack} />
            {data.back_image_url && (
              <button type="button" className="text-site-red text-xs hover:underline" disabled={backBusy} onClick={() => setBack(null)}>
                Сбросить
              </button>
            )}
          </div>
        </div>
      </div>

      <p className={`text-xs ${short ? 'text-site-red' : 'text-white/50'}`}>
        В расклад попадают карты с весом больше 0 и хотя бы одной наградой: сейчас {data.eligible_count} из {data.cards.length}.
        {short && ` Нужно минимум ${data.hand_size}, иначе игроки увидят «Карты Таро ещё не настроены».`}
        {' '}Вес — относительный: карта с весом 2 выпадает вдвое чаще карты с весом 1.
      </p>

      <div className="flex flex-col gap-2">
        {data.cards.map((c) => (
          <CardEditor key={c.id} card={c} onSaved={onSaved} />
        ))}
      </div>
    </div>
  );
};

export default TarotCardsTab;
