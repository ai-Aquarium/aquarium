import Link from "next/link";
import { APP_NAME } from "@/app.config.mjs";
import { getUser } from "@/lib/auth";
import { isActiveSuperUser, resolveAccess } from "@/lib/rbac";

export const dynamic = "force-dynamic";

export default async function AppHome() {
  const user = await getUser();
  const access = await resolveAccess(user);

  return (
    <main data-component="AppHome" style={{ padding: "2rem", fontFamily: "system-ui, sans-serif" }}>
      <h1>{APP_NAME}</h1>
      <p>
        {access
          ? `Signed in as ${access.displayName} (${access.roleName}${access.isActive ? "" : " — inactive"}).`
          : "Not signed in."}
      </p>
      {isActiveSuperUser(access) && (
        <p style={{ marginTop: "0.75rem" }}>
          <Link href="/admin/access">Manage Access Control (RBAC)</Link>
        </p>
      )}
    </main>
  );
}
