// FEAT-218 (R13) — «Невыданные награды»: reward items of completed quests that
// inventory did not accept. A retry re-sends the same grants (the server keys
// them, so nothing is handed out twice).
import { Gift, RotateCcw } from 'lucide-react';
import ProfileCard from '../shared/ProfileCard';
import GoldIconFrame from '../shared/GoldIconFrame';
import LoadingState from '../shared/LoadingState';
import { type PendingRewardGrant, rewardItemName } from './questModel';

/** FEAT-229: what the grant is for — shown under the quest title */
const GRANT_KIND_LABELS: Record<string, string> = {
  issue: 'выдаётся при взятии',
  stolen: 'краденое после провала',
};

interface PendingRewardsBannerProps {
  grants: PendingRewardGrant[];
  retrying: boolean;
  onRetry: () => void;
  /** FEAT-218: hide a grant whose item no longer exists */
  onDismiss: (grantId: number) => void;
  dismissingId: number | null;
}

const PendingRewardsBanner = ({ grants, retrying, onRetry, onDismiss, dismissingId }: PendingRewardsBannerProps) => {
  if (grants.length === 0) return null;
  const retryable = grants.some((g) => g.status !== 'failed_permanent');

  return (
    <ProfileCard variant="accent" className="p-3.5 sm:p-4 flex flex-col gap-3 lg:col-span-2">
      <div className="flex flex-col sm:flex-row sm:items-center gap-2.5">
        <span className="flex items-center gap-2 min-w-0 flex-1">
          <Gift size={18} strokeWidth={1.8} className="text-gold shrink-0" />
          <span className="flex flex-col min-w-0">
            <span className="text-gold-light text-sm font-medium uppercase tracking-[0.06em]">Невыданные награды</span>
            <span className="text-white/60 text-xs leading-snug">
              Часть предметов заданий не дошла до сумки. Повторите выдачу — лишнего не придёт.
            </span>
          </span>
        </span>
        {retryable && (
          <button
            type="button"
            onClick={onRetry}
            disabled={retrying}
            className="btn-blue !text-sm !px-5 !py-2 w-full sm:w-auto flex items-center justify-center gap-2 disabled:opacity-50"
          >
            {retrying ? <LoadingState size="xs" /> : <RotateCcw size={15} strokeWidth={2} className="shrink-0" />}
            Повторить выдачу
          </button>
        )}
      </div>

      <ul className="flex flex-wrap gap-2.5">
        {grants.map((g) => {
          const lost = g.status === 'failed_permanent';
          return (
            <li
              key={g.grant_id}
              className={`flex items-center gap-2 pl-1.5 pr-3 py-1.5 rounded-[10px] border min-w-0 max-w-full ${
                lost ? 'border-site-red/30' : 'border-white/10'
              }`}
            >
              <GoldIconFrame
                size={32}
                shape="circle"
                src={g.item_image ?? undefined}
                alt={rewardItemName(g)}
                fallback={<span className="text-[9px] text-white/30">?</span>}
              />
              <span className="flex flex-col min-w-0">
                <span className="text-xs text-white/85 break-words">
                  {rewardItemName(g)}{' '}
                  <span className="font-mono tabular-nums font-medium text-white">×{g.quantity}</span>
                </span>
                <span className={`text-[11px] break-words ${lost ? 'text-site-red' : 'text-white/45'}`}>
                  {lost ? 'Предмет больше не существует' : g.quest_title || `Задание #${g.quest_id}`}
                  {!lost && g.kind && GRANT_KIND_LABELS[g.kind] ? ` · ${GRANT_KIND_LABELS[g.kind]}` : ''}
                </span>
              </span>
              {lost && (
                <button
                  type="button"
                  onClick={() => onDismiss(g.grant_id)}
                  disabled={dismissingId !== null}
                  className="shrink-0 ml-1 text-xs text-white/60 hover:text-site-blue transition-colors duration-200 ease-site disabled:opacity-50"
                >
                  {dismissingId === g.grant_id ? '...' : 'Скрыть'}
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </ProfileCard>
  );
};

export default PendingRewardsBanner;
