import { useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import { useAppSelector } from '../../../redux/store';
import { ADMIN_SECTIONS } from './adminSections';
import { matchSectionByPath } from './adminSearch';
import { pushRecent, updatePrefs } from './adminPrefs';

/**
 * FEAT-232 «Недавние»: records an admin section whenever its route is visited — by a tile, the search,
 * the header menu, a deep link or the back button alike. Mounted once in Layout.
 */
export const useTrackAdminRecent = (): void => {
  const { pathname } = useLocation();
  const userId = useAppSelector((state) => state.user.id) as number | null;

  useEffect(() => {
    if (userId === null) return;
    const section = matchSectionByPath(ADMIN_SECTIONS, pathname);
    if (!section) return;
    const { saved } = updatePrefs(window.localStorage, userId, (prefs) => pushRecent(prefs, section.id));
    if (!saved) console.warn('[admin] could not save recent sections to localStorage');
  }, [pathname, userId]);
};
