import type { ReactNode } from "react";
import { hasPermission, isActiveSuperUser, resolveAccess, type EffectiveAccess } from "@/lib/rbac";
import { getUser } from "@/lib/auth";
import AccessDenied from "./access-denied";

export interface ProtectedPageProps {
  componentName: string;
  permission?: string;
  superOnly?: boolean;
  children: (access: EffectiveAccess) => ReactNode;
}

export default async function ProtectedPage({
  componentName,
  permission,
  superOnly = false,
  children,
}: ProtectedPageProps) {
  const access = await resolveAccess(await getUser());

  if (!access || !access.isActive) {
    return (
      <div data-component={componentName}>
        <AccessDenied required={superOnly ? "super_user" : permission || "authenticated"} />
      </div>
    );
  }
  if (superOnly && !isActiveSuperUser(access)) {
    return (
      <div data-component={componentName}>
        <AccessDenied required="super_user" />
      </div>
    );
  }
  if (permission && !hasPermission(access, permission)) {
    return (
      <div data-component={componentName}>
        <AccessDenied required={permission} />
      </div>
    );
  }

  return <div data-component={componentName}>{children(access)}</div>;
}
