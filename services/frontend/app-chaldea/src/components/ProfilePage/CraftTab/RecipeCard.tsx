// FEAT-151/166 — recipe card: result icon, name, materials have/need and the
// craft button. FEAT-279: one card = one quality of one item, so the frame,
// the border and the name take the rarity colour; «×N» shows how many times
// the recipe can be crafted now, and the star pins it to «Избранное».
// The same card is a cell of a recipe row (desktop) and the body of the
// recipe modal (mobile squares).
import { Star } from 'lucide-react';
import type { Recipe } from '../../../types/professions';
import ProfileCard from '../shared/ProfileCard';
import { QUALITY_LABELS, qualityTier, recipeRarity } from './recipeMenu';
import RarityIconFrame, { rarityStyle } from './RarityIconFrame';

interface RecipeCardProps {
  recipe: Recipe;
  count: number;
  favorite: boolean;
  onToggleFavorite: (recipeId: number) => void;
  onCraft: (recipe: Recipe) => void;
  /** Character's profession rank, to explain a locked «Создать» */
  currentRank?: number;
  /** Modal view: larger icon and the description */
  detailed?: boolean;
  className?: string;
}

const RecipeCard = ({
  recipe,
  count,
  favorite,
  onToggleFavorite,
  onCraft,
  currentRank,
  detailed = false,
  className = '',
}: RecipeCardProps) => {
  const rarity = recipeRarity(recipe);
  const style = rarityStyle(rarity);
  const name = recipe.result_item?.name || recipe.name;
  const rankTooLow = currentRank !== undefined && currentRank < recipe.required_rank;

  return (
    <ProfileCard locked={!recipe.can_craft} className={`flex flex-col gap-3 p-3 min-w-0 ${style.border} ${className}`}>
      {/* Header: icon + name/quality + star. In a row cell (narrow) the name goes under the icon. */}
      <div className={`flex items-start gap-2.5 ${detailed ? '' : 'flex-wrap'}`}>
        <RarityIconFrame rarity={rarity} src={recipe.result_item?.image} alt={name} size={detailed ? 56 : 40} />
        <div className={`flex flex-col gap-1 min-w-0 ${detailed ? 'flex-1' : 'order-last basis-full'}`}>
          <span
            className={`font-medium leading-tight break-words ${
              detailed ? 'text-[15px]' : 'text-[13px] line-clamp-3'
            } ${style.text}`}
            title={name}
          >
            {name}
            {recipe.result_quantity > 1 && (
              <span className="font-mono tabular-nums text-[11px] text-white/50 ml-1.5">
                x{recipe.result_quantity}
              </span>
            )}
          </span>
          <span className={`text-[10px] font-medium uppercase tracking-[0.04em] opacity-80 ${style.text}`}>
            {QUALITY_LABELS[qualityTier(recipe)]}
          </span>
        </div>
        {!detailed && <span className="flex-1" />}
        <button
          type="button"
          onClick={() => onToggleFavorite(recipe.id)}
          aria-label={favorite ? 'Убрать из избранного' : 'В избранное'}
          aria-pressed={favorite}
          className="shrink-0 -mr-1 -mt-1 p-1.5 rounded-full text-white/40 hover:text-site-blue transition-colors duration-200 ease-site"
        >
          <Star
            size={16}
            strokeWidth={1.8}
            className={favorite ? 'text-gold fill-gold' : ''}
          />
        </button>
      </div>

      {detailed && recipe.description && (
        <p className="text-xs leading-relaxed text-white/50">{recipe.description}</p>
      )}

      {/* Ingredients: have/need */}
      <div className="flex flex-col gap-1.5">
        <span className="text-[10px] uppercase tracking-[0.08em] text-white/40">Материалы</span>
        {(recipe.ingredients ?? []).map((ing) => {
          const hasEnough = ing.available >= ing.quantity;
          return (
            <div key={ing.item_id} className="flex items-center gap-2 min-w-0">
              <span className="w-6 h-6 shrink-0 flex items-center justify-center rounded-[7px] bg-white/5 border border-white/10 overflow-hidden">
                {ing.item_image ? (
                  <img src={ing.item_image} alt={ing.item_name} className="w-full h-full object-cover" />
                ) : (
                  <span className="text-white/20 text-[10px]">?</span>
                )}
              </span>
              <span
                className={`flex-1 text-xs text-white/70 min-w-0 ${detailed ? 'break-words' : 'truncate'}`}
                title={ing.item_name}
              >
                {ing.item_name}
              </span>
              <span
                className={`font-mono tabular-nums text-xs font-medium shrink-0 ${
                  hasEnough ? 'text-stat-energy' : 'text-site-red'
                }`}
              >
                {ing.available}/{ing.quantity}
              </span>
            </div>
          );
        })}
      </div>

      {rankTooLow && (
        <p className="text-[11px] text-site-red/80">Нужен ранг профессии {recipe.required_rank}</p>
      )}

      {/* Craft button with the craftable count */}
      <button
        type="button"
        onClick={() => onCraft(recipe)}
        disabled={!recipe.can_craft}
        className={`mt-auto w-full py-2.5 rounded-[10px] text-xs font-medium uppercase tracking-[0.04em] transition-colors duration-200 ease-site ${
          recipe.can_craft
            ? 'bg-site-blue/20 text-site-blue hover:bg-site-blue/30 cursor-pointer'
            : 'bg-white/5 text-white/25 border border-white/10 cursor-not-allowed'
        }`}
      >
        Создать
        <span className="font-mono tabular-nums ml-1.5 normal-case">×{count}</span>
      </button>
    </ProfileCard>
  );
};

export default RecipeCard;
