import { Fragment } from 'react';
import { recoveryParts, type RecoverySource } from '../../utils/foodRecovery';

interface RecoveryLineProps {
  item: RecoverySource;
}

/**
 * What a consumable does at once, in a few words: "+50 здоровья, −25 маны сразу".
 * Harmful values (FEAT-274) are red. Renders nothing for an item without recovery.
 */
const RecoveryLine = ({ item }: RecoveryLineProps) => {
  const parts = recoveryParts(item);
  if (!parts.length) return null;
  return (
    <span className="break-words">
      {parts.map((part, i) => (
        <Fragment key={part.field}>
          {i > 0 && ', '}
          <span className={part.harmful ? 'text-site-red' : undefined}>{part.text}</span>
        </Fragment>
      ))}
    </span>
  );
};

export default RecoveryLine;
