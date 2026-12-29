"""Sign in with live browser (Sites): a person drives the server's own browser.

Some sites cannot be signed in to by a script: a bot check (Cloudflare) wants a
human click, or the login emails a one-time code. The site owner opens a live
browser here instead: the server's Chromium shows the site's login page, the
web UI shows its screen and forwards clicks and keys, and **Save session**
keeps the signed-in cookies (Playwright storage state) under the site owner.
Refreshes and studies then start from that session
(:func:`hermes_cli.site_sources.run_credential`).

The browser runs with the same network guard as a refresh, in its sign-in
window: page loads stay on the site's own domain and its ``login.hosts``,
iframes (the bot check) may load from public hosts, and data-changing URLs are
refused. One live browser per site; it closes after ``IDLE_SECONDS`` without
input, on Save or on Cancel.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import queue
import threading
import time
from typing import Any, Callable, Dict, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

VIEWPORT = (1024, 720)
IDLE_SECONDS = 600
MAX_LIVE = 3
#: Keys a person may press besides typing text.
KEYS = frozenset({
    "Enter", "Tab", "Backspace", "Delete", "Escape", "Space",
    "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown",
})
MAX_TEXT = 512


class LiveSignInError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class LiveBrowser:
    """One live browser on its own thread (the Playwright sync API is thread-bound)."""

    def __init__(self, site_id: str, start_url: str, base_url: str, login_hosts: Sequence[str], *,
                 headless: bool = True, driver_factory: Optional[Callable[..., Any]] = None,
                 login: Optional[str] = None, proxy: Optional[str] = None):
        self.site_id = site_id
        #: The site's named login this sign-in is for (None = the one site login).
        self.login = login
        self.start_url = start_url
        self.base_url = base_url
        self.login_hosts = list(login_hosts)
        self.headless = headless
        self.proxy = proxy
        self.blocked: list = []
        self.last_input = time.monotonic()
        self.closed = False
        self._driver_factory = driver_factory
        self._jobs: "queue.Queue[Any]" = queue.Queue()
        self._ready: concurrent.futures.Future = concurrent.futures.Future()
        self._thread = threading.Thread(target=self._loop, name=f"site-live-{site_id[:8]}", daemon=True)
        self._thread.start()

    def _open(self) -> Any:
        from hermes_cli import site_recipe_runner as srr

        guard = srr._network_guard(self.base_url, False, self.login_hosts)
        guard.signing_in = True
        factory = self._driver_factory or srr.PlaywrightDriver
        extra = {"proxy": self.proxy} if self.proxy else {}
        driver = factory(timeout_ms=30_000, guard=guard, on_blocked=self.blocked.append,
                         headless=self.headless, viewport=VIEWPORT, **extra)
        try:
            driver.goto(self.start_url)
        except Exception:  # noqa: BLE001 - the page may still show (a bot check, a slow page)
            logger.debug("live sign-in: opening %s did not settle", self.start_url, exc_info=True)
        return driver

    def _loop(self) -> None:
        try:
            driver = self._open()
        except Exception as exc:  # noqa: BLE001
            self.closed = True
            self._ready.set_exception(exc)
            return
        self._ready.set_result(True)
        try:
            while True:
                try:
                    job = self._jobs.get(timeout=5)
                except queue.Empty:
                    if time.monotonic() - self.last_input > IDLE_SECONDS:
                        break
                    continue
                if job is None:
                    break
                fn, fut = job
                try:
                    fut.set_result(fn(driver))
                except Exception as exc:  # noqa: BLE001
                    fut.set_exception(exc)
        finally:
            self.closed = True
            try:
                driver.close()
            except Exception:  # noqa: BLE001
                logger.debug("live sign-in: closing the browser failed", exc_info=True)
            while not self._jobs.empty():
                job = self._jobs.get_nowait()
                if job is not None:
                    job[1].set_exception(LiveSignInError("the live browser closed", 409))

    async def ready(self) -> None:
        await asyncio.wrap_future(self._ready)

    async def call(self, fn: Callable[[Any], Any]) -> Any:
        if self.closed:
            raise LiveSignInError("the live browser closed; start it again", 409)
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self._jobs.put((fn, fut))
        return await asyncio.wrap_future(fut)

    def close(self) -> None:
        self._jobs.put(None)

    async def status(self) -> Dict[str, Any]:
        url = await self.call(lambda d: d.current_url())
        return {"active": True, "url": url, "viewport": {"width": VIEWPORT[0], "height": VIEWPORT[1]},
                "login": self.login}

    async def screen(self) -> bytes:
        return await self.call(lambda d: d.screen())

    async def send(self, event: Mapping[str, Any]) -> None:
        kind = event.get("type")
        if kind == "click":
            x, y = _coord(event.get("x"), VIEWPORT[0]), _coord(event.get("y"), VIEWPORT[1])
            fn: Callable[[Any], Any] = lambda d: d.pointer_click(x, y)
        elif kind == "text":
            text = event.get("text")
            if not isinstance(text, str) or not text or len(text) > MAX_TEXT:
                raise LiveSignInError(f"text must be 1-{MAX_TEXT} characters")
            fn = lambda d: d.type_text(text)
        elif kind == "key":
            key = event.get("key")
            if key not in KEYS:
                raise LiveSignInError("that key is not supported")
            fn = lambda d: d.press_key(key)
        elif kind == "scroll":
            dy = event.get("dy")
            if not isinstance(dy, (int, float)) or abs(dy) > 5000:
                raise LiveSignInError("dy must be a number of pixels")
            fn = lambda d: d.wheel(float(dy))
        else:
            raise LiveSignInError("type must be click, text, key or scroll")
        self.last_input = time.monotonic()
        await self.call(fn)

    async def storage_state(self) -> Dict[str, Any]:
        return await self.call(lambda d: d.storage_state())


def _coord(value: Any, limit: int) -> float:
    if not isinstance(value, (int, float)) or not 0 <= value <= limit:
        raise LiveSignInError(f"click coordinates must be within the {VIEWPORT[0]}x{VIEWPORT[1]} screen")
    return float(value)


_LIVE: Dict[str, LiveBrowser] = {}


def get(site_id: str) -> Optional[LiveBrowser]:
    live = _LIVE.get(site_id)
    if live is not None and live.closed:
        _LIVE.pop(site_id, None)
        return None
    return live


async def start(site: Any, recipe: Optional[Mapping[str, Any]], *, headless: bool = True,
                driver_factory: Optional[Callable[..., Any]] = None, login: Optional[str] = None,
                proxy: Optional[str] = None) -> LiveBrowser:
    """Open (or reopen) the live browser of ``site`` on its login page."""
    from hermes_cli import site_recipe_runner as srr

    stop(site.id)
    if sum(1 for k in list(_LIVE) if get(k) is not None) >= MAX_LIVE:
        raise LiveSignInError("too many live browsers are open on this server; try again in a few minutes", 429)
    login_cfg = dict((recipe or {}).get("login") or {})
    start_url = site.login_url or site.base_url
    hosts = srr._login_hosts({"login": {**login_cfg, "url": start_url}})
    live = LiveBrowser(site.id, start_url, site.base_url, hosts, headless=headless,
                       driver_factory=driver_factory, login=login, proxy=proxy)
    _LIVE[site.id] = live
    try:
        await live.ready()
    except Exception as exc:
        _LIVE.pop(site.id, None)
        raise LiveSignInError(f"the server browser did not start: {type(exc).__name__}: {exc}", 503) from None
    return live


def stop(site_id: str) -> bool:
    live = _LIVE.pop(site_id, None)
    if live is None:
        return False
    live.close()
    return True
