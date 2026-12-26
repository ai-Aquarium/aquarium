"use client";

import { useState, type FormEvent } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import { useT } from "@/i18n/client";
import { siteFromUrl } from "@/lib/clone/provenance";
import type { CloneTargetHosting } from "@/types";

import { ExternalGlyph, HouseGlyph } from "./AppKindBadge";

export interface CloneRequestPayload {
  source_urls: string[];
  pages_or_flows: string;
  target_hosting: CloneTargetHosting;
  permission_confirmed: true;
  permission_statement: string;
  project?: string;
}

function parseSourceUrls(raw: string): { valid: string[]; invalid: string[] } {
  const lines = raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const valid: string[] = [];
  const invalid: string[] = [];
  for (const line of lines) {
    try {
      const u = new URL(line);
      if (u.protocol === "http:" || u.protocol === "https:") {
        valid.push(u.toString());
      } else {
        invalid.push(line);
      }
    } catch {
      invalid.push(line);
    }
  }
  return { valid, invalid };
}

/**
 * "Clone a web app" request form (Figma 273-193 desktop / 273-388 mobile).
 * Submits `POST /api/clones` with action-locking via `useProjectAction`.
 */
export function CloneWebAppForm({
  projectSlug,
  onCancel,
  onSubmitted,
  fetchImpl,
  initialUrls = "",
  initialPages = "",
  initialHosting = "internal",
  initialPermission = false,
}: {
  projectSlug?: string;
  onCancel?: () => void;
  onSubmitted?: (result: { id?: string; site: string }) => void;
  fetchImpl?: typeof fetch;
  initialUrls?: string;
  initialPages?: string;
  initialHosting?: CloneTargetHosting;
  initialPermission?: boolean;
}) {
  const t = useT("tools");
  const action = useProjectAction<{ id?: string; clone_id?: string }>(fetchImpl);

  const [urlsText, setUrlsText] = useState(initialUrls);
  const [pagesText, setPagesText] = useState(initialPages);
  const [hosting, setHosting] = useState<CloneTargetHosting>(initialHosting);
  const [permission, setPermission] = useState(initialPermission);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [submittedSite, setSubmittedSite] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setValidationError(null);

    const { valid, invalid } = parseSourceUrls(urlsText);
    if (valid.length === 0 || invalid.length > 0) {
      setValidationError(t("clone.form.errorInvalidUrl"));
      return;
    }
    if (!permission) {
      setValidationError(t("clone.form.errorPermission"));
      return;
    }

    const payload: CloneRequestPayload = {
      source_urls: valid,
      pages_or_flows: pagesText.trim(),
      target_hosting: hosting,
      permission_confirmed: true,
      permission_statement: t("clone.form.permissionLabel"),
      ...(projectSlug ? { project: projectSlug } : {}),
    };

    const res = await action.run("/api/clones", {
      method: "POST",
      body: payload,
      skipRefresh: true,
    });
    if (res?.ok) {
      const site = siteFromUrl(valid[0]);
      setSubmittedSite(site);
      onSubmitted?.({
        id: res.data?.id ?? res.data?.clone_id,
        site,
      });
    }
  };

  if (submittedSite) {
    return (
      <div
        data-component="CloneWebAppForm"
        data-state="submitted"
        className="flex flex-col gap-4 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5"
      >
        <div className="flex flex-col gap-1.5">
          <h2 className="text-base font-semibold text-[var(--color-fg)]">
            {t("clone.form.submittedTitle")}
          </h2>
          <p className="text-sm text-[var(--color-muted)]">
            {t("clone.form.submittedBody", { site: submittedSite })}
          </p>
        </div>
        <div className="flex justify-end">
          <button
            type="button"
            data-action="clone-form-done"
            data-appmcp-hint="Close clone request confirmation"
            onClick={onCancel}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95"
          >
            {t("clone.form.done")}
          </button>
        </div>
      </div>
    );
  }

  const errorMessage = validationError ?? action.error;

  return (
    <form
      data-component="CloneWebAppForm"
      onSubmit={(e) => void handleSubmit(e)}
      noValidate
      className="flex flex-col gap-4 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h2 className="text-lg font-semibold text-[var(--color-fg)]">
            {t("clone.form.title")}
          </h2>
          <p className="text-xs leading-relaxed text-[var(--color-muted)]">
            {t("clone.form.subtitle")}
          </p>
        </div>
        {onCancel ? (
          <button
            type="button"
            data-action="clone-form-close"
            data-appmcp-hint="Close Clone a web app form"
            aria-label={t("clone.form.close")}
            onClick={onCancel}
            className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-[var(--color-border)] text-sm text-[var(--color-muted)] hover:text-[var(--color-fg)]"
          >
            ×
          </button>
        ) : null}
      </div>

      <div className="flex flex-col gap-1.5">
        <label
          htmlFor="clone-source-urls"
          className="text-xs font-semibold text-[var(--color-fg)]"
        >
          {t("clone.form.sourceUrlsLabel")}
        </label>
        <textarea
          id="clone-source-urls"
          rows={3}
          required
          data-appmcp-hint="Source URLs to clone, one per line"
          value={urlsText}
          onChange={(e) => {
            setUrlsText(e.target.value);
            if (validationError) setValidationError(null);
          }}
          placeholder={t("clone.form.sourceUrlsPlaceholder")}
          className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2.5 font-mono text-xs text-[var(--color-fg)] placeholder:text-[var(--color-muted)]/70 focus-visible:outline-2 focus-visible:outline-[var(--color-accent)]"
        />
        <p className="text-xs text-[var(--color-muted)]">
          {t("clone.form.sourceUrlsHint")}
        </p>
      </div>

      <div className="flex flex-col gap-1.5">
        <label
          htmlFor="clone-pages-flows"
          className="text-xs font-semibold text-[var(--color-fg)]"
        >
          {t("clone.form.pagesLabel")}
        </label>
        <textarea
          id="clone-pages-flows"
          rows={3}
          data-appmcp-hint="Which pages or flows to copy"
          value={pagesText}
          onChange={(e) => setPagesText(e.target.value)}
          placeholder={t("clone.form.pagesPlaceholder")}
          className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2.5 text-sm text-[var(--color-fg)] placeholder:text-[var(--color-muted)]/70 focus-visible:outline-2 focus-visible:outline-[var(--color-accent)]"
        />
      </div>

      <fieldset className="flex flex-col gap-2">
        <legend className="text-xs font-semibold text-[var(--color-fg)]">
          {t("clone.form.hostingLabel")}
        </legend>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          <label
            data-hosting-option="internal"
            className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors ${
              hosting === "internal"
                ? "border-[var(--color-accent)] bg-[var(--color-accent)]/10"
                : "border-[var(--color-border)] bg-[var(--color-surface-2)]/50 hover:bg-[var(--color-surface-2)]"
            }`}
          >
            <input
              type="radio"
              name="clone-target-hosting"
              value="internal"
              checked={hosting === "internal"}
              onChange={() => setHosting("internal")}
              data-appmcp-hint="Clone as an Internal app"
              className="mt-1 h-4 w-4 accent-[var(--color-accent)]"
            />
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-[var(--color-fg)]">
                <HouseGlyph size={14} />
                {t("clone.form.internalTitle")}
              </span>
              <span className="text-xs text-[var(--color-muted)]">
                {t("clone.form.internalDesc")}
              </span>
            </span>
          </label>

          <label
            data-hosting-option="external"
            className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors ${
              hosting === "external"
                ? "border-[var(--color-accent)] bg-[var(--color-accent)]/10"
                : "border-[var(--color-border)] bg-[var(--color-surface-2)]/50 hover:bg-[var(--color-surface-2)]"
            }`}
          >
            <input
              type="radio"
              name="clone-target-hosting"
              value="external"
              checked={hosting === "external"}
              onChange={() => setHosting("external")}
              data-appmcp-hint="Clone as an External app"
              className="mt-1 h-4 w-4 accent-[var(--color-accent)]"
            />
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-[var(--color-fg)]">
                <ExternalGlyph size={14} />
                {t("clone.form.externalTitle")}
              </span>
              <span className="text-xs text-[var(--color-muted)]">
                {t("clone.form.externalDesc")}
              </span>
            </span>
          </label>
        </div>
      </fieldset>

      <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] p-3">
        <input
          id="clone-permission-check"
          type="checkbox"
          required
          checked={permission}
          onChange={(e) => {
            setPermission(e.target.checked);
            if (validationError) setValidationError(null);
          }}
          data-appmcp-hint="Confirm ownership or permission to copy this app"
          className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--color-accent)]"
        />
        <span className="flex flex-col gap-0.5">
          <span className="text-sm font-semibold text-[var(--color-fg)]">
            {t("clone.form.permissionLabel")}
          </span>
          <span className="text-xs text-[var(--color-muted)]">
            {t("clone.form.permissionHint")}
          </span>
        </span>
      </label>

      {errorMessage ? (
        <p
          role="alert"
          className="rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-3 py-2 text-xs text-[var(--color-danger)]"
        >
          {errorMessage}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
        {onCancel ? (
          <button
            type="button"
            disabled={action.busy}
            data-action="clone-form-cancel"
            data-appmcp-hint="Cancel cloning a web app"
            onClick={onCancel}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40 disabled:opacity-50"
          >
            {t("clone.form.cancel")}
          </button>
        ) : null}
        <button
          type="submit"
          disabled={action.busy}
          data-action="request-clone-approval"
          data-appmcp-hint="Submit web app clone request for owner/admin approval"
          className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95 disabled:cursor-default disabled:opacity-60"
        >
          {action.busy ? t("clone.form.submitting") : t("clone.form.submit")}
        </button>
      </div>
    </form>
  );
}
