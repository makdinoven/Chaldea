import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';
import { NPC_ROLES } from '../../constants/npc';
import {
  NPC_FATE_BIO_MAX,
  NPC_FATES_MAX,
  NPC_PINNED_FACT_MAX,
  type NpcFateMode,
  type NpcFateRule,
} from '../../types/quests';

/*
  FEAT-252: «Судьба жителя» — what a quest (any completion) or an ending does to NPCs.
  One record = one NPC: his place in the world (stays / dies / moves / leaves the world), a new role, a biography
  line, and «снять повторяемые задания и деревья». By default the fate waits for an admin's confirmation
  («Квесты краёв» → «Судьбы жителей»); «сразу» applies it right after the turn-in.
  A fate fires once per world — on the first turn-in that carries it. The exception is «Закрепить строку в памяти
  жителя»: it is per player — pinned about EVERY character who turns the quest in, every time, right away.
*/

export type FatePlace = 'stay' | 'die' | 'move' | 'hide';

export interface NpcFateForm {
  key: string;
  npc_id: number | null;
  place: FatePlace;
  move_location_id: number | null;
  change_role: boolean;
  /** '' = no role */
  set_role: string;
  bio_append: string;
  deactivate_content: boolean;
  mode: NpcFateMode;
  /** per player: a line pinned in the NPC's AI memory about whoever turns the quest in */
  pin_memory: string;
}

let fateSeq = 0;

export const newFate = (): NpcFateForm => {
  fateSeq += 1;
  return {
    key: `f${fateSeq}`,
    npc_id: null,
    place: 'stay',
    move_location_id: null,
    change_role: false,
    set_role: '',
    bio_append: '',
    deactivate_content: false,
    mode: 'confirm',
    pin_memory: '',
  };
};

/** The admin read → form rows. */
export const fatesFromRead = (rules: NpcFateRule[] | null | undefined): NpcFateForm[] =>
  (Array.isArray(rules) ? rules : []).map((r) => ({
    ...newFate(),
    npc_id: r.npc_id,
    place: r.die ? 'die' : r.move_location_id ? 'move' : r.hide ? 'hide' : 'stay',
    move_location_id: r.move_location_id ?? null,
    change_role: r.set_role !== null && r.set_role !== undefined,
    set_role: r.set_role ?? '',
    bio_append: r.bio_append ?? '',
    deactivate_content: !!r.deactivate_content,
    mode: r.mode === 'auto' ? 'auto' : 'confirm',
    pin_memory: r.pin_memory ?? '',
  }));

/** Validates what the client can see; returns a Russian error text or the payload list. */
export const fatesPayload = (fates: NpcFateForm[], where: string): string | NpcFateRule[] => {
  if (fates.length > NPC_FATES_MAX) return `${where}: судеб жителей — не больше ${NPC_FATES_MAX}`;
  const seen = new Set<number>();
  const out: NpcFateRule[] = [];
  for (let i = 0; i < fates.length; i += 1) {
    const f = fates[i];
    const label = `${where}, судьба ${i + 1}`;
    if (!f.npc_id) return `${label}: выберите жителя`;
    if (seen.has(f.npc_id)) return `${label}: у этого жителя уже есть судьба в списке`;
    seen.add(f.npc_id);
    if (f.place === 'move' && !f.move_location_id) return `${label}: выберите локацию для переселения`;
    const bio = f.bio_append.trim();
    if (bio.length > NPC_FATE_BIO_MAX) return `${label}: строка биографии — не длиннее ${NPC_FATE_BIO_MAX} символов`;
    const pin = f.pin_memory.trim();
    if (pin.length > NPC_PINNED_FACT_MAX) return `${label}: строка памяти — не длиннее ${NPC_PINNED_FACT_MAX} символов`;
    if (f.place === 'stay' && !f.change_role && !bio && !f.deactivate_content && !pin) {
      return `${label}: не выбрано ни одного последствия`;
    }
    out.push({
      npc_id: f.npc_id,
      die: f.place === 'die',
      move_location_id: f.place === 'move' ? f.move_location_id : null,
      hide: f.place === 'hide',
      set_role: f.change_role ? f.set_role : null,
      bio_append: bio || null,
      deactivate_content: f.deactivate_content,
      mode: f.mode,
      pin_memory: pin || null,
    });
  }
  return out;
};

