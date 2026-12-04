"""Eval harness against a real Postgres store: question rows, seeding, run_eval.

Needs ``HERMES_TEST_SITE_PG_DSN`` (a disposable superuser address); skipped otherwise.
The answer arm runs a real SqliteAdapter over a temp file, so expected-SQL
comparisons execute for real; only the text-to-SQL model is stubbed.
"""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

import hermes_cli.data_dictionary as dd
import hermes_cli.data_engines as de
import hermes_cli.dictionary_eval as dev
from tests.hermes_cli.test_data_dictionary_pg import ALICE, DSN, env  # noqa: F401

pytestmark = pytest.mark.skipif(not DSN, reason="HERMES_TEST_SITE_PG_DSN not set")

ORDERS = {
    "meaning": "Orders placed in the shop",
    "columns": {"status": "paid, open or cancelled", "amount": "Total in HKD"},
}


def run(coro):
    return asyncio.run(coro)


def app_source(profile):
    return next(s for s in run(dd.sync_sources(profile)) if s.kind == "app")


def sqlite_adapter(tmp_path):
    db_file = tmp_path / "shop.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE orders (status text, amount real)")
    conn.executemany(
        "INSERT INTO orders VALUES (?, ?)",
        [("paid", 10), ("paid", 20), ("open", 5)],
    )
    conn.commit()
    conn.close()
    return de.SqliteAdapter({"path": str(db_file)})


def test_eval_questions_roundtrip_and_dedupe(env):
    profile, _site = env
    source = app_source(profile)
    out = run(
        dev.add_eval_questions(
            source,
            [
                {
                    "question": "How many orders?",
                    "expected": "SELECT count(*) FROM orders",
                },
                {"question": "how many orders?", "expected": "3"},
                {"question": "Revenue?", "expected": "paid"},
            ],
        )
    )
    assert out == {"added": 2, "skipped": 1}
    rows = run(dev.eval_questions(source))
    assert [r["question"] for r in rows] == ["How many orders?", "Revenue?"]
    assert run(dev.eval_questions(source, limit=1))[0]["question"] == "How many orders?"


def test_seed_eval_from_the_query_log(env):
    profile, _site = env
    source = app_source(profile)
    for _ in range(2):
        run(dd.log_query(source, ALICE, "SELECT count(*) FROM orders", ok=True, ms=3))
    run(dd.log_query(source, ALICE, "SELECT * FROM t WHERE id = :id", ok=True, ms=2))

    dry = run(
        dev.seed_eval(
            source,
            dry_run=True,
            label_fn=lambda clusters: {
                i: {"question": f"How many rows {i}?"} for i in range(len(clusters))
            },
        )
    )
    assert dry["candidates"] and run(dev.eval_questions(source)) == []

    out = run(
        dev.seed_eval(
            source,
            adds=["Pinned question?|SELECT 1 AS one"],
            min_count=2,
            label_fn=lambda clusters: {
                i: {"question": "How many orders are there?"}
                for i in range(len(clusters))
            },
        )
    )
    assert out["added"] == 2 and out["skipped"] == 0
    rows = run(dev.eval_questions(source))
    seeded = {r["question"]: r["expected"] for r in rows}
    assert seeded["How many orders are there?"] == "SELECT count(*) FROM orders"
    assert seeded["Pinned question?"] == "SELECT 1 AS one"
    # Re-seeding the same question text dedupes.
    again = run(
        dev.add_eval_questions(
            source, [{"question": "Pinned question?", "expected": "x"}]
        )
    )
    assert again == {"added": 0, "skipped": 1}


