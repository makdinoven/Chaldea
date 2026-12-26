import { useEffect, useState } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import { motion } from 'motion/react';
import { UserX } from 'lucide-react';
import toast from 'react-hot-toast';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import {
  loadProfileData,
  selectProfileLoading,
  selectProfileError,
} from '../../redux/slices/profileSlice';
import ProfileTabs, { TABS } from './ProfileTabs';
import CharacterTab from './CharacterTab/CharacterTab';
import SkillsTab from './SkillsTab/SkillsTab';
import PartyTab from './PartyTab/PartyTab';
import QuestsTab from './QuestsTab/QuestsTab';
import BattlesTab from './BattlesTab/BattlesTab';
import LogsTab from './LogsTab/LogsTab';
import PostHistoryTab from './PostHistoryTab/PostHistoryTab';
import TitlesTab from './TitlesTab/TitlesTab';
import CraftsTab from './CraftsTab/CraftsTab';
import ReputationTab from './ReputationTab/ReputationTab';
import FactionsTab from './FactionsTab/FactionsTab';
import ErrorBoundary from '../ui/ErrorBoundary';
import EmptyState from './shared/EmptyState';
import LoadingState from './shared/LoadingState';
import useActivityLock from '../../hooks/useActivityLock';

const ProfilePage = () => {
  // The page tucks itself up under the header; the dungeon / knocked-out strip above it
  // (Layout) takes that room, so then it stays put instead of sliding under the strip.
  const lockStrip = useActivityLock().locked;
  const dispatch = useAppDispatch();
  const character = useAppSelector((state) => state.user.character);
  const loading = useAppSelector(selectProfileLoading);
  const error = useAppSelector(selectProfileError);
  // FEAT-219: `?tab=quests` (bell links of quest notifications) opens that tab
  const [searchParams] = useSearchParams();
  // The «Перки» tab now lives inside «Навыки» (FEAT-269); old links land there.
  const rawTab = searchParams.get('tab');
  // «Сбор» and «Крафт» are one tab, «Ремесло», since 2026-12-26.
  const tabParam = rawTab === 'perks' ? 'skills' : rawTab === 'gathering' ? 'craft' : rawTab;
  const [activeTab, setActiveTab] = useState(() =>
    tabParam && TABS.some((t) => t.key === tabParam) ? tabParam : 'character',
  );

  // Every visit by link re-opens its tab, even if the same link was followed
  // before: the header avatar's `?tab=character` must bring back the inventory.
  const { key: visitKey } = useLocation();
  useEffect(() => {
    if (tabParam && TABS.some((t) => t.key === tabParam)) setActiveTab(tabParam);
  }, [tabParam, visitKey]);

  const characterId = character?.id ?? null;

  useEffect(() => {
    if (characterId) {
      dispatch(loadProfileData(characterId));
    }
  }, [dispatch, characterId]);

  useEffect(() => {
    if (error) {
      toast.error(error);
    }
  }, [error]);

  if (!characterId) {
    return (
      <EmptyState
        icon={<UserX size={32} strokeWidth={1.5} className="text-white/20" />}
        message="Персонаж не найден. Создайте персонажа, чтобы просматривать профиль."
        className="py-32 px-4"
      />
    );
  }

  if (loading) {
    return (
      <LoadingState className="py-32" />
    );
  }

  const renderTabContent = () => {
    switch (activeTab) {
      case 'character':
        return <CharacterTab characterId={characterId} />;
      case 'skills':
        return <SkillsTab characterId={characterId} />;
      case 'party':
        return <PartyTab characterId={characterId} />;
      case 'quests':
        return <QuestsTab characterId={characterId} />;
      case 'battles':
        return <BattlesTab characterId={characterId} />;
      case 'logs':
        return <LogsTab characterId={characterId} />;
      case 'posts':
        return <PostHistoryTab characterId={characterId} />;
      case 'reputation':
        return (
          <ErrorBoundary>
            <ReputationTab characterId={characterId} />
          </ErrorBoundary>
        );
      case 'factions':
        return (
          <ErrorBoundary>
            <FactionsTab characterId={characterId} />
          </ErrorBoundary>
        );
      case 'titles':
        return <TitlesTab characterId={characterId} />;
      case 'craft':
        return <CraftsTab characterId={characterId} initialView={rawTab === 'gathering' ? 'gathering' : 'craft'} />;
      default:
        return null;
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      className={lockStrip ? '' : '-mt-12'}
    >
      <ProfileTabs activeTab={activeTab} onTabChange={setActiveTab} />
      {renderTabContent()}
    </motion.div>
  );
};

export default ProfilePage;
