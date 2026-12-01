"""Eval harness without a database: scoring, extraction, contexts, run paths, CLI."""

from __future__ import annotations

import argparse
import asyncio

import pytest

import hermes_cli.data_dictionary as dd
import hermes_cli.dictionary_eval as dev
import hermes_cli.dictionary_mining as dm

SOURCE = dd.Source(
    id="s1",
    kind="connection",
    profile="default",
    name="erp",
    engine="postgres",
    connection_name="shop",
    owner_user_id="alice",
)


def run(coro):
    return asyncio.run(coro)


# -- SQL extraction ---------------------------------------------------------------


def test_extract_sql_prefers_the_fenced_block():
    text = "Here you go:\n```sql\nSELECT count(*) FROM orders;\n```\nhope that helps"
    assert dev.extract_sql(text) == "SELECT count(*) FROM orders"


def test_extract_sql_from_prose_and_stops_at_semicolon():
    text = "The answer is\nSELECT 1 AS one;\nThis counts things."
    assert dev.extract_sql(text) == "SELECT 1 AS one"
    assert dev.extract_sql("no sql here") == ""


def test_extract_sql_drops_a_trailing_fence_remnant():
    assert dev.extract_sql("SELECT `a` FROM t\n```") == "SELECT `a` FROM t"


def test_extract_sql_prefers_a_keyword_at_line_start_and_drops_prose():
    text = "To select the rows use this:\nSELECT * FROM t\n\nLet me explain."
    assert dev.extract_sql(text) == "SELECT * FROM t"


# -- expectations ----------------------------------------------------------------


def test_expected_sql_distinguishes_queries_from_text():
    assert (
        dev.expected_sql("SELECT count(*) FROM orders;", "postgres")
        == "SELECT count(*) FROM orders"
    )
    assert dev.expected_sql("WITH x AS (SELECT 1) SELECT * FROM x", "postgres")
    assert dev.expected_sql("42", "postgres") is None
    assert dev.expected_sql("orders.status", "postgres") is None
    assert dev.expected_sql("DELETE FROM orders", "postgres") is None


def test_has_params_flags_placeholders_only_in_code():
    assert dev._has_params("SELECT * FROM t WHERE id = :id", "postgres")
    assert dev._has_params("SELECT * FROM t WHERE id = @id", "mssql")
    assert not dev._has_params("SELECT ':not' AS lit, a::int FROM t", "postgres")


def test_rows_equal_is_an_order_insensitive_multiset():
    assert dev.rows_equal([[1, "a"], [2, "b"]], [[2, "b"], [1, "a"]])
    assert not dev.rows_equal([[1]], [[1], [1]])
    assert dev.rows_equal([], [])


def test_score_substring_matches_sql_or_rows():
    res = {"columns": ["status"], "rows": [["paid"]]}
    assert dev.score("paid", sql="SELECT status FROM t", result=res)["passed"]
    assert dev.score(
        "status='paid'",
        sql="SELECT 1 WHERE status='paid'",
        result={"columns": [], "rows": []},
    )["passed"]
    assert not dev.score("shipped", sql="SELECT 1", result=res)["passed"]


def test_score_sql_compares_result_rows():
    res = {"columns": ["n"], "rows": [[3]]}
    expected = "SELECT count(*) FROM orders"
    assert (
        dev.score(expected, sql="x", result=res, expected_rows=[[3]])["mode"] == "sql"
    )
    assert dev.score(expected, sql="x", result=res, expected_rows=[[3]])["passed"]
    assert not dev.score(expected, sql="x", result=res, expected_rows=[[2]])["passed"]
    bad = dev.score(expected, sql="x", result=res, expected_error="no table")
    assert not bad["passed"] and "expected" in bad["error"]


# -- contexts ----------------------------------------------------------------------


def test_schema_context_lists_tables_within_budget():
    out = dev._schema_context({"b": {"y", "x"}, "a": {"id"}})
    assert "a: id" in out and "b: x, y" in out
    many = {f"t{i}": {"c"} for i in range(100)}
    assert "more tables" in dev._schema_context(many, budget=200)


# -- run_eval over fakes ------------------------------------------------------------


class _Conn:
    """Stand-in asyncpg connection: ``fetch`` routes on the SQL text, writes are recorded."""

    def __init__(self, tables):
        self.tables = tables
        self.writes = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def fetch(self, sql, *args):
        for name, rows in self.tables.items():
            if name in sql:
                return list(rows)
        return []

    async def executemany(self, sql, rows):
        self.writes.extend(rows)