def test_run_eval_measures_the_lift(env, tmp_path):
    profile, _site = env
    source = app_source(profile)
    run(dd.propose(source, tables={"orders": ORDERS}, by="boss"))
    run(dd.approve(source, 1, by="boss"))
    run(
        dev.add_eval_questions(
            source,
            [
                {
                    "question": "How many paid orders?",
                    "expected": "SELECT count(*) FROM orders WHERE status = 'paid'",
                }
            ],
        )
    )
    adapter = sqlite_adapter(tmp_path)
    seen = []

    def gen(question, context):
        seen.append(context)
        if "Orders placed in the shop" in context:
            return "SELECT count(*) FROM orders WHERE status = 'paid'"
        return "SELECT count(*) FROM orders"

    out = run(dev.run_eval(source, adapter=adapter, generate_fn=gen))
    assert out["questions"] == 1 and out["lift"] == 1.0
    item = out["items"][0]
    assert item["mode"] == "sql" and item["delta"] == 1
    assert item["with"]["passed"] and not item["without"]["passed"]
    # The dictionary arm retrieved the approved entry; the bare arm got schema only.
    assert "Orders placed in the shop" in seen[0]
    assert "Orders placed in the shop" not in seen[1]
    # Eval queries go through the adapter directly — the mining log stays clean.
    assert not any("data_source_queries" in q for q in adapter.queries)
    from tests.hermes_cli.test_data_dictionary_pg import _logged

    assert _logged(source.id) == []


def test_test_questions_typed_in_by_a_person(env):
    """Improve dictionary › Test questions: add, refuse a duplicate, edit, delete."""
    import hermes_cli.dictionary_improve as di
    import hermes_cli.site_sources as ss

    profile, _site = env
    source = app_source(profile)
    assert run(di.availability(source))["eval"] == {"available": False, "questions": 0}
    added = run(dev.add_eval_question(source, " How many orders? ", "3"))
    assert added["question"] == "How many orders?" and added["expected"] == "3"
    with pytest.raises(ss.SiteError) as dup:
        run(dev.add_eval_question(source, "how many orders?", "4"))
    assert dup.value.status == 409
    other = run(dev.add_eval_question(source, "Paid total?", "SELECT sum(amount) FROM orders"))
    with pytest.raises(ss.SiteError):
        run(dev.update_eval_question(source, other["id"], "HOW MANY ORDERS?", "1"))
    edited = run(dev.update_eval_question(source, other["id"], "Paid total in HKD?", "30"))
    assert edited["question"] == "Paid total in HKD?" and edited["expected"] == "30"
    assert run(di.availability(source))["eval"] == {"available": True, "questions": 2}
    with pytest.raises(ss.SiteError) as missing:
        run(dev.update_eval_question(source, "not-a-uuid", "q", "1"))
    assert missing.value.status == 404
    assert run(dev.delete_eval_question(source, added["id"])) is True
    assert run(dev.delete_eval_question(source, added["id"])) is False
    assert [q["question"] for q in run(dev.eval_questions(source))] == ["Paid total in HKD?"]


def test_button_joins_land_in_the_draft_not_approved(env):
    import hermes_cli.dictionary_joins as dj

    profile, _site = env
    source = app_source(profile)
    before = run(dd.dictionary(source, draft=True))
    high = {"from_table": "tasks", "from_col": "project_id", "to_table": "projects",
            "to_col": "id", "containment": 1.0, "confidence": "high"}
    out = run(dj.propose_suggested(source, [high], by=ALICE.user_id))
    after = run(dd.dictionary(source, draft=True))
    assert out["status"] == "draft"
    assert (after["approved"] or {}).get("version") == (before["approved"] or {}).get("version")
    joins = after["draft"]["entries"]["tables"]["tasks"]["joins"]
    assert joins[-1]["on"] == "tasks.project_id = projects.id"
    assert run(dj.propose_suggested(source, [], by=ALICE.user_id)) is None


def test_button_joins_leave_a_pending_removal_alone(env):
    import hermes_cli.dictionary_joins as dj

    profile, _site = env
    source = app_source(profile)
    gone = "orders"
    run(dd.auto_approve(source, tables={gone: ORDERS}, origin="chat", note="seed", by=ALICE.user_id))
    run(dd.propose(source, remove=[gone], origin="chat", note="drop", by=ALICE.user_id))
    high = {"from_table": gone, "from_col": "x_id", "to_table": "other", "to_col": "id",
            "containment": 1.0, "confidence": "high"}
    assert run(dj.propose_suggested(source, [high], by=ALICE.user_id)) is None
    assert gone not in run(dd.dictionary(source, draft=True))["draft"]["entries"]["tables"]
