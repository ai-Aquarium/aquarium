"""Query-history mining without a database: shapes, candidates, labels, CLI."""

from __future__ import annotations

import argparse
import asyncio

import pytest

import hermes_cli.data_dictionary as dd
import hermes_cli.dictionary_mining as dm

SOURCE = dd.Source(
    id="s1",
    kind="connection",
    profile="default",
    name="erp",
    engine="sqlite",
    connection_name="shop",
    owner_user_id="alice",
)


def run(coro):
    return asyncio.run(coro)


# -- signatures / clustering -----------------------------------------------------


def test_signature_strips_literals_numbers_and_comments():
    a = dm.sql_signature(
        "SELECT sum(amount) FROM orders WHERE status = 'paid' AND n > 3 -- hi"
    )
    b = dm.sql_signature("  select  SUM(amount)  from orders where status='x' and n>99")
    assert a == b and "'paid'" not in a and "99" not in a
    assert dm.sql_signature("SELECT * FROM orders") != dm.sql_signature(
        "SELECT * FROM refunds"
    )
    # Unparseable text still clusters on its raw text instead of raising.
    assert dm.sql_signature("SELECT 'unterminated") == "select 'unterminated"


def test_cluster_queries_dedupes_shapes_in_first_seen_order():
    clusters = dm.cluster_queries([
        "SELECT count(*) FROM orders",
        "SELECT count(*) FROM orders",  # same shape
        "SELECT status, count(*) FROM orders GROUP BY status",
        "SELECT count(*) FROM orders WHERE day > '2026-01-01",
    ])
    assert [c["count"] for c in clusters] == [2, 1, 1]
    assert clusters[0]["sql"] == "SELECT count(*) FROM orders"
    assert clusters[0]["tables"] == ["orders"]


def test_tables_skip_ctes_and_keep_qualification():
    sql = "WITH daily AS (SELECT 1 FROM raw t) SELECT * FROM daily d JOIN dbo.orders o ON true"
    assert dm._tables(sql, "postgres") == ["raw", "dbo.orders"]
    assert dm._tables("select * from a join b on a.id=b.id", "postgres") == ["a", "b"]


# -- metric extraction ------------------------------------------------------------


def test_metric_names_come_from_alias_or_position():
    sql = (
        "SELECT status, sum(amount) AS total, count(*) n, avg(price), name "
        "FROM orders GROUP BY status"
    )
    tokens = dm.de._sql_tokens(sql, "postgres")
    metrics = [m for m in (dm._metric(i) for i in dm._select_items(tokens)) if m]
    assert [m["name"] for m in metrics] == ["total", "n", ""]
    assert [m["sql"] for m in metrics] == ["sum(amount)", "count(*)", "avg(price)"]


def test_select_items_skip_the_with_clause():
    # The CTE's inner select must not be mined: the outer list is the one read.
    sql = "WITH daily AS (SELECT 1 FROM raw) SELECT day, sum(total) AS total_sum FROM daily"
    tokens = dm.de._sql_tokens(sql, "postgres")
    metrics = [m for m in (dm._metric(i) for i in dm._select_items(tokens)) if m]
    assert metrics == [{"name": "total_sum", "sql": "sum(total)"}]
    cluster = dm.cluster_queries([sql])[0]
    assert cluster["tables"] == ["raw"]  # daily is a CTE name, not a table
    assert cluster["metrics"] == metrics


def test_metric_handles_distinct_window_and_no_alias():
    sql = "SELECT count(distinct user_id) AS users, sum(x) over (partition by y) FROM t"
    tokens = dm.de._sql_tokens(sql, "postgres")
    metrics = [m for m in (dm._metric(i) for i in dm._select_items(tokens)) if m]
    assert metrics[0] == {"name": "users", "sql": "count(distinct user_id)"}
    assert metrics[1]["sql"].startswith("sum(x) over")


# -- mined tables ----------------------------------------------------------------


def _clusters(*sqls):
    return dm.cluster_queries(list(sqls))


def test_mined_tables_caps_and_filters_by_min_count():
    clusters = _clusters(
        "SELECT sum(amount) AS total FROM orders",  # count 1: below min_count
        "SELECT count(*) FROM orders",
        "SELECT count(*) FROM orders",
        "SELECT max(amount) FROM orders",
        "SELECT max(amount) FROM orders",
        "SELECT min(amount) FROM orders",
        "SELECT min(amount) FROM orders",
    )
    mined = dm.mined_tables(clusters, min_count=2, limit=2)
    assert [m["name"] for m in mined["orders"]["metrics"]] == ["expr_1", "expr_2"]
    assert [m["sql"] for m in mined["orders"]["metrics"]] == ["count(*)", "max(amount)"]
    assert len(mined["orders"]["examples"]) == 2  # limit caps examples too
    # min_count filters out the single-run query entirely.
    assert not any(m["sql"] == "sum(amount)" for m in mined["orders"]["metrics"])


