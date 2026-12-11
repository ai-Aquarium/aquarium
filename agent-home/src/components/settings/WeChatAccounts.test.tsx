// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WeChatAccounts } from "@/components/settings/WeChatAccounts";
import { pickLang, translate } from "@/components/settings/wechatStrings";
import en from "@/i18n/messages/en/wechat.json";
import zhHant from "@/i18n/messages/zh-Hant/wechat.json";
import type { WeChatAccount } from "@/types";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const SAMPLE_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128"><rect width="128" height="128" fill="#111"/></svg>';
const SAMPLE_SVG_2 =
  '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128"><rect width="128" height="128" fill="#222"/></svg>';

function account(over: Partial<WeChatAccount> = {}): WeChatAccount {
  return {
    source_id: "src-wx-1",
    account_label: "wx••••89",
    owner_user_id: "leo",
    owner_name: "Leo",
    is_mine: true,
    profile: "default",
    status: "connected",
    paused_until: null,
    last_error: null,
    last_inbound_at: 1_760_000_000,
    ...over,
  };
}

describe("WeChatAccounts", () => {
  it("hides completely when enabled is false", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ enabled: false, accounts: [] })),
    );
    const { container } = render(<WeChatAccounts />);
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    expect(container.querySelector('[data-component="WeChatAccounts"]')).toBeNull();
  });

  it("renders connected, paused, and stopped accounts and other people's status-only rows", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          enabled: true,
          accounts: [
            account({ source_id: "wx-1", account_label: "wx••••01", status: "connected" }),
            account({
              source_id: "wx-2",
              account_label: "wx••••02",
              status: "paused",
              last_inbound_at: null,
            }),
            account({
              source_id: "wx-3",
              account_label: "wx••••03",
              status: "stopped",
              last_inbound_at: null,
            }),
            account({
              source_id: "wx-other",
              account_label: "wx••••99",
              owner_user_id: "amy",
              owner_name: "Amy Chan",
              is_mine: false,
              status: "connected",
            }),
          ],
        }),
      ),
    );
    render(<WeChatAccounts />);
    await screen.findByText("wx••••01");
    expect(screen.getAllByText("Connected").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Paused – sign in again")).toBeTruthy();
    expect(screen.getByText("Stopped")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reconnect" })).toBeTruthy();

    const others = screen.getByTestId("wechat-others");
    expect(others.textContent).toContain("Amy Chan");
    expect(others.textContent).toContain("wx••••99");
    expect(others.querySelector("button")).toBeNull();
  });

  it("runs QR → poll → need_pin → pin_mismatch → PIN submit → confirmed and refreshes list", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let listCount = 0;
    let pollCount = 0;
    let pinCount = 0;
    const calls: Array<[string, string]> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      calls.push([method, url]);

      if (url === "/api/weixin-accounts" && method === "GET") {
        listCount += 1;
        return new Response(
          JSON.stringify({
            enabled: true,
            accounts: listCount > 1 ? [account()] : [],
          }),
        );
      }
      if (url === "/api/weixin-accounts/login" && method === "POST") {
        return new Response(
          JSON.stringify({
            login_id: "login-1",
            status: "wait",
            qr_svg: SAMPLE_SVG,
          }),
        );
      }
      if (url === "/api/weixin-accounts/login/login-1" && method === "GET") {
        pollCount += 1;
        if (pollCount === 1) {
          return new Response(
            JSON.stringify({
              login_id: "login-1",
              status: "wait",
              qr_svg: SAMPLE_SVG,
              error: "network",
              source_id: null,
            }),
          );
        }
        return new Response(
          JSON.stringify({
            login_id: "login-1",
            status: "need_pin",
            qr_svg: null,
            error: null,
            source_id: null,
          }),
        );
      }
      if (url === "/api/weixin-accounts/login/login-1/pin" && method === "POST") {
        pinCount += 1;
        if (pinCount === 1) {
          return new Response(
            JSON.stringify({
              login_id: "login-1",
              status: "need_pin",
              qr_svg: null,
              error: "pin_mismatch",
              source_id: null,
            }),
          );
        }
        return new Response(
          JSON.stringify({
            login_id: "login-1",
            status: "confirmed",
            qr_svg: null,
            error: null,
            source_id: "src-wx-1",
          }),
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<WeChatAccounts />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    const connectBtn = await screen.findByRole("button", { name: "Connect WeChat" });
    fireEvent.click(connectBtn);

    await screen.findByTestId("wechat-qr-svg");

    // Poll 1: transient network error -> notice shown, keeps polling
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    await screen.findByText(/Temporary network issue/);

    // Poll 2: transitions to need_pin
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    const pinInput = await screen.findByLabelText("Verification PIN");
    fireEvent.change(pinInput, { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit PIN" }));

    // First PIN attempt -> pin_mismatch, stays on PIN step
    await screen.findByText(/PIN did not match/);

    fireEvent.change(screen.getByLabelText("Verification PIN"), {
      target: { value: "123456" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Submit PIN" }));

    await screen.findByText(/WeChat account connected/);
    await screen.findByText("wx••••89");
    expect(calls.some(([m, u]) => m === "POST" && u === "/api/weixin-accounts/login/login-1/pin")).toBe(true);
  });

  it("handles expired_refreshed with error=pin_blocked by showing new QR + note", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/weixin-accounts") {
        return new Response(JSON.stringify({ enabled: true, accounts: [] }));
      }
      if (url === "/api/weixin-accounts/login" && method === "POST") {
        return new Response(
          JSON.stringify({ login_id: "login-2", status: "need_pin", qr_svg: null }),
        );
      }
      if (url === "/api/weixin-accounts/login/login-2/pin" && method === "POST") {
        return new Response(
          JSON.stringify({
            login_id: "login-2",
            status: "expired_refreshed",
            qr_svg: SAMPLE_SVG_2,
            error: "pin_blocked",
            source_id: null,
          }),
        );
      }
      return new Response(
        JSON.stringify({
          login_id: "login-2",
          status: "wait",
          qr_svg: SAMPLE_SVG_2,
          error: null,
          source_id: null,
        }),
      );
    });

    render(<WeChatAccounts />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    fireEvent.click(await screen.findByRole("button", { name: "Connect WeChat" }));
    const pinInput = await screen.findByLabelText("Verification PIN");
    fireEvent.change(pinInput, { target: { value: "999999" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit PIN" }));

    await screen.findByText(/Too many wrong PIN attempts/);
    expect(screen.getByTestId("wechat-qr-svg").innerHTML).toContain("#222");
  });

  it("cancels an active login via DELETE and supports terminal error retry", async () => {
    const calls: Array<[string, string]> = [];
    let starts = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      calls.push([method, url]);
      if (url === "/api/weixin-accounts") {
        return new Response(JSON.stringify({ enabled: true, accounts: [] }));
      }
      if (url === "/api/weixin-accounts/login" && method === "POST") {
        starts += 1;
        if (starts === 1) {
          return new Response(
            JSON.stringify({
              login_id: "login-err",
              status: "failed",
              qr_svg: null,
              error: "already_bound",
            }),
          );
        }
        return new Response(
          JSON.stringify({
            login_id: "login-cancel",
            status: "wait",
            qr_svg: SAMPLE_SVG,
          }),
        );
      }
      if (url === "/api/weixin-accounts/login/login-cancel" && method === "DELETE") {
        return new Response(JSON.stringify({ ok: true }));
      }
      return new Response("{}", { status: 404 });
    });

    render(<WeChatAccounts />);
    fireEvent.click(await screen.findByRole("button", { name: "Connect WeChat" }));
    await screen.findByText(/already connected to another Aquarium user/);

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByTestId("wechat-qr-svg");

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(screen.queryByTestId("wechat-login-flow")).toBeNull(),
    );
    expect(calls).toContainEqual(["DELETE", "/api/weixin-accounts/login/login-cancel"]);
  });

  it("sends test message and disconnects after confirmation", async () => {
    const calls: Array<[string, string]> = [];
    let removed = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      calls.push([method, url]);
      if (url === "/api/weixin-accounts" && method === "GET") {
        return new Response(
          JSON.stringify({ enabled: true, accounts: removed ? [] : [account()] }),
        );
      }
      if (url === "/api/weixin-accounts/src-wx-1/test" && method === "POST") {
        return new Response(JSON.stringify({ ok: true, error: null }));
      }
      if (url === "/api/weixin-accounts/src-wx-1" && method === "DELETE") {
        removed = true;
        return new Response(JSON.stringify({ ok: true }));
      }
      return new Response("{}", { status: 404 });
    });

    render(<WeChatAccounts />);
    await screen.findByText("wx••••89");

    fireEvent.click(screen.getByRole("button", { name: "Send test" }));
    await screen.findByText(/Test message sent/);

    fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    const confirmBtns = await screen.findAllByRole("button", { name: "Disconnect" });
    fireEvent.click(confirmBtns[confirmBtns.length - 1]);

    await screen.findByText(/You haven't connected a WeChat account yet/);
    expect(calls).toContainEqual(["POST", "/api/weixin-accounts/src-wx-1/test"]);
    expect(calls).toContainEqual(["DELETE", "/api/weixin-accounts/src-wx-1"]);
  });

  it("has every string in both languages", () => {
    expect(Object.keys(zhHant).sort()).toEqual(Object.keys(en).sort());
    expect(pickLang("zh-Hant")).toBe("zh-Hant");
    expect(pickLang("en")).toBe("en");
    expect(translate("zh-Hant", "connect")).toBe("連結 WeChat");
    expect(translate("en", "profile", { profile: "work" })).toContain("work");
  });
});
