// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HostingConnections } from "@/components/settings/HostingConnections";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("HostingConnections", () => {
  it("lists only hosting credential kinds with Not materialized badge", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          credentials: [
            {
              owner_user_id: "u1",
              provider: "google",
              name: "alice@example.com",
              kind: "google-oauth2",
              visibility: "private:u1",
              services: ["email"],
              payload: {},
            },
            {
              owner_user_id: "u1",
              provider: "railway",
              name: "railway-own",
              kind: "railway-token",
              visibility: "private:u1",
              services: [],
              payload: { workspace_id: "ws_123", label: "Prod runners" },
            },
          ],
        }),
      ),
    );

    render(<HostingConnections />);

    await waitFor(() => {
      expect(screen.getByText("railway-own")).toBeTruthy();
    });
    expect(screen.queryByText("alice@example.com")).toBeNull();
    expect(screen.getByText("Not materialized")).toBeTruthy();
    expect(screen.getByText(/Prod runners/)).toBeTruthy();
  });

  it("saves a new hosting credential via PUT /api/credentials/{provider}/{name}", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify({ credentials: [] })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true })))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            credentials: [
              {
                owner_user_id: "u1",
                provider: "vercel",
                name: "vercel-prod",
                kind: "vercel-token",
                visibility: "private:u1",
                services: [],
                payload: { team_id: "team_1" },
              },
            ],
          }),
        ),
      );

    render(<HostingConnections />);
    await waitFor(() => {
      expect(screen.getByText("No hosting providers connected yet.")).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "Connect hosting provider" }));
    fireEvent.change(screen.getByPlaceholderText("e.g. vercel-own"), {
      target: { value: "vercel-prod" },
    });
    fireEvent.change(
      screen.getByPlaceholderText("Paste token (stored redacted, never shown again)"),
      { target: { value: "vcp_secret_123" } },
    );
    fireEvent.change(screen.getByPlaceholderText("team_..."), {
      target: { value: "team_1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save credential" }));

    await waitFor(() => {
      expect(screen.getByText("vercel-prod")).toBeTruthy();
    });
    const putCall = fetchSpy.mock.calls.find(
      ([url, init]) =>
        String(url) === "/api/credentials/vercel/vercel-prod" &&
        init?.method === "PUT",
    );
    expect(putCall).toBeTruthy();
    const sent = JSON.parse(String(putCall?.[1]?.body));
    expect(sent.kind).toBe("vercel-token");
    expect(sent.payload).toEqual({ token: "vcp_secret_123", team_id: "team_1" });
  });

  it("refuses to silently overwrite an existing owned credential of the same provider and name", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          credentials: [
            {
              owner_user_id: "u1",
              provider: "vercel",
              name: "vercel-prod",
              kind: "vercel-token",
              visibility: "private:u1",
              services: [],
              payload: {},
            },
          ],
        }),
      ),
    );

    render(<HostingConnections userId="u1" />);
    await waitFor(() => {
      expect(screen.getByText("vercel-prod")).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "Connect hosting provider" }));
    fireEvent.change(screen.getByPlaceholderText("e.g. vercel-own"), {
      target: { value: "vercel-prod" },
    });
    fireEvent.change(
      screen.getByPlaceholderText("Paste token (stored redacted, never shown again)"),
      { target: { value: "vcp_new_token" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Save credential" }));

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain("already exists");
    });
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("hides Disconnect on another user's shared credential", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          credentials: [
            {
              owner_user_id: "u1",
              provider: "vercel",
              name: "mine",
              kind: "vercel-token",
              visibility: "private:u1",
              services: [],
              payload: {},
            },
            {
              owner_user_id: "u2",
              provider: "vercel",
              name: "shared-team",
              kind: "vercel-token",
              visibility: "shared",
              services: [],
              payload: {},
            },
          ],
        }),
      ),
    );

    render(<HostingConnections userId="u1" />);
    await waitFor(() => {
      expect(screen.getByText("shared-team")).toBeTruthy();
    });
    expect(screen.getByRole("button", { name: "Disconnect mine" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Disconnect shared-team" })).toBeNull();
    expect(screen.getByText("Shared")).toBeTruthy();
  });
});
