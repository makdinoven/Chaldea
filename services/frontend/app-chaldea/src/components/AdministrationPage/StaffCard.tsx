import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { motion } from 'motion/react';
import toast from 'react-hot-toast';
import { MessageCircle, User, UserRound } from 'lucide-react';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { createConversation } from '../../redux/slices/messengerSlice';
import type { StaffMember } from '../../api/staff';

const ROLE_LABELS: Record<string, string> = {
  admin: 'Администратор',
  moderator: 'Модератор',
  editor: 'Редактор',
};

interface StaffCardProps {
  member: StaffMember;
}

/** FEAT-264: one staff member on the «Администрация» page */
const StaffCard = ({ member }: StaffCardProps) => {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const myId = useAppSelector((state) => state.user.id);
  const [sending, setSending] = useState(false);

  const roleLabel = member.role_display_name || ROLE_LABELS[member.role] || member.role;
  const isMe = myId === member.user_id;

  const handleMessage = async () => {
    if (sending) return;
    if (!myId) {
      toast.error('Войдите, чтобы написать сообщение');
      return;
    }
    setSending(true);
    try {
      await dispatch(
        createConversation({ type: 'direct', participant_ids: [member.user_id], title: null }),
      ).unwrap();
      navigate('/messages');
    } catch (err) {
      toast.error(typeof err === 'string' && err ? err : 'Не удалось открыть диалог');
    } finally {
      setSending(false);
    }
  };

  return (
    <motion.article
      variants={{ hidden: { opacity: 0, y: 10 }, visible: { opacity: 1, y: 0 } }}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      className="gold-outline relative flex h-full flex-col items-center rounded-card bg-site-bg p-5 text-center shadow-card"
    >
      <div className="gold-outline relative h-24 w-24 shrink-0 rounded-full shadow-[0_0_20px_rgba(240,217,92,0.16)] sm:h-28 sm:w-28">
        <div className="h-full w-full overflow-hidden rounded-full bg-black/50">
          {member.avatar ? (
            <img src={member.avatar} alt={member.username} className="h-full w-full object-cover" loading="lazy" />
          ) : (
            <div className="flex h-full w-full items-center justify-center text-white/25">
              <User size={40} strokeWidth={1} />
            </div>
          )}
        </div>
      </div>

      <h3 className="gold-text mt-4 max-w-full break-words text-xl font-medium leading-tight">
        {member.username}
      </h3>
      <span className="mt-2 max-w-full truncate rounded-full border border-gold/40 bg-black/30 px-3 py-0.5 text-[11px] font-medium uppercase tracking-[0.1em] text-gold-light">
        {roleLabel}
      </span>

      <div className="mt-4 w-full flex-1">
        <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-white/40">За что отвечает</p>
        {member.staff_duties ? (
          <p className="mt-1 break-words font-serif text-lg italic leading-snug text-white/85">
            {member.staff_duties}
          </p>
        ) : (
          <p className="mt-1 text-sm text-white/35">Пока не указано</p>
        )}
      </div>

      <div className="mt-5 flex w-full flex-col gap-2 sm:flex-row">
        <Link
          to={`/user-profile/${member.user_id}`}
          className="chip-outline flex min-h-[40px] flex-1 items-center justify-center gap-1.5 rounded-full px-4 py-2 text-xs font-medium"
        >
          <UserRound size={14} strokeWidth={1.6} />
          Профиль
        </Link>
        {!isMe && (
          <button
            type="button"
            onClick={handleMessage}
            disabled={sending}
            className="chip-outline flex min-h-[40px] flex-1 items-center justify-center gap-1.5 rounded-full px-4 py-2 text-xs font-medium disabled:opacity-50"
          >
            <MessageCircle size={14} strokeWidth={1.6} />
            {sending ? 'Открываем…' : 'Написать'}
          </button>
        )}
      </div>
    </motion.article>
  );
};

export default StaffCard;
