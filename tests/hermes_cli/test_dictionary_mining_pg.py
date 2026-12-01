"""Query-history mining against a real Postgres: log → clusters → draft proposals.

Needs ``HERMES_TEST_SITE_PG_DSN`` (a disposable superuser address); skipped otherwise.
"""

from __future__ import annotations

import asyncio

import pytest

import hermes_cli.data_dictionary as dd
import hermes_cli.dictionary_mining as dm
from tests.hermes_cli.test_data_dictionary_pg import ALICE, BOSS, DSN, env  # noqa: F401

pytestmark = pytest.mark.skipif(not DSN, reason="HERMES_TEST_SITE_PG_DSN not set")


def run(coro):
    return asyncio.run(coro)


def app_source(profile):
    return next(s for s in run(dd.sync_sources(profile)) if s.kind == "app")


def log(source, sql, n=1, ok=True):
    for _ in range(n):
        run(dd.log_query(source, ALICE, sql, ok=ok, ms=3))


def test_mined_queries_become_draft_proposals(env):
    profile, _site = env
    source = app_source(profile)
    log(source, "SELECT status, count(*) AS n FROM orders GROUP BY status", 3)
    log(source, "SELECT sum(amount) AS total FROM orders WHERE status = 'paid'", 2)
    log(source, "SELECT * FROM refunds WHERE id = 1")
    log(source, "SELECT oops FROM", ok=False)  # failures carry no SQL — not mined

    out = run(dm.mine_queries(source, label_fn=False))
    assert out["queries"] == 6 and out["shapes"] == 4
    assert out["proposed"]["status"] == "draft"
    draft = run(dd.dictionary(source, draft=True))["draft"]
    assert {c["origin"] for c in draft["changes"]} == {"query_history"}
    assert draft["proposed_by"] == "auto:query_history"
    orders = draft["entries"]["tables"]["orders"]
    assert [m["name"] for m in orders["metrics"]] == ["n", "total"]
    assert orders["metrics"][0]["sql"] == "count(*)"
    assert {e["sql"] for e in orders["examples"]} == {
        "SELECT status, count(*) AS n FROM orders GROUP BY status",
        "SELECT sum(amount) AS total FROM orders WHERE status = 'paid'",
    }
    assert draft["entries"]["tables"]["refunds"]["examples"][0]["question"]

    # Re-running is idempotent: same shapes dedupe against the draft, nothing new.
    again = run(dm.mine_queries(source, label_fn=False))
    assert again["proposed"] is None and not any(
        m["metrics"] or m["examples"] for m in again["mined"].values()
    )


def test_mine_dry_run_and_min_count(env):
    profile, _site = env
    source = app_source(profile)
    log(source, "SELECT count(*) FROM orders")
    log(source, "SELECT sum(amount) FROM orders", 2)

    dry = run(dm.mine_queries(source, dry_run=True, label_fn=False))
    assert (
        dry["proposed"] is None
        and run(dd.dictionary(source, draft=True))["draft"] is None
    )
    once = run(dm.mine_queries(source, min_count=2, label_fn=False))
    sqls = [m["sql"] for m in once["mined"]["orders"]["metrics"]]
    assert sqls == ["sum(amount)"]  # the single-run shape stays out


def test_mine_sources_resolves_refs(env):
    profile, site = env
    app = app_source(profile)
    slug = run(
        dd.get_source(
            next(s for s in run(dd.sync_sources(profile)) if s.site_id == site.id).id
        )
    )
    by_ref = {s.id: s for s in run(dm.mine_sources("all"))}
    assert {s.kind for s in by_ref.values()} == {"app", "site"}
    assert run(dm.mine_sources("app"))[0].id == app.id
    assert run(dm.mine_sources(site.slug))[0].id == slug.id
    assert run(dm.mine_sources(app.id))[0].id == app.id
    assert run(dm.mine_sources("nope")) == []


def test_mine_cli_command(env, capsys):
    import argparse

    profile, _site = env
    app = app_source(profile)
    log(app, "SELECT count(*) AS n FROM todos", 2)
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    dm.register_dictionary_subparser(sub)
    args = parser.parse_args(["data-dictionary", "mine", "app", "--no-llm"])
    assert args.func(args) == 0
    assert "-> 1 metrics, 1 examples (draft v" in capsys.readouterr().out
    draft = run(dd.dictionary(app, draft=True))["draft"]
    assert draft["entries"]["tables"]["todos"]["metrics"][0]["name"] == "n"


def test_access_is_unchanged_by_mining(env):
    """Mining runs box-level; a member still can't propose on the app source."""
    profile, _site = env
    app = app_source(profile)
    assert run(dd.resolve_access(app, ALICE)) is None
    assert run(dd.resolve_access(app, BOSS)) == "manage"
