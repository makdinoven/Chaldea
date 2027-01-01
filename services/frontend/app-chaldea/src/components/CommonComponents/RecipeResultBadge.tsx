/*
  FEAT-280: recipe items share a few generic pictures (a scroll or a book per profession
  and quality). This badge puts the icon of the item the recipe makes in the bottom-right
  corner of the recipe's icon so every recipe still looks distinct.

  The parent must be `relative`. The badge takes ~40% of the parent's width, so it scales
  with the cell; the minimum size keeps it readable in small cells.
*/

/** The two fields the item endpoints add to a recipe item (NULL / absent for other items). */
export interface RecipeResultFields {
  recipe_result_image?: string | null;
  recipe_result_name?: string | null;
}

interface RecipeResultBadgeProps {
  image?: string | null;
  name?: string | null;
  /** Extra classes, e.g. a different corner offset for round cells. */
  className?: string;
}

const RecipeResultBadge = ({ image, name, className = '' }: RecipeResultBadgeProps) => {
  if (!image) return null;
  return (
    <span
      className={`pointer-events-none absolute bottom-0 right-0 z-[5] w-[40%] min-w-[16px] aspect-square overflow-hidden rounded-md border border-white/30 bg-black/80 p-[5%] shadow-[0_1px_4px_rgba(0,0,0,0.7)] ${className}`}
    >
      <img
        src={image}
        alt={name ? `Создаёт: ${name}` : ''}
        className="block h-full w-full rounded-[3px] object-cover"
        draggable={false}
      />
    </span>
  );
};

/** Hover text line for a recipe item: «Рецепт: создаёт …». Empty for other items. */
export const recipeResultTitle = (item: RecipeResultFields): string =>
  item.recipe_result_name ? `Рецепт: создаёт «${item.recipe_result_name}»` : '';

export default RecipeResultBadge;
