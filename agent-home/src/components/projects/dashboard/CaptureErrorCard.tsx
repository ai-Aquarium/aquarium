"use client";

import { useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import { useT } from "@/i18n/client";
import type { CaptureErrorInfo } from "@/types";

/**
 * Capture refusal & failure state cards (Figma 274-778 desktop / 274-864 mobile).
 * - `refused_origin`: "Capture refused — origin not allowed" with "Edit allowed origins" + "Go back".
 * - `failed`: "Capture failed — timed out after 5 min" with "Try again", "Upload HAR instead", and technical details.
 */
export function CaptureErrorCard({
  cloneId,
  error,
  initialAllowedOrigins = [],
  onEditOrigins,
  onGoBack,
  onRetry,
  onUploadHar,
  fetchImpl,
}: {
  cloneId?: string;
  error: CaptureErrorInfo;
  initialAllowedOrigins?: string[];
  onEditOrigins?: (origins: string[]) => void;
  onGoBack?: () => void;
  onRetry?: () => void;
  onUploadHar?: (file: File) => void;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("tools");
  const action = useProjectAction(fetchImpl);
  const [editingOrigins, setEditingOrigins] = useState(false);
  const [originsText, setOriginsText] = useState(initialAllowedOrigins.join("\n"));
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [selectedHarName, setSelectedHarName] = useState<string | null>(null);
  const harInputRef = useRef<HTMLInputElement | null>(null);

  if (error.kind === "refused_origin") {
    const handleSaveOrigins = async (e: FormEvent) => {
      e.preventDefault();
      const origins = originsText
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean);
      if (origins.length === 0) return;
      if (onEditOrigins) {
        onEditOrigins(origins);
        setEditingOrigins(false);
        return;
      }
      if (!cloneId) return;
      const res = await action.run(
        `/api/clones/${encodeURIComponent(cloneId)}/origins`,
        {
          method: "PATCH",
          body: { allowed_origins: origins },
          skipRefresh: true,
        },
      );
      if (res?.ok) {
        setEditingOrigins(false);
      }
    };

    return (
      <section
        role="alert"
        data-component="CaptureErrorCard"
        data-error-kind="refused_origin"
        className="flex flex-col gap-3 rounded-2xl border border-[var(--color-danger)]/45 bg-[var(--color-surface)] p-4"
      >
        <div className="flex flex-col gap-1">
          <span className="inline-flex w-fit items-center rounded-full border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-2.5 py-0.5 text-[11px] font-semibold tracking-wide text-[var(--color-danger)]">
            {t("clone.error.refusedBadge")}
          </span>
          <h3 className="text-base font-semibold text-[var(--color-fg)]">
            {t("clone.error.refusedTitle")}
          </h3>
        </div>

        {error.blocked_target ? (
          <div className="rounded-xl border border-[var(--color-danger)]/35 bg-[var(--color-danger)]/10 px-3 py-2 font-mono text-xs text-[var(--color-danger)]">
            <span>{t("clone.error.blockedTarget", { target: error.blocked_target })}</span>
            {error.source_site ? (
              <span className="ml-1 text-[var(--color-muted)]">
                {t("clone.error.redirectedFrom", { source: error.source_site })}
              </span>
            ) : null}
          </div>
        ) : null}

        <p className="text-xs leading-relaxed text-[var(--color-muted)]">
          {error.detail || t("clone.error.refusedBody")}
        </p>

        {editingOrigins ? (
          <form
            onSubmit={(e) => void handleSaveOrigins(e)}
            className="flex flex-col gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 p-3"
          >
            <textarea
              rows={2}
              value={originsText}
              onChange={(e) => setOriginsText(e.target.value)}
              placeholder={t("clone.error.originsPlaceholder")}
              data-appmcp-hint="Allowed origins, one per line"
              className="w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-2 font-mono text-xs text-[var(--color-fg)]"
            />
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="submit"
                disabled={action.busy}
                data-action="save-allowed-origins"
                data-appmcp-hint="Save updated allowed origins"
                className="inline-flex min-h-[40px] items-center rounded-xl bg-[var(--color-accent)] px-3.5 text-xs font-semibold text-[var(--color-accent-fg)] disabled:opacity-60"
              >
                {action.busy ? t("clone.error.savingOrigins") : t("clone.error.saveOrigins")}
              </button>
              <button
                type="button"
                disabled={action.busy}
                data-action="cancel-edit-origins"
                data-appmcp-hint="Cancel editing allowed origins"
                onClick={() => setEditingOrigins(false)}
                className="inline-flex min-h-[40px] items-center rounded-xl border border-[var(--color-border)] px-3 text-xs font-medium text-[var(--color-muted)]"
              >
                {t("clone.form.cancel")}
              </button>
            </div>
          </form>
        ) : null}

        {action.error ? (
          <p className="text-xs text-[var(--color-danger)]">{action.error}</p>
        ) : null}

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-action="edit-allowed-origins"
            data-appmcp-hint="Edit allowed origins for this clone"
            onClick={() => setEditingOrigins((v) => !v)}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95"
          >
            {t("clone.error.editAllowedOrigins")}
          </button>
          {onGoBack ? (
            <button
              type="button"
              data-action="capture-error-go-back"
              data-appmcp-hint="Go back from capture error"
              onClick={onGoBack}
              className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40"
            >
              {t("clone.error.goBack")}
            </button>
          ) : null}
        </div>
      </section>
    );
  }

  const handleRetry = async () => {
    if (onRetry) {
      onRetry();
      return;
    }
    if (!cloneId) return;
    await action.run(`/api/clones/${encodeURIComponent(cloneId)}/retry`, {
      method: "POST",
      body: {},
      skipRefresh: true,
    });
  };

  const handleHarChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setSelectedHarName(file.name);
    onUploadHar?.(file);
  };

  const reason = error.reason?.trim() || t("clone.error.failedDefaultReason");

  return (
    <section
      role="alert"
      data-component="CaptureErrorCard"
      data-error-kind="failed"
      className="flex flex-col gap-3 rounded-2xl border border-[var(--color-danger)]/45 bg-[var(--color-surface)] p-4"
    >
      <div className="flex flex-col gap-1">
        <span className="inline-flex w-fit items-center rounded-full border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-2.5 py-0.5 text-[11px] font-semibold tracking-wide text-[var(--color-danger)]">
          {t("clone.error.failedBadge")}
        </span>
        <h3 className="text-base font-semibold text-[var(--color-fg)]">
          {t("clone.error.failedTitle", { reason })}
        </h3>
      </div>

      <p className="text-xs leading-relaxed text-[var(--color-fg)]">
        {error.detail ||
          (error.target_url
            ? t("clone.error.failedBody", { url: error.target_url })
            : t("clone.error.failedBodyGeneric"))}
      </p>

      <p className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/70 px-3 py-2 text-xs text-[var(--color-muted)]">
        {error.cleanup_note || t("clone.error.cleanupDefault")}
      </p>

      {selectedHarName ? (
        <p className="text-xs font-medium text-[var(--color-success)]">
          {t("clone.error.harSelected", { name: selectedHarName })}
        </p>
      ) : null}

      {action.error ? (
        <p className="text-xs text-[var(--color-danger)]">{action.error}</p>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={action.busy}
          data-action="capture-try-again"
          data-appmcp-hint="Retry web-app capture"
          onClick={() => void handleRetry()}
          className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95 disabled:opacity-60"
        >
          {action.busy ? t("clone.error.retrying") : t("clone.error.tryAgain")}
        </button>

        <button
          type="button"
          disabled={action.busy}
          data-action="capture-upload-har"
          data-appmcp-hint="Upload a HAR capture file instead"
          onClick={() => harInputRef.current?.click()}
          className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40 disabled:opacity-50"
        >
          {t("clone.error.uploadHar")}
        </button>
        <input
          ref={harInputRef}
          type="file"
          accept=".har,application/json"
          aria-label={t("clone.error.uploadHar")}
          data-appmcp-hint="Select a HAR capture file to upload"
          onChange={handleHarChange}
          className="hidden"
        />

        {error.technical_details ? (
          <button
            type="button"
            data-action="capture-toggle-details"
            data-appmcp-hint="Toggle capture technical details"
            aria-expanded={detailsOpen}
            onClick={() => setDetailsOpen((v) => !v)}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl px-2 text-xs font-medium text-[var(--color-muted)] hover:text-[var(--color-fg)]"
          >
            {detailsOpen ? t("clone.error.hideDetails") : t("clone.error.showDetails")}
          </button>
        ) : null}
      </div>

      {detailsOpen && error.technical_details ? (
        <pre className="overflow-x-auto rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] p-3 font-mono text-[11px] leading-relaxed text-[var(--color-muted)]">
          {error.technical_details}
        </pre>
      ) : null}
    </section>
  );
}
