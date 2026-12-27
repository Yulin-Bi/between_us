import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { Loading } from "../components/ui/loading";

it.each(["cards", "feed", "list", "detail", "chat", "page", "spinner"] as const)(
  "exposes one live status message in the %s placeholder",
  (variant) => {
    const html = renderToStaticMarkup(createElement(Loading, { variant, label: "正在取回" }));
    expect(html.match(/role="status"/g)).toHaveLength(1);
    expect(html.match(/正在取回/g)).toHaveLength(1);
    expect(html).toContain('<span class="sr-only">正在取回</span>');
    expect(html).not.toContain("aria-label=");
  },
);

it("uses a nonempty status when a compact loader has no useful label", () => {
  const html = renderToStaticMarkup(createElement(Loading, { compact: true, label: "  " }));
  expect(html).toContain('<span class="sr-only">正在加载</span>');
});