def test_mined_tables_dedupes_against_existing_entry():
    existing = {
        "orders": {
            "metrics": [{"name": "revenue", "definition": "d", "sql": "sum(amount)"}],
            "examples": [
                {"question": "q", "sql": "SELECT count(*) FROM orders WHERE x=1"}
            ],
        }
    }
    clusters = _clusters(
        "SELECT sum(amount) AS total FROM orders",  # same shape as existing metric
        "SELECT count(*) FROM orders WHERE x = 9",  # same shape as existing example
        "SELECT avg(amount) AS avg_amount FROM orders",
    )
    mined = dm.mined_tables(clusters, existing)
    assert mined["orders"]["metrics"] == [
        {"name": "expr_1", "definition": "count(*)", "sql": "count(*)"},
        {"name": "avg_amount", "definition": "avg(amount)", "sql": "avg(amount)"},
    ]
    # The count(*)-WHERE example dedupes by shape; the other two clusters are new.
    assert {e["sql"] for e in mined["orders"]["examples"]} == {
        "SELECT sum(amount) AS total FROM orders",
        "SELECT avg(amount) AS avg_amount FROM orders",
    }


def test_mined_tables_applies_llm_labels():
    clusters = _clusters("SELECT sum(amount) AS total FROM orders GROUP BY day")
    labels = {
        0: {
            "question": "Daily revenue?",
            "metrics": [{"name": "daily_revenue", "definition": "Revenue per day"}],
        }
    }
    mined = dm.mined_tables(clusters, labels=labels)
    assert mined["orders"]["metrics"][0] == {
        "name": "daily_revenue",
        "definition": "Revenue per day",
        "sql": "sum(amount)",
    }
    assert mined["orders"]["examples"][0]["question"] == "Daily revenue?"


def test_parse_labels_reads_json_amid_prose():
    text = (
        'sure! {"items": [{"i": 1, "question": "Q?", "metrics": [{"name": "m"}]}]} done'
    )
    assert dm._parse_labels(text) == {
        0: {"i": 1, "question": "Q?", "metrics": [{"name": "m"}]}
    }
    assert dm._parse_labels("not json") == {}
    assert dm._parse_labels('{"items": "nope"}') == {}


def test_merge_mined_appends_without_overwriting():
    entry = {
        "meaning": "Orders",
        "metrics": [{"name": "a", "definition": "", "sql": "s"}],
    }
    mined = {
        "metrics": [{"name": "b", "definition": "", "sql": "t", "count": 3}],
        "examples": [{"question": "q", "sql": "x", "count": 2}],
    }
    merged = dm.merge_mined(entry, mined)
    assert [m["name"] for m in merged["metrics"]] == ["a", "b"]
    assert merged["examples"] == [{"question": "q", "sql": "x"}]  # count stripped
    assert merged["meaning"] == "Orders"


# -- mine_queries over a faked store ----------------------------------------------


class _Rows:
    """Stand-in for an asyncpg connection: ``fetch`` returns canned rows."""

    def __init__(self, rows=()):
        self.rows = list(rows)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def fetch(self, *_args):
        return self.rows


def _patch_store(monkeypatch, sqls, entries=None):
    monkeypatch.setattr(
        dm.dd, "_Conn", lambda db=None: _Rows([{"sql": s} for s in sqls])
    )

    async def dictionary(source, *, draft=False, db=None):
        return {"approved": {"version": 1, "entries": entries}, "draft": None}

    proposed = {}

    async def propose(source, **kw):
        proposed.update(kw)
        return {
            "version": 2,
            "status": "draft",
            "changed_tables": sorted(kw["tables"] or {}),
        }

    monkeypatch.setattr(dm.dd, "dictionary", dictionary)
    monkeypatch.setattr(dm.dd, "propose", propose)
    return proposed


def test_mine_queries_emits_proposals(monkeypatch):
    proposed = _patch_store(
        monkeypatch,
        [  # newest first, as the query returns them
            "SELECT * FROM refunds",
            "SELECT status, count(*) FROM orders GROUP BY status",
            "SELECT sum(amount) AS total FROM orders WHERE status = 'b'",
            "SELECT sum(amount) AS total FROM orders WHERE status = 'a'",
        ],
        entries={"tables": {"orders": {"meaning": "Orders"}}},
    )
    out = run(dm.mine_queries(SOURCE, label_fn=False))
    assert (out["queries"], out["shapes"], out["labeled"]) == (4, 3, False)
    assert out["proposed"]["version"] == 2
    assert (
        proposed["origin"] == "query_history" and proposed["by"] == "auto:query_history"
    )
    orders = proposed["tables"]["orders"]
    assert orders["meaning"] == "Orders"  # merged over the existing entry
    assert [m["name"] for m in orders["metrics"]] == ["total", "expr_1"]
    assert orders["examples"][0]["question"] == "Query used 2 times over orders"
    refunds = proposed["tables"]["refunds"]
    assert refunds["metrics"] == [] and len(refunds["examples"]) == 1


