// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { Tool } from "@/types";
import { ToolsView } from "./ToolsView";

const TOOL = (over: Partial<Tool>): Tool =>
  ({
    id: over.id ?? over.name ?? "t",
    name: "habit-tracker",
    kind: "in_house",
    hosting: "local",
    owner_user_id: "leo",
    visibility: "private",
    mode: "prod",
    enabled: true,
    config_json: {},
    display_name: null,
    icon: null,
    icon_color: null,
    icon_asset_id: null,
    icon_source: "generated",
    public_url: null,
    dashboard_url: null,
    build_state: "ready",
    ...over,
  }) as Tool;

afterEach(() => cleanup());

describe("ToolsView", () => {
  it("hides entirely when no pins are present", () => {
    const { container } = render(<ToolsView tools={[TOOL({ id: "a", name: "a" })]} pins={[]} />);
    expect(container.querySelector('[data-component="ToolsView"]')).toBeNull();
  });

  it("hides when pins only reference external or missing tools", () => {
    const ext = TOOL({ id: "ext1", name: "shop", kind: "external", hosting: "external" });
    const { container } = render(<ToolsView tools={[ext]} pins={["ext1", "missing"]} />);
    expect(container.querySelector('[data-component="ToolsView"]')).toBeNull();
  });

  it("renders pinned internal apps in exact pin order with title under icon and Edit pins link", () => {
    const tools: Tool[] = [
      TOOL({ id: "t1", name: "alpha-app", display_name: "Alpha" }),
      TOOL({ id: "t2", name: "beta-app", display_name: "Beta" }),
      TOOL({ id: "t3", name: "gamma-app", display_name: "Gamma" }),
      TOOL({ id: "ext", name: "vercel-shop", kind: "external", hosting: "external" }),
    ];

    const { container } = render(
      <ToolsView
        tools={tools}
        health={{ "alpha-app": { runtime_state: "running" }, "beta-app": { runtime_state: "stopped" } }}
        pins={["t2", "ext", "t1"]}
      />,
    );

    const bar = container.querySelector('[data-component="ToolsView"]')!;
    expect(bar).not.toBeNull();

    const tiles = Array.from(container.querySelectorAll('[data-component="PinnedToolTile"]'));
    expect(tiles).toHaveLength(2);
    expect(tiles[0]!.getAttribute("data-tool-id")).toBe("t2");
    expect(tiles[1]!.getAttribute("data-tool-id")).toBe("t1");

    const link0 = tiles[0]!.querySelector("a")!;
    const link1 = tiles[1]!.querySelector("a")!;
    // Ready app opens in new tab; stopped app links to details page.
    expect(link0.getAttribute("href")).toBe("/tools/beta-app?mode=prod");
    expect(link1.getAttribute("href")).toBe("/apps/alpha-app/");
    expect(link1.getAttribute("target")).toBe("_blank");
    expect(link1.getAttribute("rel")).toBe("noopener noreferrer");

    // Icon appears before title inside a vertical flex-col tile.
    expect(link1.className).toContain("flex-col");
    const icon = link1.querySelector('[data-component="AppIcon"]');
    const title = link1.querySelector('[data-testid="tools-bar-title"]');
    expect(icon).not.toBeNull();
    expect(title?.textContent).toBe("Alpha");
    expect(icon!.compareDocumentPosition(title!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // Edit pins links to /tools.
    const editLink = screen.getByRole("link", { name: "Edit pins" });
    expect(editLink.getAttribute("href")).toBe("/tools");
  });
});
