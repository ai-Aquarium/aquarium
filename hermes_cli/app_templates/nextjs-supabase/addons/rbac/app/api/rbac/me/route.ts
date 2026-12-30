import { NextResponse } from "next/server";
import { getUser } from "@/lib/auth";
import { resolveAccess } from "@/lib/rbac";

export async function GET() {
  const access = await resolveAccess(await getUser());
  if (!access) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  return NextResponse.json({
    userId: access.userId,
    displayName: access.displayName,
    roleCode: access.roleCode,
    roleName: access.roleName,
    superUser: access.superUser,
    isActive: access.isActive,
    permissions: Array.from(access.permissions),
    allowedScopes: access.allowedScopes,
  });
}
