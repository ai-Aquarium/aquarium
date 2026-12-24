"""The projects reconcile sweep honours ``projects.reconcile_in_gateway``.

A profile gateway serving one outside service sets it false: the sweep covers
every project on the box and needs the root's stores, which that profile's
settings don't reach.
"""

import asyncio
from unittest.mock import patch

import pytest

from gateway.run import GatewayRunner
from hermes_cli import projects_reconcile, projects_run


@pytest.fixture(autouse=True)
def _fresh_projects_config(monkeypatch):
    monkeypatch.setattr(projects_run, "_CONFIG_CACHE", None)


def _make_runner():
    runner = GatewayRunner.__new__(GatewayRunner)
    runner._running = True
    return runner


def _run_watcher(config):
    runner = _make_runner()
    swept = []

    async def fake_sleep(_delay):
        if swept:
            runner._running = False

    async def fake_to_thread(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    with patch("hermes_cli.config.load_config", return_value=config), \
            patch.object(projects_reconcile, "reconcile_all_open_runs",
                         side_effect=lambda: swept.append(True) or []), \
            patch("asyncio.sleep", side_effect=fake_sleep), \
            patch("asyncio.to_thread", side_effect=fake_to_thread):
        asyncio.run(runner._projects_reconcile_watcher())
    return swept


def test_sweep_runs_by_default():
    assert _run_watcher({}) == [True]


def test_sweep_skipped_when_disabled():
    assert _run_watcher({"projects": {"reconcile_in_gateway": False}}) == []


@pytest.mark.parametrize("value, expected", [
    (None, True), (True, True), (False, False),
])
def test_runtime_config_reads_reconcile_in_gateway(value, expected):
    section = {} if value is None else {"reconcile_in_gateway": value}
    with patch("hermes_cli.config.load_config", return_value={"projects": section}):
        assert projects_run.projects_runtime_config()["reconcile_in_gateway"] is expected
