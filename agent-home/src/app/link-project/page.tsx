import { ProjectLinkPicker } from "@/components/projects/ProjectLinkPicker";
import { requirePrincipal } from "@/lib/auth/principal";

export const dynamic = "force-dynamic";

export default async function LinkProjectPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  await requirePrincipal();
  const sp = await searchParams;
  const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] ?? "" : v ?? "");

  return (
    <ProjectLinkPicker
      app={first(sp.app)}
      item={first(sp.item)}
      name={first(sp.name)}
      returnUrl={first(sp.return)}
    />
  );
}
