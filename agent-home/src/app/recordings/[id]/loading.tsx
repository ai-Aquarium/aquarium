import { MobileShell } from "@/components/MobileShell";
import { PageSkeleton } from "@/components/ui/PageSkeleton";

/** Route-level loading UI for one recording. */
export default function Loading() {
  return (
    <MobileShell title="Recording">
      <PageSkeleton rows={5} />
    </MobileShell>
  );
}
