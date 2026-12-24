import { useEffect } from 'react';
import { useLocation, useNavigationType } from 'react-router-dom';

/**
 * The SPA keeps the window scroll between pages, so a link clicked low on one page opened the next one
 * mid-way. On every new page (PUSH / REPLACE to another pathname) scroll to the top; Back/Forward (POP)
 * is left to the browser so the previous position is restored. Query-only changes (?tab=…) and hash
 * links don't scroll — tabs within a page keep their place.
 */
const ScrollToTop = () => {
  const { pathname, hash } = useLocation();
  const navigationType = useNavigationType();

  useEffect(() => {
    if (navigationType === 'POP' || hash) return;
    window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
  }, [pathname, hash, navigationType]);

  return null;
};

export default ScrollToTop;
