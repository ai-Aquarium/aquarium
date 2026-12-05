"use client";

import { useState, type FormEvent } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Pill } from "@/components/ui/Pill";
import { inputClass, primaryButtonClass, secondaryButtonClass } from "@/components/ui/Sheet";
import { useRefresh } from "@/components/ui/useRefresh";
import { useT } from "@/i18n";
import type { SiteLogin, SiteLoginInput, SiteSource } from "@/types/sites";

import { JSON_HEADERS, formatWhen, readJson, sitePath } from "./format";

type Draft = Required<Pick<SiteLoginInput, "name" | "label" | "api_token" | "username" | "password">>;
const EMPTY: Draft = { name: "", label: "", api_token: "", username: "", password: "" };

/** Only the fields the user filled in: a blank secret keeps what is saved. */
function filled(draft: Draft, editing: boolean): SiteLoginInput {
  const out: SiteLoginInput = {};
  for (const [k, v] of Object.entries(draft) as [keyof Draft, string][]) {
    if (editing && k === "name") continue;
    if (v.trim()) out[k] = k === "password" || k === "api_token" ? v : v.trim();
  }
  return out;
}

/**
 * Logins: one site, several accounts. Each login has its own API token and/or
 * password and its own signed-in browser session; refreshes read every login
 * into the same tables, told apart by the `login` column.
 */
export function LoginsCard({ site, isOwner, perLogin = false, onSignIn }: {
  site: SiteSource;
  isOwner: boolean;
  /** The design reads every login (tables have a `login` column). */
  perLogin?: boolean;
  /** `""` signs in the site's unnamed login. */
  onSignIn(login: string): void;
}) {
  const t = useT("sites");
  const { refresh } = useRefresh();
  const logins = site.logins ?? [];
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [error, setError] = useState<string | null>(null);

  function open(login: SiteLogin | null) {
    setError(null);
    setEditing(login ? login.name : "");
    setDraft(login ? { ...EMPTY, name: login.name, label: login.label ?? "" } : EMPTY);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const isNew = editing === "";
    try {
      await readJson(
        await fetch(isNew ? sitePath(site.id, "logins") : sitePath(site.id, "logins", editing ?? ""), {
          method: isNew ? "POST" : "PATCH",
          headers: JSON_HEADERS,
          body: JSON.stringify(filled(draft, !isNew)),
        }),
      );
      setEditing(null);
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function remove(name: string) {
    if (!window.confirm(t("logins.removeConfirm", { name }))) return;
    setError(null);
    try {
      await readJson(await fetch(sitePath(site.id, "logins", name), { method: "DELETE" }));
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  if (!isOwner && logins.length === 0) return null;
  const field = (key: keyof Draft, type = "text") => (
    <label className="flex min-w-0 flex-col gap-1 text-xs text-[var(--color-muted)]">
      {t(`logins.field.${key}`)}
      <input
        type={type}
        autoComplete="off"
        data-appmcp-hint={`Login ${key.replace("_", " ")}`}
        className={inputClass}
        value={draft[key]}
        disabled={key === "name" && editing !== ""}
        placeholder={editing && (key === "password" || key === "api_token") ? t("logins.keepSaved") : undefined}
        onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
      />
    </label>
  );

  return (
    <section data-component="LoginsCard" className="space-y-2 rounded-2xl border border-[var(--color-border)] p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">{t("logins.title")}</h2>
        <span className="text-xs text-[var(--color-muted)]">
          {logins.length ? t("logins.hint") : t("logins.empty")}
        </span>
        {isOwner && editing === null ? (
          <button
            type="button"
            className={`${secondaryButtonClass} ml-auto`}
            onClick={() => open(null)}
            data-appmcp-hint="Add another account to read into this site's tables"
          >
            {t("logins.add")}
          </button>
        ) : null}
      </div>
      {logins.length ? (
        <ul className="divide-y divide-[var(--color-border)]">
          {logins.map((login) => (
            <li key={login.name} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <span className="font-mono">{login.name}</span>
              {login.label ? <span className="text-[var(--color-muted)]">{login.label}</span> : null}
              {login.unnamed ? <span className="text-[var(--color-muted)]">{t("logins.original")}</span> : null}
              <Pill tone={login.api_token_saved ? "success" : "muted"}>
                {login.api_token_saved ? t("logins.tokenSaved") : t("logins.noToken")}
              </Pill>
              {login.session?.expired_at ? (
                <Pill tone="warning">● {t("detail.signInNeeded")}</Pill>
              ) : login.session ? (
                <Pill tone="success">
                  ● {t("detail.signedIn", { when: formatWhen(login.session.checked_at ?? login.session.saved_at) })}
                </Pill>
              ) : login.password_saved ? (
                <Pill tone="muted">{t("detail.loginSaved")}</Pill>
              ) : null}
              {isOwner ? (
                <span className="ml-auto flex gap-2">
                  {site.login_url ? (
                    <button type="button" className={secondaryButtonClass} onClick={() => onSignIn(login.unnamed ? "" : login.name)} data-appmcp-hint="Sign this login in with the live browser">
                      {login.session ? t("detail.signInAgain") : t("logins.signIn")}
                    </button>
                  ) : null}
                  <button type="button" className={secondaryButtonClass} onClick={() => open(login)} data-appmcp-hint="Change this login's label, API token or password">
                    {t("logins.edit")}
                  </button>
                  <ActionButton className={secondaryButtonClass} onAction={() => remove(login.name)} data-appmcp-hint="Remove this login and its saved secrets">
                    {t("logins.remove")}
                  </ActionButton>
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {logins.length > 1 && !perLogin ? (
        <InlineAlert tone="warn">{t("logins.oneAccountDesign", { name: logins[0].name })}</InlineAlert>
      ) : null}
      {editing !== null ? (
        <form onSubmit={submit} className="grid gap-2 sm:grid-cols-2" aria-label={t("logins.formLabel")}>
          {field("name")}
          {field("label")}
          {field("api_token", "password")}
          <span className="self-end text-xs text-[var(--color-muted)]">{t("logins.tokenHint")}</span>
          {field("username")}
          {field("password", "password")}
          <div className="flex gap-2 sm:col-span-2">
            <button type="submit" className={primaryButtonClass} data-appmcp-hint="Save this login">
              {editing ? t("logins.save") : t("logins.add")}
            </button>
            <button type="button" className={secondaryButtonClass} onClick={() => setEditing(null)} data-appmcp-hint="Close the login form without saving">
              {t("logins.cancel")}
            </button>
          </div>
        </form>
      ) : null}
      {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}
    </section>
  );
}
