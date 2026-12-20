import { useRef, type ReactNode } from 'react';
import { BubbleMenu, type Editor } from '@tiptap/react';
import { TextSelection } from '@tiptap/pm/state';
import {
  Bold,
  Italic,
  Underline as UnderlineIcon,
  AlignLeft,
  AlignCenter,
  AlignRight,
  Link as LinkIcon,
  Type,
} from 'react-feather';

/*
  Mini toolbar by the selected text (FEAT-254): bold, italic, underline,
  strike, colour (last colour in one tap + open the palette), alignment, link.

  Buttons never take focus (mousedown is prevented), so the selection stays
  and nothing scrolls. On touch screens the bar sits *under* the selection so
  it does not fight the system «Копировать / Вставить» menu above it.
*/

export interface ScreenRect {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

interface EditorBubbleMenuProps {
  editor: Editor;
  isTouch: boolean;
  lastColor: string | null;
  onApplyLastColor: () => void;
  onOpenColor: (rect: ScreenRect) => void;
  onOpenLink: (rect: ScreenRect) => void;
  onAlign: (align: 'left' | 'center' | 'right') => void;
  /** Runs a formatting command without scrolling to the selection. */
  run: (fn: (editor: Editor) => void) => void;
}

/** Offset (px) under the selection on touch screens — clears the selection handles. */
const TOUCH_OFFSET_PX = 26;
const DESKTOP_OFFSET_PX = 8;

interface BubbleBtnProps {
  title: string;
  active?: boolean;
  disabled?: boolean;
  onClick: (e: React.MouseEvent<HTMLButtonElement>) => void;
  children: ReactNode;
}

const BubbleBtn = ({ title, active = false, disabled = false, onClick, children }: BubbleBtnProps) => (
  <button
    type="button"
    title={title}
    aria-label={title}
    aria-pressed={active}
    disabled={disabled}
    onMouseDown={(e) => e.preventDefault()}
    onClick={onClick}
    className={`flex items-center justify-center min-w-[32px] h-9 px-1.5 rounded text-sm transition-colors duration-200 ease-site disabled:opacity-30 ${
      active ? 'bg-site-blue/30 text-white' : 'text-white/70 hover:text-white hover:bg-white/[0.07]'
    }`}
  >
    {children}
  </button>
);

const Sep = () => <span className="w-px h-5 bg-white/10 mx-0.5" aria-hidden="true" />;

const rectOf = (el: HTMLElement): ScreenRect => {
  const r = el.getBoundingClientRect();
  return { top: r.top, bottom: r.bottom, left: r.left, right: r.right };
};

const EditorBubbleMenu = ({
  editor,
  isTouch,
  lastColor,
  onApplyLastColor,
  onOpenColor,
  onOpenLink,
  onAlign,
  run,
}: EditorBubbleMenuProps) => {
  // The plugin reads its options once; keep them stable.
  const tippyOptions = useRef({
    placement: isTouch ? ('bottom' as const) : ('top' as const),
    offset: [0, isTouch ? TOUCH_OFFSET_PX : DESKTOP_OFFSET_PX] as [number, number],
    maxWidth: 'calc(100vw - 32px)',
    zIndex: 900,
    // Inside the React root, NOT <body>: React delegates events from its root
    // container, so a bar moved to <body> by tippy would ignore every click.
    // #root does not clip, so the bar still escapes the editor box.
    // In a modal (ModalShell portals to <body> with z-index 1000) a bar in
    // #root would sit under the overlay — use the modal's dialog instead: it
    // does not clip either, and React handles events of its portal.
    appendTo: (reference: Element) =>
      reference.closest('[role="dialog"]') ?? document.getElementById('root') ?? document.body,
    popperOptions: {
      modifiers: [
        { name: 'preventOverflow', options: { padding: 8, altAxis: true } },
        { name: 'flip', options: { fallbackPlacements: isTouch ? ['top'] : ['bottom'] } },
      ],
    },
  }).current;

  const isAligned = (align: string) => editor.isActive({ textAlign: align });

  return (
    <BubbleMenu
      editor={editor}
      tippyOptions={tippyOptions}
      shouldShow={({ editor: ed, state, from, to }) => {
        if (!ed.isEditable) return false;
        if (!(state.selection instanceof TextSelection) || state.selection.empty) return false;
        return state.doc.textBetween(from, to, ' ').trim().length > 0;
      }}
    >
      <div
        role="toolbar"
        aria-label="Форматирование выделенного текста"
        className="dropdown-menu !min-w-0 !p-1 flex flex-wrap items-center gap-0.5 border border-white/10 max-w-[calc(100vw-32px)]"
      >
        <BubbleBtn title="Жирный" active={editor.isActive('bold')} onClick={() => run((ed) => ed.chain().toggleBold().run())}>
          <Bold size={15} />
        </BubbleBtn>
        <BubbleBtn title="Курсив" active={editor.isActive('italic')} onClick={() => run((ed) => ed.chain().toggleItalic().run())}>
          <Italic size={15} />
        </BubbleBtn>
        <BubbleBtn title="Подчёркнутый" active={editor.isActive('underline')} onClick={() => run((ed) => ed.chain().toggleUnderline().run())}>
          <UnderlineIcon size={15} />
        </BubbleBtn>
        <BubbleBtn title="Зачёркнутый" active={editor.isActive('strike')} onClick={() => run((ed) => ed.chain().toggleStrike().run())}>
          <span className="line-through">S</span>
        </BubbleBtn>

        <Sep />

        <BubbleBtn
          title={lastColor ? `Покрасить последним цветом (${lastColor})` : 'Последнего цвета пока нет'}
          disabled={!lastColor}
          onClick={onApplyLastColor}
        >
          <span
            className="w-4 h-4 rounded-full border border-white/40"
            style={{ backgroundColor: lastColor ?? 'transparent' }}
          />
        </BubbleBtn>
        <BubbleBtn title="Палитра цветов" onClick={(e) => onOpenColor(rectOf(e.currentTarget))}>
          <Type size={15} />
        </BubbleBtn>

        <Sep />

        <BubbleBtn title="По левому краю" active={isAligned('left')} onClick={() => onAlign('left')}>
          <AlignLeft size={15} />
        </BubbleBtn>
        <BubbleBtn title="По центру" active={isAligned('center')} onClick={() => onAlign('center')}>
          <AlignCenter size={15} />
        </BubbleBtn>
        <BubbleBtn title="По правому краю" active={isAligned('right')} onClick={() => onAlign('right')}>
          <AlignRight size={15} />
        </BubbleBtn>

        <Sep />

        <BubbleBtn
          title={editor.isActive('link') ? 'Убрать ссылку' : 'Ссылка'}
          active={editor.isActive('link')}
          onClick={(e) => {
            if (editor.isActive('link')) {
              run((ed) => ed.chain().extendMarkRange('link').unsetLink().run());
            } else {
              onOpenLink(rectOf(e.currentTarget));
            }
          }}
        >
          <LinkIcon size={15} />
        </BubbleBtn>
      </div>
    </BubbleMenu>
  );
};

export default EditorBubbleMenu;
