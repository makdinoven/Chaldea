import { useCallback, useEffect, useState } from 'react';
import { motion } from 'motion/react';
import { getStaff } from '../../api/staff';
import type { StaffMember } from '../../api/staff';
import StaffCard from './StaffCard';

const SECTIONS: { role: string; title: string }[] = [
  { role: 'admin', title: 'Администраторы' },
  { role: 'moderator', title: 'Модераторы' },
  { role: 'editor', title: 'Редакторы' },
];

/** FEAT-264: public «Администрация» page — who keeps Эйдонэя running */
const AdministrationPage = () => {
  const [staff, setStaff] = useState<StaffMember[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setStaff(await getStaff());
    } catch {
      setError('Не удалось загрузить список администрации. Попробуйте обновить страницу.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const sections = SECTIONS.map((s) => ({ ...s, members: staff.filter((m) => m.role === s.role) })).filter(
    (s) => s.members.length > 0,
  );

  return (
    <div className="mx-auto w-full max-w-6xl px-3 py-6 sm:px-6 sm:py-10">
      <motion.header
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, ease: 'easeOut' }}
        className="text-center"
      >
        <h1 className="gold-text text-2xl font-medium uppercase leading-tight sm:text-4xl">Администрация</h1>
        <p className="mx-auto mt-3 max-w-2xl font-serif text-lg italic text-white/75 sm:text-xl">
          Те, кто бережёт этот мир и помогает Скитальцам в пути. Если что-то случилось или есть идея — смело пишите.
        </p>
      </motion.header>

      {loading && (
        <div className="flex justify-center py-16">
          <div className="h-10 w-10 animate-spin rounded-full border-2 border-white/20 border-t-gold" aria-label="Загрузка" />
        </div>
      )}

      {!loading && error && (
        <div className="mt-10 flex flex-col items-center gap-3 text-center">
          <p className="text-sm text-site-red">{error}</p>
          <button type="button" onClick={load} className="btn-line text-sm">
            Повторить
          </button>
        </div>
      )}

      {!loading && !error && sections.length === 0 && (
        <p className="mt-12 text-center text-sm text-white/50">Список администрации пока пуст.</p>
      )}

      {!loading &&
        !error &&
        sections.map((section) => (
          <section key={section.role} className="mt-10 sm:mt-12">
            <div className="mb-5 flex items-center gap-3">
              <span className="h-px flex-1 bg-gradient-to-r from-transparent to-gold/40" aria-hidden />
              <h2 className="gold-text text-center text-xl font-medium uppercase sm:text-2xl">{section.title}</h2>
              <span className="h-px flex-1 bg-gradient-to-l from-transparent to-gold/40" aria-hidden />
            </div>
            <motion.div
              initial="hidden"
              animate="visible"
              variants={{ hidden: {}, visible: { transition: { staggerChildren: 0.05 } } }}
              className="grid grid-cols-1 gap-4 sm:grid-cols-2 sm:gap-5 lg:grid-cols-3"
            >
              {section.members.map((member) => (
                <StaffCard key={member.user_id} member={member} />
              ))}
            </motion.div>
          </section>
        ))}
    </div>
  );
};

export default AdministrationPage;
