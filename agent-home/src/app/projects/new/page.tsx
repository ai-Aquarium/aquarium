import { MobileShell } from "@/components/MobileShell";
import { NewProjectForm } from "@/components/projects/NewProjectForm";
import { NewProjectStart } from "@/components/projects/templates/NewProjectStart";
import { InfoTip } from "@/components/ui/InfoTip";
import { getT } from "@/i18n/server";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import type { ProjectTemplate } from "@/types";

// Reads the live principal per request — never at build time.
export const dynamic = "force-dynamic";

/**
 * **New project** — blank (the four-step create form, §13) or from a
 * project template (`?template=` opens on one).
 *
 * A server-rendered route, not a modal: the two mandatory Markdown-ish
 * fields need room, and a refused submit must be linkable and reloadable
 * without losing what was typed. The host profile is fixed to the profile
 * serving this request — the Projects page addresses one `HERMES_HOME`,
 * and a create form that names another would file the record where the
 * caller cannot see it.
 */
export default async function Page({
  searchParams,
}: {
  searchParams: Promise<{ template?: string }>;
}) {
  await requirePrincipal();
  const t = await getT("projects");
  const { template } = await searchParams;
  let templates: ProjectTemplate[] = [];
  let templatesError: string | null = null;
  try {
    templates = (await (await apiClientForRequest()).projectTemplates()).items;
  } catch {
    templatesError = "Templates could not be loaded. A blank project still works.";
  }
  return (
    <MobileShell
      title={t("newProject")}
      subtitle={t("wizard.subtitle")}
      info={<InfoTip label={t("wizard.infoLabel")}>{t("wizard.info")}</InfoTip>}
    >
      <NewProjectStart
        templates={templates}
        initialTemplate={template ?? null}
        error={templatesError}
        blank={<NewProjectForm servingProfile="default" />}
      />
    </MobileShell>
  );
}
