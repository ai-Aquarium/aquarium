// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GoalMeasurementsSection } from "@/components/settings/GoalMeasurementsSection";
import en from "@/i18n/messages/en/goalMeasurements.json";
import zh from "@/i18n/messages/zh-Hant/goalMeasurements.json";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

const GOALS = [
  {
    id: "g-entity",
    title: "Entity goal",
    owner_user_id: "ada",
    visibility: "shared",
    tier: "entity",
    parent_goal_id: null,
    priority: "high",
    status: "active",
  },
  {
    id: "g-child",
    title: "Grow revenue",
    owner_user_id: "ada",
    visibility: "shared",
    tier: "profile",
    parent_goal_id: "g-entity",
    priority: "high",
    status: "active",
  },
];

const MEASUREMENTS = {
  metrics: [
    {
      name: "revenue",
      target: 100,
      current: 40,
      unit: "k",
      source_query: "",
      cadence: "weekly",
      direction: "at_least",
      primary: true,
    },
    {
      name: "nps",
      target: 60,
      current: 55,
      unit: "",
      source_query: "",
      cadence: "",
      direction: "at_least",
      primary: false,
    },
  ],
  method: {
    measurable: true,
    weights: { revenue: 50, nps: 50 },
    child_weights: { "g-child": 60, "g-c2": 40 },
    has_method: true,
  },
  children: [
    { id: "g-child", title: "Grow revenue", score: 42, weight: 60, weight_source: "stored" },
    { id: "g-c2", title: "Second child", score: null, weight: 40, weight_source: "priority" },
  ],
};

function mockFetch(handler: (url: string, init?: RequestInit) => unknown) {
  return vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const result = handler(String(input), init);
      const status = result instanceof Response ? result.status : 200;
      const body = result instanceof Response ? await result.text() : JSON.stringify(result);
      return new Response(body, { status, headers: { "content-type": "application/json" } });
    });
}

function renderSection(over: Partial<Parameters<typeof GoalMeasurementsSection>[0]> = {}) {
  return render(
    <GoalMeasurementsSection
      goals={GOALS}
      defaultGoalId="g-entity"
      userId="ada"
      isOwner
      isViewer={false}
      {...over}
    />,
  );
}

