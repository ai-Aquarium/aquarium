/**
 * BFF tests for `/api/clones/*` over the real Python-API client: FastAPI only
 * parses a JSON body model when the request says `application/json`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PATCH as originsPATCH } from "@/app/api/clones/[id]/origins/route";
import { POST as approvePOST } from "@/app/api/clones/[id]/approve/route";
import { POST as declinePOST } from "@/app/api/clones/[id]/decline/route";
import { POST as linksPOST } from "@/app/api/clones/[id]/link-decisions/route";
import { POST as retryPOST } from "@/app/api/clones/[id]/retry/route";
import { POST as startPOST } from "@/app/api/clones/route";
import { HermesApiClient } from "@/lib/api/client";
import type { Principal } from "@/types";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () => new HermesApiClient({ hermesToken: "t", baseUrl: "http://api.test" }),
}));

const ID = "clone_d30d8672c40a6ca6";
const ctx = { params: Promise.resolve({ id: ID }) };
const DECISIONS = [
  {
    target: "https://iana.org/help/example-domains",
    action: "replace",
    replacement: "#about",
    reason: "Keep on this page",
  },
];

function who(role: Principal["role"]): Principal {
  return { user_id: role, display: role, role, channels: [], is_owner: role === "owner" };
}

function req(body: unknown, method = "POST"): Request {
  return new Request("http://x/api/clones", { method, body: JSON.stringify(body) });
}

/** Answers as FastAPI does: a body that is not declared as JSON is a 422 with a list `detail`. */
const fastApi = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const sent = new Request(input, init);
  if (sent.headers.get("content-type") !== "application/json") {
    return Response.json(
      {
        detail: [
          { type: "model_attributes_type", loc: ["body"], msg: "Input should be a valid dictionary", input: "{}" },
        ],
      },
      { status: 422 },
    );
  }
  return Response.json({ received: await sent.json() });
});

beforeEach(() => {
  fastApi.mockClear();
  getPrincipal.mockResolvedValue(who("owner"));
  vi.stubGlobal("fetch", fastApi);
});

afterEach(() => vi.unstubAllGlobals());

describe("/api/clones BFF", () => {
  it.each([
    ["link-decisions", () => linksPOST(req({ decisions: DECISIONS }), ctx), { decisions: DECISIONS }],
    ["approve", () => approvePOST(req({}), ctx), {}],
    ["decline", () => declinePOST(req({ reason: "Not ours" }), ctx), { reason: "Not ours" }],
    ["retry", () => retryPOST(req({}), ctx), {}],
    [
      "origins",
      () => originsPATCH(req({ allowed_origins: ["https://example.com"] }, "PATCH"), ctx),
      { allowed_origins: ["https://example.com"] },
    ],
    [
      "start",
      () => startPOST(req({ source_urls: ["https://example.com/"], permission_confirmed: true })),
      { source_urls: ["https://example.com/"], permission_confirmed: true },
    ],
  ])("sends %s to Python as JSON", async (_name, call, received) => {
    const res = await call();
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ received });
  });

  it("refuses link decisions from members and signed-out callers before Python", async () => {
    for (const principal of [who("member"), who("viewer"), null]) {
      getPrincipal.mockResolvedValue(principal);
      expect((await linksPOST(req({ decisions: DECISIONS }), ctx)).status).toBe(principal ? 403 : 401);
    }
    expect(fastApi).not.toHaveBeenCalled();
  });

  it("turns a 422 list detail into a sentence", async () => {
    fastApi.mockResolvedValueOnce(
      Response.json(
        {
          detail: [
            { loc: ["body", "decisions", 0, "target"], msg: "Field required" },
            { loc: ["body"], msg: "Input should be a valid dictionary" },
          ],
        },
        { status: 422 },
      ),
    );
    const res = await linksPOST(req({ decisions: DECISIONS }), ctx);
    expect(res.status).toBe(422);
    expect((await res.json()).detail).toBe(
      "decisions.0.target: Field required; Input should be a valid dictionary",
    );
  });

  it("names the HTTP status when Python crashes without a detail", async () => {
    fastApi.mockResolvedValueOnce(new Response("Internal Server Error", { status: 500 }));
    const res = await linksPOST(req({ decisions: DECISIONS }), ctx);
    expect((await res.json()).detail).toContain("HTTP 500");
  });
});
