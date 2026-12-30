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
  if (!pool) return NextResponse.json({ users: [] });
  const res = await pool.query(
    `SELECT u.aquarium_user_id, u.display_name, u.role_code, r.name AS role_name,
            u.super_user, u.is_active, u.allowed_scopes, u.last_seen_at, u.last_action
     FROM rbac_users u
     LEFT JOIN rbac_roles r ON r.code = u.role_code
     ORDER BY u.created_at ASC`,
  );
  return NextResponse.json({ users: res.rows });
}

export async function PATCH(request: Request) {
  const access = await resolveAccess(await getUser());
  if (!access) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  if (!isActiveSuperUser(access)) {
    return NextResponse.json({ error: "Forbidden: active super_user required" }, { status: 403 });
  }

  const body = (await request.json()) as {
    aquarium_user_id?: string;
    role_code?: string | null;
    super_user?: boolean;
    is_active?: boolean;
    allowed_scopes?: string[];
    overrides?: Array<{ permission: string; granted: boolean }>;
  };
  if (!body.aquarium_user_id) {
    return NextResponse.json({ error: "aquarium_user_id is required" }, { status: 400 });
  }

  const pool = db();
  if (!pool) return NextResponse.json({ error: "Database unavailable" }, { status: 503 });

  const client = await pool.connect();
  try {
    await client.query("BEGIN");

    if (body.super_user === false || body.is_active === false) {
      const activeSupers = await client.query<{ aquarium_user_id: string }>(
        `SELECT aquarium_user_id FROM rbac_users WHERE super_user = true AND is_active = true FOR UPDATE`,
      );
      const remaining = activeSupers.rows.filter((r) => r.aquarium_user_id !== body.aquarium_user_id);
      if (remaining.length === 0) {
        await client.query("ROLLBACK");
        return NextResponse.json(
          { error: "Cannot demote or deactivate the last active super user." },
          { status: 400 },
        );
      }
    }

    await client.query(
      `UPDATE rbac_users
       SET role_code = $2,
           super_user = COALESCE($3, super_user),
           is_active = COALESCE($4, is_active),
           allowed_scopes = COALESCE($5::text[], allowed_scopes),
           updated_at = now()
       WHERE aquarium_user_id = $1`,
      [
        body.aquarium_user_id,
        body.role_code || null,
        typeof body.super_user === "boolean" ? body.super_user : null,
        typeof body.is_active === "boolean" ? body.is_active : null,
        Array.isArray(body.allowed_scopes) ? body.allowed_scopes : null,
      ],
    );

    if (Array.isArray(body.overrides)) {
      await client.query(`DELETE FROM rbac_user_permissions WHERE aquarium_user_id = $1`, [
        body.aquarium_user_id,
      ]);
      for (const ov of body.overrides) {
        if (!ov.permission) continue;
        await client.query(
          `INSERT INTO rbac_user_permissions (aquarium_user_id, permission, granted)
           VALUES ($1, $2, $3)
           ON CONFLICT (aquarium_user_id, permission) DO UPDATE SET granted = excluded.granted`,
          [body.aquarium_user_id, ov.permission, Boolean(ov.granted)],
        );
      }
    }

    await client.query("COMMIT");
  } catch (err) {
    await client.query("ROLLBACK").catch(() => {});
    throw err;
  } finally {
    client.release();
  }

  await logAudit(access.userId, access.displayName, "RBAC_USER", body.aquarium_user_id, "UPDATE_USER", {
    role_code: body.role_code ?? null,
    super_user: body.super_user,
    is_active: body.is_active,
  });
  return NextResponse.json({ ok: true });
}
