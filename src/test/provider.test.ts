import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { beforeEach, expect, test, vi } from "vitest";
const state = vi.hoisted(() => ({ load: vi.fn(), save: vi.fn() }));
vi.mock("../lib/client", () => ({ supabase: null }));
vi.mock("../../demo1/src/features/demo/service", () => ({
  loadDemo: state.load,
  saveDemo: state.save,
}));
vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ clear: vi.fn() }),
}));
import { Provider, useApp } from "../app/provider";
import {
  Provider as DemoProvider,
  useApp as useDemoApp,
} from "../../demo1/src/app/provider";
beforeEach(() => {
  vi.clearAllMocks();
});
test("production provider exposes auth only and never loads local demo data", () => {
  function Probe() {
    expect(Object.keys(useApp()).sort()).toEqual(["loading", "logout", "user"]);
    expect(useApp().user).toBeNull();
    return null;
  }
  renderToString(createElement(Provider, null, createElement(Probe)));
  expect(state.load).not.toHaveBeenCalled();
  expect(state.save).not.toHaveBeenCalled();
});
test("the standalone Demo provider owns local demo data", () => {
  const data = { spaces: [], notes: [], topics: [] };
  state.load.mockReturnValue(data);
  function Probe() {
    expect(useDemoApp().data).toBe(data);
    expect(useDemoApp().user).toBe("demo");
    return null;
  }
  renderToString(createElement(DemoProvider, null, createElement(Probe)));
  expect(state.load).toHaveBeenCalledOnce();
});
