import { MobileShell } from "@/components/MobileShell";
import { RecordingsList } from "@/components/recordings/RecordingsList";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import { getT } from "@/i18n/server";
import type { RecordingsListResponse } from "@/lib/recordings/types";

// Reads the live principal (cookie) + this box's recordings per request.
export const dynamic = "force-dynamic";

const EMPTY: RecordingsListResponse = { recordings: [], total: 0 };

/**
 * **Recordings** — the audio archive: widget captures, imports, and
 * folder-pipeline drops, newest first. The URL carries the filters
 * (`?q=&source=&lang=&starred=`) so a shared link lands already filtered.
 */
export default async function Page({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  await requirePrincipal();
  const t = await getT("recordings");
  const params = await searchParams;
  const first = (key: string) => {
    const value = params[key];
    return (Array.isArray(value) ? value[0] : value) ?? undefined;
  };

  const qs = new URLSearchParams();
  for (const key of ["from", "to", "lang", "source", "q"] as const) {
    const value = first(key);
    if (value) qs.set(key, value);
  }
  if (first("starred") === "1" || first("starred") === "true") qs.set("starred", "1");
  qs.set("limit", "50");

  let data = EMPTY;
  let error: string | null = null;
  try {
    const client = await apiClientForRequest();
    data = await client.request<RecordingsListResponse>(`/api/recordings?${qs.toString()}`);
  } catch (err) {
    error = err instanceof Error ? err.message : "Failed to load recordings";
  }

  return (
    <MobileShell title={t("title")} subtitle={t("subtitle")}>
      {error ? (
        <div
          data-component="RecordingsPageError"
          className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 text-sm text-[var(--color-muted)]"
        >
          {t("loadError", { detail: error })}
        </div>
      ) : (
        <RecordingsList
          initial={data}
          filters={{
            q: first("q") ?? "",
            from: first("from") ?? "",
            to: first("to") ?? "",
            lang: first("lang") ?? "",
            source: first("source") ?? "",
            starred: qs.get("starred") === "1",
          }}
        />
      )}
    </MobileShell>
  );
}
