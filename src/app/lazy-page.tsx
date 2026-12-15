import { Capacitor } from "@capacitor/core";
import { lazy, useEffect, useState, type ComponentProps } from "react";
import { reconnectDelayMs } from "../lib/connection-recovery";

type PageModule = Awaited<ReturnType<Parameters<typeof lazy>[0]>>;

// React.lazy caches a rejected import. Don't start one for a new web page
// while offline. An already mounted editor and bundled native pages still work.
export function lazyPage<Module extends PageModule>(load: () => Promise<Module>) {
  let loaded = false;
  const Component = lazy<Module["default"]>(async () => {
    const module = await load();
    loaded = true;
    return module;
  });

  return function Page(props: ComponentProps<typeof Component>) {
    const [ready, setReady] = useState(
      () => loaded || navigator.onLine || Capacitor.isNativePlatform(),
    );
    useEffect(() => {
      if (ready) return;
      let timer: number | undefined;
      const check = () => {
        window.clearTimeout(timer);
        if (!navigator.onLine || document.hidden) return;
        timer = window.setTimeout(() => {
          if (navigator.onLine && !document.hidden) setReady(true);
        }, reconnectDelayMs);
      };
      check();
      window.addEventListener("online", check);
      window.addEventListener("offline", check);
      document.addEventListener("visibilitychange", check);
      return () => {
        window.clearTimeout(timer);
        window.removeEventListener("online", check);
        window.removeEventListener("offline", check);
        document.removeEventListener("visibilitychange", check);
      };
    }, [ready]);

    return ready ? (
      <Component {...props} />
    ) : (
      <div className="d1-error-boundary" role="status">
        <div className="d1-error-boundary-card">
          <h2>这个页面还没加载</h2>
          <p>网络恢复后会自动打开。你也可以先返回上一页。</p>
        </div>
      </div>
    );
  };
}
