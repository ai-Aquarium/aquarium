import { Pool } from "pg";
import { secret } from "./env";

export interface Queryable {
  query(text: string, values?: unknown[]): Promise<{ rows: Record<string, unknown>[] }>;
}

// Next.js bundles server components, route handlers and server actions into
// separate chunks, each with its own copy of this module. Keep the pools on
// globalThis so the process opens one pool per database, not one per chunk.
const shared = globalThis as typeof globalThis & { __appDbPools?: Map<string, Pool> };
const pools = (shared.__appDbPools ??= new Map<string, Pool>());

function pool(url: string): Pool {
  let current = pools.get(url);
  if (!current) {
    current = new Pool({
      connectionString: url,
      // Below the role's connection limit (5), leaving room for a migration or psql.
      max: 4,
      idleTimeoutMillis: 30_000,
      connectionTimeoutMillis: 2_000,
    });
    // An idle client dying (database restart, network blip) must not crash the
    // process; pg drops the broken client and the next query reconnects.
    current.on("error", (err) => console.error("db pool error:", err.message));
    pools.set(url, current);
  }
  return current;
}

/** The app's read-write database, or null when the app has none configured. */
export function db(): Pool | null {
  const url = secret("DATABASE_URL");
  return url ? pool(url) : null;
}

/** The read-only role (falls back to the read-write DSN; callers still use a READ ONLY transaction). */
export function readOnlyDb(): Pool | null {
  const url = secret("DATABASE_URL_RO") ?? secret("DATABASE_URL");
  return url ? pool(url) : null;
}
