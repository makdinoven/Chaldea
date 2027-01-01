// FEAT-279 — compact recipe cell (phones/tablets): the icon in a rarity frame
// and the craftable «×N»; tapping it opens the full card in a modal.
import { Star } from 'lucide-react';
import type { Recipe } from '../../../types/professions';
import { QUALITY_LABELS, qualityTier, recipeRarity } from './recipeMenu';
import RarityIconFrame, { rarityStyle } from './RarityIconFrame';

interface RecipeSquareProps {
  recipe: Recipe;
  count: number;
  favorite: boolean;
  onOpen: (recipe: Recipe) => void;
}

const RecipeSquare = ({ recipe, count, favorite, onOpen }: RecipeSquareProps) => {
  const rarity = recipeRarity(recipe);
  const name = recipe.result_item?.name || recipe.name;

  return (
    <button
      type="button"
      onClick={() => onOpen(recipe)}
      aria-label={`${name}, ${QUALITY_LABELS[qualityTier(recipe)].toLowerCase()}, можно создать: ${count}`}
      className="group flex flex-col gap-1.5 min-w-0 text-left cursor-pointer"
    >
      <span className={`relative block w-full ${recipe.can_craft ? '' : 'opacity-50'}`}>
        <RarityIconFrame
          rarity={rarity}
          src={recipe.result_item?.image}
          alt={name}
          className="transition-transform duration-200 ease-site group-hover:scale-[1.03]"
        />
        <span
          className={`absolute bottom-1 right-1 px-1.5 py-px rounded-md bg-site-dark/85 font-mono tabular-nums text-[11px] leading-4 ${
            count > 0 ? 'text-stat-energy' : 'text-white/45'
          }`}
        >
          ×{count}
        </span>
        {favorite && (
          <Star
            size={13}
            strokeWidth={1.8}
            className="absolute top-1 left-1 text-gold fill-gold drop-shadow"
            aria-hidden
          />
        )}
      </span>
      <span className={`hidden sm:block text-[11.5px] leading-tight line-clamp-2 break-words ${rarityStyle(rarity).text}`}>
        {name}
      </span>
    </button>
  );
};

export default RecipeSquare;