class _Adapter:
    """Canned query results plus a schema."""

    def __init__(self, schema, results):
        self._schema = schema
        self.results = results
        self.queries = []

    async def schema(self):
        return self._schema

    async def query(self, sql, params=None, *, max_rows=500):
        self.queries.append(sql)
        out = self.results.get(sql)
        if isinstance(out, Exception):
            raise out
        if out is not None:
            return out
        return {"columns": ["n"], "rows": [[0]], "row_count": 1}


def _patch_store(monkeypatch, questions, approved=None, matches=None, conn=None):
    conn = conn or _Conn({"eval_questions": questions})
    monkeypatch.setattr(dev.dd, "_Conn", lambda db=None: conn)

    async def dictionary(source, *, draft=False, db=None):
        return {"approved": approved, "schema_drift": []}

    monkeypatch.setattr(dev.dd, "dictionary", dictionary)

    async def answerable(source, approved, q, *, top_k=8, db=None):
        return {"coverage": "covered", "matches": matches or []}

    monkeypatch.setattr(dev.dds, "answerable", answerable)
    return conn


APPROVED = {
    "version": 1,
    "entries": {
        "tables": {
            "orders": {
                "meaning": "Orders placed in the shop",
                "columns": {"status": "paid or open"},
            }
        },
        "glossary": [],
    },
}


def test_run_eval_scores_both_arms(monkeypatch):
    questions = [
        {
            "id": "q1",
            "question": "How many paid orders?",
            "expected": "SELECT count(*) FROM orders WHERE status = 'paid'",
            "created_at": None,
        },
        {
            "id": "q2",
            "question": "Which status?",
            "expected": "paid",
            "created_at": None,
        },
    ]
    _patch_store(
        monkeypatch, questions, approved=APPROVED, matches=[{"name": "orders"}]
    )
    adapter = _Adapter(
        {"orders": {"status", "amount"}},
        {
            "SELECT count(*) FROM orders WHERE status = 'paid'": {
                "columns": ["count"],
                "rows": [[3]],
                "row_count": 1,
            },
            "SELECT status FROM orders": {
                "columns": ["status"],
                "rows": [["open"]],
                "row_count": 1,
            },
        },
    )
    seen = {}

    def gen(question, context):
        seen.setdefault(question, []).append(context)
        if "Orders placed in the shop" in context:  # dictionary arm
            return "SELECT count(*) FROM orders WHERE status = 'paid'"
        return "SELECT status FROM orders"  # bare arm

    out = run(dev.run_eval(SOURCE, adapter=adapter, generate_fn=gen))
    assert out["questions"] == 2 and out["lift"] == 1.0
    assert out["with"] == {"passed": 2, "accuracy": 1.0}
    assert out["without"] == {"passed": 0, "accuracy": 0.0}
    first, second = out["items"]
    assert first["mode"] == "sql" and first["delta"] == 1
    assert first["with"]["passed"] and not first["without"]["passed"]
    assert second["mode"] == "substring" and second["delta"] == 1
    # The dictionary arm saw the entry text; the bare arm saw only the schema.
    with_ctx, bare_ctx = seen["How many paid orders?"]
    assert "Orders placed in the shop" in with_ctx
    assert "Orders placed in the shop" not in bare_ctx and "orders:" in bare_ctx


def test_run_eval_limit_and_empty(monkeypatch):
    _patch_store(monkeypatch, [])
    out = run(
        dev.run_eval(SOURCE, adapter=_Adapter({}, {}), generate_fn=lambda q, c: "")
    )
    assert out["questions"] == 0 and out["lift"] is None


def test_run_eval_expected_error_fails_every_arm(monkeypatch):
    questions = [
        {
            "id": "q",
            "question": "Q?",
            "expected": "SELECT * FROM gone",
            "created_at": None,
        }
    ]
    _patch_store(monkeypatch, questions)
    adapter = _Adapter({}, {"SELECT * FROM gone": dd.SiteError("no table")})
    out = run(
        dev.run_eval(SOURCE, adapter=adapter, generate_fn=lambda q, c: "SELECT 1")
    )
    item = out["items"][0]
    assert item["expected_error"] == "no table"
    assert item["with"]["passed"] is False and "expected" in item["with"]["error"]


