import { afterEach, describe, expect, it, vi } from "vitest";

describe("db", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("shares one pool per database across module copies (Next.js chunks)", async () => {
    vi.stubEnv("DATABASE_URL", "postgres://app@127.0.0.1:1/app");
    const first = (await import("@/lib/db")).db();
    vi.resetModules();
    const second = (await import("@/lib/db")).db();
    expect(first).not.toBeNull();
    expect(second).toBe(first);
    expect(first?.options.max).toBeLessThan(5);
  });
});
