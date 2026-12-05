"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Sheet, primaryButtonClass, secondaryButtonClass } from "@/components/ui/Sheet";
import { useT } from "@/i18n";
import type { SiteLiveInput, SiteLiveSignIn } from "@/types/sites";

import { JSON_HEADERS, readJson, sitePath } from "./format";

const SCREEN_MS = 800;
const KEYS = new Set([
  "Enter", "Tab", "Backspace", "Delete", "Escape",
  "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown",
]);

/** Where a click on the shown screen lands in the server browser's viewport. */
export function toViewport(
  click: { x: number; y: number },
  box: { width: number; height: number },
  viewport: { width: number; height: number },
): { x: number; y: number } {
  const clamp = (v: number, max: number) => Math.max(0, Math.min(max, Math.round(v)));
  return {
    x: clamp((click.x / box.width) * viewport.width, viewport.width),
    y: clamp((click.y / box.height) * viewport.height, viewport.height),
  };
}

/**
 * Sign in with live browser: the server's own Chromium on the site's login
 * page. Its screen refreshes every SCREEN_MS; clicks and keys are forwarded.
 * Save session keeps the signed-in cookies for the site's refreshes.
 */
export function LiveSignIn({ siteId, host, login, onClose, onSaved }: {
  siteId: string;
  host: string;
  /** The named login to sign in as; the site's only login when omitted. */
  login?: string;
  onClose(): void;
  onSaved(): void;
}) {
  const t = useT("sites");
  const base = sitePath(siteId, "live-sign-in");
  const [state, setState] = useState<SiteLiveSignIn | null>(null);
  const [frame, setFrame] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const typed = useRef("");
  const flush = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let alive = true;
    fetch(login ? `${base}?login=${encodeURIComponent(login)}` : base, { method: "POST" })
      .then((res) => readJson<SiteLiveSignIn>(res))
      .then((s) => alive && setState(s))
      .catch((err) => alive && setError(err instanceof Error ? err.message : String(err)));
    return () => {
      alive = false;
      void fetch(base, { method: "DELETE" }).catch(() => undefined);
    };
  }, [base, login]);

  useEffect(() => {
    if (!state?.active) return;
    let alive = true;
    let url: string | null = null;
    async function tick() {
      try {
        const res = await fetch(`${base}/screen`, { cache: "no-store" });
        if (!res.ok) throw new Error(`${res.status}`);
        const next = URL.createObjectURL(await res.blob());
        if (!alive) return URL.revokeObjectURL(next);
        if (url) URL.revokeObjectURL(url);
        url = next;
        setFrame(next);
      } catch {
        /* the next tick retries */
      }
    }
    void tick();
    const timer = setInterval(tick, SCREEN_MS);
    return () => {
      alive = false;
      clearInterval(timer);
      if (url) URL.revokeObjectURL(url);
    };
  }, [base, state?.active]);

  async function send(event: SiteLiveInput) {
    try {
      await readJson(await fetch(`${base}/input`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(event) }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  function sendTyped() {
    const text = typed.current;
    typed.current = "";
    if (text) void send({ type: "text", text });
  }

  function onClick(e: MouseEvent<HTMLImageElement>) {
    if (!state?.viewport) return;
    const box = e.currentTarget.getBoundingClientRect();
    sendTyped();
    void send({ type: "click", ...toViewport({ x: e.clientX - box.left, y: e.clientY - box.top }, box, state.viewport) });
    e.currentTarget.parentElement?.focus();
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key.length === 1) {
      e.preventDefault();
      typed.current += e.key;
      if (flush.current) clearTimeout(flush.current);
      flush.current = setTimeout(sendTyped, 150);
    } else if (KEYS.has(e.key)) {
      e.preventDefault();
      sendTyped();
      void send({ type: "key", key: e.key });
    }
  }

  async function save() {
    setSaving(true);
    setError(null);
    try {
      await readJson(await fetch(`${base}/save`, { method: "POST", headers: JSON_HEADERS, body: "{}" }));
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setSaving(false);
    }
  }

  return (
    <Sheet
      title={t("live.title", { host })}
      onClose={onClose}
      wide
      component="LiveSignIn"
      footer={
        <div className="flex w-full flex-wrap items-center gap-2">
          <span className="text-xs text-[var(--color-muted)]">{t("live.saveHint")}</span>
          <button
            type="button"
            className={`${secondaryButtonClass} ml-auto`}
            onClick={onClose}
            data-appmcp-hint="Close the live browser without saving a sign-in session"
          >
            {t("live.cancel")}
          </button>
          <ActionButton
            className={primaryButtonClass}
            disabled={!state?.active}
            busy={saving}
            onAction={save}
            data-appmcp-hint="Save the signed-in browser session for this site's refreshes"
          >
            {t("live.save")}
          </ActionButton>
        </div>
      }
    >
      <div className="space-y-3">
        <p className="text-[13px] text-[var(--color-muted)]">{t("live.intro")}</p>
        {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}
        <div
          tabIndex={0}
          role="application"
          aria-label={t("live.screenLabel")}
          onKeyDown={onKeyDown}
          className="overflow-hidden rounded-md border border-[var(--color-border)] bg-white outline-none focus:ring-2 focus:ring-[var(--color-accent)]"
        >
          {frame ? (
            // eslint-disable-next-line @next/next/no-img-element -- a live JPEG frame from the server browser
            <img src={frame} alt={t("live.screenLabel")} onClick={onClick} className="block w-full cursor-pointer select-none" draggable={false} />
          ) : (
            <p className="p-6 text-center text-sm text-[var(--color-muted)]">{t("live.starting")}</p>
          )}
        </div>
        <p className="text-xs text-[var(--color-success)]">● {t("live.live")}</p>
        <p className="text-xs text-[var(--color-muted)]">{t("live.typeHint")}</p>
        <ol className="flex flex-wrap gap-4 border-t border-[var(--color-border)] pt-2 text-xs text-[var(--color-muted)]">
          <li>1 {t("live.step1")}</li>
          <li>2 {t("live.step2")}</li>
          <li>3 {t("live.step3")}</li>
        </ol>
      </div>
    </Sheet>
  );
}
