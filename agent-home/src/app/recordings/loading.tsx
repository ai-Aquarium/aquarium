import { MobileShell } from "@/components/MobileShell";
import { PageSkeleton } from "@/components/ui/PageSkeleton";

/** Route-level loading UI for **Recordings**. */
export default function Loading() {
  return (
    <MobileShell title="Recordings">
      <PageSkeleton rows={5} />
    </MobileShell>
  );
}
