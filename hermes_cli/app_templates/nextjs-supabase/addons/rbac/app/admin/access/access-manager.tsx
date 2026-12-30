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
  const [roles, setRoles] = useState(initialRoles);
  const [overrides, setOverrides] = useState<Record<string, Array<{ permission: string; granted: boolean }>>>(() => {
    const map: Record<string, Array<{ permission: string; granted: boolean }>> = {};
    for (const ov of initialOverrides) {
      if (!map[ov.aquarium_user_id]) map[ov.aquarium_user_id] = [];
      map[ov.aquarium_user_id].push({ permission: ov.permission, granted: ov.granted });
    }
    return map;
  });
  const [notice, setNotice] = useState("");

  async function saveRole(role: RoleRow) {
    setNotice("");
    const res = await fetch(`${apiBase}/api/rbac/roles`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(role),
    });
    setNotice(res.ok ? `Saved role ${role.code}.` : `Failed to save role ${role.code}.`);
  }

  async function saveUser(user: UserRow) {
    setNotice("");
    const res = await fetch(`${apiBase}/api/rbac/users`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...user,
        overrides: overrides[user.aquarium_user_id] ?? [],
      }),
    });
    setNotice(res.ok ? `Updated ${user.display_name || user.aquarium_user_id}.` : "Failed to update user.");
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
            {roles.map((r, idx) => (
              <tr key={r.code}>
                <td style={{ padding: 6 }}><code>{r.code}</code> ({r.name})</td>
                <td style={{ padding: 6 }}>
                  <input
                    style={{ width: "100%" }}
                    value={(r.default_permissions ?? []).join(", ")}
                    onChange={(e) => {
                      const arr = e.target.value.split(",").map((s) => s.trim()).filter(Boolean);
                      setRoles((prev) => prev.map((x, i) => (i === idx ? { ...x, default_permissions: arr } : x)));
                    }}
                  />
                </td>
                <td style={{ padding: 6 }}>
                  <input
                    style={{ width: "100%" }}
                    value={(r.default_scopes ?? []).join(", ")}
                    placeholder="All"
                    onChange={(e) => {
                      const arr = e.target.value.split(",").map((s) => s.trim()).filter(Boolean);
                      setRoles((prev) => prev.map((x, i) => (i === idx ? { ...x, default_scopes: arr } : x)));
                    }}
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
            {users.map((u, idx) => {
              const ovStr = (overrides[u.aquarium_user_id] ?? [])
                .map((o) => `${o.granted ? "+" : "-"}${o.permission}`)
                .join(", ");
              return (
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
                      value={(u.allowed_scopes ?? []).join(", ")}
                      placeholder="All"
                      onChange={(e) => {
                        const arr = e.target.value.split(",").map((s) => s.trim()).filter(Boolean);
                        setUsers((prev) => prev.map((x, i) => (i === idx ? { ...x, allowed_scopes: arr } : x)));
                      }}
                    />
                  </td>
                  <td style={{ padding: 6 }}>
                    <input
                      defaultValue={ovStr}
                      placeholder="+records:export, -records:write"
                      onBlur={(e) => {
                        const parsed = e.target.value
                          .split(",")
                          .map((s) => s.trim())
                          .filter(Boolean)
                          .map((tok) =>
                            tok.startsWith("-")
                              ? { permission: tok.slice(1).trim(), granted: false }
                              : { permission: tok.replace(/^\+/, "").trim(), granted: true },
                          )
                          .filter((o) => o.permission.length > 0);
                        setOverrides((prev) => ({ ...prev, [u.aquarium_user_id]: parsed }));
                      }}
                    />
                  </td>
                  <td style={{ padding: 6 }}>
                    <button type="button" onClick={() => saveUser(u)}>Save</button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>
    </main>
  );
}
