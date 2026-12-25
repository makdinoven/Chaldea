import { useEffect } from "react";
import { BrowserRouter as Router, Navigate, Route, Routes } from "react-router-dom";
import { Toaster } from "react-hot-toast";
import { useAppDispatch } from "../../redux/store";
import { getMe, setAuthInitialized } from "../../redux/slices/userSlice";
import { fetchFrames, fetchBackgrounds } from "../../redux/slices/cosmeticsSlice";
import { fetchCurrencyForms } from "../../redux/slices/economySlice";

import StartPage from "../StartPage/StartPage";
import HomePage from "../HomePage/HomePage";
import FeedPage from "../pages/FeedPage/FeedPage";
import CreateCharacterPage from "../CreateCharacterPage/CreateCharacterPage";
import RequestsPage from "../Admin/RequestsPage/RequestsPage";
import Layout from "./Layout/Layout";
import WorldMapPage from "../WorldMapPage/WorldMapPage";
import WorldPage from "../WorldPage/WorldPage";
import AdminLocationsPage from "../AdminLocationsPage/AdminLocationsPage";
import FloatingStructuresPage from "../AdminLocationsPage/FloatingStructuresPage";
import AdminSkillsPage from "../AdminSkillsPage/AdminSkillsPage";
import LocationPage from "../pages/LocationPage/LocationPage";
import ItemsAdminPage from "../ItemsAdminPage/ItemsAdminPage";
import AdminPage from "../Admin/AdminPage";
import StarterKitsPage from "../Admin/StarterKitsPage/StarterKitsPage";
import EquipmentRulesAdminPage from "../Admin/EquipmentRulesAdminPage/EquipmentRulesAdminPage";
import BattlePage from "../pages/BattlePage/BattlePage";
import ProfilePage from "../ProfilePage/ProfilePage";
import AdminCharactersPage from "../Admin/CharactersPage/AdminCharactersPage";
import AdminCharacterDetailPage from "../Admin/CharactersPage/AdminCharacterDetailPage";
import GuidePage from "../GuidePage/GuidePage";
import GuideSectionPage from "../GuidePage/GuideSectionPage";
import GuideRulePage from "../GuidePage/GuideRulePage";
import RulesAdminPage from "../Admin/RulesAdminPage/RulesAdminPage";
import RbacAdminPage from "../Admin/RbacAdminPage/RbacAdminPage";
import AdministrationPage from "../AdministrationPage/AdministrationPage";
import AdminRacesPage from "../Admin/AdminRaces/AdminRacesPage";
import AdminOriginsPage from "../Admin/AdminOrigins/AdminOriginsPage";
import UserProfilePage from "../UserProfilePage/UserProfilePage";
import AllUsersPage from "../pages/AllUsersPage/AllUsersPage";
import OnlineUsersPage from "../pages/OnlineUsersPage/OnlineUsersPage";
import ProtectedRoute from "../CommonComponents/ProtectedRoute/ProtectedRoute";
import ChatHistoryPage from "../Chat/ChatHistoryPage";
import GameTimeAdminPage from "../Admin/GameTimeAdminPage";
import EconomyPage from "../Admin/EconomyPage/EconomyPage";
import ReputationPage from "../Admin/ReputationPage/ReputationPage";
import FactionsAdminPage from "../Admin/FactionsPage/FactionsAdminPage";
import FactionsPage from "../pages/FactionsPage/FactionsPage";
import AdminClassTreePage from "../AdminClassTreeEditor/AdminClassTreePage";
import AdminModerationPage from "../AdminModerationPage/AdminModerationPage";
import AdminNpcsPage from "../AdminNpcsPage/AdminNpcsPage";
import NpcAiAdminPage from "../Admin/NpcAiAdminPage/NpcAiAdminPage";
import ConsultantAdminPage from "../Admin/ConsultantAdminPage/ConsultantAdminPage";
import ConsultantPage from "../ConsultantPage/ConsultantPage";
import NpcKnowledgePage from "../Admin/NpcKnowledgePage/NpcKnowledgePage";
import AdminPersonalQuestsPage from "../Admin/PersonalQuestsPage/AdminPersonalQuestsPage";
import AdminWorldPage from "../Admin/WorldPage/AdminWorldPage";
import AdminRegionQuestsPage from "../Admin/RegionQuestsPage/AdminRegionQuestsPage";
import { WORLD_PAGE_MIN_ROLE, WORLD_PAGE_PERMISSIONS } from "../../api/world";
import AdminMobTemplates from "../Admin/MobsPage/AdminMobTemplates";
import AdminLevelsPage from "../Admin/LevelsPage/AdminLevelsPage";
import AdminActiveMobs from "../Admin/MobsPage/AdminActiveMobs";
import AdminMobPacks from "../Admin/MobPacksPage/AdminMobPacks";
import AdminBattlesPage from "../Admin/BattlesPage/AdminBattlesPage";
import AdminBattlePassPage from "../Admin/AdminBattlePass/AdminBattlePassPage";
import AdminCosmeticsPage from "../Admin/AdminCosmetics/AdminCosmeticsPage";
import SkillTreePage from "../SkillTreeView/SkillTreePage";
import CharactersHubPage from "../pages/CharactersPage/CharactersHubPage";
import CharactersListPage from "../pages/CharactersPage/CharactersListPage";
import SelectCharacterPage from "../pages/SelectCharacterPage/SelectCharacterPage";
import MyRequestsPage from "../pages/MyRequestsPage/MyRequestsPage";
import SettingsPage from "../SettingsPage/SettingsPage";
import ClientPrefsEffects from "./ClientPrefsEffects";
import SiteThemeEffects from "./SiteThemeEffects";
import AdminSiteThemesPage from "../Admin/AdminSiteThemes/AdminSiteThemesPage";
import ScrollToTop from "./ScrollToTop";
import BestiaryPage from "../Bestiary/BestiaryPage";
import ArchivePage from "../pages/ArchivePage/ArchivePage";
import ArchiveArticlePage from "../pages/ArchivePage/ArchiveArticlePage";
import EpisodesPage from "../pages/EpisodesPage/EpisodesPage";
import EpisodePage from "../pages/EpisodesPage/EpisodePage";
import EpisodeLocationPage from "../pages/EpisodesPage/EpisodeLocationPage";
import MyHousesPage from "../pages/HousesPage/MyHousesPage";
import HousePage from "../pages/HousesPage/HousePage";
import HouseMarketPage from "../pages/HousesPage/HouseMarketPage";
import HousesAdminPage from "../Admin/HousesAdminPage/HousesAdminPage";
import ShipsPage from "../Admin/ShipsPage/ShipsPage";
import ArchiveAdminPage from "../Admin/ArchiveAdminPage/ArchiveAdminPage";
import AdminPerksPage from "../Admin/PerksPage/AdminPerksPage";
import AdminTitlesPage from "../Admin/TitlesPage/AdminTitlesPage";
import ProfessionsAdminPage from "../Admin/ProfessionsAdminPage/ProfessionsAdminPage";
import RecipesAdminPage from "../Admin/RecipesAdminPage/RecipesAdminPage";
import AdminPathEditorPage from "../AdminPathEditor/AdminPathEditorPage";
import MessengerPage from "../Messenger/MessengerPage";
import PostHistoryPage from "../pages/PostHistoryPage/PostHistoryPage";
import AuctionPage from "../Auction/AuctionPage";
import ShopPage from "../ShopPage/ShopPage";
import TicketListPage from "../Tickets/TicketListPage";
import TicketDetailPage from "../Tickets/TicketDetailPage";
import AdminTicketsPage from "../Tickets/AdminTicketsPage";
import AdminTicketDetailPage from "../Tickets/AdminTicketDetailPage";
import EventsPage from "../Events/EventsPage";
import BattlePassPage from "../Events/BattlePass/BattlePassPage";
import TarotPage from "../Events/Activities/TarotPage";
import CalendarPage from "../Events/Activities/CalendarPage";
import AdminActivitiesPage from "../Admin/AdminActivities/AdminActivitiesPage";
import AdminDungeonList from "../Admin/DungeonsPage/AdminDungeonList";
import AdminDungeonForm from "../Admin/DungeonsPage/AdminDungeonForm";
import AdminDungeonDetail from "../Admin/DungeonsPage/AdminDungeonDetail";

