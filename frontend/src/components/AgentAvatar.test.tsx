import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AgentAvatar } from "./AgentAvatar";

describe("AgentAvatar", () => {
  it("renders the matching WebP pose and accessible label for a repair run", () => {
    const markup = renderToStaticMarkup(createElement(AgentAvatar, { state: "REPAIR", size: "lg" }));

    expect(markup).toContain('src="/assets/avatar/repair.webp"');
    expect(markup).toContain('alt="AegisOps repair avatar"');
    expect(markup).toContain("Applying scoped patch");
  });

  it("uses the sleep pose while standing by", () => {
    const markup = renderToStaticMarkup(createElement(AgentAvatar, { state: "SLEEP" }));

    expect(markup).toContain('src="/assets/avatar/sleep.webp"');
    expect(markup).toContain("Standing by");
  });

  it("uses the ideal pose while idle", () => {
    const markup = renderToStaticMarkup(createElement(AgentAvatar, { state: "IDLE" }));

    expect(markup).toContain('src="/assets/avatar/idle.webp"');
    expect(markup).toContain("Watching for incidents");
  });
});
