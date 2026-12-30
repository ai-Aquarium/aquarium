import { NextResponse } from "next/server";
import { getUser } from "@/lib/auth";
import { db } from "@/lib/db";
import { isActiveSuperUser, logAudit, resolveAccess } from "@/lib/rbac";

export async function GET() {
  const access = await resolveAccess(await getUser());
  if (!access) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  if (!isActiveSuperUser(access)) {
    return NextResponse.json({ error: "Forbidden: active super_user required" }, { status: 403 });
  }

  const pool = db();
  if (!pool) return NextResponse.json({ roles: [] });
  const res = await pool.query(
    `SELECT code, name, description, default_permissions, default_scopes FROM rbac_roles ORDER BY code`,
  );
  return NextResponse.json({ roles: res.rows });
}

export async function PATCH(request: Request) {
  const access = await resolveAccess(await getUser());
  if (!access) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  if (!isActiveSuperUser(access)) {
    return NextResponse.json({ error: "Forbidden: active super_user required" }, { status: 403 });
  }

  const body = (await request.json()) as {
    code?: string;
    name?: string;
    description?: string;
    default_permissions?: string[];
    default_scopes?: string[];
  };
  if (!body.code) return NextResponse.json({ error: "code is required" }, { status: 400 });

  const pool = db();
  if (!pool) return NextResponse.json({ error: "Database unavailable" }, { status: 503 });

  const perms = Array.isArray(body.default_permissions) ? body.default_permissions : [];
  const scopes = Array.isArray(body.default_scopes) ? body.default_scopes : [];

  await pool.query(
    `INSERT INTO rbac_roles (code, name, description, default_permissions, default_scopes)
     VALUES ($1, $2, $3, $4::text[], $5::text[])
     ON CONFLICT (code) DO UPDATE
     SET name = COALESCE(NULLIF($2, ''), rbac_roles.name),
         description = COALESCE($3, rbac_roles.description),
         default_permissions = $4::text[],
         default_scopes = $5::text[],
         updated_at = now()`,
    [body.code, body.name || body.code, body.description ?? "", perms, scopes],
  );

  await logAudit(access.userId, access.displayName, "RBAC_ROLE", body.code, "UPSERT_ROLE", {
    permission_count: perms.length,
    scopes,
  });
  return NextResponse.json({ ok: true });
}
