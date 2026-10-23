import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { beforeEach, expect, test, vi } from "vitest";
const state = vi.hoisted(() => ({ demo: false, load: vi.fn(), save: vi.fn() }));
vi.mock("../lib/client", () => ({
  get demo() {
    return state.demo;
  },
  supabase: null,
}));
vi.mock("../features/demo/service", () => ({
  loadDemo: state.load,
  saveDemo: state.save,
}));
vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ clear: vi.fn() }),
}));
import { Provider, useApp } from "../app/provider";
beforeEach(() => {
  vi.clearAllMocks();
});
test("live provider neither loads nor writes Demo data, even on accidental update", () => {
  state.demo = false;
  function Probe() {
    const app = useApp();
    expect(app.data).toEqual({ spaces: [], notes: [], topics: [] });
    expect(() => app.update(app.data)).toThrow("disabled in live mode");
    return null;
  }
  renderToString(createElement(Provider, null, createElement(Probe)));
  expect(state.load).not.toHaveBeenCalled();
  expect(state.save).not.toHaveBeenCalled();
});
test("Demo provider still loads local data", () => {
  state.demo = true;
  const data = { spaces: [], notes: [], topics: [] };
  state.load.mockReturnValue(data);
  function Probe() {
    expect(useApp().data).toBe(data);
    return null;
  }
  renderToString(createElement(Provider, null, createElement(Probe)));
  expect(state.load).toHaveBeenCalledOnce();
});
