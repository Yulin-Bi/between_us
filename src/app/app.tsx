import {
  BrowserRouter,
  Navigate,
  Route,
  Routes,
  Outlet,
  useLocation,
} from "react-router-dom";
import React, { Suspense } from "react";
import { lazyPage } from "./lazy-page";
import { Provider, useApp } from "./provider";
import { formatErrorCode } from "../lib/native-ux";

/**
 * 生产安全错误边界：捕获渲染/分包加载错误并展示温和恢复卡。
 * 生产环境绝不向用户裸露 JS 堆栈或内部报错文本，仅附带简短排查码；
 * 仅在本地开发环境（DEV）折叠展示调试堆栈。
 */
function PageBoundary({ children }: { children: React.ReactNode }) {
  const { key } = useLocation();
  return <DebugErrorBoundary routeKey={key}>{children}</DebugErrorBoundary>;
}

class DebugErrorBoundary extends React.Component<
  {
    children: React.ReactNode;
    routeKey: string;
  },
  {
    error: Error | null;
  }
> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidUpdate(previous: { routeKey: string }, state: { error: Error | null }) {
    // Recover on Back without remounting the shell on successful navigation.
    if (state.error && this.state.error && previous.routeKey !== this.props.routeKey)
      this.setState({ error: null });
  }
  render() {
    if (this.state.error) {
      const code = formatErrorCode(this.state.error);
      const isDev = import.meta.env.DEV;
      return (
        <div className="d1-error-boundary" role="alert">
          <div className="d1-error-boundary-card">
            <h2>页面遇到一点小波动</h2>
            <p>
              请检查网络后重新加载，或返回上一页。尚未保存的内容可能没有同步。
            </p>
            <div className="d1-error-boundary-actions">
              <button
                type="button"
                className="button"
                onClick={() => window.location.reload()}
              >
                重新加载
              </button>
              <button
                type="button"
                className="button outline"
                onClick={() => {
                  window.location.assign("/spaces");
                }}
              >
                回到首页
              </button>
            </div>
            <small className="d1-error-boundary-code">参考码：{code}</small>
            {isDev && (
              <details className="d1-error-boundary-dev">
                <summary>开发调试堆栈</summary>
                <pre>{String(this.state.error?.message)}</pre>
                <pre>{this.state.error?.stack}</pre>
              </details>
            )}
          </div>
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
import { PasswordReset, Welcome } from "../features/auth/public-auth";

// Guard mounts this sibling of the active page only after session recovery.
// The same Suspense boundary waits for the stylesheet before revealing either.
const MemberOnboarding = React.lazy(async () => {
  const [onboarding] = await Promise.all([
    import("../features/memory/preference-onboarding"),
    import("../styles/member.css"),
  ]);
  return { default: onboarding.PreferenceOnboarding };
});
const Spaces = lazyPage(() =>
  import("../features/spaces/hub").then((m) => ({ default: m.Spaces })),
);
const PersonalHub = lazyPage(() =>
  import("../features/memo/page").then((m) => ({ default: m.PersonalHub })),
);
const PlazaPage = lazyPage(() =>
  import("../features/plaza/page").then((m) => ({ default: m.PlazaPage })),
);
const DriftSeaPage = lazyPage(() =>
  import("../features/plaza/drift-sea-page").then((m) => ({
    default: m.DriftSeaPage,
  })),
);
const Settings = lazyPage(() =>
  import("../features/auth/pages").then((m) => ({ default: m.Settings })),
);
const SpaceHome = lazyPage(() =>
  import("../features/spaces/hub").then((m) => ({ default: m.SpaceHome })),
);
const Notes = lazyPage(() =>
  import("../features/notes/page").then((m) => ({ default: m.Notes })),
);
const PrivacyPage = lazyPage(() =>
  import("../features/auth/pages").then((m) => ({ default: m.PrivacyPage })),
);
const ProfilePage = lazyPage(() =>
  import("../features/auth/pages").then((m) => ({ default: m.ProfilePage })),
);
const Negotiations = lazyPage(() =>
  import("../features/negotiation/pages").then((m) => ({
    default: m.Negotiations,
  })),
);
const Negotiation = lazyPage(() =>
  import("../features/negotiation/pages").then((m) => ({
    default: m.Negotiation,
  })),
);
const Assistant = lazyPage(() =>
  import("../features/assistant/page").then((m) => ({ default: m.Assistant })),
);
const Join = lazyPage(() =>
  import("../features/spaces/invite").then((m) => ({ default: m.Join })),
);
const Cards = lazyPage(() =>
  import("../features/cards/page").then((m) => ({ default: m.Cards })),
);
const CardComposer = lazyPage(() =>
  import("../features/cards/page").then((m) => ({ default: m.CardComposer })),
);
const AgreementsPage = lazyPage(() =>
  import("../features/cards/agreement-page").then((m) => ({
    default: m.AgreementsPage,
  })),
);
const MemoEditor = lazyPage(() =>
  import("../features/memo/editor").then((m) => ({ default: m.MemoEditor })),
);
const SpaceSettings = lazyPage(() =>
  import("../features/spaces/settings").then((m) => ({
    default: m.SpaceSettings,
  })),
);
const AISettings = lazyPage(() =>
  import("../features/auth/ai-settings").then((m) => ({
    default: m.AISettings,
  })),
);
const FeedbackPage = lazyPage(() =>
  import("../features/auth/feedback").then((m) => ({
    default: m.FeedbackPage,
  })),
);
const Guide = lazyPage(() =>
  import("../features/auth/guide").then((m) => ({ default: m.Guide })),
);
const ReviewsPage = lazyPage(() =>
  import("../features/reviews/pages").then((m) => ({ default: m.ReviewsPage })),
);
const LifeCalendar = lazyPage(() =>
  import("../features/reviews/pages").then((m) => ({
    default: m.LifeCalendar,
  })),
);
const PersonalMemoryPage = lazyPage(() =>
  import("../features/memory/pages").then((m) => ({
    default: m.PersonalMemoryPage,
  })),
);
const PreferencesPage = lazyPage(() =>
  import("../features/memory/pages").then((m) => ({
    default: m.PreferencesPage,
  })),
);
const PortraitPage = lazyPage(() =>
  import("../features/memory/pages").then((m) => ({ default: m.PortraitPage })),
);
const MemoryDetailPage = lazyPage(() =>
  import("../features/memory/detail-page").then((m) => ({
    default: m.MemoryDetailPage,
  })),
);
const SharedMemoryPage = lazyPage(() =>
  import("../features/memory/shared-page").then((m) => ({
    default: m.SharedMemoryPage,
  })),
);
const SpaceMemoriesPage = lazyPage(() =>
  import("../features/memory/spaces-page").then((m) => ({
    default: m.SpaceMemoriesPage,
  })),
);

function Guard() {
  const { user, loading } = useApp();
  const location = useLocation();
  return loading ? (
    <Loading variant="spinner" label="正在恢复登录" />
  ) : user ? (
    <>
      <Outlet />
      {!/^\/join\/?$/i.test(location.pathname) && <MemberOnboarding />}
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
          <PageBoundary>
            <Suspense fallback={<Loading variant="page" label="正在打开页面" />}>
              <Routes>
                <Route element={<Layout />}>
                  <Route path="/welcome" element={<Welcome key="welcome" />} />
                  <Route path="/login" element={<Welcome key="login" />} />
                  <Route path="/register" element={<Welcome key="register" />} />
                  <Route path="/reset" element={<PasswordReset />} />
                  <Route element={<Guard />}>
                    <Route path="/join" element={<Join />} />
                    <Route path="/spaces" element={<Spaces />} />
                    <Route
                      path="/memo"
                      element={
                        <PageBoundary>
                          <PersonalHub />
                        </PageBoundary>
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
          </PageBoundary>
        </ConfirmationProvider>
      </Provider>
    </BrowserRouter>
  );
}
