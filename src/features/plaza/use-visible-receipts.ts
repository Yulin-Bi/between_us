import { useEffect, useRef, useState, type RefObject } from "react";

type Sender = (ids: string[]) => Promise<void>;

// Rows may be mounted below the fold or behind an unopened dialog. Only
// acknowledge identifiers actually intersecting the viewport on a visible tab.
// Keep failed batches for an explicit retry without widening their scope.
export function useVisibleReceipts(
  root: RefObject<HTMLElement | null>,
  scope: string | undefined,
  revision: string,
  send: Sender,
) {
  const seen = useRef(new Set<string>());
  const [failure, setFailure] = useState<{ scope: string; ids: string[] }>();
  useEffect(() => {
    seen.current = new Set();
  }, [scope]);

  useEffect(() => {
    const container = root.current;
    if (!scope || !container || !revision) return;
    const attempted = seen.current;
    let disposed = false;
    const observer = new IntersectionObserver((entries) => {
      if (disposed || document.hidden || !container.isConnected ||
          (container instanceof HTMLDialogElement && !container.open)) return;
      const batch: string[] = [];
      for (const entry of entries) {
        if (!entry.isIntersecting || entry.intersectionRatio < 0.1 ||
            !container.contains(entry.target)) continue;
        // Intersection alone also counts content beneath a modal or fixed bar.
        const { left, top, width, height } = entry.intersectionRect;
        if (!width || !height ||
            !entry.target.contains(document.elementFromPoint(left + width / 2, top + height / 2))) continue;
        for (const id of (entry.target.getAttribute("data-receipt") ?? "").split(",")) {
          if (id && !attempted.has(id)) {
            attempted.add(id);
            batch.push(id);
          }
        }
      }
      if (!batch.length) return;
      void send(batch).catch(() => {
        if (attempted !== seen.current) return;
        setFailure((prev) => ({
          scope, ids: prev?.scope === scope ? [...prev.ids, ...batch] : batch,
        }));
      });
    }, { threshold: [0.1, 0.5, 1] });
    const observe = () => {
      observer.disconnect();
      if (!document.hidden)
        container.querySelectorAll("[data-receipt]").forEach((item) => observer.observe(item));
    };
    observe();
    document.addEventListener("visibilitychange", observe);
    document.addEventListener("close", observe, true);
    document.addEventListener("scrollend", observe, true);
    return () => {
      disposed = true;
      document.removeEventListener("visibilitychange", observe);
      document.removeEventListener("close", observe, true);
      document.removeEventListener("scrollend", observe, true);
      observer.disconnect();
    };
  }, [root, scope, revision, send]);

  const retry = async () => {
    if (!failure || failure.scope !== scope) return;
    const attempted = seen.current;
    setFailure(undefined);
    try {
      await send(failure.ids);
    } catch {
      if (attempted === seen.current) setFailure((prev) => prev?.scope === failure.scope
        ? { scope: failure.scope, ids: [...prev.ids, ...failure.ids] }
        : failure);
    }
  };
  return { failed: !!scope && failure?.scope === scope, retry };
}
