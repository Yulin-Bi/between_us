import { useEffect, useState } from "react";

export type DemoAgreement = {
  id: string;
  relationship_id: string;
  title: string;
  origin: "decision" | "card" | "negotiation";
  mine: boolean | null;
  done: boolean;
  peer?: boolean;
};

const STORAGE_KEY = "between-demo1-agreements-v4";
const CHANGE_EVENT = "between-demo1-agreements-change";

const seedAgreements: DemoAgreement[] = [
  {
    id: "agree-demo-2",
    relationship_id: "garden",
    title: "周末找个下午一起散步、聊聊最近的事",
    origin: "card",
    mine: false,
    done: false,
    peer: true,
  },
  {
    id: "agree-demo-5",
    relationship_id: "garden",
    title: "周日晚上一起整理下周的行程安排",
    origin: "decision",
    mine: false,
    done: false,
    peer: true,
  },
  {
    id: "agree-demo-1",
    relationship_id: "garden",
    title: "三个月内，一起决定要不要搬家",
    origin: "negotiation",
    mine: null,
    done: true,
    peer: true,
  },
  {
    id: "agree-demo-3",
    relationship_id: "garden",
    title: "这周我来做饭",
    origin: "card",
    mine: true,
    done: true,
    peer: true,
  },
  {
    id: "agree-demo-4",
    relationship_id: "garden",
    title: "下周日一起去看展",
    origin: "card",
    mine: true,
    done: true,
    peer: true,
  },
];

export function isAgreementOngoing(a: DemoAgreement): boolean {
  if (a.origin === "negotiation") return false;
  if (a.done) return false;
  if (a.origin === "card" && a.mine === true && a.peer === true) return false;
  return true;
}

function readAll(): DemoAgreement[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return seedAgreements;
    const parsed = JSON.parse(raw) as DemoAgreement[];
    return Array.isArray(parsed) ? parsed : seedAgreements;
  } catch {
    return seedAgreements;
  }
}

function writeAll(next: DemoAgreement[]) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    window.dispatchEvent(new Event(CHANGE_EVENT));
  } catch {
    /* ignore */
  }
}

export function useDemoAgreements(relationshipId: string) {
  const [all, setAll] = useState<DemoAgreement[]>(readAll);

  useEffect(() => {
    const sync = () => setAll(readAll());
    window.addEventListener(CHANGE_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(CHANGE_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  const rows = all.filter((a) => a.relationship_id === relationshipId);
  const negotiations = rows.filter((a) => a.origin === "negotiation");
  const actionable = rows.filter((a) => a.origin !== "negotiation");
  const ongoing = actionable.filter(isAgreementOngoing);
  const completed = actionable.filter((a) => !isAgreementOngoing(a));

  const toggle = (agreementId: string) => {
    const next = readAll().map((item) => {
      if (item.id !== agreementId || item.mine === null) return item;
      const nextMine = !item.mine;
      const nextDone =
        item.origin === "card" ? nextMine && !!item.peer : nextMine;
      return { ...item, mine: nextMine, done: nextDone };
    });
    setAll(next);
    writeAll(next);
  };

  return { rows, actionable, ongoing, completed, negotiations, toggle };
}
