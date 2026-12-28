"""Click every link of a local dev preview in headless Chrome and record what visibly happens.

A link can have a valid ``href`` and still do nothing a person can see, such as
``#about`` when that box is already on screen. This drives Chrome over CDP with
real mouse input. Page loads caused by a click are recorded and then stopped,
and every request to another origin is blocked, so no off-site page is opened.
"""

from __future__ import annotations

import json
import time
import urllib.request
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urldefrag, urlparse

from hermes_cli.app_clone_spec import classify_link, redact_text

NAVIGATED = "navigated"
CURRENT_PAGE = "current_page"
SCROLLED = "scrolled"
FOCUSED = "focused"
CHANGED = "changed"
NO_EFFECT = "none"
NOT_CLICKABLE = "not_clickable"
INCONCLUSIVE = "inconclusive"

_MAX_CLICKS = 150
_VIEWPORT = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}

_LIST_LINKS_JS = """
[...document.querySelectorAll('a[href]')].map((a, index) => ({
  index,
  href: a.getAttribute('href').trim(),
  url: a.href,
  base: document.baseURI,
  label: (a.textContent.replace(/\\s+/g, ' ').trim()
    || a.getAttribute('aria-label') || a.title
    || (a.querySelector('img') || {}).alt || ''),
}))
"""

# The point must hit the link itself, so covered and off-screen links are reported, not clicked.
_LOCATE_JS = """
(() => {
  const a = document.querySelectorAll('a[href]')[%d];
  if (!a) return null;
  const inView = [...a.getClientRects()].some(r => r.top >= 0 && r.bottom <= innerHeight);
  if (!inView) a.scrollIntoView({block: 'center', behavior: 'instant'});
  for (const r of a.getClientRects()) {
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const hit = r.width && r.height && document.elementFromPoint(x, y);
    if (hit && (a === hit || a.contains(hit))) return {x, y};
  }
  return null;
})()
"""

_STATE_JS = """
(() => {
  const a = document.querySelectorAll('a[href]')[%d];
  const f = document.activeElement;
  const scrolled = [...document.querySelectorAll('*')]
    .filter(e => e.scrollTop || e.scrollLeft).map(e => [Math.round(e.scrollLeft), Math.round(e.scrollTop)]);
  return {
    url: location.href,
    scroll: JSON.stringify([Math.round(scrollX), Math.round(scrollY), scrolled]),
    focus: f && f !== document.body && f !== a && !(a && a.contains(f))
      ? f.tagName + '#' + f.id + '.' + f.className : '',
  };
})()
"""


class _Cdp:
    """Minimal synchronous CDP client driving one page through the browser endpoint.

    New tabs are only announced (and paused before they load) at browser level.
    """

    def __init__(self, ws: Any, origin: str) -> None:
        self._ws = ws
        self._origin = origin
        self._next_id = 0
        self._session = ""
        self.stop_loads = False
        self.opened: List[str] = []

    def _on_event(self, msg: Mapping[str, Any]) -> None:
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "Fetch.requestPaused":
            url = params["request"]["url"] + params["request"].get("urlFragment", "")
            is_page = params.get("resourceType") == "Document"
            if is_page and self.stop_loads:
                self.opened.append(url)
            local = url.startswith((self._origin + "/", "data:", "blob:"))
            if not local or (is_page and self.stop_loads):
                self._send("Fetch.failRequest", {"requestId": params["requestId"], "errorReason": "Aborted"})
            else:
                self._send("Fetch.continueRequest", {"requestId": params["requestId"]})
        elif method == "Page.frameRequestedNavigation" or method == "Page.windowOpen":
            if self.stop_loads:
                self.opened.append(str(params.get("url") or ""))
        elif method == "Target.attachedToTarget":
            info = params["targetInfo"]
            if info["type"] == "page" and not self._session:
                self._session = params["sessionId"]
            elif info["type"] == "page":
                if self.stop_loads:
                    self.opened.append(str(info.get("url") or ""))
                self._send("Target.closeTarget", {"targetId": info["targetId"]}, session="")
            if params.get("waitingForDebugger") and params["sessionId"] == self._session:
                self._send("Runtime.runIfWaitingForDebugger", {})
        elif method == "Page.javascriptDialogOpening":
            self._send("Page.handleJavaScriptDialog", {"accept": False})

    def _send(self, method: str, params: Mapping[str, Any], session: Optional[str] = None) -> int:
        self._next_id += 1
        msg: Dict[str, Any] = {"id": self._next_id, "method": method, "params": dict(params)}
        session = self._session if session is None else session
        if session:
            msg["sessionId"] = session
        self._ws.send(json.dumps(msg))
        return self._next_id

    def call(self, method: str, timeout: float = 20.0, **params: Any) -> Dict[str, Any]:
        call_id = self._send(method, params)
        deadline = time.monotonic() + timeout
        while True:
            msg = json.loads(self._ws.recv(timeout=max(0.01, deadline - time.monotonic())))
            if msg.get("id") == call_id:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error'].get('message')}")
                return msg.get("result") or {}
            self._on_event(msg)

    def attach(self) -> None:
        self.call("Target.setAutoAttach", autoAttach=True, waitForDebuggerOnStart=True, flatten=True)
        if not self._session:
            self.pump(5, until="Target.attachedToTarget")
        if not self._session:
            raise RuntimeError("Chrome has no page to click links in")
        self.call("Page.enable")
        self.call("Page.setDownloadBehavior", behavior="deny")
        self.call("Emulation.setDeviceMetricsOverride", **_VIEWPORT)
        self.call("Network.setBypassServiceWorker", bypass=True)
        self.call("Fetch.enable", patterns=[{"urlPattern": "*"}])

    def pump(self, seconds: float, until: Optional[str] = None) -> None:
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            try:
                msg = json.loads(self._ws.recv(timeout=left))
            except TimeoutError:
                return
            self._on_event(msg)
            if until and msg.get("method") == until:
                return

    def evaluate(self, expression: str) -> Any:
        return self.call("Runtime.evaluate", expression=expression, returnByValue=True)["result"].get("value")

    def open(self, url: str) -> None:
        self.stop_loads = False
        self.call("Page.bringToFront")
        self.call("Page.navigate", url="about:blank")
        self.pump(2, until="Page.loadEventFired")
        self.call("Page.navigate", url=url)
        self.pump(15, until="Page.loadEventFired")
        self.pump(0.4)  # hydration

    def shot(self, index: int) -> str:
        """Screenshot without the clicked link, whose own pressed or focus style is not an effect."""
        style = f"document.querySelectorAll('a[href]')[{index}]?.style"
        self.evaluate(f"{style}.setProperty('visibility', 'hidden', 'important')")
        data = self.call("Page.captureScreenshot", format="png")["data"]
        self.evaluate(f"{style}.removeProperty('visibility')")
        return data


