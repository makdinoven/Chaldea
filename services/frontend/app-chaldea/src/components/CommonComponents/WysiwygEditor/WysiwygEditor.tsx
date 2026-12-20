import { useEditor, EditorContent, type Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import BulletList from "@tiptap/extension-bullet-list";
import Underline from "@tiptap/extension-underline";
import TextAlign from "@tiptap/extension-text-align";
import TextStyle from "@tiptap/extension-text-style";
import Color from "@tiptap/extension-color";
import Highlight from "@tiptap/extension-highlight";
import Link from "@tiptap/extension-link";
import { ResizableImage } from "./ResizableImageExtension";
import ArchiveLink from "./ArchiveLinkExtension";
import { useState, useRef, useEffect, useCallback } from "react";
import {
  Bold,
  Italic,
  Underline as UnderlineIcon,
  Type,
  AlignLeft,
  AlignCenter,
  AlignRight,
  List,
  Image as ImageIcon,
  Link as LinkIcon,
  BookOpen,
} from "react-feather";
import { fetchArticles, type ArchiveArticleListItem } from "../../../api/archive";
import useMediaQuery from "../../../hooks/useMediaQuery";
import useEditorColors from "../../../hooks/useEditorColors";
import FloatingPanel from "./FloatingPanel";
import EditorColorPanel from "./EditorColorPanel";
import EditorBubbleMenu, { type ScreenRect } from "./EditorBubbleMenu";

/* ── Extensions ── */

/**
 * Bullet list that keeps the toolbar toggle but drops the markdown-style input
 * rule. With the default StarterKit rule, typing "- " (or "* " / "+ ") at the
 * start of a line auto-converts the paragraph into a bullet list — unwanted in
 * a prose/roleplay editor where players start lines with a dash for dialogue.
 */
const BulletListNoInputRule = BulletList.extend({
  addInputRules() {
    return [];
  },
});

/* ── Dash options (for direct speech) ── */

interface DashOption {
  char: string;
  name: string;
  hint: string;
}

const DASH_OPTIONS: DashOption[] = [
  { char: "—", name: "Длинное тире", hint: "Прямая речь · U+2014" },
  { char: "–", name: "Среднее тире", hint: "Диапазоны · U+2013" },
  { char: "―", name: "Горизонтальная черта", hint: "Диалог · U+2015" },
];

/* ── Types ── */

interface WysiwygEditorProps {
  content: string;
  onChange: (html: string) => void;
  enableArchiveLinks?: boolean;
}

type PanelType = "color" | "link" | "image" | "archive" | "dash";

interface OpenPanel {
  type: PanelType;
  /** Set when opened from the bubble menu: a fixed screen rect to hang from. */
  rect?: ScreenRect;
}

type Align = "left" | "center" | "right";

interface ToolbarBtnProps {
  label?: string;
  icon?: React.ReactNode;
  isActive: boolean;
  onClick: () => void;
  title?: string;
  disabled?: boolean;
}

/* ── Toolbar button ── */

/**
 * mousedown is prevented so the editor keeps focus and its selection: the
 * command then applies in place, with no jump back to the selection.
 */
const ToolbarBtn = ({ label, icon, isActive, onClick, title, disabled = false }: ToolbarBtnProps) => (
  <button
    type="button"
    onMouseDown={(e) => e.preventDefault()}
    onClick={onClick}
    title={title}
    aria-label={title}
    aria-pressed={isActive}
    disabled={disabled}
    className={`min-w-[32px] h-8 px-2 text-sm rounded transition-colors duration-200 ease-site flex items-center justify-center disabled:opacity-30 disabled:cursor-not-allowed ${
      isActive
        ? "bg-site-blue/30 text-white"
        : "text-white/60 hover:text-white hover:bg-white/[0.07]"
    }`}
  >
    {icon || label}
  </button>
);

/* ── Separator ── */

const Separator = () => <span className="w-px h-6 bg-white/10 self-center mx-1" aria-hidden="true" />;

/* ── URL Input Popover ── */

interface UrlPopoverProps {
  onSubmit: (url: string) => void;
  onClose: () => void;
  placeholder: string;
  submitLabel: string;
  initialValue?: string;
}

const UrlPopover = ({ onSubmit, onClose, placeholder, submitLabel, initialValue = "" }: UrlPopoverProps) => {
  const [url, setUrl] = useState(initialValue);
  const handleSubmit = () => {
    if (url.trim()) {
      onSubmit(url.trim());
    }
    onClose();
  };

  return (
    <div>
      <input
        type="text"
        value={url}
        onChange={(e) => setUrl(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            handleSubmit();
          }
        }}
        placeholder={placeholder}
        className="input-underline w-full text-base sm:text-sm mb-2"
        autoFocus
      />
      <button
        type="button"
        onClick={handleSubmit}
        className="btn-blue text-xs px-3 py-2 w-full"
      >
        {submitLabel}
      </button>
    </div>
  );
};

