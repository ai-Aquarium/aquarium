// Bootstrap administrator user ID recorded when the app was scaffolded.
// Only this user ID is auto-promoted to super_user on first sign-in.
const RAW_BOOTSTRAP_ADMIN: string = {{rbac_bootstrap_admin}};
export const RBAC_BOOTSTRAP_ADMIN: string | null = RAW_BOOTSTRAP_ADMIN || null;
