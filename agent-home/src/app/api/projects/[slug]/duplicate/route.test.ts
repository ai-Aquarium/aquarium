/**
 * BFF route tests for duplicating a project: principal gate, upstream
 * refusal passed through, and the optional `name` forwarded trimmed.
 */
import { describe, expect, it } from "vitest";
import { vi } from "vitest";

import { HermesApiError } from "@/lib/api/client";

const principalState: { principal: unknown } = { principal: { user_id: "leo" } };
const clientState: { client: unknown } = { client: null };

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: async () => principalState.principal,
  apiClientForRequest: async () => clientState.client,
}));

import { POST } from "./route";

function params(slug: string) {
  return { params: Promise.resolve({ slug }) };
}

function req(body: unknown): Request {
  return new Request("http://x/api/projects/digest/duplicate", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

describe("POST /api/projects/:slug/duplicate", () => {
  it("answers 401 without a session", async () => {
    principalState.principal = null;
    const res = await POST(req({}), params("digest"));
    expect(res.status).toBe(401);
  });

  it("forwards the upstream's refusal", async () => {
    principalState.principal = { user_id: "vic" };
    clientState.client = {
      duplicateProject: async () => {
        throw new HermesApiError(403, "POST /duplicate", { detail: "not permitted" });
      },
    };
    const res = await POST(req({}), params("digest"));
    expect(res.status).toBe(403);
  });

  it("forwards the name and returns the new row", async () => {
    principalState.principal = { user_id: "leo" };
    const calls: Array<[string, string | undefined]> = [];
    clientState.client = {
      duplicateProject: async (slug: string, name?: string) => {
        calls.push([slug, name]);
        return { slug: "digest-2", status: "planning" };
      },
    };
    const res = await POST(req({ name: "  Auction 111826  " }), params("digest"));
    expect(res.status).toBe(200);
    expect(calls).toEqual([["digest", "Auction 111826"]]);
    expect(await res.json()).toEqual({ slug: "digest-2", status: "planning" });
  });
});