def test_run_eval_records_generation_and_query_failures(monkeypatch):
    questions = [{"id": "q", "question": "Q?", "expected": "1", "created_at": None}]
    _patch_store(monkeypatch, questions)

    calls = {"n": 0}

    def gen(question, context):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("model down")
        return "SELECT * FROM bad"

    adapter = _Adapter({}, {"SELECT * FROM bad": dd.SiteError("syntax error")})
    out = run(dev.run_eval(SOURCE, adapter=adapter, generate_fn=gen))
    item = out["items"][0]
    assert item["with"]["error"] == "generate: model down"
    assert "syntax error" in item["without"]["error"]
    assert item["with"]["passed"] is False and item["without"]["passed"] is False


def test_run_eval_sync_generate_fn(monkeypatch):
    questions = [{"id": "q", "question": "Q?", "expected": "0", "created_at": None}]
    _patch_store(monkeypatch, questions)
    out = run(
        dev.run_eval(
            SOURCE, adapter=_Adapter({}, {}), generate_fn=lambda q, c: "SELECT 0"
        )
    )
    assert out["with"]["passed"] == 1 and out["without"]["passed"] == 1


# -- question store / seeding -------------------------------------------------------


def test_add_eval_questions_dedupes(monkeypatch):
    conn = _Conn({"eval_questions": [{"question": "How many orders?"}]})
    monkeypatch.setattr(dev.dd, "_Conn", lambda db=None: conn)
    out = run(
        dev.add_eval_questions(
            SOURCE,
            [
                {"question": "How many orders?", "expected": "3"},
                {"question": "how many orders?", "expected": "x"},  # case dupe
                {"question": "Revenue?", "expected": "SELECT sum(a) FROM t"},
                {"question": "", "expected": "x"},
            ],
        )
    )
    assert out == {"added": 1, "skipped": 2}
    assert [w[2] for w in conn.writes] == ["Revenue?"]


def test_seed_eval_mines_questions_and_adds(monkeypatch):
    conn = _Conn({
        "data_source_queries": [
            {"sql": "SELECT sum(amount) FROM orders"},
            {"sql": "SELECT * FROM t WHERE id = :id"},  # params: not replayable
            {"sql": "SELECT count(*) FROM orders"},
        ],
        "eval_questions": [],
    })
    monkeypatch.setattr(dev.dd, "_Conn", lambda db=None: conn)

    def labels(clusters):
        return {i: {"question": f"Question {i}?"} for i in range(len(clusters))}

    out = run(
        dev.seed_eval(
            SOURCE,
            adds=["Added question?|SELECT 1"],
            label_fn=labels,
        )
    )
    assert out["queries"] == 3 and out["shapes"] == 3
    kinds = [(c["from"], c["question"]) for c in out["candidates"]]
    assert ("added", "Added question?") in kinds
    assert ("query_log", "Question 0?") in kinds
    # The parametrised shape never becomes an expectation.
    assert not any(":id" in c["expected"] for c in out["candidates"])
    assert out["added"] == 3 and out["skipped"] == 0
    assert len(conn.writes) == 3


def test_seed_eval_dry_run_and_min_count(monkeypatch):
    conn = _Conn({
        "data_source_queries": [
            {"sql": "SELECT 1"},
            {"sql": "SELECT 1"},
            {"sql": "SELECT 2"},
        ],
        "eval_questions": [],
    })
    monkeypatch.setattr(dev.dd, "_Conn", lambda db=None: conn)
    out = run(
        dev.seed_eval(
            SOURCE,
            min_count=2,
            dry_run=True,
            label_fn=lambda clusters: {
                i: {"question": "Q?"} for i in range(len(clusters))
            },
        )
    )
    assert len(out["candidates"]) == 1 and conn.writes == []  # dry run writes nothing
    out = run(dev.seed_eval(SOURCE, label_fn=False, adds=["Q|SELECT 9"]))
    assert [c["question"] for c in out["candidates"]] == ["Q"]  # no_llm: adds only


# -- CLI ----------------------------------------------------------------------------


def _parser():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    dm.register_dictionary_subparser(sub)
    return parser


