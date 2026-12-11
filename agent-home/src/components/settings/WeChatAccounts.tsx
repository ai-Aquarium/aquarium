"use client";

/**
 * WeChat (Settings → In&Out and Get ready): each person connects their own
 * personal WeChat ClawBot via QR login (with optional verification PIN).
 * Hidden when `platforms.weixin.enabled_in_ui` is false on the server.
 * Owner/admin also see other people's accounts as status-only rows.
 */
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { CredentialForm } from "@/components/ui/CredentialForm";
import { PanelLoading } from "@/components/ui/PanelLoading";
import {
  useWeChatT,
  type WeChatKey,
} from "@/components/settings/wechatStrings";
import { useAction } from "@/lib/use-action";
import { useHydrated } from "@/lib/use-hydrated";
import type {
  WeChatAccount,
  WeChatAccountsResponse,
  WeChatAccountStatus,
  WeChatLoginResponse,
  WeChatLoginStatus,
  WeChatTestResponse,
} from "@/types";

const POLL_MS = 2_000;

const POLLABLE_STATUSES = new Set<WeChatLoginStatus>([
  "wait",
  "scanned",
  "expired_refreshed",
]);

const TERMINAL_ERROR_CODES = new Set<string>([
  "qr_refresh_limit",
  "already_bound",
  "bad_redirect",
  "incomplete_credentials",
  "unknown_login",
]);

const PIN_ERROR_CODES = new Set<string>(["invalid_pin", "pin_mismatch"]);

const BADGE_CLS: Record<WeChatAccountStatus, string> = {
  connected:
    "border-[var(--color-success)]/35 bg-[var(--color-success)]/10 text-[var(--color-success)]",
  paused:
    "border-[var(--color-warn)]/40 bg-[var(--color-warn)]/10 text-[var(--color-warn-text)]",
  stopped:
    "border-[var(--color-danger)]/35 bg-[var(--color-danger)]/10 text-[var(--color-danger)]",
  disconnected:
    "border-[var(--color-danger)]/35 bg-[var(--color-danger)]/10 text-[var(--color-danger)]",
};

const TONE: Record<WeChatAccountStatus, string> = {
  connected: "text-[var(--color-success)]",
  paused: "text-[var(--color-warn-text)]",
  stopped: "text-[var(--color-danger)]",
  disconnected: "text-[var(--color-danger)]",
};

const BTN =
  "inline-flex min-h-9 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-50";
const BTN_PRIMARY =
  "inline-flex min-h-9 items-center justify-center rounded-lg border border-[var(--color-accent)] bg-[var(--color-accent)] px-3 text-xs font-medium text-[var(--color-accent-fg)] disabled:cursor-not-allowed disabled:opacity-50";
const GHOST =
  "min-h-9 rounded-lg px-2 text-xs disabled:cursor-not-allowed disabled:opacity-50";
const INPUT =
  "w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 text-sm";

type LoginUiState = {
  loginId: string;
  status: WeChatLoginStatus;
  qrSvg: string | null;
  errorCode: string | null;
  networkRetry: boolean;
  refreshedReason: "expired" | "pin_blocked" | null;
  terminal: boolean;
};

async function errorDetail(res: Response): Promise<string | undefined> {
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string;
    error?: string;
  };
  return data.detail || data.error;
}

function loginErrorKey(
  code: string | null,
  status: WeChatLoginStatus,
): WeChatKey {
  if (code) {
    const candidate = `err.${code}` as WeChatKey;
    if (candidate in LOGIN_ERR_KEYS) return candidate;
  }
  if (status === "timeout") return "err.timeout";
  return "err.failed";
}

const LOGIN_ERR_KEYS: Record<string, true> = {
  "err.invalid_pin": true,
  "err.pin_mismatch": true,
  "err.qr_refresh_limit": true,
  "err.already_bound": true,
  "err.bad_redirect": true,
  "err.incomplete_credentials": true,
  "err.unknown_login": true,
  "err.timeout": true,
  "err.failed": true,
};

function isTerminalResponse(data: WeChatLoginResponse): boolean {
  if (
    data.status === "failed" ||
    data.status === "timeout" ||
    data.status === "cancelled" ||
    data.status === "pin_blocked"
  ) {
    return true;
  }
  return Boolean(data.error && TERMINAL_ERROR_CODES.has(data.error));
}

