// The one open/closed flag of the header search palette, shared by its triggers (the desktop field, the icon
// button, the mobile menu row, the Ctrl+K and «/» shortcuts) without threading props through the header.
import { useSyncExternalStore } from 'react';

let open = false;
const listeners = new Set<() => void>();

const emit = () => listeners.forEach((listener) => listener());

export const openSiteSearch = () => {
  if (open) return;
  open = true;
  emit();
};

export const closeSiteSearch = () => {
  if (!open) return;
  open = false;
  emit();
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

export const useSiteSearchOpen = (): boolean => useSyncExternalStore(subscribe, () => open);
