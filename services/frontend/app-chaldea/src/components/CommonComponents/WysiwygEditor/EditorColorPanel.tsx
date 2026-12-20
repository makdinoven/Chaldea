import { useState } from 'react';
import { HexColorPicker } from 'react-colorful';
import { X, Plus } from 'react-feather';
import useEditorColors from '../../../hooks/useEditorColors';
import { normalizeHex, SAVED_COLORS_MAX } from './colorUtils';

/*
  Text colour panel of the post editor (FEAT-254): ready-made colours, a
  custom colour by HEX code with preview, and the player's own colour set
  stored in the account. Ready-made and own colours apply in one click; a
  custom colour is applied with «Применить».
*/

const PRESET_COLORS = [
  '#f0d95c',
  '#ff6347',
  '#76a6bd',
  '#c0c0c0',
  '#b875bd',
  '#88b332',
  '#ff9900',
  '#e94545',
  '#1a1a2e',
  '#ffffff',
];

interface EditorColorPanelProps {
  currentColor: string | null;
  onApply: (color: string) => void;
  onReset: () => void;
}

interface SwatchProps {
  color: string;
  active: boolean;
  onClick: () => void;
  removable?: boolean;
}

const Swatch = ({ color, active, onClick, removable = false }: SwatchProps) => (
  <button
    type="button"
    onClick={onClick}
    title={removable ? `Убрать ${color} из набора` : color}
    aria-label={removable ? `Убрать ${color} из набора` : `Цвет ${color}`}
    className={`relative w-8 h-8 sm:w-7 sm:h-7 rounded-full border-2 transition-all duration-200 ease-site ${
      active ? 'border-white scale-110' : 'border-white/20 hover:border-white/60'
    }`}
    style={{ backgroundColor: color }}
  >
    {removable && (
      <span className="absolute -top-1 -right-1 flex items-center justify-center w-4 h-4 rounded-full bg-site-dark border border-white/40 text-white">
        <X size={10} />
      </span>
    )}
  </button>
);

const EditorColorPanel = ({ currentColor, onApply, onReset }: EditorColorPanelProps) => {
  const {
    isLoggedIn,
    status,
    loadError,
    savedColors,
    reload,
    addSavedColor,
    removeSavedColor,
  } = useEditorColors();

  const initial = (currentColor && normalizeHex(currentColor)) || '#ffffff';
  const [draft, setDraft] = useState(initial);
  const [hexInput, setHexInput] = useState(initial);
  const [editingSet, setEditingSet] = useState(false);
  const [setMessage, setSetMessage] = useState<string | null>(null);

  const typedHex = normalizeHex(hexInput);
  const active = currentColor ? normalizeHex(currentColor) : null;

  const changeDraft = (color: string) => {
    setDraft(color);
    setHexInput(color);
  };

  const onHexChange = (value: string) => {
    setHexInput(value);
    const hex = normalizeHex(value);
    if (hex) setDraft(hex);
  };

  const applyTyped = () => {
    if (typedHex) onApply(typedHex);
  };

  const saveDraft = () => {
    if (!typedHex) return;
    setSetMessage(addSavedColor(typedHex));
  };

  return (
    <div className="flex flex-col gap-3 text-white">
      {/* Custom colour: preview + HEX code */}
      <div className="flex items-center gap-2">
        <span
          className="w-9 h-9 shrink-0 rounded-full border-2 border-white/30"
          style={{ backgroundColor: typedHex ?? draft }}
          aria-hidden="true"
        />
        <input
          type="text"
          value={hexInput}
          onChange={(e) => onHexChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              applyTyped();
            }
          }}
          maxLength={7}
          spellCheck={false}
          autoCapitalize="off"
          autoComplete="off"
          aria-label="HEX-код цвета"
          aria-invalid={!typedHex}
          placeholder="#c9a227"
          className="input-underline min-w-0 flex-1 text-base sm:text-sm font-mono uppercase"
        />
        <button
          type="button"
          onClick={applyTyped}
          disabled={!typedHex}
          className="btn-blue shrink-0 text-xs px-3 py-2 disabled:opacity-40 disabled:cursor-not-allowed"
        >
          Применить
        </button>
      </div>
      {!typedHex && (
        <p className="-mt-2 text-xs text-site-red">Формат: #RRGGBB, #RGB или без #</p>
      )}

      <HexColorPicker color={draft} onChange={changeDraft} style={{ width: '100%', height: 140 }} />

      {/* Ready-made colours */}
      <div>
        <p className="mb-1.5 text-xs text-white/50">Готовые цвета</p>
        <div className="flex flex-wrap gap-2">
          {PRESET_COLORS.map((preset) => (
            <Swatch
              key={preset}
              color={preset}
              active={active === preset}
              onClick={() => onApply(preset)}
            />
          ))}
        </div>
      </div>

      {/* Player's own colour set */}
      <div>
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <p className="text-xs text-white/50">
            Мои цвета{isLoggedIn && ` · ${savedColors.length}/${SAVED_COLORS_MAX}`}
          </p>
          {savedColors.length > 0 && (
            <button
              type="button"
              onClick={() => setEditingSet((v) => !v)}
              className="text-xs text-white/60 hover:text-site-blue transition-colors duration-200 py-1"
            >
              {editingSet ? 'Готово' : 'Удалить…'}
            </button>
          )}
        </div>

        {!isLoggedIn && (
          <p className="text-xs text-white/40">Войдите, чтобы сохранять свои цвета.</p>
        )}
        {isLoggedIn && status === 'loading' && (
          <p className="text-xs text-white/40">Загрузка…</p>
        )}
        {isLoggedIn && status === 'error' && (
          <p className="text-xs text-site-red">
            {loadError}{' '}
            <button type="button" onClick={reload} className="underline hover:text-site-blue">
              Повторить
            </button>
          </p>
        )}
        {isLoggedIn && status === 'ready' && savedColors.length === 0 && (
          <p className="text-xs text-white/40">Пока пусто — добавьте цвет кнопкой ниже.</p>
        )}

        {savedColors.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {savedColors.map((color) => (
              <Swatch
                key={color}
                color={color}
                active={!editingSet && active === color}
                removable={editingSet}
                onClick={() => (editingSet ? removeSavedColor(color) : onApply(color))}
              />
            ))}
          </div>
        )}

        {isLoggedIn && (
          <button
            type="button"
            onClick={saveDraft}
            disabled={!typedHex || status !== 'ready'}
            className="mt-2 flex items-center gap-1.5 text-xs text-white/70 hover:text-site-blue transition-colors duration-200 py-1 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Plus size={14} />
            <span>Сохранить</span>
            <span
              className="inline-block w-3 h-3 rounded-full border border-white/30"
              style={{ backgroundColor: typedHex ?? draft }}
            />
            <span>в мои цвета</span>
          </button>
        )}
        {setMessage && <p className="mt-1 text-xs text-site-red">{setMessage}</p>}
      </div>

      <button
        type="button"
        onClick={onReset}
        className="w-full text-xs text-white/60 hover:text-white transition-colors duration-200 py-2 border-t border-white/10"
      >
        Сбросить цвет
      </button>
    </div>
  );
};

export default EditorColorPanel;
