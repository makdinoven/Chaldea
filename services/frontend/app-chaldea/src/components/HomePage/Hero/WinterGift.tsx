import { useEffect, useState } from 'react';
import { motion } from 'motion/react';
import toast from 'react-hot-toast';
import { Award, Coins, Package } from 'lucide-react';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import { claimThemeGift, getThemeGift, type ThemeGiftClaimResult } from '../../../api/siteTheme';
import { apiErrorMessage } from '../../../api/errors';
import { useSiteTheme } from '../../../hooks/useSiteTheme';
import { useCurrency } from '../../../hooks/useCurrency';
import winterGiftImage from '../../../assets/winter_gift.png';

/* FEAT-263 — «Зимний свёрток»: the winter theme's gift, once per character, in the «Твой путь» hero next to the
   daily hints. Shown only while the theme is live on the server, the active character hasn't opened it yet and
   the gift has contents (one status call). A click opens it: the bundle unwraps and lists what was received.
   The status is decorative — a failure hides the button and only warns in the console; the claim itself shows
   its errors. Rendered only for a player with an active character (the hero checks that). */

const WinterGift = () => {
  const { theme, isPreview } = useSiteTheme();
  const { format: formatMarks } = useCurrency();
  const [available, setAvailable] = useState(false);
  const [claiming, setClaiming] = useState(false);
  const [result, setResult] = useState<ThemeGiftClaimResult | null>(null);

  // asked only while the server's winter theme is live (re-checked when it switches); a preview never decides
  const serverWinter = theme === 'winter' && !isPreview;
  useEffect(() => {
    if (!serverWinter) {
      setAvailable(false);
      return undefined;
    }
    let alive = true;
    getThemeGift()
      .then((s) => alive && setAvailable(s.available))
      .catch((err) => console.warn('Theme gift status unavailable:', err));
    return () => {
      alive = false;
    };
  }, [serverWinter]);

  const open = async () => {
    setClaiming(true);
    try {
      const res = await claimThemeGift();
      setResult(res);
      setAvailable(false);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось развернуть свёрток'));
    } finally {
      setClaiming(false);
    }
  };

  const c = result?.contents;
  const lines = c
    ? [
        c.title_name && { key: 'title', icon: Award, label: 'Титул', value: `«${c.title_name}»`, image: null },
        c.item_id && c.quantity > 0 && {
          key: 'item', icon: Package, label: 'Предмет',
          value: `${c.item_name ?? 'Предмет'} × ${c.quantity}`, image: c.item_image,
        },
        c.marks > 0 && { key: 'marks', icon: Coins, label: 'Марки', value: formatMarks(c.marks), image: null },
      ].filter((l): l is { key: string; icon: typeof Award; label: string; value: string; image: string | null } => Boolean(l))
    : [];

  return (
    <>
      {available && (
        <div className="flex justify-center">
          <button
            type="button"
            onClick={open}
            disabled={claiming}
            className="chip-outline flex items-center gap-2 rounded-full py-1 pl-1 pr-4 text-[11px] font-medium uppercase tracking-[0.08em] text-gold transition-colors duration-200 ease-site hover:text-white disabled:opacity-60"
          >
            <motion.img
              src={winterGiftImage}
              alt=""
              className="h-8 w-8 object-contain"
              animate={claiming ? { rotate: [0, -12, 12, -8, 8, 0] } : { y: [0, -2, 0] }}
              transition={claiming ? { duration: 0.6, repeat: Infinity } : { duration: 2.4, repeat: Infinity, ease: 'easeInOut' }}
            />
            {claiming ? 'Разворачиваем…' : 'Зимний свёрток ждёт'}
          </button>
        </div>
      )}

      <ModalShell open={Boolean(result)} onClose={() => setResult(null)} title="Зимний свёрток" size="sm">
        <div className="flex flex-col items-center gap-4 text-center">
          <motion.img
            src={winterGiftImage}
            alt="Зимний свёрток"
            className="h-32 w-32 object-contain sm:h-40 sm:w-40"
            initial={{ scale: 0.6, rotate: -8, opacity: 0 }}
            animate={{ scale: [0.6, 1.1, 1], rotate: [-8, 6, 0], opacity: 1 }}
            transition={{ duration: 0.7, ease: 'easeOut' }}
          />
          <p className="text-sm text-white/70">
            {result?.character_name ? <>Свёрток развернул(а) <span className="gold-text">{result.character_name}</span>. Внутри:</> : 'Внутри:'}
          </p>
          <ul className="flex w-full flex-col gap-2">
            {lines.map(({ key, icon: Icon, label, value, image }, i) => (
              <motion.li
                key={key}
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 0.6 + i * 0.25, duration: 0.35 }}
                className="flex items-center gap-3 rounded-card border border-white/10 bg-white/[0.04] px-3 py-2 text-left"
              >
                {image ? (
                  <img src={image} alt="" className="h-9 w-9 shrink-0 rounded object-contain" />
                ) : (
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-gold/30">
                    <Icon size={16} className="text-gold" strokeWidth={1.6} aria-hidden="true" />
                  </span>
                )}
                <span className="min-w-0">
                  <span className="block text-[11px] uppercase tracking-[0.08em] text-white/50">{label}</span>
                  <span className="block break-words text-sm text-white">{value}</span>
                </span>
              </motion.li>
            ))}
          </ul>
          <button type="button" className="btn-blue" onClick={() => setResult(null)}>
            С праздником!
          </button>
        </div>
      </ModalShell>
    </>
  );
};

export default WinterGift;
