import { basePath } from "@/app.config.mjs";
import { db } from "@/lib/db";
import ProtectedPage from "@/app/components/protected-page";
import AccessManager from "./access-manager";

export const dynamic = "force-dynamic";

export default async function Page() {
  return (
    <ProtectedPage componentName="AccessAdminPage" superOnly>
      {async () => {
        const pool = db();
        const [users, roles, overrides] = pool
          ? await Promise.all([
              pool
                .query(
                  `SELECT aquarium_user_id, display_name, role_code, super_user, is_active, allowed_scopes
                   FROM rbac_users ORDER BY created_at ASC`,
                )
                .then((r) => r.rows),
              pool
                .query(`SELECT code, name, description, default_permissions, default_scopes FROM rbac_roles ORDER BY code`)
                .then((r) => r.rows),
              pool
                .query(`SELECT aquarium_user_id, permission, granted FROM rbac_user_permissions ORDER BY aquarium_user_id, permission`)
                .then((r) => r.rows),
            ])
          : [[], [], []];

        return (
          <AccessManager
            apiBase={basePath()}
            initialUsers={users}
            initialRoles={roles}
            initialOverrides={overrides}
          />
        );
      }}
    </ProtectedPage>
  );
}
