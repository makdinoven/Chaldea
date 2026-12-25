import { useSiteThemeSync } from '../../hooks/useSiteTheme';

/**
 * FEAT-263: puts the seasonal theme class (`theme-winter`) on <html> while a theme is live
 * (or previewed with `?theme=winter`), next to ClientPrefsEffects. Renders nothing.
 */
const SiteThemeEffects = () => {
  useSiteThemeSync();
  return null;
};

export default SiteThemeEffects;
