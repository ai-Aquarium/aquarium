// @vitest-environment jsdom
/** FG-40: linked folders list, link and describe their last pass. */
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { FolderLink } from "@/types";

import { LinkedFolders, describeResult } from "./LinkedFolders";

afterEach(cleanup);

const LINK: FolderLink = {
  id: "l1",
  owner_user_id: "leo",
  source_kind: "network",
  source_id: "net-tender",
  label: "HKIA Tender",
  project_id: "p1",
  skip_patterns: [],
  interval_hours: 24,
  last_run_at: "2026-12-02T10:00:00Z",
  last_result: { added: 3, removed: 1, complete: true },
  sync_requested: false,
};

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }));

describe("LinkedFolders", () => {
  it("lists the project's links with their last pass", async () => {
    const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(() =>
      json({ links: [LINK] }),
    );
    const { findByText } = render(
      <LinkedFolders projectId="p1" fetchImpl={fetchMock as unknown as typeof fetch} />,
    );
    expect(await findByText("HKIA Tender")).toBeTruthy();
    expect(await findByText(/3 added, 1 removed/)).toBeTruthy();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/memory/folder-links?project=p1");
  });

  it("links a chosen network folder to the project", async () => {
    const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>((url, init) => {
      if (url.endsWith("/sources")) {
        return json({ network: [{ id: "net-tender", label: "HKIA Tender" }], browser: [], workspace: "/w" });
      }
      if (init?.method === "POST") return json(LINK);
      return json({ links: [] });
    });
    const { getByText, findByRole, getByLabelText } = render(
      <LinkedFolders projectId="p1" fetchImpl={fetchMock as unknown as typeof fetch} />,
    );
    fireEvent.click(getByText("Link a folder…"));
    await findByRole("option", { name: "HKIA Tender" });
    fireEvent.change(getByLabelText("Folder"), { target: { value: "net-tender" } });
    fireEvent.change(getByLabelText("Skip patterns"), { target: { value: "*.tmp, Archive/" } });
    fireEvent.click(getByText("Link folder"));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(true),
    );
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST")!;
    expect(JSON.parse(String(post[1]?.body))).toEqual({
      source_kind: "network",
      source_id: "net-tender",
      project: "p1",
      skip_patterns: ["*.tmp", "Archive/"],
    });
  });

  it("describes errors, pending syncs and unfinished passes", () => {
    expect(describeResult({ ...LINK, last_result: { error: "Not connected." } })).toBe("Not connected.");
    expect(describeResult({ ...LINK, sync_requested: true })).toBe("Syncing soon…");
    expect(describeResult({ ...LINK, last_result: { added: 1, complete: false } })).toBe(
      "1 added (more next pass)",
    );
  });
});
