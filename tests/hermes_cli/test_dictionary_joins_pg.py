"""suggest_joins' write path against a real Postgres: ``auto_approve`` lands
verified joins as a new approved version while an open draft stays untouched.

Needs ``HERMES_TEST_SITE_PG_DSN`` (a disposable superuser address); skipped otherwise.
"""

from __future__ import annotations

import asyncio

import pytest

import hermes_cli.data_dictionary as dd
import hermes_cli.dictionary_joins as dj
from tests.hermes_cli.test_data_dictionary_pg import DSN, env  # noqa: F401

pytestmark = pytest.mark.skipif(not DSN, reason="HERMES_TEST_SITE_PG_DSN not set")


def run(coro):
    return asyncio.run(coro)


def app_source(profile):
    return next(s for s in run(dd.sync_sources(profile)) if s.kind == "app")


def test_auto_approve_lands_verified_joins_and_keeps_the_draft(env):
    profile, _site = env
    app = app_source(profile)
    draft = run(
        dd.propose(
            app,
            tables={
                "orders": {"meaning": "Orders"},
                "customers": {"meaning": "People"},
            },
            by="boss",
        )
    )
    run(dd.approve(app, draft["version"], by="boss"))
    out = run(
        dj.emit_suggested(
            app,
            [
                {
                    "from_table": "orders",
                    "from_col": "customer_id",
                    "to_table": "customers",
                    "to_col": "id",
                    "containment": 0.97,
                    "confidence": "high",
                },
                {
                    "from_table": "lines",
                    "from_col": "order_no",
                    "to_table": "orders",
                    "to_col": "order_no",
                    "containment": None,
                    "confidence": "low",
                },
            ],
            by="alice",
        )
    )
    assert out["approved"]["status"] == "approved"
    found = run(dd.dictionary(app, draft=True))
    approved = found["approved"]
    assert approved["approved_by"] == "auto:suggest_joins"
    join = approved["entries"]["tables"]["orders"]["joins"][0]
    assert join == {
        "to": "customers",
        "on": "orders.customer_id = customers.id",
        "note": "suggest_joins: containment 0.97",
    }
    # the low-confidence suggestion waits in the draft for the owner
    assert found["draft"] is not None
    assert found["draft"]["entries"]["tables"]["lines"]["joins"][0]["to"] == "orders"
    assert found["draft"]["entries"]["tables"]["orders"]["meaning"] == "Orders"


def test_auto_approve_supersedes_and_records_itself(env):
    profile, _site = env
    app = app_source(profile)
    first = run(
        dd.auto_approve(app, tables={"a": {"meaning": "one"}}, by="auto:suggest_joins")
    )
    assert first["version"] == 1 and first["status"] == "approved"
    second = run(
        dd.auto_approve(
            app,
            tables={"b": {"meaning": "two"}},
            origin="study",
            by="auto:suggest_joins",
        )
    )
    assert second["version"] == 2
    approved = run(dd.dictionary(app))["approved"]
    assert approved["version"] == 2 and approved["approved_by"] == "auto:suggest_joins"
    assert set(approved["entries"]["tables"]) == {"a", "b"}
    versions = run(dd.list_versions(app))
    assert {v["version"]: v["status"] for v in versions} == {
        1: "superseded",
        2: "approved",
    }
