// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QueueChip } from "@/components/queue/QueueChip";
import { I18nProvider } from "@/i18n/client";
import { loadMessages } from "@/i18n/load";

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const EN = loadMessages("en");
const ZH = loadMessages("zh-Hant");

describe("QueueChip", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders literal 'Waiting · #N in <resource>' and links to /queue#<resource>", () => {
    render(
      <I18nProvider locale="en" messages={EN}>
        <QueueChip position={2} resource="app-build" resourceLabelKey="queue.resource.appBuild" />
      </I18nProvider>,
    );

    const link = screen.getByRole("link", { name: /Waiting · #2 in App builds/i });
    expect(link.getAttribute("href")).toBe("/queue#app-build");
    expect(link.getAttribute("data-appmcp-hint")).toBe("Open work queue at App builds");
    expect(link.getAttribute("data-resource")).toBe("app-build");
    expect(link.getAttribute("data-position")).toBe("2");
  });

  it("renders custom API-provided resource names without a hard-coded list", () => {
    render(
      <I18nProvider locale="en" messages={EN}>
        <QueueChip position={3} resource="gpu-render" resourceLabel="GPU render" />
      </I18nProvider>,
    );

    const link = screen.getByRole("link", { name: /Waiting · #3 in GPU render/i });
    expect(link.getAttribute("href")).toBe("/queue#gpu-render");
  });

  it("renders Traditional Chinese (zh-Hant) copy", () => {
    render(
      <I18nProvider locale="zh-Hant" messages={ZH}>
        <QueueChip position={1} resource="web-capture" resourceLabelKey="queue.resource.webCapture" />
      </I18nProvider>,
    );

    const link = screen.getByRole("link", { name: /等候中 · 網頁擷取 第 #1 位/i });
    expect(link.getAttribute("href")).toBe("/queue#web-capture");
  });
});