import AdminDungeonSessions from "../Admin/DungeonsPage/AdminDungeonSessions";
import DungeonBoardSketchPage from "../DungeonBoard3D/DungeonBoardSketchPage";
import AdminMinigamesPage from "../Admin/DungeonsPage/AdminMinigamesPage";
import DungeonSessionPage from "../DungeonPage/DungeonSessionPage";

const App = () => {
  const dispatch = useAppDispatch();

  useEffect(() => {
    const token = localStorage.getItem('accessToken');
    if (token) {
      dispatch(getMe());
    } else {
      dispatch(setAuthInitialized());
    }

    // Load cosmetics catalogs so AvatarWithFrame / MessageBackground can
    // resolve frame/background slugs everywhere in the app.
    dispatch(fetchFrames());
    dispatch(fetchBackgrounds());
    // Currency word forms (FEAT-181); defaults are shown until they arrive.
    dispatch(fetchCurrencyForms());
  }, [dispatch]);

  return (
    <ClientPrefsEffects>
      <SiteThemeEffects />
      <Toaster
        position="top-right"
        toastOptions={{
          style: {
            background: '#1a1a2e',
            color: '#fff',
            border: '1px solid rgba(255,255,255,0.1)',
          },
        }}
      />
      <Router>
        <ScrollToTop />
        <Routes>
          <Route path="/" element={<StartPage />} />
          {/* Standalone full-screen world map — deliberately outside <Layout>.
              Admin-only; the graph endpoint enforces the same rule server-side. */}
          <Route
            path="/map"
            element={(
              <ProtectedRoute requiredRole="admin">
                <WorldMapPage />
              </ProtectedRoute>
            )}
          />
          <Route path="/*" element={<Layout />}>
            <Route path="home" element={<HomePage />} />
            <Route path="feed" element={<FeedPage />} />
            <Route path="characters" element={<CharactersHubPage />} />
            <Route path="characters/list" element={<CharactersListPage />} />
            <Route path="createCharacter" element={<CreateCharacterPage />} />
            <Route path="selectCharacter" element={<SelectCharacterPage />} />
            <Route path="my-requests" element={
              <ProtectedRoute>
                <MyRequestsPage />
              </ProtectedRoute>
            } />
            <Route path="settings" element={
              <ProtectedRoute>
                <SettingsPage />
              </ProtectedRoute>
            } />
            <Route path="requestsPage" element={
              <ProtectedRoute requiredPermission="characters:approve">
                <RequestsPage />
              </ProtectedRoute>
            } />
            <Route path="world" element={<WorldPage />} />
            <Route path="world/area/:areaId" element={<WorldPage />} />
            <Route path="world/country/:countryId" element={<WorldPage />} />
            <Route path="world/region/:regionId" element={<WorldPage />} />
            <Route path="location/:locationId" element={<LocationPage />} />
            <Route path="skill-tree" element={<SkillTreePage />} />
            <Route path="bestiary" element={<BestiaryPage />} />
            <Route path="archive" element={<ArchivePage />} />
            <Route path="archive/:slug" element={<ArchiveArticlePage />} />
            <Route path="episodes" element={<EpisodesPage />} />
            <Route path="episodes/:episodeId" element={<EpisodePage />} />
            <Route path="episodes/:episodeId/location/:locationId" element={<EpisodeLocationPage />} />
            <Route path="houses" element={<ProtectedRoute><MyHousesPage /></ProtectedRoute>} />
            <Route path="houses/market" element={<HouseMarketPage />} />
            <Route path="houses/:houseId" element={<HousePage />} />
            <Route path="houses/:houseId/room/:roomId" element={<HousePage />} />
            <Route path="houses/:houseId/manage" element={<HousePage manage />} />
            <Route path="admin" element={
              <ProtectedRoute requiredRole="editor">
                <AdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/locations" element={
              <ProtectedRoute requiredPermission="locations:read">
                <AdminLocationsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/houses" element={
              <ProtectedRoute requiredPermission="locations:read">
                <HousesAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/ships" element={
              <ProtectedRoute requiredPermission="locations:read">
                <ShipsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/economy" element={
              <ProtectedRoute requiredPermission="economy:read">
                <EconomyPage />
              </ProtectedRoute>
            } />
            <Route path="factions" element={<ProtectedRoute><FactionsPage /></ProtectedRoute>} />
            <Route path="admin/factions" element={
              <ProtectedRoute requiredPermission="factions:read">
                <FactionsAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/reputation" element={
              <ProtectedRoute requiredPermission="reputation:read">
                <ReputationPage />
              </ProtectedRoute>
            } />
            <Route path="admin/floating-structures" element={
              <ProtectedRoute requiredPermission="locations:read">
                <FloatingStructuresPage />
              </ProtectedRoute>
            } />
            <Route path="home/admin/skills" element={
              <ProtectedRoute requiredPermission="skills:read">
                <AdminSkillsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/class-trees" element={
              <ProtectedRoute requiredPermission="skill_trees:read">
                <AdminClassTreePage />
              </ProtectedRoute>
            } />
            <Route path="admin/items" element={
              <ProtectedRoute requiredPermission="items:read">
                <ItemsAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/equipment-rules" element={
              <ProtectedRoute requiredPermission="items:read">
                <EquipmentRulesAdminPage />
              </ProtectedRoute>
            } />
            {/* Old bookmark: craft items are now a category of the items page */}
            <Route path="admin/craft-items" element={<Navigate to="/admin/items?category=craft" replace />} />
            <Route path="admin/starter-kits" element={
              <ProtectedRoute requiredPermission="characters:update">
                <StarterKitsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/characters" element={
              <ProtectedRoute requiredPermission="characters:read">
                <AdminCharactersPage />
              </ProtectedRoute>
            } />
            <Route path="admin/characters/:characterId" element={
              <ProtectedRoute requiredPermission="characters:read">
                <AdminCharacterDetailPage />
              </ProtectedRoute>
            } />
            <Route path="guide" element={<GuidePage />} />
            <Route path="guide/:section" element={<GuideSectionPage />} />
            <Route path="guide/:section/:id" element={<GuideRulePage />} />
            {/* Старый адрес остаётся рабочим ради закладок */}
            <Route path="rules" element={<Navigate to="/guide" replace />} />
            <Route path="admin/rules" element={
              <ProtectedRoute requiredPermission="rules:read">
                <RulesAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/users-roles" element={
              <ProtectedRoute requiredPermission="users:manage">
                <RbacAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/races" element={
              <ProtectedRoute requiredPermission="races:create">
                <AdminRacesPage />
              </ProtectedRoute>
            } />
            <Route path="admin/origins" element={
              <ProtectedRoute requiredPermission="origins:read">
                <AdminOriginsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/game-time" element={
              <ProtectedRoute requiredPermission="gametime:read">
                <GameTimeAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/moderation" element={
              <ProtectedRoute requiredPermission="moderation:read">
                <AdminModerationPage />
              </ProtectedRoute>
            } />
            <Route path="admin/npcs" element={
              <ProtectedRoute requiredPermission="npcs:read">
                <AdminNpcsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/npc-ai" element={
              <ProtectedRoute requiredPermission="npcs:read">
                <NpcAiAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/consultant" element={
              <ProtectedRoute requiredPermission="npcs:read">
                <ConsultantAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/npc-knowledge" element={
              <ProtectedRoute requiredPermission="npc_knowledge:read">
                <NpcKnowledgePage />
              </ProtectedRoute>
            } />
            <Route path="admin/personal-quests" element={
              <ProtectedRoute requiredPermission="quests:assign">
                <AdminPersonalQuestsPage />
              </ProtectedRoute>
            } />
            {/* FEAT-227: world quests, unique mobs, chronicle */}
            <Route path="admin/world" element={
              <ProtectedRoute requiredRole={WORLD_PAGE_MIN_ROLE} requiredPermissions={WORLD_PAGE_PERMISSIONS}>
                <AdminWorldPage />
              </ProtectedRoute>
            } />
            {/* FEAT-231: region quest map, «Требует внимания» */}
            <Route path="admin/region-quests" element={
              <ProtectedRoute requiredPermission="quests:monitor">
                <AdminRegionQuestsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/levels" element={
              <ProtectedRoute requiredPermission="characters:update">
                <AdminLevelsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/mobs" element={
              <ProtectedRoute requiredPermission="mobs:manage">
                <AdminMobTemplates />
              </ProtectedRoute>
            } />
            <Route path="admin/active-mobs" element={
              <ProtectedRoute requiredPermission="mobs:manage">
                <AdminActiveMobs />
              </ProtectedRoute>
            } />
            <Route path="admin/mob-packs" element={
              <ProtectedRoute requiredPermission="mobs:manage">
                <AdminMobPacks />
              </ProtectedRoute>
            } />
            <Route path="admin/battles" element={
              <ProtectedRoute requiredPermission="battles:manage">
                <AdminBattlesPage />
              </ProtectedRoute>
            } />
            <Route path="admin/archive" element={
              <ProtectedRoute requiredPermission="archive:read">
                <ArchiveAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/perks" element={
              <ProtectedRoute requiredPermission="perks:read">
                <AdminPerksPage />
              </ProtectedRoute>
            } />
            <Route path="admin/titles" element={
              <ProtectedRoute requiredPermission="titles:read">
                <AdminTitlesPage />
              </ProtectedRoute>
            } />
            <Route path="admin/professions" element={
              <ProtectedRoute requiredPermission="professions:read">
                <ProfessionsAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/recipes" element={
              <ProtectedRoute requiredPermission="professions:read">
                <RecipesAdminPage />
              </ProtectedRoute>
            } />
            <Route path="admin/path-editor/:regionId" element={
              <ProtectedRoute requiredPermission="locations:update">
                <AdminPathEditorPage />
              </ProtectedRoute>
            } />
            <Route path="admin/battle-pass" element={
              <ProtectedRoute requiredPermission="battlepass:read">
                <AdminBattlePassPage />
              </ProtectedRoute>
            } />
            <Route path="admin/cosmetics" element={
              <ProtectedRoute requiredPermission="cosmetics:read">
                <AdminCosmeticsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/dungeons" element={
              <ProtectedRoute requiredPermission="dungeons:view">
                <AdminDungeonList />
              </ProtectedRoute>
            } />
            <Route path="admin/dungeons/create" element={
              <ProtectedRoute requiredPermission="dungeons:create">
                <AdminDungeonForm />
              </ProtectedRoute>
            } />
            <Route path="admin/dungeons/:id/edit" element={
              <ProtectedRoute requiredPermission="dungeons:edit">
                <AdminDungeonForm />
              </ProtectedRoute>
            } />
            <Route path="admin/dungeons/:id" element={
              <ProtectedRoute requiredPermission="dungeons:view">
                <AdminDungeonDetail />
              </ProtectedRoute>
            } />

            <Route path="admin/dungeons/minigames" element={
              <ProtectedRoute requiredPermission="dungeons:view">
                <AdminMinigamesPage />
              </ProtectedRoute>
            } />
            <Route path="admin/dungeons/board-sketch" element={
              <ProtectedRoute requiredPermission="dungeons:view">
                <DungeonBoardSketchPage />
              </ProtectedRoute>
            } />
            <Route path="admin/dungeons/sessions" element={
              <ProtectedRoute requiredPermission="dungeons:view">
                <AdminDungeonSessions />
              </ProtectedRoute>
            } />
            <Route path="dungeon-session/:sessionId" element={<DungeonSessionPage />} />
            <Route path="post-history/:characterId" element={<PostHistoryPage />} />
            <Route path="events" element={<EventsPage />} />
            <Route path="events/battle-pass" element={<BattlePassPage />} />
            {/* FEAT-265: «Карты Таро» (replaced the daily roulette) + login calendar */}
            <Route path="events/tarot" element={<TarotPage />} />
            <Route path="events/roulette" element={<Navigate to="/events/tarot" replace />} />
            <Route path="events/calendar" element={<CalendarPage />} />
            <Route path="admin/activities" element={
              <ProtectedRoute requiredPermission="activities:read">
                <AdminActivitiesPage />
              </ProtectedRoute>
            } />
            {/* FEAT-263: seasonal site themes — Admin only (themes:manage is granted to no role) */}
            <Route path="admin/site-themes" element={
              <ProtectedRoute requiredPermission="themes:manage">
                <AdminSiteThemesPage />
              </ProtectedRoute>
            } />
            {/* FEAT-262: the hub is called «Активности» to players; /events stays the canonical URL */}
            <Route path="activities" element={<Navigate to="/events" replace />} />
            <Route path="auction" element={<AuctionPage />} />
            <Route path="shop" element={<ShopPage />} />
            <Route path="support" element={<TicketListPage />} />
            <Route path="support/:ticketId" element={<TicketDetailPage />} />
            <Route path="admin/tickets" element={
              <ProtectedRoute requiredPermission="tickets:read">
                <AdminTicketsPage />
              </ProtectedRoute>
            } />
            <Route path="admin/tickets/:ticketId" element={
              <ProtectedRoute requiredPermission="tickets:read">
                <AdminTicketDetailPage />
              </ProtectedRoute>
            } />
            <Route path="messages" element={<MessengerPage />} />
            {/* FEAT-171: chat history is authenticated-only (401 for guests) */}
            <Route path="chat/history" element={
              <ProtectedRoute>
                <ChatHistoryPage />
              </ProtectedRoute>
            } />
            <Route path="administration" element={<AdministrationPage />} />
            <Route path="consultant" element={<ConsultantPage />} />
            <Route path="players" element={<AllUsersPage />} />
            <Route path="players/online" element={<OnlineUsersPage />} />
            <Route path="profile" element={<ProfilePage />} />
            <Route path="user-profile" element={<UserProfilePage />} />
            <Route path="user-profile/:userId" element={<UserProfilePage />} />
            <Route
              path="location/:locationId/battle/:battleId"
              element={<BattlePage />}
            />
            <Route
              path="location/:locationId/battle/:battleId/spectate"
              element={<BattlePage />}
            />
            <Route
              path="location/:locationId/battle3d/:battleId"
              element={<BattlePage />}
            />
            <Route
              path="location/:locationId/battle3d/:battleId/spectate"
              element={<BattlePage />}
            />
          </Route>
        </Routes>
      </Router>
    </ClientPrefsEffects>
  );
};

export default App;
