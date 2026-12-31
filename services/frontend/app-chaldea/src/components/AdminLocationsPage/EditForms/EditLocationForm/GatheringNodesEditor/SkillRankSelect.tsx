/**
 * SkillRankSelect (FEAT-276) — the "required gathering-skill rank" field of a
 * gathering node, shared by the create form and the inline edit row.
 *
 * `null` means "no gate" (anyone can gather). Ranks 2..5 lock the node until
 * the character's gathering skill for the node category reaches that rank
 * (rank 1 is everyone's starting rank, so it is the same as no gate).
 */

export const GATHER_SKILL_RANK_OPTIONS = [2, 3, 4, 5] as const;

interface SkillRankSelectProps {
  value: number | null;
  onChange: (value: number | null) => void;
}

const SkillRankSelect = ({ value, onChange }: SkillRankSelectProps) => (
  <label className="flex flex-col gap-1">
    <span className="text-[#8ab3d5] text-xs uppercase">
      Ранг навыка сбора
    </span>
    <select
      value={value === null || value <= 1 ? '' : String(value)}
      onChange={(e) =>
        onChange(e.target.value === '' ? null : Number(e.target.value))
      }
      className="w-full p-2 bg-black/30 border border-white/10 rounded text-[#d4e6f3] focus:border-site-blue/50 focus:outline-none"
    >
      <option value="">Без порога</option>
      {GATHER_SKILL_RANK_OPTIONS.map((rank) => (
        <option key={rank} value={rank}>
          {`С ранга ${rank}`}
        </option>
      ))}
    </select>
  </label>
);

export default SkillRankSelect;
