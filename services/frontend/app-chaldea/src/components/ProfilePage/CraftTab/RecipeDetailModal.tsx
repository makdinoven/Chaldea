// FEAT-279 — full recipe card for a tapped square (phones/tablets), on the
// portaled ModalShell. «Создать» closes it and hands over to the craft confirm.
import { BookOpen } from 'lucide-react';
import type { Recipe } from '../../../types/professions';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import RecipeCard from './RecipeCard';

interface RecipeDetailModalProps {
  recipe: Recipe | null;
  count: number;
  favorite: boolean;
  onToggleFavorite: (recipeId: number) => void;
  onCraft: (recipe: Recipe) => void;
  onClose: () => void;
  currentRank?: number;
}

const RecipeDetailModal = ({
  recipe,
  count,
  favorite,
  onToggleFavorite,
  onCraft,
  onClose,
  currentRank,
}: RecipeDetailModalProps) => (
  <ModalShell
    open={recipe !== null}
    onClose={onClose}
    title="Рецепт"
    icon={<BookOpen size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
    size="sm"
  >
    {recipe && (
      <RecipeCard
        recipe={recipe}
        count={count}
        favorite={favorite}
        onToggleFavorite={onToggleFavorite}
        onCraft={onCraft}
        currentRank={currentRank}
        detailed
      />
    )}
  </ModalShell>
);

export default RecipeDetailModal;
