import { useCallback, useEffect, useLayoutEffect, useState, useRef } from "react";
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigationType,
  useNavigate,
} from "react-router-dom";
import { App as CapApp } from "@capacitor/app";
import { Capacitor } from "@capacitor/core";
import { useQueryClient } from "@tanstack/react-query";
import {
  Compass,
  HouseLine,
  LockSimple,
  Notebook,
  User,
  type Icon,
} from "@phosphor-icons/react";
import { GlassDock } from "./glass/dock";
import { brandLogos } from "../lib/brand-images";
import { nativeLinkTarget } from "../lib/native-links";
import { createForegroundThrottle } from "../lib/native-ux";
import { refreshForeground, restartLists } from "../lib/foreground-refresh";

// Capacitor keeps returning the original launch URL on subsequent calls,
// including after a new account remounts the router.
let launchHandled = false;

export function Layout() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const navigateRef = useRef(navigate);
  const foregroundThrottle = useRef(createForegroundThrottle(15_000));
  useEffect(() => {
    navigateRef.current = navigate;
  }, [navigate]);
  useEffect(() => {
    if (!Capacitor.isNativePlatform()) return;
    let alive = true;
    const open = ({ url }: { url: string }) => {
      if (!alive) return;
      const target = nativeLinkTarget(url);
      if (target)
        navigateRef.current(target.path, {
          replace: true,
          state: { emailCallback: target.emailCallback },
        });
    };
    const listener = CapApp.addListener("appUrlOpen", (url) => {
      if (!alive) return;
      launchHandled = true;
      open(url);
    });
    if (!launchHandled) {
      void CapApp.getLaunchUrl().then((url) => {
        if (!alive || launchHandled) return;
        launchHandled = true;
        if (url) open(url);
      });
    }
    return () => {
      alive = false;
      void listener.then((handle) => handle.remove());
    };
  }, []);
  const location = useLocation();
  const navigationType = useNavigationType();
  const authPage = ["/welcome", "/login", "/register", "/reset"].includes(
    location.pathname,
  );
  const chatPage = /^\/spaces\/[^/]+\/assistant\/?$/.test(location.pathname);
  // SPA 客户端导航不会自动复位滚动：进入新页面（PUSH/REPLACE）在绘制前回到顶部；
  // 系统返回键（POP）不干预，交给浏览器自带的滚动位置恢复。
  useLayoutEffect(() => {
    if (navigationType !== "POP") window.scrollTo(0, 0);
  }, [location.pathname, navigationType]);
  const [online, setOnline] = useState(navigator.onLine);
  const [reconnected, setReconnected] = useState(false);
  const [deferred, setDeferred] = useState<{ route: string; hashes: string[] }>();
  const routeRef = useRef(location.key);
  const syncSequence = useRef(0);
  useLayoutEffect(() => {
    routeRef.current = location.key;
    syncSequence.current++;
  }, [location.key]);
  const refreshActive = useCallback(async () => {
    const sequence = ++syncSequence.current;
    const hashes = await refreshForeground(queryClient);
    if (sequence === syncSequence.current)
      setDeferred(hashes.length ? { route: routeRef.current, hashes } : undefined);
  }, [queryClient]);
  const [keyboard, setKeyboard] = useState(false);
  // Android 返回手势（Capacitor 8 核心不再处理，由 @capacitor/app 插件接管）：
  // 优先关闭打开中的弹窗（派发 cancel 让组件自行收尾）；
  // 三个主界面（关系空间/个人备忘/我的）视为顶层，返回直接回到桌面；
  // 只有更深层级的页面才按路由历史回溯上一页。浏览器环境不注册。
  useEffect(() => {
    if (!Capacitor.isNativePlatform()) return;
    const listener = CapApp.addListener("backButton", () => {
      const dialog = document.querySelector<HTMLDialogElement>("dialog[open]");
      if (dialog) {
        const shouldClose = dialog.dispatchEvent(
          new Event("cancel", { cancelable: true }),
        );
        if (shouldClose && dialog.open) dialog.close();
        return;
      }
      const portalOverlay = document.querySelector(
        '[role="dialog"][aria-modal="true"], .d1-ctx-backdrop',
      );
      if (portalOverlay) {
        window.dispatchEvent(
          new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
        );
        return;
      }
      const path = window.location.pathname;
      const isRoot =
        path === "/spaces" ||
        path === "/memo" ||
        path === "/plaza" ||
        path === "/settings";
      const idx =
        (
          window.history.state as {
            idx?: number;
          } | null
        )?.idx ?? 0;
      if (!isRoot && idx > 0) window.history.back();
      else void CapApp.exitApp();
    });
    return () => {
      void listener.then((handle) => handle.remove());
    };
  }, []);
  // 点击任意底部/居中 native-sheet 弹窗外部遮罩即可退出（按坐标判断，避免误触内边距或文本拖拽关闭）
  useEffect(() => {
    let downDialog: HTMLDialogElement | null = null;
    const isOutside = (dlg: HTMLDialogElement, x: number, y: number) => {
      const r = dlg.getBoundingClientRect();
      return x < r.left || x > r.right || y < r.top || y > r.bottom;
    };
    const isDismissible = (node: EventTarget | null): node is HTMLDialogElement =>
      node instanceof HTMLDialogElement &&
      node.open &&
      node.classList.contains("native-sheet") &&
      !node.classList.contains("memory-onboarding") &&
      node.getAttribute("aria-busy") !== "true";
    const onPointerDown = (e: PointerEvent) => {
      downDialog =
        isDismissible(e.target) && isOutside(e.target, e.clientX, e.clientY)
          ? e.target
          : null;
    };
    const onClick = (e: MouseEvent) => {
      const target = downDialog;
      downDialog = null;
      if (
        !target ||
        e.target !== target ||
        !isDismissible(target) ||
        !isOutside(target, e.clientX, e.clientY)
      )
        return;
      const shouldClose = target.dispatchEvent(
        new Event("cancel", { cancelable: true }),
      );
      if (shouldClose && target.open) target.close();
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("click", onClick);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("click", onClick);
    };
  }, []);
  useEffect(() => {
    const viewport = window.visualViewport;
    const sync = () =>
      setKeyboard(
        !!viewport &&
          window.innerHeight - viewport.height > 120 &&
          !!document.activeElement?.matches("input, textarea, select"),
      );
    viewport?.addEventListener("resize", sync);
    document.addEventListener("focusin", sync);
    document.addEventListener("focusout", sync);
    return () => {
      viewport?.removeEventListener("resize", sync);
      document.removeEventListener("focusin", sync);
      document.removeEventListener("focusout", sync);
    };
  }, []);
  useEffect(() => {
    let reconnectTimer: number | undefined;
    const onOffline = () => {
      window.clearTimeout(reconnectTimer);
      setReconnected(false);
      setOnline(false);
    };
    const onOnline = () => {
      setOnline(true);
      setReconnected(true);
      foregroundThrottle.current.markSynced();
      void refreshActive();
      window.clearTimeout(reconnectTimer);
      reconnectTimer = window.setTimeout(() => setReconnected(false), 2600);
    };
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.clearTimeout(reconnectTimer);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, [refreshActive]);

  // 切回前台静默同步：桌面端切回标签页 / 手机 APK 从后台恢复且距上次同步 >= 15s 时刷新活跃数据
  useEffect(() => {
    const syncActiveQueries = () => {
      if (!navigator.onLine) return;
      if (!foregroundThrottle.current.shouldSync()) return;
      void refreshActive();
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") syncActiveQueries();
    };
    document.addEventListener("visibilitychange", onVisibility);

    let capListener: Promise<{ remove: () => Promise<void> }> | null = null;
    if (Capacitor.isNativePlatform()) {
      capListener = CapApp.addListener("appStateChange", ({ isActive }) => {
        if (isActive) syncActiveQueries();
      });
    }
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      if (capListener) void capListener.then((handle) => handle.remove());
    };
  }, [refreshActive]);
  const items: {
    to: string;
    name: string;
    icon: Icon;
    end?: boolean;
  }[] = [
    { to: "/spaces", name: "关系空间", icon: HouseLine },
    { to: "/memo", name: "个人备忘", icon: Notebook },
    { to: "/plaza", name: "广场", icon: Compass },
    { to: "/settings", name: "我的", icon: User },
  ];
  const links = items.map((item) => (
    <NavLink
      key={item.to}
      to={item.to}
      end={"end" in item ? item.end : undefined}
      className={({ isActive }) =>
        isActive ||
        (location.pathname.startsWith("/negotiations/") &&
          item.to === "/spaces")
          ? "active"
          : undefined
      }
    >
      {({ isActive }) => (
        <>
          <item.icon
            aria-hidden="true"
            size={24}
            weight={isActive ? "duotone" : "regular"}
          />
          <span>{item.name}</span>
        </>
      )}
    </NavLink>
  ));
  return (
    <div
      className={
        "app-frame" +
        (authPage ? " auth-frame" : "") +
        (chatPage ? " chat-mode" : "")
      }
      data-lg-role="stage"
      data-keyboard={keyboard}
    >
      <a href="#main" className="skip-link">
        跳到正文
      </a>

      {!online && (
        <div className="d1-network-banner is-offline" role="alert">
          <span className="d1-network-dot" aria-hidden="true" />
          <span>当前离线，未保存的内容请在联网后重试</span>
        </div>
      )}
      {online && reconnected && (
        <div className="d1-network-banner is-online" role="status">
          <span className="d1-network-dot" aria-hidden="true" />
          <span>网络已恢复，正在检查云端记录</span>
        </div>
      )}
      {online && !reconnected && deferred?.route === location.key && (
        <div role="status" className="d1-network-banner is-online"
          style={{ position: "fixed", left: "50%", transform: "translateX(-50%)" }}>
          <span>已保留浏览位置</span>
          <button type="button" className="text-action" onClick={() => {
            setDeferred(undefined);
            void restartLists(queryClient, deferred.hashes);
            window.scrollTo(0, 0);
          }}>从头刷新</button>
          <button type="button" className="text-action" aria-label="稍后刷新"
            onClick={() => setDeferred(undefined)}>稍后</button>
        </div>
      )}
      <div className="app-body">
        <aside className="app-sidebar">
          <Link to="/spaces" className="sidebar-brand" aria-label="知间首页">
            <img
              className="sidebar-logo-light"
              {...brandLogos.light}
              sizes="108px"
              alt="知间 between us"
              width={400}
              height={171}
              loading="lazy"
              decoding="async"
            />
            <img
              className="sidebar-logo-dark"
              {...brandLogos.dark}
              sizes="108px"
              alt=""
              aria-hidden="true"
              width={400}
              height={171}
              loading="lazy"
              decoding="async"
            />
          </Link>
          <div className="sidebar-label">我的知间</div>
          {links}
          <div className="sidebar-foot">
            <p>
              有自己的空间，
              <br />
              也有一起的日常。
            </p>
            <Link to="/settings/privacy">
              <LockSimple aria-hidden="true" size={16} />
              <span>隐私与授权</span>
            </Link>
          </div>
        </aside>
        <main
          id="main"
          key={location.pathname}
          className="app-main"
          tabIndex={-1}
        >
          <Outlet />
        </main>
      </div>
      {!authPage && !chatPage && <GlassDock>{links}</GlassDock>}
    </div>
  );
}
