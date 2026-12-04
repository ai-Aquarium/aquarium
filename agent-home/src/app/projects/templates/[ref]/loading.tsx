import { MobileShell } from "@/components/MobileShell";
import { PageSkeleton } from "@/components/ui/PageSkeleton";

export default function Loading() {
  return (
    <MobileShell title="Project template" wide>
      <PageSkeleton rows={6} />
    </MobileShell>
  );
}
