import {
  BrowserRouter,
  HashRouter,
  Navigate,
  Route,
  Routes,
  Outlet,
  useLocation,
} from "react-router-dom";
import React from "react";
import { Provider, useApp } from "./provider";
/** 调试用错误边界：捕获渲染错误并显示，代替空白页。 */
class DebugErrorBoundary extends React.Component<
  {
    children: React.ReactNode;
  },
  {
    error: Error | null;
  }
> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (this.state.error) {
      return (
        <div
          style={{
            padding: 20,
            background: "#ffe0e0",
            color: "#c00",
            fontSize: 13,
            lineHeight: 1.6,
          }}
        >
          <h2 style={{ margin: "0 0 10px" }}>⚠ 组件渲染出错</h2>
          <pre style={{ whiteSpace: "pre-wrap", margin: 0 }}>
            {String(this.state.error?.message)}
          </pre>
          <details style={{ marginTop: 10 }}>
            <summary>堆栈</summary>
            <pre style={{ whiteSpace: "pre-wrap", fontSize: 11 }}>
              {this.state.error?.stack}
            </pre>
          </details>
        </div>
      );
    }
    return this.props.children;
  }
}
import { Layout } from "../components/app-shell";
import { ConfirmationProvider } from "../components/confirmation";
import { Spaces, SpaceHome } from "../features/spaces/hub";
import { Notes } from "../features/notes/page";
import { Assistant } from "../features/assistant/page";
import { Negotiations, Negotiation } from "../features/negotiation/pages";
import {
  Welcome,
  PasswordReset,
  Settings,
  PrivacyPage,
  ProfilePage,
} from "../features/auth/pages";
import { Join } from "../features/spaces/invite";
import { Cards, CardComposer } from "../features/cards/page";
import { AgreementsPage } from "../features/cards/agreement-page";
import { PersonalHub } from "../features/memo/page";
import { MemoEditor } from "../features/memo/editor";
import { PlazaPage } from "../features/plaza/page";
import { DriftSeaPage } from "../features/plaza/drift-sea-page";
import { SpaceSettings } from "../features/spaces/settings";
import { AISettings } from "../features/auth/ai-settings";
import { FeedbackPage } from "../features/auth/feedback";
import { Guide } from "../features/auth/guide";
import { ReviewsPage, LifeCalendar } from "../features/reviews/pages";
import { Loading } from "../components/ui/loading";
import { CrayonSvgDefs } from "../components/brand/crayon-fx";
import {
  PersonalMemoryPage,
  PreferencesPage,
  PortraitPage,
  PreferenceOnboarding,
} from "../features/memory/pages";
import { MemoryDetailPage } from "../features/memory/detail-page";
import { SharedMemoryPage } from "../features/memory/shared-page";
import {
  SpaceMemoriesPage,
  LegacySharedMemoryRedirect,
} from "../features/memory/spaces-page";
function Guard() {
  const { loading } = useApp();
  useLocation();
  return loading ? (
    <Loading label="正在恢复登录" />
  ) : (
    <>
      <Outlet />
      <PreferenceOnboarding />
    </>
  );
}
// 单文件版本从 file:// 打开：没有服务器回退，改用 hash 路由。
const Router =
  typeof window !== "undefined" && window.location.protocol === "file:"
    ? HashRouter
    : BrowserRouter;
export function App() {
  return (
    <Router>
      <Provider>
        <ConfirmationProvider>
          <CrayonSvgDefs />
          <Routes>
            <Route element={<Layout />}>
              <Route path="/welcome" element={<Welcome />} />
              <Route path="/login" element={<Welcome />} />
              <Route path="/register" element={<Welcome />} />
              <Route path="/reset" element={<PasswordReset />} />
              <Route element={<Guard />}>
                <Route path="/join" element={<Join />} />
                <Route path="/spaces" element={<Spaces />} />
                <Route
                  path="/memo"
                  element={
                    <DebugErrorBoundary>
                      <PersonalHub />
                    </DebugErrorBoundary>
                  }
                />
                <Route path="/memo/new" element={<MemoEditor />} />
                <Route path="/memo/edit/:itemId" element={<MemoEditor />} />
                <Route path="/plaza" element={<PlazaPage />} />
                <Route path="/plaza/sea" element={<DriftSeaPage />} />
                <Route path="/spaces/:id" element={<SpaceHome />} />
                <Route path="/spaces/:id/manage" element={<SpaceSettings />} />
                <Route
                  path="/spaces/:id/invite"
                  element={<SpaceSettings invite />}
                />
                <Route path="/spaces/:id/notes" element={<Notes />} />
                <Route path="/spaces/:id/emotions" element={<Notes />} />
                <Route path="/spaces/:id/cards" element={<Cards />} />
                <Route
                  path="/spaces/:id/cards/new"
                  element={<CardComposer />}
                />
                <Route
                  path="/spaces/:id/cards/new/:kind"
                  element={<CardComposer />}
                />
                <Route
                  path="/spaces/:id/negotiations/new"
                  element={<Negotiations compose />}
                />
                <Route path="/spaces/:id/assistant" element={<Assistant />} />
                <Route
                  path="/spaces/:id/negotiations"
                  element={<Negotiations />}
                />
                <Route path="/negotiations/:id" element={<Negotiation />} />
                <Route path="/spaces/:id/tasks" element={<AgreementsPage />} />
                <Route path="/settings" element={<Settings />} />
                <Route path="/guide" element={<Guide />} />
                <Route
                  path="/settings/reviews/:scope"
                  element={<ReviewsPage />}
                />
                <Route path="/settings/calendar" element={<LifeCalendar />} />
                <Route path="/settings/ai" element={<AISettings />} />
                <Route path="/settings/feedback" element={<FeedbackPage />} />
                <Route path="/settings/privacy" element={<PrivacyPage />} />
                <Route path="/settings/profile" element={<ProfilePage />} />
                <Route
                  path="/settings/memory"
                  element={<PersonalMemoryPage />}
                />
                <Route
                  path="/settings/memory/spaces"
                  element={<SpaceMemoriesPage />}
                />
                <Route
                  path="/settings/memory/spaces/:id"
                  element={<SharedMemoryPage />}
                />
                <Route
                  path="/spaces/:id/memory"
                  element={<LegacySharedMemoryRedirect />}
                />
                <Route
                  path="/settings/memory/preferences"
                  element={<PreferencesPage />}
                />
                <Route
                  path="/settings/memory/portrait"
                  element={<PortraitPage />}
                />
                <Route
                  path="/settings/memory/portrait/:memoryId"
                  element={<MemoryDetailPage />}
                />
                <Route
                  path="/settings/memory/spaces/:id/:memoryId"
                  element={<MemoryDetailPage shared />}
                />
              </Route>
              <Route path="/" element={<Navigate to="/spaces" replace />} />
              <Route
                path="*"
                element={
                  <div className="empty">
                    找不到这个页面。<a href="/spaces">回到空间</a>
                  </div>
                }
              />
            </Route>
          </Routes>
        </ConfirmationProvider>
      </Provider>
    </Router>
  );
}
