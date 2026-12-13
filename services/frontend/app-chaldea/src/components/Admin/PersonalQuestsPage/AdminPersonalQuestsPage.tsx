import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import QuestEditor, { type QuestEditorSource } from '../../AdminNpcsPage/QuestEditor';
import QuestAssignmentsPanel from '../../AdminNpcsPage/QuestAssignmentsPanel';

/*
  FEAT-224: «Персональные задания» — story quests a GM hands out by name. «Задания»: the quest editor of the
  personal source (create / edit / «Выдать персонажу»); «Журнал выдач»: every GM assignment of any quest.
  Route guarded by `quests:assign`.
*/

type Tab = 'quests' | 'log';

const TABS: { key: Tab; label: string }[] = [
  { key: 'quests', label: 'Задания' },
  { key: 'log', label: 'Журнал выдач' },
];

const PERSONAL_SOURCE: QuestEditorSource = { kind: 'personal' };

const AdminPersonalQuestsPage = () => {
  const [tab, setTab] = useState<Tab>('quests');

  return (
    <div className="w-full max-w-container mx-auto flex flex-col gap-5 pb-10 min-w-0">
      <Link to="/admin" className="self-start text-white/60 hover:text-white text-sm flex items-center gap-1">
        <ArrowLeft size={15} />
        Админ-панель
      </Link>
      <div className="flex flex-col gap-2">
        <h1 className="gold-text text-2xl sm:text-3xl font-semibold uppercase tracking-[0.06em]">
          Персональные задания
        </h1>
        <p className="text-white/60 text-sm max-w-2xl">
          Сюжетные задания, которые нигде не висят: их выдаёт ГМ конкретным персонажам — предложением или сразу в
          журнал. Игрок видит подпись «Летописец». Выдать персонажу можно и любое другое задание — кнопкой в его
          редакторе.
        </p>
      </div>

      <div className="flex flex-wrap gap-2">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setTab(t.key)}
            className={`chip-outline rounded-full px-4 py-2 text-xs font-medium ${tab === t.key ? 'chip-outline-active' : ''}`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'quests' ? (
        <QuestEditor source={PERSONAL_SOURCE} embedded />
      ) : (
        // the journal sits on the page background here (in the editor it is inside a gray-bg card) — same card
        <div className="gray-bg p-2 sm:p-3 min-w-0">
          <QuestAssignmentsPanel />
        </div>
      )}
    </div>
  );
};

export default AdminPersonalQuestsPage;
