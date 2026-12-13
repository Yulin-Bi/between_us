import {
  BrowserRouter,
  Navigate,
  Route,
  Routes,
  Outlet,
  useLocation,
} from "react-router-dom";
import React, { Suspense, lazy } from "react";
import { Provider, useApp } from "./provider";
/** 调试用错误边界：捕获渲染/分包加载错误并显示刷新按钮，代替空白页。 */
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
            background:
              "color-mix(in srgb, var(--danger) 12%, var(--surface))",
            color: "var(--danger)",
            fontSize: 13,
            lineHeight: 1.6,
          }}
        >
          <h2 style={{ margin: "0 0 10px" }}>页面加载遇到一点小问题</h2>
          <p style={{ margin: "0 0 12px" }}>
            可能是网络波动或刚发布了新版本，点下面刷新即可恢复。
          </p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            style={{
              padding: "8px 16px",
              borderRadius: 999,
              border: "1px solid currentColor",
              background: "transparent",
              color: "inherit",
              cursor: "pointer",
              marginBottom: 12,
            }}
          >
            重新加载
          </button>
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
import { Loading } from "../components/ui/loading";
import { CrayonSvgDefs } from "../components/brand/crayon-fx";
import { PreferenceOnboarding } from "../features/memory/preference-onboarding";

const Welcome = lazy(() =>
  import("../features/auth/public-auth").then((m) => ({ default: m.Welcome })),
);
const Spaces = lazy(() =>
  import("../features/spaces/hub").then((m) => ({ default: m.Spaces })),
);
const PersonalHub = lazy(() =>
  import("../features/memo/page").then((m) => ({ default: m.PersonalHub })),
);
const PlazaPage = lazy(() =>
  import("../features/plaza/page").then((m) => ({ default: m.PlazaPage })),
);
const DriftSeaPage = lazy(() =>
  import("../features/plaza/drift-sea-page").then((m) => ({
    default: m.DriftSeaPage,
  })),
);
const Settings = lazy(() =>
  import("../features/auth/pages").then((m) => ({ default: m.Settings })),
);
const SpaceHome = lazy(() =>
  import("../features/spaces/hub").then((m) => ({ default: m.SpaceHome })),
);
const Notes = lazy(() =>
  import("../features/notes/page").then((m) => ({ default: m.Notes })),
);
const PasswordReset = lazy(() =>
  import("../features/auth/public-auth").then((m) => ({ default: m.PasswordReset })),
);
const PrivacyPage = lazy(() =>
  import("../features/auth/pages").then((m) => ({ default: m.PrivacyPage })),
);
const ProfilePage = lazy(() =>
  import("../features/auth/pages").then((m) => ({ default: m.ProfilePage })),
);
const Negotiations = lazy(() =>
  import("../features/negotiation/pages").then((m) => ({
    default: m.Negotiations,
  })),
);
const Negotiation = lazy(() =>
  import("../features/negotiation/pages").then((m) => ({
    default: m.Negotiation,
  })),
);
const Assistant = lazy(() =>
  import("../features/assistant/page").then((m) => ({ default: m.Assistant })),
);
const Join = lazy(() =>
  import("../features/spaces/invite").then((m) => ({ default: m.Join })),
);
const Cards = lazy(() =>
  import("../features/cards/page").then((m) => ({ default: m.Cards })),
);
const CardComposer = lazy(() =>
  import("../features/cards/page").then((m) => ({ default: m.CardComposer })),
);
const AgreementsPage = lazy(() =>
  import("../features/cards/agreement-page").then((m) => ({
    default: m.AgreementsPage,
  })),
);
const MemoEditor = lazy(() =>
  import("../features/memo/editor").then((m) => ({ default: m.MemoEditor })),
);
const SpaceSettings = lazy(() =>
  import("../features/spaces/settings").then((m) => ({
    default: m.SpaceSettings,
  })),
);
const AISettings = lazy(() =>
  import("../features/auth/ai-settings").then((m) => ({
    default: m.AISettings,
  })),
);
const FeedbackPage = lazy(() =>
  import("../features/auth/feedback").then((m) => ({
    default: m.FeedbackPage,
  })),
);
const Guide = lazy(() =>
  import("../features/auth/guide").then((m) => ({ default: m.Guide })),
);
const ReviewsPage = lazy(() =>
  import("../features/reviews/pages").then((m) => ({ default: m.ReviewsPage })),
);
const LifeCalendar = lazy(() =>
  import("../features/reviews/pages").then((m) => ({
    default: m.LifeCalendar,
  })),
);
const PersonalMemoryPage = lazy(() =>
  import("../features/memory/pages").then((m) => ({
    default: m.PersonalMemoryPage,
  })),
);
const PreferencesPage = lazy(() =>
  import("../features/memory/pages").then((m) => ({
    default: m.PreferencesPage,
  })),
);
const PortraitPage = lazy(() =>
  import("../features/memory/pages").then((m) => ({ default: m.PortraitPage })),
);
const MemoryDetailPage = lazy(() =>
  import("../features/memory/detail-page").then((m) => ({
    default: m.MemoryDetailPage,
  })),
);
const SharedMemoryPage = lazy(() =>
  import("../features/memory/shared-page").then((m) => ({
    default: m.SharedMemoryPage,
  })),
);
const SpaceMemoriesPage = lazy(() =>
  import("../features/memory/spaces-page").then((m) => ({
    default: m.SpaceMemoriesPage,
  })),
);
const LegacySharedMemoryRedirect = lazy(() =>
  import("../features/memory/spaces-page").then((m) => ({
    default: m.LegacySharedMemoryRedirect,
  })),
);

function Guard() {
  const { user, loading } = useApp();
  const location = useLocation();
  return loading ? (
    <Loading label="正在恢复登录" />
  ) : user ? (
    <>
      <Outlet />
      <PreferenceOnboarding />
    </>
  ) : (
    <Navigate
      to="/welcome"
      replace
      state={{ returnTo: location.pathname + location.hash }}
    />
  );
}
export function App() {
  return (
    <BrowserRouter>
      <Provider>
        <ConfirmationProvider>
          <CrayonSvgDefs />
          <DebugErrorBoundary>
            <Suspense fallback={<Loading label="正在打开页面" />}>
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
            </Suspense>
          </DebugErrorBoundary>
        </ConfirmationProvider>
      </Provider>
    </BrowserRouter>
  );
}