def test_mine_queries_dry_run_and_empty(monkeypatch):
    proposed = _patch_store(monkeypatch, ["SELECT count(*) FROM orders"])
    out = run(dm.mine_queries(SOURCE, dry_run=True, label_fn=False))
    assert out["proposed"] is None and out["mined"]["orders"]["metrics"]
    assert proposed == {}  # dry run never proposes
    out = run(dm.mine_queries(SOURCE, min_count=5, label_fn=False))
    assert out["proposed"] is None and proposed == {}  # nothing over min_count


def test_mine_queries_labels_with_a_model(monkeypatch):
    _patch_store(monkeypatch, ["SELECT sum(amount) AS total FROM orders"])
    out = run(
        dm.mine_queries(
            SOURCE,
            label_fn=lambda clusters: {
                0: {"question": "Total taken?", "metrics": [{"name": "taken"}]}
            },
        )
    )
    assert out["labeled"] is True
    assert out["mined"]["orders"]["metrics"][0]["name"] == "taken"


def test_origin_is_registered():
    assert "query_history" in dd.ORIGINS


# -- CLI --------------------------------------------------------------------------


def _parser():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    dm.register_dictionary_subparser(sub)
    return parser


def test_mine_subcommand_parses_and_runs(monkeypatch, capsys):
    args = _parser().parse_args([
        "data-dictionary",
        "mine",
        "--source",
        "app",
        "--dry-run",
        "--min-count",
        "2",
    ])
    assert args.source_flag == "app" and args.min_count == 2 and args.dry_run
    seen = {}

    async def sources(ref, *, db=None):
        seen["ref"] = ref
        return [SOURCE]

    async def mine(source, **kw):
        seen["kw"] = kw
        return {
            "queries": 5,
            "shapes": 2,
            "labeled": False,
            "proposed": None,
            "mined": {
                "orders": {
                    "metrics": [
                        {"name": "total", "definition": "d", "sql": "sum(amount)"}
                    ],
                    "examples": [{"question": "q", "sql": "SELECT 1", "count": 2}],
                }
            },
        }

    monkeypatch.setattr(dm, "mine_sources", sources)
    monkeypatch.setattr(dm, "mine_queries", mine)
    assert args.func(args) == 0
    assert seen["ref"] == "app" and seen["kw"]["min_count"] == 2
    text = capsys.readouterr().out
    assert (
        "erp (connection): 5 queries, 2 shapes -> 1 metrics, 1 examples (dry run)"
        in text
    )
    assert "metric   orders.total: sum(amount)" in text


def test_mine_reports_per_source_failures(monkeypatch, capsys):
    args = _parser().parse_args(["data-dictionary", "mine"])
    other = dd.Source(id="s2", kind="app", profile="default", name="Aquarium data")

    async def sources(ref, *, db=None):
        assert ref == "all"
        return [SOURCE, other]

    async def mine(source, **kw):
        if source.kind == "connection":
            raise dd.SiteError("log table gone")
        return {
            "queries": 0,
            "shapes": 0,
            "labeled": False,
            "proposed": None,
            "mined": {},
        }

    monkeypatch.setattr(dm, "mine_sources", sources)
    monkeypatch.setattr(dm, "mine_queries", mine)
    assert args.func(args) == 1
    out = capsys.readouterr()
    assert "FAILED  erp: log table gone" in out.err
    assert (
        "Aquarium data (app): 0 queries, 0 shapes -> 0 metrics, 0 examples" in out.out
    )


def test_mine_unknown_source(monkeypatch, capsys):
    args = _parser().parse_args(["data-dictionary", "mine", "nowhere"])

    async def sources(ref, *, db=None):
        return []

    monkeypatch.setattr(dm, "mine_sources", sources)
    assert args.func(args) == 1
    assert "No data sources match 'nowhere'" in capsys.readouterr().err



def test_mined_tables_skips_statements_too_long_to_store():
    long_sql = "SELECT " + "x, " * 2000 + "1 FROM t"
    clusters = [
        {"count": 5, "tables": ["t"], "signature": "long", "sql": long_sql, "metrics": [{"name": "", "sql": long_sql}]},
        {"count": 3, "tables": ["t"], "signature": "short", "sql": "SELECT count(*) FROM t", "metrics": []},
    ]
    out = dm.mined_tables(clusters, {}, limit=1)
    assert [e["sql"] for e in out["t"]["examples"]] == ["SELECT count(*) FROM t"]
    assert out["t"]["metrics"] == []
    dd.validate_entry("t", dm.merge_mined({}, out["t"]))