const PLACE_OPTIONS: { value: FatePlace; label: string }[] = [
  { value: 'stay', label: 'Остаётся' },
  { value: 'die', label: 'Умирает' },
  { value: 'move', label: 'Переселяется' },
  { value: 'hide', label: 'Уходит из мира' },
];

const LABEL = 'text-white/50 text-xs';

interface NpcFateEditorProps {
  fates: NpcFateForm[];
  onChange: (fates: NpcFateForm[]) => void;
  /** the quest is a world quest (otherwise: «сработает один раз — при первой сдаче») */
  isWorld: boolean;
  /** «Судьба жителя при сдаче задания» / «… при этой концовке» */
  title: string;
  hint?: string;
  /** a 422 of the last save about this list */
  error?: string | null;
}

const NpcFateEditor = ({ fates, onChange, isWorld, title, hint, error }: NpcFateEditorProps) => {
  const update = (index: number, patch: Partial<NpcFateForm>) =>
    onChange(fates.map((f, i) => (i === index ? { ...f, ...patch } : f)));
  const remove = (index: number) => onChange(fates.filter((_, i) => i !== index));

  return (
    <div className="flex flex-col gap-2 border-l border-gold/30 pl-3">
      <span className="text-white/80 text-sm font-medium">
        {title} {fates.length > 0 && <span className="text-gold">({fates.length})</span>}
      </span>
      {hint && <span className="text-white/40 text-xs leading-snug">{hint}</span>}
      {fates.length > 0 && !isWorld && (
        <span className="text-gold/90 text-xs leading-snug">
          Задание не мировое: судьба сработает один раз в мире — при первой сдаче. Повторные сдачи другими игроками
          ничего не изменят.
        </span>
      )}

      {fates.map((f, idx) => (
        <div key={f.key} className="flex flex-col gap-3 rounded-card border border-white/10 p-3">
          <div className="flex items-start gap-2 flex-wrap">
            <div className="flex flex-col gap-1 min-w-0 flex-1 sm:max-w-[360px]">
              <span className={LABEL}>Житель</span>
              <EntityPicker kind="npc" value={f.npc_id} onChange={(id) => update(idx, { npc_id: id })} />
            </div>
            <button
              type="button"
              onClick={() => remove(idx)}
              className="text-xs text-site-red hover:text-white transition-colors px-1 ml-auto"
            >
              Убрать
            </button>
          </div>

          <div className="flex flex-col gap-1">
            <span className={LABEL}>Что с ним будет</span>
            <div className="flex flex-wrap gap-2">
              {PLACE_OPTIONS.map((o) => (
                <button
                  key={o.value}
                  type="button"
                  onClick={() => update(idx, { place: o.value })}
                  className={`chip-outline rounded-full px-3 py-1.5 text-xs font-medium ${
                    f.place === o.value ? 'chip-outline-active' : ''
                  }`}
                >
                  {o.label}
                </button>
              ))}
            </div>
            {f.place === 'die' && (
              <span className="text-white/40 text-xs leading-snug">
                Смерть «за кадром»: игроку не начисляется репутация за убийство и не пишется преступление. Стражник тоже
                будет отмечен мёртвым.
              </span>
            )}
            {f.place === 'hide' && (
              <span className="text-white/40 text-xs leading-snug">
                Житель остаётся в базе, но нигде не стоит. Зацепки на его задания станут «опоздала».
              </span>
            )}
          </div>

          {f.place === 'move' && (
            <div className="flex flex-col gap-1 min-w-0 sm:max-w-[360px]">
              <span className={LABEL}>Куда переселяется</span>
              <EntityPicker
                kind="location"
                value={f.move_location_id}
                onChange={(id) => update(idx, { move_location_id: id })}
              />
              <span className="text-white/40 text-xs">Переезд не попадает в ленту «Кто приходил и уходил»</span>
            </div>
          )}

          <div className="flex flex-col sm:flex-row sm:items-end gap-2">
            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={f.change_role}
                onChange={(e) => update(idx, { change_role: e.target.checked })}
                className="w-4 h-4 accent-gold"
              />
              <span className="text-white/80 text-sm">Сменить роль</span>
            </label>
            {f.change_role && (
              <select
                value={f.set_role}
                onChange={(e) => update(idx, { set_role: e.target.value })}
                className="input-underline !text-sm w-full sm:max-w-[260px]"
              >
                <option value="" className="bg-site-dark text-white">
                  Без роли
                </option>
                {NPC_ROLES.map((r) => (
                  <option key={r.value} value={r.value} className="bg-site-dark text-white">
                    {r.label}
                  </option>
                ))}
              </select>
            )}
          </div>

          <label className="flex flex-col gap-1">
            <span className={LABEL}>
              Дописать в биографию ({f.bio_append.trim().length}/{NPC_FATE_BIO_MAX})
            </span>
            <textarea
              value={f.bio_append}
              maxLength={NPC_FATE_BIO_MAX}
              onChange={(e) => update(idx, { bio_append: e.target.value })}
              rows={2}
              className="textarea-bordered text-sm"
              placeholder="Например: «Взят под стражу Ликторами.»"
            />
          </label>

          <label className="flex items-start gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={f.deactivate_content}
              onChange={(e) => update(idx, { deactivate_content: e.target.checked })}
              className="w-4 h-4 mt-0.5 accent-gold shrink-0"
            />
            <span className="text-white/80 text-sm leading-snug">
              Снять его повторяемые задания (ежедневные, еженедельные, повторяемые) и деревья диалогов
            </span>
          </label>

          {/* per player — unlike every other effect here */}
          <label className="flex flex-col gap-1 border-l border-site-blue/40 pl-3">
            <span className={LABEL}>
              Закрепить строку в памяти жителя о персонаже ({f.pin_memory.trim().length}/{NPC_PINNED_FACT_MAX})
            </span>
            <textarea
              value={f.pin_memory}
              maxLength={NPC_PINNED_FACT_MAX}
              onChange={(e) => update(idx, { pin_memory: e.target.value })}
              rows={2}
              className="textarea-bordered text-sm"
              placeholder="Например: «Теперь он мой супруг.»"
            />
            <span className="text-site-blue text-xs leading-snug">
              Это действует для каждого игрока отдельно: строка закрепляется о персонаже, который сдал задание (в
              отряде — о каждом участнике), при каждой сдаче и сразу, без подтверждения. Остальные последствия выше
              срабатывают один раз в мире. ИИ-житель не сотрёт эту строку, переписывая свою заметку.
            </span>
          </label>

          <div className="flex flex-col gap-1">
            <span className={LABEL}>Когда применить (последствия для мира)</span>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => update(idx, { mode: 'confirm' })}
                className={`chip-outline rounded-full px-3 py-1.5 text-xs font-medium ${
                  f.mode === 'confirm' ? 'chip-outline-active' : ''
                }`}
              >
                После подтверждения админа
              </button>
              <button
                type="button"
                onClick={() => update(idx, { mode: 'auto' })}
                className={`chip-outline rounded-full px-3 py-1.5 text-xs font-medium ${
                  f.mode === 'auto' ? 'chip-outline-active' : ''
                }`}
              >
                Сразу при сдаче
              </button>
            </div>
            {f.mode === 'auto' && f.place === 'die' && (
              <span className="text-site-red text-xs">Смерть применится без подтверждения — её не отменить</span>
            )}
          </div>
        </div>
      ))}

      {error && <span className="text-site-red text-xs">{error}</span>}

      {fates.length < NPC_FATES_MAX && (
        <button
          type="button"
          onClick={() => onChange([...fates, newFate()])}
          className="text-sm text-site-blue hover:text-white transition-colors self-start"
        >
          + Судьба жителя ({fates.length}/{NPC_FATES_MAX})
        </button>
      )}
    </div>
  );
};

export default NpcFateEditor;
