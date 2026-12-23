import Sidebar from "./components/Sidebar";
import ChatView from "./components/Chat";
import ThreeDGenerator from "./components/ThreeD";
import { ImageStudio, VideoStudio } from "./components/Studios";
import { ModelsPage, SettingsPage } from "./components/Admin";
import FolderPage from "./components/FolderPage";
import TaskManager from "./components/TaskManager";
import CodePage from "./components/CodePage";
import AgentPage from "./components/AgentPage";
import CadStudio from "./components/CadStudio";
import Mesh2MotionStudio from "./components/Mesh2MotionStudio";
import RgbMocapStudio from "./components/RgbMocapStudio";
import Integrations from "./components/Integrations";
import NocaPage from "./components/NocaPage";
import RefStudio from "./components/RefStudio";
import RightPanel from "./components/RightPanel";
import JobBar from "./components/JobBar";
import { useApp, type Page } from "./store";

// Pages that run long jobs stay mounted (just hidden) when you navigate away, so progress,
// previews and unsent text are still there when you come back.
const Keep = ({ page, on, children }: { page: Page; on: Page; children: React.ReactNode }) => (
  <div className={page === on ? "page-in flex min-w-0 flex-1" : "hidden"}>{children}</div>
);

export default function App() {
  const { page } = useApp();
  return (
    <div className="flex h-full w-full overflow-hidden bg-bg">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
      <JobBar />
      <main className="flex min-h-0 min-w-0 flex-1">
        <Keep page={page} on="chat"><ChatView /></Keep>
        <Keep page={page} on="agents"><AgentPage /></Keep>
        <Keep page={page} on="cad"><CadStudio /></Keep>
        <Keep page={page} on="m2m"><Mesh2MotionStudio /></Keep>
        <Keep page={page} on="mocap"><RgbMocapStudio /></Keep>
        <Keep page={page} on="code"><CodePage /></Keep>
        <Keep page={page} on="image"><ImageStudio /></Keep>
        <Keep page={page} on="video"><VideoStudio /></Keep>
        <Keep page={page} on="3d"><ThreeDGenerator /></Keep>
        <Keep page={page} on="refstudio"><RefStudio /></Keep>
        {page === "models" && <ModelsPage />}
        {page === "settings" && <SettingsPage />}
        {page === "folder" && <FolderPage />}
        {page === "tasks" && <TaskManager />}
        {page === "integrations" && <Integrations />}
        {page === "noca" && <NocaPage />}
      </main>
      </div>
      <RightPanel />
    </div>
  );
}