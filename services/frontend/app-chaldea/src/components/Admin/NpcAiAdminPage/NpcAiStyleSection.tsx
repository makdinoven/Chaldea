import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../../api/errors';
import { updateNpcAiSettings } from '../../../api/npcAi';
import type { NpcAiSettings, NpcAiSettingsUpdate } from '../../../types/npcAi';
import { NPC_AI_REPLY_EXAMPLES_MAX, NPC_AI_STYLE_TEXT_MAX } from '../../../types/npcAi';
import ConfirmDialog from '../../pages/LocationPage/ConfirmDialog';

/*
  FEAT-247 — «Стиль ответов»: the style rules and the reference replies of AI
  NPCs, edited without a deploy. Empty / «Вернуть по умолчанию» = the default
  from code (the server stores NULL). Only the admin role saves.
*/

type Field = 'style' | 'examples';

const EXAMPLES_PLACEHOLDER =
  'Пусто — жители берут манеру из фрагментов постов игроков.\n\n' +
  'Несколько ответов, каждый — короткая сцена с репликами через «—». Разделяйте ответы пустой строкой.\n\n' +
  'Пример:\nГретхен вытерла стойку.\n— Чего встал? Садись, налью.';

const RESET_TEXT: Record<Field, { title: string; message: string }> = {
  style: {
    title: 'Вернуть правила по умолчанию',
    message: 'Ваши правила стиля будут удалены, жители снова будут писать по правилам из кода.',
  },
  examples: {
    title: 'Вернуть образцы по умолчанию',
    message: 'Ваши эталонные ответы будут удалены, жители снова будут брать манеру из фрагментов постов игроков.',
  },
};

interface Props {
  settings: NpcAiSettings;
  isAdmin: boolean;
  onSaved: (s: NpcAiSettings) => void;
}

interface StyleFieldProps {
  label: string;
  hint: string;
  value: string;
  max: number;
  isDefault: boolean;
  disabled: boolean;
  placeholder?: string;
  rows: number;
  onChange: (v: string) => void;
  onReset: () => void;
}

const StyleField = ({
  label,
  hint,
  value,
  max,
  isDefault,
  disabled,
  placeholder,
  rows,
  onChange,
  onReset,
}: StyleFieldProps) => {
  const length = value.trim().length;
  const over = length > max;
  return (
    <div className="flex flex-col gap-2 min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">{label}</span>
        <span className={`text-xs ${isDefault ? 'text-white/40' : 'text-gold/80'}`}>
          {isDefault ? 'По умолчанию' : 'Изменено'}
        </span>
      </div>
      <span className="text-white/40 text-xs">{hint}</span>
      <textarea
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        rows={rows}
        placeholder={placeholder}
        className="textarea-bordered !resize-y text-sm leading-relaxed w-full min-w-0 placeholder:text-white/30 disabled:opacity-70"
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        {!disabled && !isDefault ? (
          <button type="button" onClick={onReset} className="site-link text-xs min-h-[32px]">
            Вернуть по умолчанию
          </button>
        ) : (
          <span />
        )}
        <span className={`text-xs ${over ? 'text-site-red' : 'text-white/40'}`}>
          {length}/{max}
        </span>
      </div>
    </div>
  );
};

const NpcAiStyleSection = ({ settings, isAdmin, onSaved }: Props) => {
  const serverStyle = settings.style_text ?? '';
  const serverExamples = settings.reply_examples ?? '';
  const [styleText, setStyleText] = useState(serverStyle);
  const [examplesText, setExamplesText] = useState(serverExamples);
  const [saving, setSaving] = useState(false);
  const [resetField, setResetField] = useState<Field | null>(null);

  // Each field follows only its own server value, so resetting one keeps unsaved edits of the other.
  useEffect(() => setStyleText(serverStyle), [serverStyle]);
  useEffect(() => setExamplesText(serverExamples), [serverExamples]);

  if (settings.style_text === undefined) return null; // an older backend without FEAT-247

  const styleDirty = styleText.trim() !== serverStyle.trim();
  const examplesDirty = examplesText.trim() !== serverExamples.trim();
  const tooLong =
    styleText.trim().length > NPC_AI_STYLE_TEXT_MAX || examplesText.trim().length > NPC_AI_REPLY_EXAMPLES_MAX;

  const send = async (body: NpcAiSettingsUpdate, success: string) => {
    setSaving(true);
    try {
      onSaved(await updateNpcAiSettings(body));
      toast.success(success);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить стиль ответов'));
    } finally {
      setSaving(false);
    }
  };

  const save = () => {
    if (saving || (!styleDirty && !examplesDirty)) return;
    if (tooLong) {
      toast.error('Текст длиннее допустимого');
      return;
    }
    const body: NpcAiSettingsUpdate = {};
    if (styleDirty) body.style_text = styleText.trim();
    if (examplesDirty) body.reply_examples = examplesText.trim();
    void send(body, 'Стиль ответов сохранён');
  };

  const confirmReset = () => {
    const field = resetField;
    setResetField(null);
    if (!field || saving) return;
    void send(
      field === 'style' ? { reset_style: true } : { reset_examples: true },
      field === 'style' ? 'Правила стиля — по умолчанию' : 'Эталонные ответы — по умолчанию',
    );
  };

  return (
    <section className="gray-bg rounded-card p-4 sm:p-6 flex flex-col gap-5 min-w-0">
      <div className="flex flex-col gap-1">
        <h2 className="gold-text text-lg sm:text-xl font-medium uppercase tracking-[0.06em]">Стиль ответов</h2>
        <p className="text-white/50 text-sm">
          Как жители пишут посты. Меняется сразу, без обновления сайта. Правила безопасности и механики задаются в коде
          и здесь не редактируются.
        </p>
      </div>

      <StyleField
        label="Правила стиля"
        hint="Список правил: как звучит речь, сколько действий, чего избегать. Пусто — правила по умолчанию."
        value={styleText}
        max={NPC_AI_STYLE_TEXT_MAX}
        isDefault={Boolean(settings.style_is_default)}
        disabled={!isAdmin || saving}
        rows={12}
        onChange={setStyleText}
        onReset={() => setResetField('style')}
      />

      <StyleField
        label="Эталонные ответы жителей"
        hint="Жители пишут так же, как в этих ответах. Заменяют фрагменты постов игроков."
        value={examplesText}
        max={NPC_AI_REPLY_EXAMPLES_MAX}
        isDefault={Boolean(settings.examples_is_default)}
        disabled={!isAdmin || saving}
        placeholder={EXAMPLES_PLACEHOLDER}
        rows={10}
        onChange={setExamplesText}
        onReset={() => setResetField('examples')}
      />

      {isAdmin ? (
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={save}
            disabled={(!styleDirty && !examplesDirty) || saving || tooLong}
            className="btn-blue !text-sm !px-6 !py-2 disabled:opacity-50"
          >
            {saving ? 'Сохранение...' : 'Сохранить'}
          </button>
          {(styleDirty || examplesDirty) && <span className="text-gold/80 text-xs">Есть несохранённые изменения</span>}
        </div>
      ) : (
        <span className="text-white/40 text-xs">Менять стиль может только администратор</span>
      )}

      {resetField && (
        <ConfirmDialog
          title={RESET_TEXT[resetField].title}
          message={RESET_TEXT[resetField].message}
          confirmLabel="Вернуть"
          danger
          onCancel={() => setResetField(null)}
          onConfirm={confirmReset}
        />
      )}
    </section>
  );
};

export default NpcAiStyleSection;
