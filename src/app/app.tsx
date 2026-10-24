import {
  BrowserRouter,
  Navigate,
  Route,
  Routes,
  Outlet,
  useLocation,
} from "react-router-dom";
import { Provider, useApp } from "./provider";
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
import {
  CloudNegotiations,
  CloudNegotiation,
} from "../features/negotiation/cloud";
import { CloudAssistant } from "../features/assistant/cloud";
import { Join } from "../features/spaces/invite";
import { demo } from "../lib/client";
import { Cards, CardComposer } from "../features/cards/page";
import { AgreementsPage } from "../features/cards/agreement-page";
import { PersonalHub } from "../features/memo/page";
import { MemoEditor } from "../features/memo/editor";
import { SpaceSettings } from "../features/spaces/settings";
import { AISettings } from "../features/auth/ai-settings";
import { Guide } from "../features/auth/guide";
import { ReviewsPage, LifeCalendar } from "../features/reviews/pages";
import { Loading } from "../components/ui/loading";
function Guard() {
  const { user, loading } = useApp();
  const location = useLocation();
  return loading ? (
    <Loading label="正在恢复登录" />
  ) : user || demo ? (
    <Outlet />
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
          <Routes>
            <Route element={<Layout />}>
              <Route path="/welcome" element={<Welcome />} />
              <Route path="/login" element={<Welcome />} />
              <Route path="/register" element={<Welcome />} />
              <Route path="/reset" element={<PasswordReset />} />
              <Route element={<Guard />}>
                <Route path="/join" element={<Join />} />
                <Route path="/spaces" element={<Spaces />} />
                <Route path="/memo" element={<PersonalHub />} />
                <Route path="/memo/new" element={<MemoEditor />} />
                <Route path="/memo/edit/:itemId" element={<MemoEditor />} />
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
                  element={
                    demo ? (
                      <Negotiations compose />
                    ) : (
                      <CloudNegotiations compose />
                    )
                  }
                />
                <Route
                  path="/spaces/:id/assistant"
                  element={demo ? <Assistant /> : <CloudAssistant />}
                />
                <Route
                  path="/spaces/:id/negotiations"
                  element={demo ? <Negotiations /> : <CloudNegotiations />}
                />
                <Route
                  path="/negotiations/:id"
                  element={demo ? <Negotiation /> : <CloudNegotiation />}
                />
                <Route path="/spaces/:id/tasks" element={<AgreementsPage />} />
                <Route path="/settings" element={<Settings />} />
                <Route path="/guide" element={<Guide />} />
                <Route
                  path="/settings/reviews/:scope"
                  element={<ReviewsPage />}
                />
                <Route path="/settings/calendar" element={<LifeCalendar />} />
                <Route path="/settings/ai" element={<AISettings />} />
                <Route path="/settings/privacy" element={<PrivacyPage />} />
                <Route path="/settings/profile" element={<ProfilePage />} />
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
    </BrowserRouter>
  );
}
