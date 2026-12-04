// @vitest-environment jsdom
/**
 * Project templates UI: the profile section (screen A), the New project
 * choice (screen C) and Save as template in the project ⋯ menu (screen D).
 */
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects",
  useRouter: () => router,
}));

import { NewProjectStart } from "@/components/projects/templates/NewProjectStart";
import { ProjectTemplatesSection } from "@/components/projects/templates/ProjectTemplatesSection";
import type { Project, ProjectTemplate } from "@/types";

const TEMPLATE = (over: Partial<ProjectTemplate> = {}): ProjectTemplate => ({
  id: "tpl_1",
  slug: "auction-workbook",
  name: "Auction workbook",
  icon: null,
  owner_profile: "scout",
  shared_with: [],
  profiles: ["scout"],
  rev: 2,
  archived: false,
  archived_at: null,
  source_project_id: null,
  created_by: "leo",
  created_at: 1,
  updated_at: 1,
  goal: "A priced workbook for the {auction date} sale",
  description: "Price every lot for {auction date}.",
  step_count: 4,
  output_count: 1,
  inputs: [{ title: "Raw workbook", required: true }],
  fields: ["auction date"],
  cadence: "repeatable",
  autonomy: "supervised",
  used_count: 3,
  last_used_at: null,
  ...over,
});

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  router.push.mockClear();
  router.refresh.mockClear();
});

describe("ProjectTemplatesSection", () => {
  it("shows live templates, hides archived ones until asked", () => {
    const { getByText, queryByText } = render(
      <ProjectTemplatesSection
        profile="scout"
        templates={[TEMPLATE(), TEMPLATE({ id: "tpl_2", slug: "old", name: "Old method", archived: true })]}
        canManage
        projects={[]}
        allProfiles={["scout", "default"]}
      />,
    );
    expect(getByText("Auction workbook")).toBeTruthy();
    expect(getByText(/4 steps · 1 output · used 3 times/)).toBeTruthy();
    expect(getByText("Needs: Raw workbook")).toBeTruthy();
    expect(queryByText("Old method")).toBeNull();
    fireEvent.click(getByText("Show archived (1)"));
    expect(getByText("Old method")).toBeTruthy();
  });

  it("explains the empty state and offers nothing to manage to non-managers", () => {
    const { getByText, queryByText } = render(
      <ProjectTemplatesSection profile="scout" templates={[]} canManage={false} projects={[]} allProfiles={[]} />,
    );
    expect(getByText(/No templates yet/)).toBeTruthy();
    expect(queryByText("+ New template")).toBeNull();
  });

  it("creates a template from one of the agent's projects and opens it", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { slug: "weekly-digest" }));
    vi.stubGlobal("fetch", fetchMock);
    const projects = [{ slug: "monday-digest", name: "Monday digest" }] as Project[];
    const { getByText, getByRole } = render(
      <ProjectTemplatesSection profile="scout" templates={[]} canManage projects={projects} allProfiles={["scout"]} />,
    );
    fireEvent.click(getByText("+ New template"));
    fireEvent.click(getByText("From one of its projects…"));
    fireEvent.change(getByRole("combobox"), { target: { value: "monday-digest" } });
    fireEvent.click(getByText("Create template"));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/projects/templates/weekly-digest"));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/project-templates");
    expect(JSON.parse(init.body)).toEqual({
      from_project: "monday-digest",
      name: "Monday digest",
      owner_profile: "scout",
    });
  });
});

describe("NewProjectStart", () => {
  it("starts on the blank form", () => {
    const { getByText } = render(
      <NewProjectStart templates={[TEMPLATE()]} blank={<p>blank wizard</p>} />,
    );
    expect(getByText("blank wizard")).toBeTruthy();
  });

  it("opens on ?template=, needs the fields, and creates the project once", async () => {
    let resolve: (r: Response) => void = () => {};
    const fetchMock = vi.fn().mockReturnValue(new Promise<Response>((r) => (resolve = r)));
    vi.stubGlobal("fetch", fetchMock);
    const { getByText, getByLabelText, queryByText } = render(
      <NewProjectStart
        templates={[TEMPLATE()]}
        initialTemplate="auction-workbook"
        blank={<p>blank wizard</p>}
      />,
    );
    expect(queryByText("blank wizard")).toBeNull();
    expect(getByText(/Runs, cards, chat, deliveries, input files and project memory are not copied/)).toBeTruthy();
    const create = getByText("Create project").closest("button") as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    fireEvent.change(getByLabelText("Auction date"), { target: { value: "18 Nov 2026" } });
    expect(create.disabled).toBe(false);
    fireEvent.click(create);
    fireEvent.click(create);
    resolve(jsonResponse(200, { slug: "auction-workbook-2" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/projects/auction-workbook-2"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/project-templates/auction-workbook/use");
    expect(JSON.parse(init.body)).toEqual({
      name: "Auction workbook",
      host_profile: "scout",
      values: { "auction date": "18 Nov 2026" },
    });
  });

  it("filters templates by agent", () => {
    const { getByText, getByLabelText, queryByText } = render(
      <NewProjectStart
        templates={[
          TEMPLATE(),
          TEMPLATE({ id: "tpl_2", slug: "tender", name: "Tender reply", owner_profile: "default", profiles: ["default"] }),
        ]}
        blank={<p>blank wizard</p>}
      />,
    );
    fireEvent.click(getByText("From a template"));
    fireEvent.change(getByLabelText("Agent"), { target: { value: "default" } });
    expect(getByText("Tender reply")).toBeTruthy();
    expect(queryByText("Auction workbook")).toBeNull();
  });
});
