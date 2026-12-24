import { readFileSync } from "node:fs";
import { join } from "node:path";
import { runInNewContext } from "node:vm";

import { describe, expect, it } from "vitest";

const ORIGIN = "https://home.example.com";

function loadFetchHandler(): (event: unknown) => void {
  const listeners: Record<string, (event: unknown) => void> = {};
  const self = {
    location: { origin: ORIGIN },
    addEventListener: (type: string, fn: (event: unknown) => void) => {
      listeners[type] = fn;
    },
    skipWaiting: () => undefined,
    clients: { claim: () => Promise.resolve() },
  };
  runInNewContext(readFileSync(join(process.cwd(), "public", "sw.js"), "utf8"), {
    self,
    URL,
    caches: { open: () => Promise.resolve(), match: () => Promise.resolve(), keys: () => Promise.resolve([]) },
    fetch: () => Promise.resolve(new Response("")),
    Response,
    Promise,
  });
  return listeners.fetch;
}

function navigate(path: string): boolean {
  let handled = false;
  loadFetchHandler()({
    request: { method: "GET", mode: "navigate", url: `${ORIGIN}${path}` },
    respondWith: () => {
      handled = true;
    },
  });
  return handled;
}

describe("agent-home service worker and local apps", () => {
  it("leaves page loads of /apps and /apps-dev to the browser", () => {
    for (const path of ["/apps/notes/", "/apps-dev/notes/board", "/apps", "/apps-dev"]) {
      expect(navigate(path), path).toBe(false);
    }
  });

  it("still handles agent-home's own page loads", () => {
    expect(navigate("/chat")).toBe(true);
    expect(navigate("/appsfoo")).toBe(true);
  });
});
