-- Generic in-app RBAC schema for {{name}} (structural only — zero dynamic user data).
-- Keeps Aquarium SSO (or Supabase Auth) for authentication while enforcing
-- role-based, per-user override, scope-based, and field-level access control.

CREATE TABLE IF NOT EXISTS rbac_roles (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  default_permissions TEXT[] NOT NULL DEFAULT '{}',
  default_scopes TEXT[] NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rbac_users (
  aquarium_user_id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL DEFAULT '',
  role_code TEXT REFERENCES rbac_roles(code) ON DELETE SET NULL,
  super_user BOOLEAN NOT NULL DEFAULT false,
  is_active BOOLEAN NOT NULL DEFAULT true,
  allowed_scopes TEXT[] NOT NULL DEFAULT '{}',
  last_seen_at TIMESTAMPTZ,
  last_action TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rbac_user_permissions (
  aquarium_user_id TEXT NOT NULL REFERENCES rbac_users(aquarium_user_id) ON DELETE CASCADE,
  permission TEXT NOT NULL,
  granted BOOLEAN NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (aquarium_user_id, permission)
);

CREATE TABLE IF NOT EXISTS rbac_audit_logs (
  id BIGSERIAL PRIMARY KEY,
  aquarium_user_id TEXT NOT NULL,
  user_name TEXT NOT NULL DEFAULT '',
  resource TEXT NOT NULL,
  resource_id TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL,
  details JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_rbac_audit_logs_created_at ON rbac_audit_logs (created_at DESC);

-- Structural starter role templates (customize or replace per app/clone):
INSERT INTO rbac_roles (code, name, description, default_permissions, default_scopes)
VALUES
  ('admin', 'Administrator', 'Full access to all application resources and access control.', ARRAY['*'], '{}'),
  ('editor', 'Editor', 'Standard read/write access to application records.', ARRAY['records:read', 'records:write', 'records:export'], '{}'),
  ('viewer', 'Viewer', 'Read-only access to application records.', ARRAY['records:read'], '{}')
ON CONFLICT (code) DO NOTHING;
