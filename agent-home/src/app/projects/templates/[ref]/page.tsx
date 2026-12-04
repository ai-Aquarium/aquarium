import { notFound } from "next/navigation";

import { MobileShell } from "@/components/MobileShell";
import { TemplateDetail } from "@/components/projects/templates/TemplateDetail";
import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import type { ProjectTemplateDetail } from "@/types";

export const dynamic = "force-dynamic";

/** A project template's page (screen B): its method, versions and use. */
export default async function Page({ params }: { params: Promise<{ ref: string }> }) {
  await requirePrincipal();
  const { ref } = await params;
  const client = await apiClientForRequest();
  let template: ProjectTemplateDetail | null = null;
  let message = "";
  try {
    template = await client.projectTemplate(decodeURIComponent(ref));
  } catch (err) {
    if (err instanceof HermesApiError && err.status === 404) notFound();
    message = err instanceof Error ? err.message : "Failed to load the template";
  }
  if (!template) {
    return (
      <MobileShell title="Project template" back={{ href: "/projects", label: "Projects" }} wide>
        <div className="rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4 text-sm text-[var(--color-danger)]">
          {message}
        </div>
      </MobileShell>
    );
  }
  return (
    <MobileShell
      title={template.name}
      back={{ href: `/profiles/${encodeURIComponent(template.owner_profile)}`, label: template.owner_profile }}
      wide
    >
      <TemplateDetail template={template} />
    </MobileShell>
  );
}
