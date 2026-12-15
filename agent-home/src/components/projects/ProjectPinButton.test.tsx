// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetProjectPinsCache } from "@/lib/projects/pins";
import { ProjectPinButton } from "./ProjectPinButton";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("ProjectPinButton", () => {
  beforeEach(() => resetProjectPinsCache());
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("pins at the end of the list, then unpins, sharing one read across buttons", async () => {
    const calls: { method: string; body?: unknown }[] = [];
    let saved = ["other"];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) => {
        const method = init?.method ?? "GET";
        const body = init?.body ? JSON.parse(String(init.body)) : undefined;
        calls.push({ method, body });
        if (method === "PUT") saved = (body as { pins: string[] }).pins;
        return json({ pins: saved, projects: [] });
      }),
    );
    render(
      <>
        <ProjectPinButton projectId="p8" name="GP report" />
        <ProjectPinButton projectId="other" name="Other" />
      </>,
    );
    const pin = await screen.findByRole("button", { name: "Pin GP report to Home" });
    expect(calls.filter((c) => c.method === "GET")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Unpin Other from Home" }).getAttribute("aria-pressed")).toBe("true");

    await act(async () => fireEvent.click(pin));
    await waitFor(() => expect(calls.at(-1)).toEqual({ method: "PUT", body: { pins: ["other", "p8"] } }));
    const unpin = await screen.findByRole("button", { name: "Unpin GP report from Home" });

    await act(async () => fireEvent.click(unpin));
    await waitFor(() => expect(calls.at(-1)).toEqual({ method: "PUT", body: { pins: ["other"] } }));
    await screen.findByRole("button", { name: "Pin GP report to Home" });
  });

  it("keeps both pins when two projects are pinned before the first save returns", async () => {
    const puts: string[][] = [];
    let saved: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) => {
        if (init?.method === "PUT") {
          const pins = (JSON.parse(String(init.body)) as { pins: string[] }).pins;
          puts.push(pins);
          await new Promise((resolve) => setTimeout(resolve, 10));
          saved = pins;
        }
        return json({ pins: saved, projects: [] });
      }),
    );
    render(
      <>
        <ProjectPinButton projectId="a" name="A" />
        <ProjectPinButton projectId="b" name="B" />
      </>,
    );
    const pinA = await screen.findByRole("button", { name: "Pin A to Home" });
    const pinB = screen.getByRole("button", { name: "Pin B to Home" });
    await act(async () => {
      fireEvent.click(pinA);
      fireEvent.click(pinB);
    });
    await waitFor(() => expect(puts).toEqual([["a"], ["a", "b"]]));
    await screen.findByRole("button", { name: "Unpin B from Home" });
    expect(screen.getByRole("button", { name: "Unpin A from Home" })).toBeTruthy();
  });

  it("keeps a project pinned when two of its Pin buttons are clicked before the first save returns", async () => {
    const puts: string[][] = [];
    let saved: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) => {
        if (init?.method === "PUT") {
          const pins = (JSON.parse(String(init.body)) as { pins: string[] }).pins;
          puts.push(pins);
          await new Promise((resolve) => setTimeout(resolve, 10));
          saved = pins;
        }
        return json({ pins: saved, projects: [] });
      }),
    );
    render(
      <>
        <ProjectPinButton projectId="a" name="A" />
        <ProjectPinButton projectId="a" name="A" />
      </>,
    );
    await screen.findAllByRole("button", { name: "Pin A to Home" });
    const [card, header] = screen.getAllByRole("button", { name: "Pin A to Home" });
    await act(async () => {
      fireEvent.click(card);
      fireEvent.click(header);
    });
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Unpin A from Home" })).toHaveLength(2));
    expect(puts).toEqual([["a"]]);
  });

  it("stays hidden when the server has no project pins", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({}, 404)));
    const { container } = render(<ProjectPinButton projectId="p8" name="GP report" />);
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
    expect(container.querySelector("button")).toBeNull();
  });
});