export function WeChatAccounts() {
  const t = useWeChatT();
  const hydrated = useHydrated();
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [accounts, setAccounts] = useState<WeChatAccount[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [testSentFor, setTestSentFor] = useState<string | null>(null);
  const [login, setLogin] = useState<LoginUiState | null>(null);
  const [pin, setPin] = useState("");
  const [confirmDisconnect, setConfirmDisconnect] =
    useState<WeChatAccount | null>(null);

  const reload = useCallback(async () => {
    try {
      const res = await fetch("/api/weixin-accounts", { cache: "no-store" });
      if (res.ok) {
        const data = (await res.json()) as WeChatAccountsResponse;
        setEnabled(Boolean(data.enabled));
        setAccounts(data.accounts ?? []);
        setError(null);
      } else {
        setError("errLoad");
      }
    } catch {
      setError("errLoad");
    }
    setLoaded(true);
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => void reload(), 0);
    return () => clearTimeout(timer);
  }, [reload]);

  const applyLoginResponse = useCallback(
    async (data: WeChatLoginResponse) => {
      if (data.status === "confirmed") {
        setLogin(null);
        setPin("");
        setBanner("connectedBanner");
        await reload();
        return;
      }

      if (data.status === "cancelled") {
        setLogin(null);
        setPin("");
        return;
      }

      if (data.status === "expired_refreshed") {
        setPin("");
        setLogin((prev) => ({
          loginId: data.login_id,
          status: "expired_refreshed",
          qrSvg: data.qr_svg ?? prev?.qrSvg ?? null,
          errorCode: null,
          networkRetry: false,
          refreshedReason:
            data.error === "pin_blocked" ? "pin_blocked" : "expired",
          terminal: false,
        }));
        return;
      }

      if (data.status === "need_pin") {
        const pinErr =
          data.error && PIN_ERROR_CODES.has(data.error) ? data.error : null;
        setLogin((prev) => ({
          loginId: data.login_id,
          status: "need_pin",
          qrSvg: data.qr_svg ?? prev?.qrSvg ?? null,
          errorCode: pinErr,
          networkRetry: false,
          refreshedReason: null,
          terminal: false,
        }));
        return;
      }

      if (data.error === "network" && !isTerminalResponse(data)) {
        setLogin((prev) => ({
          loginId: data.login_id,
          status: data.status,
          qrSvg: data.qr_svg ?? prev?.qrSvg ?? null,
          errorCode: null,
          networkRetry: true,
          refreshedReason: prev?.refreshedReason ?? null,
          terminal: false,
        }));
        return;
      }

      if (isTerminalResponse(data)) {
        setLogin((prev) => ({
          loginId: data.login_id,
          status: data.status,
          qrSvg: data.qr_svg ?? prev?.qrSvg ?? null,
          errorCode: data.error ?? null,
          networkRetry: false,
          refreshedReason: null,
          terminal: true,
        }));
        return;
      }

      setLogin((prev) => ({
        loginId: data.login_id,
        status: data.status,
        qrSvg: data.qr_svg ?? prev?.qrSvg ?? null,
        errorCode: null,
        networkRetry: false,
        refreshedReason:
          data.status === "scanned" ? null : (prev?.refreshedReason ?? null),
        terminal: false,
      }));
    },
    [reload],
  );

  const shouldPoll =
    login !== null && !login.terminal && POLLABLE_STATUSES.has(login.status);
  const pollLoginId = shouldPoll ? login.loginId : null;

  useEffect(() => {
    if (!pollLoginId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const tick = async () => {
      try {
        const res = await fetch(
          `/api/weixin-accounts/login/${encodeURIComponent(pollLoginId)}`,
          { cache: "no-store" },
        );
        if (cancelled) return;
        if (res.ok) {
          const data = (await res.json()) as WeChatLoginResponse;
          if (cancelled) return;
          await applyLoginResponse(data);
          if (
            !cancelled &&
            !isTerminalResponse(data) &&
            POLLABLE_STATUSES.has(data.status)
          ) {
            timer = setTimeout(() => void tick(), POLL_MS);
          }
          return;
        }
        if (res.status === 404) {
          setLogin((prev) =>
            prev
              ? {
                  ...prev,
                  status: "failed",
                  errorCode: "unknown_login",
                  networkRetry: false,
                  terminal: true,
                }
              : null,
          );
          return;
        }
        setLogin((prev) => (prev ? { ...prev, networkRetry: true } : null));
        timer = setTimeout(() => void tick(), POLL_MS);
      } catch {
        if (cancelled) return;
        setLogin((prev) => (prev ? { ...prev, networkRetry: true } : null));
        timer = setTimeout(() => void tick(), POLL_MS);
      }
    };

    timer = setTimeout(() => void tick(), POLL_MS);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [pollLoginId, applyLoginResponse]);

  const startLogin = useCallback(async () => {
    setError(null);
    setBanner(null);
    setTestSentFor(null);
    setPin("");
    try {
      const res = await fetch("/api/weixin-accounts/login", {
        method: "POST",
      });
      if (!res.ok) {
        setError((await errorDetail(res)) ?? "errStart");
        return;
      }
      const data = (await res.json()) as WeChatLoginResponse;
      await applyLoginResponse(data);
    } catch {
      setError("errStart");
    }
  }, [applyLoginResponse]);

  const submitPinAction = useAction(async () => {
    if (!login || !pin.trim()) return;
    setError(null);
    try {
      const res = await fetch(
        `/api/weixin-accounts/login/${encodeURIComponent(login.loginId)}/pin`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ pin: pin.trim() }),
        },
      );
      if (!res.ok) {
        const detail = await errorDetail(res);
        setLogin((prev) =>
          prev
            ? { ...prev, errorCode: detail ?? "invalid_pin" }
            : null,
        );
        return;
      }
      const data = (await res.json()) as WeChatLoginResponse;
      if (
        data.status === "need_pin" ||
        (data.error && PIN_ERROR_CODES.has(data.error))
      ) {
        setPin("");
      }
      await applyLoginResponse(data);
    } catch {
      setLogin((prev) => (prev ? { ...prev, networkRetry: true } : null));
    }
  });

  const handlePinSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void submitPinAction.run();
  };

  const cancelLogin = useCallback(async () => {
    if (!login) return;
    const id = login.loginId;
    setError(null);
    try {
      const res = await fetch(
        `/api/weixin-accounts/login/${encodeURIComponent(id)}`,
        { method: "DELETE" },
      );
      if (!res.ok && res.status !== 404) {
        setError((await errorDetail(res)) ?? "errCancel");
      }
    } catch {
      setError("errCancel");
    }
    setLogin(null);
    setPin("");
  }, [login]);

  const sendTest = useCallback(async (sourceId: string) => {
    setError(null);
    setTestSentFor(null);
    try {
      const res = await fetch(
        `/api/weixin-accounts/${encodeURIComponent(sourceId)}/test`,
        { method: "POST" },
      );
      if (!res.ok) {
        setError((await errorDetail(res)) ?? "errTest");
        return;
      }
      const data = (await res.json()) as WeChatTestResponse;
      if (data.ok) {
        setTestSentFor(sourceId);
      } else {
        setError(data.error ?? "errTest");
      }
    } catch {
      setError("errTest");
    }
  }, []);

  const disconnectAction = useAction(async (sourceId: string) => {
    setError(null);
    setTestSentFor(null);
    try {
      const res = await fetch(
        `/api/weixin-accounts/${encodeURIComponent(sourceId)}`,
        { method: "DELETE" },
      );
      if (!res.ok) {
        setError((await errorDetail(res)) ?? "errDisconnect");
        return;
      }
      await reload();
    } catch {
      setError("errDisconnect");
    }
  });

  if (enabled !== true) return null;

  const mine = accounts.filter((a) => a.is_mine);
  const others = accounts.filter((a) => !a.is_mine);
  const errorText =
    error && error in ERR_KEYS ? t(error as WeChatKey) : error;

  return (
    <section data-component="WeChatAccounts" className="space-y-3">
      <div>
        <h2 className="text-sm font-semibold">{t("title")}</h2>
        <p className="text-xs text-[var(--color-muted)]">{t("intro")}</p>
      </div>

      {errorText && (
        <p role="alert" className="text-xs text-[var(--color-danger)]">
          {errorText}
        </p>
      )}

      {banner && (
        <p
          role="status"
          className="rounded-lg border border-[var(--color-success)]/35 bg-[var(--color-success)]/10 px-3 py-2 text-xs text-[var(--color-success)]"
        >
          ✓ {t(banner as WeChatKey)}
        </p>
      )}

      {login && (
        <div
          data-testid="wechat-login-flow"
          className="space-y-3 rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] p-3"
        >
          {login.terminal ? (
            <div className="space-y-2">
              <p role="alert" className="text-xs text-[var(--color-danger)]">
                {t(loginErrorKey(login.errorCode, login.status))}
              </p>
              <div className="flex flex-wrap gap-2">
                <ActionButton
                  busyLabel={t("connecting")}
                  className={BTN_PRIMARY}
                  data-appmcp-hint="Retry WeChat QR sign-in"
                  onAction={() => startLogin()}
                >
                  {t("retry")}
                </ActionButton>
                <button
                  type="button"
                  className={BTN}
                  data-appmcp-hint="Dismiss WeChat sign-in error"
                  onClick={() => setLogin(null)}
                >
                  {t("dismiss")}
                </button>
              </div>
            </div>
          ) : login.status === "need_pin" ? (
            <CredentialForm onSubmit={handlePinSubmit} className="space-y-2">
              <p className="text-sm font-semibold">{t("pinTitle")}</p>
              <p className="text-xs text-[var(--color-muted)]">{t("pinHint")}</p>
              {login.errorCode && (
                <p role="alert" className="text-xs text-[var(--color-danger)]">
                  {t(loginErrorKey(login.errorCode, login.status))}
                </p>
              )}
              {login.networkRetry && (
                <p className="text-xs text-[var(--color-warn-text)]">
                  {t("networkNotice")}
                </p>
              )}
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  value={pin}
                  onChange={(e) => setPin(e.target.value)}
                  placeholder={t("pinPlaceholder")}
                  aria-label={t("pinLabel")}
                  data-appmcp-hint="Enter WeChat verification PIN"
                  className={`${INPUT} max-w-[200px]`}
                />
                <ActionButton
                  type="submit"
                  busy={submitPinAction.pending}
                  busyLabel={t("pinSubmitting")}
                  disabled={!pin.trim()}
                  className={BTN_PRIMARY}
                  data-appmcp-hint="Submit WeChat verification PIN"
                >
                  {t("pinSubmit")}
                </ActionButton>
                <ActionButton
                  busyLabel={t("cancelling")}
                  className={BTN}
                  data-appmcp-hint="Cancel WeChat sign-in"
                  onAction={() => cancelLogin()}
                >
                  {t("cancel")}
                </ActionButton>
              </div>
            </CredentialForm>
          ) : (
            <div className="space-y-2">
              <p className="text-sm font-semibold">{t("qrTitle")}</p>
              <p className="text-xs text-[var(--color-muted)]">
                {login.status === "scanned" ? t("qrScanned") : t("qrHint")}
              </p>
              {login.refreshedReason === "pin_blocked" && (
                <p
                  role="alert"
                  className="rounded-lg border border-[var(--color-warn)]/40 bg-[var(--color-warn)]/10 px-3 py-2 text-xs text-[var(--color-warn-text)]"
                >
                  {t("qrPinBlocked")}
                </p>
              )}
              {login.refreshedReason === "expired" && (
                <p
                  role="status"
                  className="text-xs text-[var(--color-warn-text)]"
                >
                  {t("qrRefreshed")}
                </p>
              )}
              {login.networkRetry && (
                <p className="text-xs text-[var(--color-warn-text)]">
                  {t("networkNotice")}
                </p>
              )}
              {login.qrSvg ? (
                <div
                  data-testid="wechat-qr-svg"
                  className="inline-block rounded bg-white p-2"
                  dangerouslySetInnerHTML={{ __html: login.qrSvg }}
                />
              ) : (
                <p className="text-xs text-[var(--color-muted)]">
                  {t("qrWaiting")}
                </p>
              )}
              <div>
                <ActionButton
                  busyLabel={t("cancelling")}
                  className={BTN}
                  data-appmcp-hint="Cancel WeChat sign-in"
                  onAction={() => cancelLogin()}
                >
                  {t("cancel")}
                </ActionButton>
              </div>
            </div>
          )}
        </div>
      )}

      <div className="space-y-2 rounded-lg border border-[var(--color-surface-2)] p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-sm font-semibold">{t("accountsHead")}</p>
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton
              busyLabel={t("connecting")}
              className={BTN_PRIMARY}
              disabled={login !== null && !login.terminal}
              data-appmcp-hint="Start WeChat QR login to connect an account"
              onAction={() => startLogin()}
            >
              {t("connect")}
            </ActionButton>
            <ActionButton
              className={BTN}
              data-appmcp-hint="Refresh WeChat accounts list"
              onAction={() => reload()}
            >
              {t("refresh")}
            </ActionButton>
          </div>
        </div>

        <ul className="space-y-2">
          {!loaded && (
            <li>
              <PanelLoading />
            </li>
          )}
          {loaded && mine.length === 0 && (
            <li className="text-xs text-[var(--color-muted)]">{t("none")}</li>
          )}
          {mine.map((a) => (
            <li
              key={a.source_id}
              data-weixin-account={a.source_id}
              className="space-y-2 rounded-lg border border-[var(--color-surface-2)] p-2.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-semibold">
                      {a.account_label}
                    </span>
                    <span
                      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${BADGE_CLS[a.status]}`}
                    >
                      {t(`status.${a.status}` as WeChatKey)}
                    </span>
                  </div>
                  <p className="text-[11px] text-[var(--color-muted)]">
                    {t("profile", { profile: a.profile })}
                    {a.last_inbound_at !== null
                      ? hydrated
                        ? ` · ${t("lastMessage", {
                            time: new Date(
                              a.last_inbound_at * 1000,
                            ).toLocaleString(),
                          })}`
                        : ""
                      : ` · ${t("noMessagesYet")}`}
                  </p>
                  {a.last_error && (
                    <p className="text-[11px] text-[var(--color-danger)]">
                      {a.last_error}
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-1">
                  {a.status === "paused" && (
                    <ActionButton
                      busyLabel={t("connecting")}
                      className={`${GHOST} text-[var(--color-accent)]`}
                      data-appmcp-hint="Reconnect paused WeChat account"
                      onAction={() => startLogin()}
                    >
                      {t("reconnect")}
                    </ActionButton>
                  )}
                  <ActionButton
                    busyLabel={t("sending")}
                    className={BTN}
                    disabled={a.status !== "connected"}
                    data-appmcp-hint="Send test message to WeChat"
                    onAction={() => sendTest(a.source_id)}
                  >
                    {t("sendTest")}
                  </ActionButton>
                  <button
                    type="button"
                    className={`${GHOST} text-[var(--color-danger)]`}
                    disabled={disconnectAction.pending}
                    data-appmcp-hint="Disconnect WeChat account"
                    onClick={() => setConfirmDisconnect(a)}
                  >
                    {t("disconnect")}
                  </button>
                </div>
              </div>

              {testSentFor === a.source_id && (
                <p
                  role="status"
                  className="rounded-lg border border-[var(--color-success)]/35 bg-[var(--color-success)]/10 px-3 py-1.5 text-xs text-[var(--color-success)]"
                >
                  ✓ {t("testSent")}
                </p>
              )}
            </li>
          ))}
        </ul>
      </div>

      {others.length > 0 && (
        <div data-testid="wechat-others" className="space-y-1">
          <p className="text-sm font-semibold">{t("othersHead")}</p>
          <p className="text-xs text-[var(--color-muted)]">{t("othersNote")}</p>
          <div className="overflow-x-auto">
            <table className="w-full table-fixed text-left text-xs">
              <thead className="text-[var(--color-muted)]">
                <tr>
                  {(["colPerson", "colAccount", "colStatus"] as const).map(
                    (k) => (
                      <th
                        key={k}
                        className="resize-x overflow-hidden border-b border-[var(--color-border)] px-2 py-1 font-medium"
                      >
                        {t(k)}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {others.map((o) => (
                  <tr
                    key={o.source_id}
                    className="border-b border-[var(--color-surface-2)]"
                  >
                    <td className="truncate px-2 py-1">{o.owner_name}</td>
                    <td className="truncate px-2 py-1">{o.account_label}</td>
                    <td className={`px-2 py-1 ${TONE[o.status]}`}>
                      {t(`status.${o.status}` as WeChatKey)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {confirmDisconnect && (
        <ConfirmDialog
          title={t("confirmDisconnectTitle")}
          body={t("confirmDisconnectBody", {
            label: confirmDisconnect.account_label,
          })}
          confirmLabel={t("disconnect")}
          onCancel={() => setConfirmDisconnect(null)}
          onConfirm={() => {
            const id = confirmDisconnect.source_id;
            setConfirmDisconnect(null);
            return disconnectAction.run(id);
          }}
        />
      )}
    </section>
  );
}

const ERR_KEYS: Record<string, true> = {
  errLoad: true,
  errStart: true,
  errCancel: true,
  errTest: true,
  errDisconnect: true,
};
