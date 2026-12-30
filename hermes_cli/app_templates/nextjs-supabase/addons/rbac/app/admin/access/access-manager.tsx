"use client";
import { useState } from "react";

interface RoleRow {
  code: string;
  name: string;
  description: string;
  default_permissions: string[];
  default_scopes: string[];
}

interface UserRow {
  aquarium_user_id: string;
  display_name: string;
  role_code: string | null;
  super_user: boolean;
  is_active: boolean;
  allowed_scopes: string[];
}

interface OverrideRow {
  aquarium_user_id: string;
  permission: string;
  granted: boolean;
}

function parseCommaList(raw: string): string[] {
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function parseOverrides(raw: string): Array<{ permission: string; granted: boolean }> {
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean)
    .map((tok) =>
      tok.startsWith("-")
        ? { permission: tok.slice(1).trim(), granted: false }
        : { permission: tok.replace(/^\+/, "").trim(), granted: true },
    )
    .filter((o) => o.permission.length > 0);
}

export default function AccessManager({
  apiBase,
  initialUsers,
  initialRoles,
  initialOverrides,
}: {
  apiBase: string;
  initialUsers: UserRow[];
  initialRoles: RoleRow[];
  initialOverrides: OverrideRow[];
}) {
  const [users, setUsers] = useState(initialUsers);
  const [roles] = useState(initialRoles);
  const [rolePermDrafts, setRolePermDrafts] = useState<Record<string, string>>(() =>
    Object.fromEntries(initialRoles.map((r) => [r.code, (r.default_permissions ?? []).join(", ")])),
  );
  const [roleScopeDrafts, setRoleScopeDrafts] = useState<Record<string, string>>(() =>
    Object.fromEntries(initialRoles.map((r) => [r.code, (r.default_scopes ?? []).join(", ")])),
  );
  const [userScopeDrafts, setUserScopeDrafts] = useState<Record<string, string>>(() =>
    Object.fromEntries(initialUsers.map((u) => [u.aquarium_user_id, (u.allowed_scopes ?? []).join(", ")])),
  );
  const [overrideDrafts, setOverrideDrafts] = useState<Record<string, string>>(() => {
    const grouped: Record<string, string[]> = {};
    for (const ov of initialOverrides) {
      if (!grouped[ov.aquarium_user_id]) grouped[ov.aquarium_user_id] = [];
      grouped[ov.aquarium_user_id].push(`${ov.granted ? "+" : "-"}${ov.permission}`);
    }
    return Object.fromEntries(
      initialUsers.map((u) => [u.aquarium_user_id, (grouped[u.aquarium_user_id] ?? []).join(", ")]),
    );
  });
  const [notice, setNotice] = useState("");

  async function saveRole(role: RoleRow) {
    setNotice("");
    const payload = {
      ...role,
      default_permissions: parseCommaList(rolePermDrafts[role.code] ?? ""),
      default_scopes: parseCommaList(roleScopeDrafts[role.code] ?? ""),
    };
    const res = await fetch(`${apiBase}/api/rbac/roles`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      setNotice(`Saved role ${role.code}.`);
    } else {
      const err = (await res.json().catch(() => ({}))) as { error?: string };
      setNotice(err.error || `Failed to save role ${role.code}.`);
    }
  }

  async function saveUser(user: UserRow) {
    setNotice("");
    const res = await fetch(`${apiBase}/api/rbac/users`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...user,
        allowed_scopes: parseCommaList(userScopeDrafts[user.aquarium_user_id] ?? ""),
        overrides: parseOverrides(overrideDrafts[user.aquarium_user_id] ?? ""),
      }),
    });
    if (res.ok) {
      setNotice(`Updated ${user.display_name || user.aquarium_user_id}.`);
    } else {
      const err = (await res.json().catch(() => ({}))) as { error?: string };
      setNotice(err.error || "Failed to update user.");
    }
  }

  return (
    <main data-component="AccessManager" style={{ padding: "1.5rem", maxWidth: 1100, margin: "0 auto" }}>
      <h1 style={{ fontSize: 22, marginBottom: "0.75rem" }}>Access Control (RBAC)</h1>
      {notice && <p style={{ color: "#065f46", fontSize: 13, marginBottom: "0.75rem" }}>{notice}</p>}

      <section style={{ marginBottom: "2rem" }}>
        <h2 style={{ fontSize: 16, marginBottom: "0.5rem" }}>Roles</h2>
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
          <thead>
            <tr>
              <th style={{ textAlign: "left", padding: 6 }}>Code</th>
              <th style={{ textAlign: "left", padding: 6 }}>Permissions (comma-separated)</th>
              <th style={{ textAlign: "left", padding: 6 }}>Default Scopes</th>
              <th style={{ textAlign: "left", padding: 6 }}>Action</th>
            </tr>
          </thead>
          <tbody>
            {roles.map((r) => (
              <tr key={r.code}>
                <td style={{ padding: 6 }}><code>{r.code}</code> ({r.name})</td>
                <td style={{ padding: 6 }}>
                  <input
                    style={{ width: "100%" }}
                    value={rolePermDrafts[r.code] ?? ""}
                    onChange={(e) =>
                      setRolePermDrafts((prev) => ({ ...prev, [r.code]: e.target.value }))
                    }
                  />
                </td>
                <td style={{ padding: 6 }}>
                  <input
                    style={{ width: "100%" }}
                    value={roleScopeDrafts[r.code] ?? ""}
                    placeholder="All"
                    onChange={(e) =>
                      setRoleScopeDrafts((prev) => ({ ...prev, [r.code]: e.target.value }))
                    }
                  />
                </td>
                <td style={{ padding: 6 }}>
                  <button type="button" onClick={() => saveRole(r)}>Save</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2 style={{ fontSize: 16, marginBottom: "0.5rem" }}>Users</h2>
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
          <thead>
            <tr>
              <th style={{ textAlign: "left", padding: 6 }}>User</th>
              <th style={{ textAlign: "left", padding: 6 }}>Role</th>
              <th style={{ textAlign: "center", padding: 6 }}>Super</th>
              <th style={{ textAlign: "center", padding: 6 }}>Active</th>
              <th style={{ textAlign: "left", padding: 6 }}>Scopes</th>
              <th style={{ textAlign: "left", padding: 6 }}>Overrides (+perm, -perm)</th>
              <th style={{ textAlign: "left", padding: 6 }}>Action</th>
            </tr>
          </thead>
          <tbody>
            {users.map((u, idx) => (
              <tr key={u.aquarium_user_id}>
                <td style={{ padding: 6 }}>{u.display_name || u.aquarium_user_id}</td>
                <td style={{ padding: 6 }}>
                  <select
                    value={u.role_code ?? ""}
                    onChange={(e) => {
                      const val = e.target.value || null;
                      setUsers((prev) => prev.map((x, i) => (i === idx ? { ...x, role_code: val } : x)));
                    }}
                  >
                    <option value="">Unassigned</option>
                    {roles.map((r) => (
                      <option key={r.code} value={r.code}>{r.name}</option>
                    ))}
                  </select>
                </td>
                <td style={{ textAlign: "center", padding: 6 }}>
                  <input
                    type="checkbox"
                    checked={u.super_user}
                    onChange={(e) =>
                      setUsers((prev) => prev.map((x, i) => (i === idx ? { ...x, super_user: e.target.checked } : x)))
                    }
                  />
                </td>
                <td style={{ textAlign: "center", padding: 6 }}>
                  <input
                    type="checkbox"
                    checked={u.is_active}
                    onChange={(e) =>
                      setUsers((prev) => prev.map((x, i) => (i === idx ? { ...x, is_active: e.target.checked } : x)))
                    }
                  />
                </td>
                <td style={{ padding: 6 }}>
                  <input
                    value={userScopeDrafts[u.aquarium_user_id] ?? ""}
                    placeholder="All"
                    onChange={(e) =>
                      setUserScopeDrafts((prev) => ({ ...prev, [u.aquarium_user_id]: e.target.value }))
                    }
                  />
                </td>
                <td style={{ padding: 6 }}>
                  <input
                    value={overrideDrafts[u.aquarium_user_id] ?? ""}
                    placeholder="+records:export, -records:write"
                    onChange={(e) =>
                      setOverrideDrafts((prev) => ({ ...prev, [u.aquarium_user_id]: e.target.value }))
                    }
                  />
                </td>
                <td style={{ padding: 6 }}>
                  <button type="button" onClick={() => saveUser(u)}>Save</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </main>
  );
}
