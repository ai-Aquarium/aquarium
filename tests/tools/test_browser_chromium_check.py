"""Tests for Chromium-presence detection in browser_tool.

Regression guard for the "browser tool advertised but Chromium missing"
class of bug — where ``agent-browser`` CLI is discoverable but no
Chromium build is on disk, causing every browser_* tool call to hang
for the full command timeout before surfacing a useless error.
"""

import os

import pytest

from tools import browser_tool as bt


@pytest.fixture(autouse=True)
def _reset_chromium_cache():
    bt._cached_chromium_installed = None
    yield
    bt._cached_chromium_installed = None


class TestChromiumSearchRoots:
    def test_respects_playwright_browsers_path_env(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        roots = bt._chromium_search_roots()
        assert str(tmp_path) == roots[0]

    def test_ignores_playwright_browsers_path_zero(self, monkeypatch):
        # Playwright treats "0" as "skip browser download" — not a real path.
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "0")
        roots = bt._chromium_search_roots()
        assert "0" not in roots

    def test_always_includes_default_ms_playwright_cache(self, monkeypatch):
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        roots = bt._chromium_search_roots()
        home = bt._browser_subprocess_home()
        assert any(r == os.path.join(home, ".cache", "ms-playwright") for r in roots)

    def test_searches_the_home_agent_browser_runs_with(self, monkeypatch, tmp_path):
        # A profile-home subprocess HOME (containers) must be searched, not
        # this process's HOME: agent-browser only looks under its own HOME.
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        sub_home = tmp_path / "profile-home"
        monkeypatch.setattr(bt, "_build_browser_env", lambda: {"HOME": str(sub_home)})
        roots = bt._chromium_search_roots()
        assert os.path.join(str(sub_home), ".agent-browser", "browsers") in roots
        assert os.path.join(str(sub_home), ".cache", "ms-playwright") in roots
        assert os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright") not in roots


