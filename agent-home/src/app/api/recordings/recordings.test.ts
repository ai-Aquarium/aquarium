/**
 * BFF tests for `/api/recordings/*` — the frozen contract's thin forwards:
 * query strings pass through, statuses are preserved (201 start, 204
 * abort/delete), and the raw-body routes carry content-type verbatim so the
 * multipart boundary survives.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HermesApiClient } from "@/lib/api/client";
import type { Principal } from "@/types";

import { DELETE as recDELETE, GET as recGET, PATCH as recPATCH } from "./[id]/route";
import { POST as abortPOST } from "./[id]/abort/route";
import { GET as audioGET } from "./[id]/audio/route";
import { POST as finalizePOST } from "./[id]/finalize/route";
import { POST as segmentsPOST } from "./[id]/segments/route";
import { POST as importPOST } from "./import/route";
import { GET as listGET, POST as startPOST } from "./route";

const getPrincipal = vi.fn<() => Promise<Principal | null>>();

vi.mock("@/lib/auth/principal", () => ({
  getPrincipal: () => getPrincipal(),
  apiClientForRequest: async () =>
    new HermesApiClient({ hermesToken: "t", baseUrl: "http://api.test" }),
}));

// The raw-passthrough helper resolves the session itself; keep it off
// next/headers cookies() (unavailable under vitest's node environment).
vi.mock("@/lib/auth/session", () => ({
  readSession: async () => ({ hermesToken: "t", principal: null, profile: "default" }),
}));

const ID = "rec_01ARZ3NDEKTSV4RRFFQ69G5FAV";
const ctx = { params: Promise.resolve({ id: ID }) };

function who(role: Principal["role"]): Principal {
  return { user_id: role, display: role, role, channels: [], is_owner: role === "owner" };
}

const upstream = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const req = new Request(input, init);
  const url = new URL(req.url);
  if (req.method === "GET" && url.pathname === "/api/recordings") {
    return Response.json({
      recordings: [],
      total: 0,
      echo: Object.fromEntries(url.searchParams),
    });
  }
  if (req.method === "POST" && url.pathname === "/api/recordings") {
    return Response.json(
      { id: ID, status: "recording", started_at: "2027-01-02T10:00:00Z", echo: await req.json() },
      { status: 201 },
    );
  }
  if (url.pathname.endsWith("/segments")) {
    return Response.json({
      segments: [],
      echoType: req.headers.get("content-type"),
      echoBytes: (await req.arrayBuffer()).byteLength,
    });
  }
  if (url.pathname.endsWith("/finalize")) {
    return Response.json({ id: ID, status: "ready", duration_s: 12.3, segment_count: 3 });
  }
  if (url.pathname.endsWith("/abort")) return new Response(null, { status: 204 });
  if (url.pathname.endsWith("/audio")) {
    return new Response("bytes", {
      status: 200,
      headers: { "content-type": "audio/webm", "accept-ranges": "bytes" },
    });
  }
  if (url.pathname.endsWith("/import")) {
    return Response.json({ id: ID, status: "processing" }, { status: 200 });
  }
  if (req.method === "GET") {
    return Response.json({ id: ID, status: "ready", audio_url: `/api/recordings/${ID}/audio`, segments: [] });
  }
  if (req.method === "PATCH") {
    return Response.json({ id: ID, echo: await req.json() });
  }
  if (req.method === "DELETE") return new Response(null, { status: 204 });
  return Response.json({ error: "unmatched" }, { status: 500 });
});

beforeEach(() => {
  upstream.mockClear();
  getPrincipal.mockResolvedValue(who("owner"));
  vi.stubGlobal("fetch", upstream);
});

afterEach(() => vi.unstubAllGlobals());

describe("/api/recordings BFF", () => {
  it("GET forwards the list query verbatim", async () => {
    const res = await listGET(
      new Request("http://x/api/recordings?q=call&starred=1&lang=yue&limit=25&offset=50"),
    );
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.echo).toMatchObject({ q: "call", starred: "1", lang: "yue", limit: "25", offset: "50" });
  });

  it("POST start answers 201 with the session shape", async () => {
    const res = await startPOST(
      new Request("http://x/api/recordings", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ source: "widget", language_hint: "yue" }),
      }),
    );
    expect(res.status).toBe(201);
    const body = await res.json();
    expect(body).toMatchObject({ id: ID, status: "recording" });
    expect(body.echo).toMatchObject({ source: "widget", language_hint: "yue" });
  });

  it("rejects a malformed recording id before hitting upstream", async () => {
    const res = await recGET(new Request("http://x"), {
      params: Promise.resolve({ id: "nope" }),
    });
    expect(res.status).toBe(400);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("GET detail, PATCH and DELETE forward to /api/recordings/{id}", async () => {
    const detail = await recGET(new Request("http://x"), ctx);
    expect(detail.status).toBe(200);
    expect(await detail.json()).toMatchObject({ id: ID, segments: [] });

    const patched = await recPATCH(
      new Request("http://x", {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ title: "Vicky call", starred: true }),
      }),
      ctx,
    );
    expect(await patched.json()).toMatchObject({ echo: { title: "Vicky call", starred: true } });

    const removed = await recDELETE(new Request("http://x", { method: "DELETE" }), ctx);
    expect(removed.status).toBe(204);
  });

  it("segments POST forwards the raw body + content-type verbatim", async () => {
    const boundary = "----vitest-boundary";
    const res = await segmentsPOST(
      new Request("http://x/api/recordings/x/segments", {
        method: "POST",
        headers: { "content-type": `multipart/form-data; boundary=${boundary}` },
        body: `--${boundary}\r\nx\r\n--${boundary}--\r\n`,
      }),
      ctx,
    );
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.echoType).toBe(`multipart/form-data; boundary=${boundary}`);
    expect(body.echoBytes).toBeGreaterThan(0);
  });

  it("segments POST rejects a content type the contract does not allow", async () => {
    const res = await segmentsPOST(
      new Request("http://x", {
        method: "POST",
        headers: { "content-type": "text/plain" },
        body: "nope",
      }),
      ctx,
    );
    expect(res.status).toBe(400);
  });

  it("finalize POST returns the ready shape; abort answers 204", async () => {
    const fin = await finalizePOST(
      new Request("http://x", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ duration_s: 12.3 }),
      }),
      ctx,
    );
    expect(await fin.json()).toMatchObject({ status: "ready", segment_count: 3 });

    const abort = await abortPOST(new Request("http://x", { method: "POST" }), ctx);
    expect(abort.status).toBe(204);
  });

  it("audio GET proxies bytes and forwards Range", async () => {
    const res = await audioGET(
      new Request("http://x", { headers: { range: "bytes=0-99" } }),
      ctx,
    );
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("audio/webm");
    expect(await res.text()).toBe("bytes");
  });

  it("import POST forwards multipart and returns the processing shape", async () => {
    const form = new FormData();
    form.append("file", new Blob(["RIFF"], { type: "audio/wav" }), "memo.wav");
    const res = await importPOST(new Request("http://x/api/recordings/import", {
      method: "POST",
      body: form,
    }));
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ id: ID, status: "processing" });
  });

  it("answers 401 signed out", async () => {
    getPrincipal.mockResolvedValue(null);
    const res = await listGET(new Request("http://x/api/recordings"));
    expect(res.status).toBe(401);
    expect(upstream).not.toHaveBeenCalled();
  });
});