describe("GoalMeasurementsSection", () => {
  it("has the same keys in English and 繁中", () => {
    expect(Object.keys(zh).sort()).toEqual(Object.keys(en).sort());
  });

  it("lists the goals in the picker and loads the selected goal's measurements", async () => {
    const fetcher = mockFetch((url) =>
      url.endsWith("/measurements") ? MEASUREMENTS : {},
    );
    renderSection();
    expect((await screen.findAllByText("revenue")).length).toBeGreaterThan(0);
    expect((await screen.findAllByText("Grow revenue")).length).toBeGreaterThan(0);
    // picker shows the hierarchy
    const select = screen.getByRole("combobox", { name: en.goalHint });
    expect((select as HTMLSelectElement).value).toBe("g-entity");
    expect(fetcher).toHaveBeenCalledWith(
      "/api/goals/g-entity/measurements",
      expect.objectContaining({ cache: "no-store" }),
    );
  });

  it("patches a metric field on blur when the value changed", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    mockFetch((url, init) => {
      calls.push({ url, init });
      if (init?.method === "PATCH") {
        return { metric: { ...MEASUREMENTS.metrics[0], target: 80 } };
      }
      return MEASUREMENTS;
    });
    renderSection();
    const target = await screen.findByLabelText("Target for revenue");
    fireEvent.change(target, { target: { value: "80" } });
    fireEvent.blur(target);
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.init?.method === "PATCH" &&
            c.url === "/api/goals/g-entity/metrics/revenue" &&
            JSON.parse(String(c.init.body)).target === 80,
        ),
      ).toBe(true),
    );
  });

  it("does not patch when the blurred value is unchanged", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    mockFetch((url, init) => {
      calls.push({ url, init });
      return MEASUREMENTS;
    });
    renderSection();
    const target = await screen.findByLabelText("Target for revenue");
    fireEvent.blur(target);
    await new Promise((r) => setTimeout(r, 20));
    expect(calls.filter((c) => c.init?.method === "PATCH")).toEqual([]);
  });

  it("designates the primary metric", async () => {
    const calls: string[] = [];
    mockFetch((url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (url.endsWith("/primary")) return { primary: "nps" };
      return MEASUREMENTS;
    });
    renderSection();
    const star = await screen.findByRole("button", {
      name: en.metrics.makePrimary.replace("{name}", "nps"),
    });
    fireEvent.click(star);
    await waitFor(() =>
      expect(calls).toContain("POST /api/goals/g-entity/metrics/nps/primary"),
    );
  });

  it("deletes a metric after confirmation", async () => {
    const calls: string[] = [];
    mockFetch((url, init) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      if (init?.method === "DELETE") return { deleted: "nps" };
      return MEASUREMENTS;
    });
    renderSection();
    const del = await screen.findByRole("button", {
      name: en.metrics.deleteHint.replace("{name}", "nps"),
    });
    fireEvent.click(del);
    // The themed confirm dialog replaces window.confirm.
    fireEvent.click(await screen.findByRole("button", { name: en.metrics.deleteConfirm }));
    await waitFor(() =>
      expect(calls).toContain("DELETE /api/goals/g-entity/metrics/nps"),
    );
    await waitFor(() => expect(screen.queryByText("nps")).toBeNull());
  });

  it("adds a metric through the inline form", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    mockFetch((url, init) => {
      calls.push({ url, init });
      if (init?.method === "POST" && url.endsWith("/metrics")) {
        const body = JSON.parse(String(init.body));
        return {
          metric: {
            name: body.name,
            target: body.target,
            current: 0,
            unit: body.unit ?? "",
            source_query: "",
            cadence: "",
            direction: body.direction,
            primary: false,
          },
        };
      }
      return MEASUREMENTS;
    });
    renderSection();
    fireEvent.click(await screen.findByRole("button", { name: `+ ${en.metrics.add}` }));
    fireEvent.change(screen.getByPlaceholderText(en.metrics.addNamePh), {
      target: { value: "bugs" },
    });
    fireEvent.click(screen.getByRole("button", { name: en.metrics.addConfirm }));
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.init?.method === "POST" &&
            c.url === "/api/goals/g-entity/metrics" &&
            JSON.parse(String(c.init.body)).name === "bugs",
        ),
      ).toBe(true),
    );
    expect((await screen.findAllByText("bugs")).length).toBeGreaterThan(0);
  });

  it("blocks the weight save until the inputs sum to 100, then PUTs", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    mockFetch((url, init) => {
      calls.push({ url, init });
      if (init?.method === "PUT") return { method: MEASUREMENTS.method };
      return MEASUREMENTS;
    });
    renderSection();
    // Both weight cards save at sum=100 from the seeded values.
    const saves = await screen.findAllByRole("button", { name: en.weights.save });
    expect(saves).toHaveLength(2);
    for (const save of saves) {
      expect((save as HTMLButtonElement).disabled).toBe(false);
    }

    // Unbalancing the child weights disables the second save and warns.
    const weight = screen.getByLabelText(
      en.weights.weightFor.replace("{label}", "Grow revenue"),
    );
    fireEvent.change(weight, { target: { value: "90" } });
    expect(screen.getByText(en.weights.unbalanced)).toBeTruthy();
    expect(
      (screen.getAllByRole("button", { name: en.weights.save })[1] as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    fireEvent.change(weight, { target: { value: "60" } });

    fireEvent.click(screen.getAllByRole("button", { name: en.weights.save })[1]);
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.init?.method === "PUT" &&
            c.url === "/api/goals/g-entity/measurements" &&
            JSON.parse(String(c.init.body)).child_weights?.["g-child"] === 60,
        ),
      ).toBe(true),
    );
  });

  it("fills the weight inputs from Suggest", async () => {
    mockFetch((url) =>
      url.endsWith("/suggest")
        ? { weights: { revenue: 70, nps: 30 }, child_weights: { "g-child": 50, "g-c2": 50 } }
        : MEASUREMENTS,
    );
    renderSection();
    const suggests = await screen.findAllByRole("button", { name: en.weights.suggest });
    fireEvent.click(suggests[1]); // the children card's Suggest
    await waitFor(() =>
      expect(
        (screen.getByLabelText(
          en.weights.weightFor.replace("{label}", "Grow revenue"),
        ) as HTMLInputElement).value,
      ).toBe("50"),
    );
  });

  it("is read-only for a viewer — inputs disabled, no write controls", async () => {
    mockFetch(() => MEASUREMENTS);
    renderSection({ userId: "ada", isOwner: false, isViewer: true });
    expect((await screen.findAllByText("revenue")).length).toBeGreaterThan(0);
    expect(screen.getByText(en.readOnly)).toBeTruthy();
    expect(
      (screen.getByLabelText("Target for revenue") as HTMLInputElement).disabled,
    ).toBe(true);
    expect(screen.queryByRole("button", { name: en.weights.save })).toBeNull();
    expect(
      screen.queryByRole("button", { name: `+ ${en.metrics.add}` }),
    ).toBeNull();
  });

  it("shows the load error when the fetch fails", async () => {
    mockFetch(() => new Response(JSON.stringify({ detail: "nope" }), { status: 500 }));
    renderSection();
    expect(await screen.findByText("nope")).toBeTruthy();
  });
});