/* ── Dash Picker Popover ── */

interface DashPopoverProps {
  onSelect: (char: string) => void;
}

const DashPopover = ({ onSelect }: DashPopoverProps) => {
  return (
    <div>
      {DASH_OPTIONS.map((opt) => (
        <button
          key={opt.char}
          type="button"
          onClick={() => onSelect(opt.char)}
          className="w-full flex items-center gap-3 px-2 py-2 rounded text-left hover:bg-white/[0.07] transition-colors duration-150"
        >
          <span className="w-6 shrink-0 text-center text-white text-lg leading-none">
            {opt.char}
          </span>
          <span className="flex flex-col">
            <span className="text-sm text-white/80">{opt.name}</span>
            <span className="text-xs text-white/40">{opt.hint}</span>
          </span>
        </button>
      ))}
    </div>
  );
};

/* ── Archive Link Search Popover ── */

interface ArchiveLinkPopoverProps {
  onSelect: (slug: string, title: string) => void;
}

const ArchiveLinkPopover = ({ onSelect }: ArchiveLinkPopoverProps) => {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<ArchiveArticleListItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!query.trim()) {
      setResults([]);
      setError(null);
      return;
    }

    if (debounceRef.current) clearTimeout(debounceRef.current);

    debounceRef.current = setTimeout(async () => {
      setLoading(true);
      setError(null);
      try {
        const data = await fetchArticles({ search: query.trim(), per_page: 6 });
        setResults(data.articles);
      } catch {
        setError("Не удалось загрузить статьи");
        setResults([]);
      } finally {
        setLoading(false);
      }
    }, 300);

    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [query]);

  return (
    <div>
      <input
        type="text"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Поиск статьи..."
        className="input-underline w-full text-base sm:text-sm mb-2"
        autoFocus
      />

      {loading && (
        <p className="text-xs text-white/40 py-2 text-center">Загрузка...</p>
      )}

      {error && (
        <p className="text-xs text-site-red py-2 text-center">{error}</p>
      )}

      {!loading && !error && query.trim() && results.length === 0 && (
        <p className="text-xs text-white/40 py-2 text-center">Статьи не найдены</p>
      )}

      {results.length > 0 && (
        <ul className="max-h-[200px] overflow-y-auto gold-scrollbar space-y-0.5">
          {results.map((article) => (
            <li key={article.id}>
              <button
                type="button"
                onClick={() => onSelect(article.slug, article.title)}
                className="w-full text-left px-2 py-1.5 rounded text-sm text-white/80 hover:text-white hover:bg-white/[0.07] transition-colors duration-150"
              >
                <span className="block truncate font-medium">{article.title}</span>
                <span className="block truncate text-xs text-white/40">/archive/{article.slug}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

/* ── Component ── */

const PANEL_LABELS: Record<PanelType, string> = {
  color: "Цвет текста",
  link: "Ссылка",
  image: "Изображение",
  archive: "Ссылка на статью архива",
  dash: "Тире",
};

const WysiwygEditor = ({ content, onChange, enableArchiveLinks = false }: WysiwygEditorProps) => {
  const [panel, setPanel] = useState<OpenPanel | null>(null);
  const isTouch = useMediaQuery("(pointer: coarse)");
  const { lastColor, rememberLastColor } = useEditorColors();

  const colorRef = useRef<HTMLDivElement>(null);
  const linkRef = useRef<HTMLDivElement>(null);
  const imageRef = useRef<HTMLDivElement>(null);
  const archiveRef = useRef<HTMLDivElement>(null);
  const dashRef = useRef<HTMLDivElement>(null);
  const anchorRefs: Record<PanelType, React.RefObject<HTMLDivElement>> = {
    color: colorRef,
    link: linkRef,
    image: imageRef,
    archive: archiveRef,
    dash: dashRef,
  };

  const editor = useEditor({
    extensions: [
      // Drop StarterKit's own bullet list so we can re-add one without the
      // "- " → list markdown input rule (see BulletListNoInputRule).
      StarterKit.configure({ bulletList: false }),
      BulletListNoInputRule,
      Underline,
      ResizableImage,
      TextAlign.configure({
        types: ["heading", "paragraph"],
      }),
      TextStyle,
      Color,
      // No toolbar button any more (FEAT-254), but the extension stays so that
      // editing an old post with highlighted text keeps the highlight.
      Highlight.configure({
        multicolor: true,
      }),
      Link.configure({
        openOnClick: false,
        HTMLAttributes: {
          class: "editor-link",
        },
      }),
      ...(enableArchiveLinks ? [ArchiveLink] : []),
    ],
    content,
    onUpdate: ({ editor: ed }) => {
      onChange(ed.getHTML());
    },
  });

  const togglePanel = useCallback((type: PanelType) => {
    setPanel((prev) => (prev && prev.type === type && !prev.rect ? null : { type }));
  }, []);
  const closePanel = useCallback(() => setPanel(null), []);

  // A panel opened from the bubble menu would hang in the air once the
  // selection is gone (e.g. the post was sent) — close it with the editor.
  useEffect(() => {
    if (!editor) return;
    const onDestroy = () => setPanel(null);
    editor.on("destroy", onDestroy);
    return () => {
      editor.off("destroy", onDestroy);
    };
  }, [editor]);

  if (!editor) return null;

  /**
   * Command chain that refocuses the editor WITHOUT scrolling to the selection
   * (the old `focus()` scrolled back to it — the «jump» from the complaint).
   * From a panel on a touch screen we do not refocus at all, so the keyboard
   * does not pop up over the text.
   */
  const chain = (refocus = true) =>
    refocus ? editor.chain().focus(undefined, { scrollIntoView: false }) : editor.chain();
  const panelChain = () => chain(!isTouch);

  const applyColor = (color: string, fromPanel: boolean) => {
    (fromPanel ? panelChain() : chain()).setColor(color).run();
    rememberLastColor(color);
    if (fromPanel) setPanel(null);
  };

  const applyAlign = (align: Align, refocus = true) => {
    const c = chain(refocus);
    if (editor.isActive("resizableImage")) {
      c.setImageAlign(align).run();
    } else {
      c.setTextAlign(align).run();
    }
  };

  const isAlignActive = (align: Align) =>
    editor.isActive({ textAlign: align }) || editor.isActive("resizableImage", { textAlign: align });

  const currentTextColor: string | null = editor.getAttributes("textStyle").color || null;

  const renderPanelBody = (type: PanelType) => {
    switch (type) {
      case "color":
        return (
          <EditorColorPanel
            currentColor={currentTextColor}
            onApply={(color) => applyColor(color, true)}
            onReset={() => {
              panelChain().unsetColor().run();
              setPanel(null);
            }}
          />
        );
      case "link":
        return (
          <UrlPopover
            placeholder="https://example.com"
            submitLabel="Вставить ссылку"
            initialValue={editor.getAttributes("link").href || ""}
            onSubmit={(url) => panelChain().extendMarkRange("link").setLink({ href: url }).run()}
            onClose={closePanel}
          />
        );
      case "image":
        return (
          <UrlPopover
            placeholder="URL изображения"
            submitLabel="Вставить изображение"
            onSubmit={(url) => panelChain().setResizableImage({ src: url }).run()}
            onClose={closePanel}
          />
        );
      case "archive":
        return (
          <ArchiveLinkPopover
            onSelect={(slug, title) => {
              panelChain().setArchiveLink({ slug, title }).run();
              setPanel(null);
            }}
          />
        );
      case "dash":
        return (
          <DashPopover
            onSelect={(char) => {
              panelChain().insertContent(char).run();
              setPanel(null);
            }}
          />
        );
      default:
        return null;
    }
  };

  return (
    <div className="relative border border-white/10 rounded-card">
      {/* Toolbar — sticks to the top of the screen while a long post is written.
          On phones it is one scrollable row, so the sticky bar stays short. */}
      <div
        role="toolbar"
        aria-label="Панель форматирования"
        className="sticky top-0 z-20 flex flex-nowrap sm:flex-wrap items-center gap-0.5 sm:gap-1 p-1.5 sm:p-2 overflow-x-auto sm:overflow-x-visible gold-scrollbar [&>*]:shrink-0 border-b border-white/10 rounded-t-card bg-[rgba(14,15,21,0.96)]"
      >
        {/* Text format: B, I, U, S */}
        <ToolbarBtn
          icon={<Bold size={15} />}
          isActive={editor.isActive("bold")}
          onClick={() => chain().toggleBold().run()}
          title="Жирный"
        />
        <ToolbarBtn
          icon={<Italic size={15} />}
          isActive={editor.isActive("italic")}
          onClick={() => chain().toggleItalic().run()}
          title="Курсив"
        />
        <ToolbarBtn
          icon={<UnderlineIcon size={15} />}
          isActive={editor.isActive("underline")}
          onClick={() => chain().toggleUnderline().run()}
          title="Подчёркнутый"
        />
        <ToolbarBtn
          label="S"
          isActive={editor.isActive("strike")}
          onClick={() => chain().toggleStrike().run()}
          title="Зачёркнутый"
        />

        <Separator />

        {/* Text colour: open the palette */}
        <div ref={colorRef}>
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => togglePanel("color")}
            title="Цвет текста"
            aria-label="Цвет текста"
            aria-expanded={panel?.type === "color"}
            className={`min-w-[32px] h-8 px-2 text-sm rounded transition-colors duration-200 ease-site flex flex-col items-center justify-center gap-0.5 ${
              panel?.type === "color"
                ? "bg-site-blue/30 text-white"
                : "text-white/60 hover:text-white hover:bg-white/[0.07]"
            }`}
          >
            <Type size={15} />
            <span
              className="w-4 h-1 rounded-full"
              style={{ backgroundColor: currentTextColor ?? "#ffffff" }}
            />
          </button>
        </div>

        {/* Last used colour — one click, no palette */}
        <ToolbarBtn
          icon={
            <span
              className="w-4 h-4 rounded-full border border-white/40"
              style={{ backgroundColor: lastColor ?? "transparent" }}
            />
          }
          isActive={false}
          disabled={!lastColor}
          onClick={() => lastColor && applyColor(lastColor, false)}
          title={lastColor ? `Покрасить последним цветом (${lastColor})` : "Последнего цвета пока нет"}
        />

        <Separator />

        {/* Headings */}
        <ToolbarBtn
          label="H1"
          isActive={editor.isActive("heading", { level: 1 })}
          onClick={() => chain().toggleHeading({ level: 1 }).run()}
          title="Заголовок 1"
        />
        <ToolbarBtn
          label="H2"
          isActive={editor.isActive("heading", { level: 2 })}
          onClick={() => chain().toggleHeading({ level: 2 }).run()}
          title="Заголовок 2"
        />
        <ToolbarBtn
          label="H3"
          isActive={editor.isActive("heading", { level: 3 })}
          onClick={() => chain().toggleHeading({ level: 3 }).run()}
          title="Заголовок 3"
        />

        <Separator />

        {/* Alignment */}
        <ToolbarBtn
          icon={<AlignLeft size={15} />}
          isActive={isAlignActive("left")}
          onClick={() => applyAlign("left")}
          title="По левому краю"
        />
        <ToolbarBtn
          icon={<AlignCenter size={15} />}
          isActive={isAlignActive("center")}
          onClick={() => applyAlign("center")}
          title="По центру"
        />
        <ToolbarBtn
          icon={<AlignRight size={15} />}
          isActive={isAlignActive("right")}
          onClick={() => applyAlign("right")}
          title="По правому краю"
        />

        <Separator />

        {/* Lists */}
        <ToolbarBtn
          icon={<List size={15} />}
          isActive={editor.isActive("bulletList")}
          onClick={() => chain().toggleBulletList().run()}
          title="Маркированный список"
        />
        <ToolbarBtn
          label="1."
          isActive={editor.isActive("orderedList")}
          onClick={() => chain().toggleOrderedList().run()}
          title="Нумерованный список"
        />

        {/* Blockquote */}
        <ToolbarBtn
          label="&#10077;"
          isActive={editor.isActive("blockquote")}
          onClick={() => chain().toggleBlockquote().run()}
          title="Цитата"
        />

        {/* Dash picker (em / en dash for direct speech) */}
        <div ref={dashRef}>
          <ToolbarBtn
            label="—"
            isActive={panel?.type === "dash"}
            onClick={() => togglePanel("dash")}
            title="Вставить тире"
          />
        </div>

        <Separator />

        {/* Link */}
        <div ref={linkRef}>
          <ToolbarBtn
            icon={<LinkIcon size={15} />}
            isActive={editor.isActive("link")}
            onClick={() => {
              if (editor.isActive("link")) {
                chain().extendMarkRange("link").unsetLink().run();
              } else {
                togglePanel("link");
              }
            }}
            title="Ссылка"
          />
        </div>

        {/* Image */}
        <div ref={imageRef}>
          <ToolbarBtn
            icon={<ImageIcon size={15} />}
            isActive={panel?.type === "image"}
            onClick={() => togglePanel("image")}
            title="Изображение"
          />
        </div>

        {/* Archive Link */}
        {enableArchiveLinks && (
          <>
            <Separator />
            <div ref={archiveRef}>
              <ToolbarBtn
                icon={<BookOpen size={15} />}
                isActive={editor.isActive("archiveLink")}
                onClick={() => {
                  if (editor.isActive("archiveLink")) {
                    chain().unsetArchiveLink().run();
                  } else {
                    togglePanel("archive");
                  }
                }}
                title="Ссылка на статью архива"
              />
            </div>
          </>
        )}
      </div>

      {/* Mini toolbar by the selected text */}
      <EditorBubbleMenu
        editor={editor}
        isTouch={isTouch}
        lastColor={lastColor}
        onApplyLastColor={() => lastColor && applyColor(lastColor, false)}
        onOpenColor={(rect) => setPanel({ type: "color", rect })}
        onOpenLink={(rect) => setPanel({ type: "link", rect })}
        onAlign={(align) => applyAlign(align)}
        run={(fn: (ed: Editor) => void) => fn(editor)}
      />

      {/* Editor area */}
      <EditorContent
        editor={editor}
        className="prose-rules p-3 sm:p-4 min-h-[200px] text-white text-base [&_.ProseMirror]:outline-none [&_.ProseMirror]:min-h-[180px]"
      />

      {panel && (
        <FloatingPanel
          key={`${panel.type}-${panel.rect ? "bubble" : "toolbar"}`}
          anchorRef={panel.rect ? undefined : anchorRefs[panel.type]}
          anchorRect={panel.rect ?? null}
          onClose={closePanel}
          sheetOnMobile={panel.type === "color"}
          label={PANEL_LABELS[panel.type]}
          widthClass={
            panel.type === "color"
              ? "w-[min(300px,calc(100vw-16px))]"
              : "w-[min(320px,calc(100vw-16px))]"
          }
        >
          {renderPanelBody(panel.type)}
        </FloatingPanel>
      )}
    </div>
  );
};

export default WysiwygEditor;