def test_eval_subcommand_parses_and_runs(monkeypatch, capsys):
    args = _parser().parse_args(["data-dictionary", "eval", "erp", "--limit", "3"])
    assert args.source == "erp" and args.limit == 3
    seen = {}

    async def sources(ref, *, db=None):
        seen["ref"] = ref
        return [SOURCE]

    async def eval_run(source, **kw):
        return {
            "source": source.view(),
            "questions": 1,
            "items": [
                {
                    "question": "How many orders?",
                    "with": {"passed": True},
                    "without": {"passed": False},
                }
            ],
            "with": {"passed": 1, "accuracy": 1.0},
            "without": {"passed": 0, "accuracy": 0.0},
            "lift": 1.0,
        }

    monkeypatch.setattr(dev.dm, "mine_sources", sources)
    monkeypatch.setattr(dev, "run_eval", eval_run)
    assert args.func(args) == 0
    text = capsys.readouterr().out
    assert "erp (connection): 1/1 with dictionary vs 0/1 bare (lift +100%)" in text
    assert "with PASS / bare FAIL  How many orders?" in text


def test_eval_dry_run_lists_questions(monkeypatch, capsys):
    args = _parser().parse_args(["data-dictionary", "eval", "--dry-run"])

    async def sources(ref, *, db=None):
        return [SOURCE]

    async def questions(source, *, db=None, limit=None):
        return [
            {"id": "1", "question": "Q?", "expected": "SELECT 1", "created_at": None}
        ]

    monkeypatch.setattr(dev.dm, "mine_sources", sources)
    monkeypatch.setattr(dev, "eval_questions", questions)
    assert args.func(args) == 0
    assert "1 eval questions (dry run)" in capsys.readouterr().out


def test_eval_no_questions_hint(monkeypatch, capsys):
    args = _parser().parse_args(["data-dictionary", "eval"])

    async def sources(ref, *, db=None):
        return [SOURCE]

    async def eval_run(source, **kw):
        return {
            "source": source.view(),
            "questions": 0,
            "items": [],
            "with": {"passed": 0, "accuracy": None},
            "without": {"passed": 0, "accuracy": None},
            "lift": None,
        }

    monkeypatch.setattr(dev.dm, "mine_sources", sources)
    monkeypatch.setattr(dev, "run_eval", eval_run)
    assert args.func(args) == 0
    assert "no eval questions" in capsys.readouterr().out


def test_eval_seed_subcommand_parses_and_runs(monkeypatch, capsys):
    args = _parser().parse_args([
        "data-dictionary",
        "eval-seed",
        "erp",
        "--add",
        "Q?|SELECT 1",
        "--no-llm",
        "--min-count",
        "2",
    ])
    assert args.add == ["Q?|SELECT 1"] and args.no_llm and args.min_count == 2
    seen = {}

    async def sources(ref, *, db=None):
        return [SOURCE]

    async def seed(source, **kw):
        seen.update(kw)
        return {
            "queries": 4,
            "shapes": 2,
            "labeled": False,
            "candidates": [{"question": "Q?", "expected": "SELECT 1", "from": "added"}],
            "added": 1,
            "skipped": 0,
        }

    monkeypatch.setattr(dev.dm, "mine_sources", sources)
    monkeypatch.setattr(dev, "seed_eval", seed)
    assert args.func(args) == 0
    assert seen["adds"] == ["Q?|SELECT 1"] and seen["label_fn"] is False
    assert (
        "erp (connection): 4 queries, 2 shapes -> added 1, skipped 0 dupes"
        in capsys.readouterr().out
    )


def test_eval_reports_per_source_failures(monkeypatch, capsys):
    args = _parser().parse_args(["data-dictionary", "eval"])
    other = dd.Source(id="s2", kind="app", profile="default", name="Aquarium data")

    async def sources(ref, *, db=None):
        return [SOURCE, other]

    async def eval_run(source, **kw):
        if source.kind == "connection":
            raise dd.SiteError("store gone")
        return {
            "source": source.view(),
            "questions": 0,
            "items": [],
            "with": {"passed": 0, "accuracy": None},
            "without": {"passed": 0, "accuracy": None},
            "lift": None,
        }

    monkeypatch.setattr(dev.dm, "mine_sources", sources)
    monkeypatch.setattr(dev, "run_eval", eval_run)
    assert args.func(args) == 1
    out = capsys.readouterr()
    assert "FAILED  erp: store gone" in out.err
    assert "no eval questions" in out.out
