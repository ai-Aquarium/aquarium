import { notFound } from "next/navigation";

import { MobileShell } from "@/components/MobileShell";
import { RecordingDetail } from "@/components/recordings/RecordingDetail";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import { getT } from "@/i18n/server";
import { recordingTitle } from "@/lib/recordings/display";
import type { RecordingDetail as RecordingDetailData } from "@/lib/recordings/types";

// The recording is per-request data under the live principal.
export const dynamic = "force-dynamic";

/**
 * `/recordings/:id` — one capture in full. An upstream 404 covers both "no
 * such recording" and "not yours"; either way this renders not-found rather
 * than confirming the row exists.
 */
export default async function Page({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  await requirePrincipal();
  const t = await getT("recordings");
  const { id } = await params;

  let item: RecordingDetailData;
  try {
    const client = await apiClientForRequest();
    item = await client.request<RecordingDetailData>(
      `/api/recordings/${encodeURIComponent(id)}`,
    );
  } catch {
    notFound();
  }

  return (
    <MobileShell
      title={recordingTitle(item.title, item.started_at)}
      back={{ href: "/recordings", label: t("title") }}
      titleSrOnly
    >
      <RecordingDetail initial={item} />
    </MobileShell>
  );
}