class TestChromiumInstalled:
    def test_cached_result_is_per_browser_home(self, monkeypatch, tmp_path):
        # Profiles in one gateway process can have different browser homes.
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        monkeypatch.delenv("AGENT_BROWSER_EXECUTABLE_PATH", raising=False)
        monkeypatch.setattr(bt.shutil, "which", lambda name: None)
        with_chrome = tmp_path / "a"
        (with_chrome / ".agent-browser" / "browsers" / "chrome-159.0.1").mkdir(parents=True)
        without = tmp_path / "b"
        without.mkdir()
        home = {"HOME": str(without)}
        monkeypatch.setattr(bt, "_build_browser_env", lambda: dict(home))
        assert bt._chromium_installed() is False
        home["HOME"] = str(with_chrome)
        assert bt._chromium_installed() is True
        home["HOME"] = str(without)
        assert bt._chromium_installed() is False

    def test_true_when_plain_chromium_on_path(self, monkeypatch):
        monkeypatch.delenv("AGENT_BROWSER_EXECUTABLE_PATH", raising=False)
        monkeypatch.setattr(
            bt.shutil,
            "which",
            lambda name: "/usr/bin/chromium" if name == "chromium" else None,
        )

        assert bt._chromium_installed() is True

    def test_true_when_chromium_dir_present(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        (tmp_path / "chromium-1208").mkdir()
        assert bt._chromium_installed() is True

    def test_true_when_headless_shell_present(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        (tmp_path / "chromium_headless_shell-1208").mkdir()
        assert bt._chromium_installed() is True




    def test_true_when_agent_browser_installed_chrome(self, monkeypatch, tmp_path):
        monkeypatch.delenv("AGENT_BROWSER_EXECUTABLE_PATH", raising=False)
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        monkeypatch.setattr(bt.shutil, "which", lambda name: None)
        monkeypatch.setattr(bt, "_build_browser_env", lambda: {"HOME": str(tmp_path)})
        (tmp_path / ".agent-browser" / "browsers" / "chrome-159.0.8154.112").mkdir(parents=True)
        assert bt._chromium_installed() is True

    def test_false_when_only_this_process_home_has_a_browser(self, monkeypatch, tmp_path):
        monkeypatch.delenv("AGENT_BROWSER_EXECUTABLE_PATH", raising=False)
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
        monkeypatch.setattr(bt.shutil, "which", lambda name: None)
        own_home, sub_home = tmp_path / "own", tmp_path / "sub"
        (own_home / ".cache" / "ms-playwright" / "chromium-1243").mkdir(parents=True)
        sub_home.mkdir()
        monkeypatch.setenv("HOME", str(own_home))
        monkeypatch.setattr(bt, "_build_browser_env", lambda: {"HOME": str(sub_home)})
        assert bt._chromium_installed() is False

    def test_result_cached(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        (tmp_path / "chromium-1208").mkdir()
        assert bt._chromium_installed() is True
        # Delete after first call — cached True should still return True.
        (tmp_path / "chromium-1208").rmdir()
        assert bt._chromium_installed() is True


class TestCheckBrowserRequirementsChromium:

    def test_local_mode_with_chromium_returns_true(self, monkeypatch, tmp_path):
        monkeypatch.setattr(bt, "_is_camofox_mode", lambda: False)
        monkeypatch.setattr(bt, "_find_agent_browser", lambda **_kw: "/usr/local/bin/agent-browser")
        monkeypatch.setattr(bt, "_requires_real_termux_browser_install", lambda _: False)
        monkeypatch.setattr(bt, "_get_cloud_provider", lambda: None)
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        (tmp_path / "chromium-1208").mkdir()

        assert bt.check_browser_requirements() is True

    def test_cloud_mode_does_not_require_local_chromium(self, monkeypatch, tmp_path):
        """Cloud browsers (Browserbase etc.) host their own Chromium."""
        class FakeProvider:
            def is_configured(self):
                return True
            def provider_name(self):
                return "browserbase"

        monkeypatch.setattr(bt, "_is_camofox_mode", lambda: False)
        monkeypatch.setattr(bt, "_find_agent_browser", lambda **_kw: "/usr/local/bin/agent-browser")
        monkeypatch.setattr(bt, "_requires_real_termux_browser_install", lambda _: False)
        monkeypatch.setattr(bt, "_get_cloud_provider", lambda: FakeProvider())
        # Point chromium search at an empty dir — should not matter for cloud.
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        monkeypatch.setattr("os.path.expanduser", lambda p: str(tmp_path / "fakehome"))

        assert bt.check_browser_requirements() is True

    def test_startup_check_uses_lightweight_agent_browser_lookup(self, monkeypatch, tmp_path):
        seen = []

        def fake_find_agent_browser(**kwargs):
            seen.append(kwargs)
            return "/usr/local/bin/agent-browser"

        monkeypatch.setattr(bt, "_is_camofox_mode", lambda: False)
        monkeypatch.setattr(bt, "_find_agent_browser", fake_find_agent_browser)
        monkeypatch.setattr(bt, "_requires_real_termux_browser_install", lambda _: False)
        monkeypatch.setattr(bt, "_get_cloud_provider", lambda: None)
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        (tmp_path / "chromium-1208").mkdir()

        assert bt.check_browser_requirements() is True
        assert seen == [{"validate": False}]

    def test_camofox_mode_does_not_require_chromium(self, monkeypatch, tmp_path):
        monkeypatch.setattr(bt, "_is_camofox_mode", lambda: True)
        # Even with no chromium on disk, camofox drives its own backend.
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        monkeypatch.setattr("os.path.expanduser", lambda p: str(tmp_path / "fakehome"))

        assert bt.check_browser_requirements() is True


class TestRunBrowserCommandChromiumGuard:
    """Verify _run_browser_command fails fast (no timeout hang) when
    Chromium is missing in local mode.
    """


