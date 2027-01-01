// FEAT-279 — «Избранное» of the recipe menu: recipe ids pinned with the star,
// kept in localStorage per character (no backend field, by the owner's choice).
import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';

const STORAGE_PREFIX = 'chaldea:craft-favorites:';

const readFavorites = (characterId: number): Set<number> => {
  try {
    const raw = window.localStorage.getItem(`${STORAGE_PREFIX}${characterId}`);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(parsed) ? parsed.filter((v): v is number => Number.isInteger(v)) : []);
  } catch {
    return new Set();
  }
};

const useRecipeFavorites = (characterId: number) => {
  const [favorites, setFavorites] = useState<Set<number>>(() => readFavorites(characterId));

  useEffect(() => {
    setFavorites(readFavorites(characterId));
  }, [characterId]);

  const toggleFavorite = useCallback(
    (recipeId: number) => {
      const next = new Set(favorites);
      if (next.has(recipeId)) next.delete(recipeId);
      else next.add(recipeId);
      setFavorites(next);
      try {
        window.localStorage.setItem(`${STORAGE_PREFIX}${characterId}`, JSON.stringify([...next]));
      } catch {
        toast.error('Не удалось сохранить избранное в браузере');
      }
    },
    [favorites, characterId],
  );

  return { favorites, toggleFavorite };
};

export default useRecipeFavorites;
