import { lazy, Suspense } from "react";
import { FlaskConical } from "lucide-react";
import { FleetProvider } from "./context/FleetContext";
import { ToastProvider } from "./context/ToastContext";
import { ConsoleShell } from "./components/ConsoleShell";
import { EmptyState, LoadingState } from "./components/ui";
import { FleetPage } from "./features/fleet/FleetPage";
import { InfrastructurePage } from "./features/infrastructure/InfrastructurePage";
import { SessionPage } from "./features/session/SessionPage";
import { useRoute } from "./lib/router";

const ResearchPage = lazy(() => import("./features/research/ResearchPage"));
const IdeaScoutPage = lazy(() => import("./features/idea-scout/IdeaScoutPage"));
const VideoNotesPage = lazy(() => import("./features/video-notes/VideoNotesPage"));
const VideoNotesSettingsPage = lazy(() => import("./features/video-notes/VideoNotesSettingsPage"));

export default function App() {
  const [route, navigate] = useRoute();

  if (route.name === "research") {
    return (
      <ToastProvider>
        <Suspense fallback={<div className="module-loading"><LoadingState label="正在进入科研工作台" /></div>}>
          <ResearchPage projectId={route.projectId} navigate={navigate} />
        </Suspense>
      </ToastProvider>
    );
  }

  if (route.name === "idea-scout") {
    return (
      <ToastProvider>
        <Suspense fallback={<div className="module-loading"><LoadingState label="正在打开论文雷达" /></div>}>
          <IdeaScoutPage libraryId={route.libraryId} navigate={navigate} />
        </Suspense>
      </ToastProvider>
    );
  }

  if (route.name === "video-notes") {
    return (
      <ToastProvider>
        <Suspense fallback={<div className="module-loading"><LoadingState label="正在打开视频笔记" /></div>}>
          <VideoNotesPage navigate={navigate} />
        </Suspense>
      </ToastProvider>
    );
  }

  if (route.name === "video-notes-settings") {
    return (
      <ToastProvider>
        <Suspense fallback={<div className="module-loading"><LoadingState label="正在打开视频笔记设置" /></div>}>
          <VideoNotesSettingsPage navigate={navigate} />
        </Suspense>
      </ToastProvider>
    );
  }

  return (
    <ToastProvider>
      <FleetProvider>
        <ConsoleShell route={route} navigate={navigate}>
          {route.name === "console" ? <FleetPage navigate={navigate} /> : null}
          {route.name === "infrastructure" ? <InfrastructurePage /> : null}
          {route.name === "session" ? <SessionPage sessionKey={route.key} navigate={navigate} /> : null}
          {route.name === "not-found" ? <EmptyState icon={<FlaskConical size={26} />} title="没有这个工作区" detail="返回控制台继续查看会话。" /> : null}
        </ConsoleShell>
      </FleetProvider>
    </ToastProvider>
  );
}