def _click(cdp: _Cdp, page_url: str, link: Mapping[str, Any]) -> Tuple[str, str]:
    """Click one link on a fresh page; return ``(effect, opened_url)``."""
    index = int(link["index"])
    cdp.open(page_url)
    point = cdp.evaluate(_LOCATE_JS % index)
    if not point:
        return NOT_CLICKABLE, ""
    mouse = {"x": point["x"], "y": point["y"]}
    cdp.call("Input.dispatchMouseEvent", type="mouseMoved", **mouse)
    cdp.pump(0.35)  # hover styles settle before the baseline
    before = cdp.evaluate(_STATE_JS % index)
    baseline = cdp.shot(index)
    cdp.pump(0.3)
    animated = cdp.shot(index) != baseline

    cdp.opened.clear()
    cdp.stop_loads = True
    press = {**mouse, "button": "left", "clickCount": 1}
    cdp.call("Input.dispatchMouseEvent", type="mousePressed", **press)
    cdp.call("Input.dispatchMouseEvent", type="mouseReleased", **press)

    frames: List[str] = []
    after = before
    here = urldefrag(before["url"])[0]
    for delay in (0.15, 0.6, 1.0):  # a highlight may fade, a route change may take a moment
        cdp.pump(delay)
        opened = [u for u in cdp.opened if u and u != "about:blank" and not u.startswith("javascript:")]
        after = cdp.evaluate(_STATE_JS % index) or after
        targets = [u for u in [*opened, after["url"]] if urldefrag(u)[0] != here]
        if targets:
            return NAVIGATED, targets[0]
        if after["scroll"] != before["scroll"]:
            return SCROLLED, ""
        if after["focus"] and after["focus"] != before["focus"]:
            return FOCUSED, ""
        frames.append(cdp.shot(index))
        if not animated and frames[-1] != baseline:
            return CHANGED, ""
    if urldefrag(str(link["url"])) == (here, "") and "#" not in str(link["href"]):
        return CURRENT_PAGE, ""
    return (INCONCLUSIVE if animated else NO_EFFECT), ""


def click_links(cdp_url: str, page_urls: Sequence[str], *, max_seconds: float = 600.0) -> List[Dict[str, Any]]:
    """Click every link on *page_urls* through the Chrome at *cdp_url*."""
    from websockets.sync.client import connect

    with urllib.request.urlopen(f"{cdp_url}/json/version", timeout=10) as resp:  # noqa: S310 - loopback CDP
        ws_url = json.load(resp)["webSocketDebuggerUrl"]
    parsed = urlparse(page_urls[0])
    results: List[Dict[str, Any]] = []
    deadline = time.monotonic() + max_seconds
    with connect(ws_url, max_size=None) as ws:
        cdp = _Cdp(ws, f"{parsed.scheme}://{parsed.netloc}")
        cdp.attach()
        for page_url in page_urls:
            cdp.open(page_url)
            landed = str(cdp.evaluate("location.href") or page_url)
            for link in cdp.evaluate(_LIST_LINKS_JS) or []:
                target = classify_link(str(link["href"]), page_url=landed, base_href=str(link["base"]))
                if target is None:
                    continue
                if len(results) >= _MAX_CLICKS or time.monotonic() > deadline:
                    effect, opened = INCONCLUSIVE, ""
                else:
                    effect, opened = _click(cdp, page_url, link)
                shown = classify_link(opened, page_url=landed) if opened else None
                results.append(
                    {
                        "page": urlparse(landed).path or "/",
                        "label": redact_text(str(link["label"]))[:80],
                        "url": target["url"] or target["path"],
                        "kind": target["kind"],
                        "effect": effect,
                        "opened": shown["url"] if shown else "",
                    }
                )
    return results


def click_test_preview(
    chromium_path: str,
    page_urls: Sequence[str],
    *,
    launch: Optional[Callable[..., Any]] = None,
    max_seconds: float = 600.0,
) -> List[Dict[str, Any]]:
    """Launch headless Chrome and click every link on *page_urls*."""
    if launch is None:
        from hermes_cli.app_clone_cmd import _ephemeral_cdp_chrome as launch

    with launch(chromium_path, "about:blank") as cdp_url:
        if not cdp_url:
            raise RuntimeError("headless Chrome did not start for the click test")
        return click_links(cdp_url, page_urls, max_seconds=max_seconds)
