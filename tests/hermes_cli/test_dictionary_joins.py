"""suggest_joins: shortlist → reranker/LLM pick → containment verification → tiers.

Everything past the adapter is unit-tested with fakes; the containment check
itself runs against a real SQLite connection adapter (the same path the live
engines use).
"""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

import hermes_cli.data_dictionary as dd
import hermes_cli.data_engines as de
import hermes_cli.dictionary_joins as dj
import hermes_cli.value_profile as vp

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


# -- containment ---------------------------------------------------------------


def test_containment_ratio_and_text_retry():
    assert dj._containment([1, 2, 3], [1, 2, 3, 4]) == 1.0
    assert dj._containment([1, 2, 9], [1, 2, 3]) == pytest.approx(2 / 3)
    # int foreign key against a text primary key: the ::text retry saves it
    assert dj._containment([1, 2, 3], ["1", "2", "3"]) == 1.0
    assert dj._containment([], [1, 2]) is None
    assert dj._containment([None], [1, 2]) == 0.0


# -- value profiling -------------------------------------------------------------


def test_distinct_ratio_and_date_format():
    assert vp.distinct_ratio(10, 10) == 1.0
    assert vp.distinct_ratio(10, 4) == 0.4
    assert vp.distinct_ratio(0, 0) is None and vp.distinct_ratio(None, None) is None
    assert vp.infer_date_format(["2026-01-02", "2026-02-03"]) == "%Y-%m-%d"
    assert vp.infer_date_format(["2026-01-02T03:04:05"]) == "%Y-%m-%dT%H:%M:%S"
    assert vp.infer_date_format(["31/01/2026", "02/03/2026"]) == "%d/%m/%Y"
    assert vp.infer_date_format(["01/31/2026", "02/12/2026"]) == "%m/%d/%Y"
    assert vp.infer_date_format(["31/01/26", "02/03/26"]) == "%d/%m/%y"
    assert vp.infer_date_format(["010226", "030226"]) == "%m%d%y"
    assert vp.infer_date_format([1770000000, 1770000001]) == "unix_epoch"
    assert vp.infer_date_format(["260126", "270126"]) == "%m%d%y"
    assert vp.infer_date_format(["20260102", "20260103"]) == "%Y%m%d"
    assert vp.infer_date_format(["A1", "B2"]) is None
    assert vp.infer_date_format([]) is None


# -- candidate columns -----------------------------------------------------------


class FakeAdapter:
    engine = "sqlite"

    def __init__(self, schema, details=None, distinct=None):
        self._schema = schema
        self._details = details or {}
        self._distinct = distinct or {}
        self.distinct_calls = []

    async def schema(self):
        return self._schema

    async def describe_table(self, name, *, samples=0):
        return self._details.get(name, {})

    async def distinct_values(self, table, column, *, limit=200):
        self.distinct_calls.append((table, column))
        value = self._distinct.get((table, column))
        if isinstance(value, BaseException):
            raise value
        return value or []


def detail(key=(), foreign=(), types=None):
    cols = [{"name": c, "type": (types or {}).get(c, "")} for c in (types or {})]
    return {
        "key": list(key),
        "foreign_keys": [
            {"columns": list(c), "to_table": t, "to_columns": [u]}
            for c, t, u in foreign
        ],
        "columns": cols,
    }


def test_key_columns_skip_primary_declared_and_approved_joins():
    schema = {
        "orders": {"order_no", "customer_id"},
        "customers": {"id", "name"},
        "lines": {"order_id"},
    }
    adapter = FakeAdapter(
        schema,
        {
            "orders": detail(
                key=["order_no"],
                foreign=[(["customer_id"], "customers", "id")],
                types={"customer_id": "int"},
            ),
            "customers": detail(key=["id"]),
            "lines": detail(),
        },
    )
    cols = run(dj._key_columns(adapter, schema, {"lines.order_id"}, limit=10))
    # order_no is the PK, customer_id a declared FK, id the other PK, and
    # lines.order_id already has an approved join
    assert cols == []


def test_key_columns_keep_undeclared_key_named_columns():
    schema = {"orders": {"order_no", "customer_id"}, "customers": {"id"}}
    adapter = FakeAdapter(
        schema,
        {
            "orders": detail(
                key=["order_no"], types={"customer_id": "integer", "order_no": "text"}
            ),
            "customers": detail(key=["id"]),
        },
    )
    cols = run(dj._key_columns(adapter, schema, set(), limit=10))
    assert cols == [("orders", "customer_id", "integer")]


# -- the pipeline ----------------------------------------------------------------


@pytest.fixture
def pipeline(monkeypatch):
    state = {"hits": [], "joined": set()}

    async def dictionary(source, *, draft=False, **_kw):
        approved = {"version": 1, "entries": {"tables": {}, "glossary": []}}
        if state["joined"]:
            approved["entries"]["tables"]["orders"] = {
                "joins": [
                    {"to": "customers", "on": "orders.customer_id = customers.id"}
                ]
            }
        out = {"approved": approved}
        if draft:
            out["draft"] = None
        return out

    async def catalog_rank(source, q, *, top_k=8, db=None, embedder=None, vector=None):
        return state["hits"]

    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(dj.dds, "catalog_rank", catalog_rank)
    return state


HITS = [
    {"kind": "catalog_column", "name": "customers", "column": "id"},
    {"kind": "catalog_column", "name": "orders", "column": "order_no"},
    {"kind": "catalog_table", "name": "customers"},  # not a column: skipped
    {
        "kind": "catalog_column",
        "name": "orders",
        "column": "customer_id",
    },  # self: skipped
]


def schema():
    return {
        "orders": {"order_no", "customer_id", "amount"},
        "customers": {"id", "name"},
    }


def adapter_with(distinct=None):
    return FakeAdapter(
        schema(),
        {
            "orders": detail(key=["order_no"], types={"customer_id": "integer"}),
            "customers": detail(key=["id"], types={"id": "integer"}),
        },
        distinct,
    )


async def llm_zero(q, docs):
    return 0


def test_verified_and_agreed_is_high_confidence(pipeline):
    pipeline["hits"] = HITS
    adapter = adapter_with({
        ("orders", "customer_id"): [1, 2, 3],
        ("customers", "id"): [1, 2, 3, 4, 5],
    })
    out = run(dj.suggest_joins(SOURCE, adapter, reranker=None, llm_pick=llm_zero))
    assert out["rejected"] == []
    assert out["suggested"] == [
        {
            "from_table": "orders",
            "from_col": "customer_id",
            "to_table": "customers",
            "to_col": "id",
            "containment": 1.0,
            "confidence": "high",
        }
    ]


def test_verified_but_disagreed_is_low_confidence(pipeline):
    pipeline["hits"] = HITS
    adapter = adapter_with({
        ("orders", "customer_id"): [1, 2],
        ("customers", "id"): [1, 2],
    })

    class Ranker:
        def rerank(self, q, docs):
            return [0.9, 0.1]  # ranker and LLM (0) agree -> still high

    out = run(dj.suggest_joins(SOURCE, adapter, reranker=Ranker(), llm_pick=llm_zero))
    assert out["suggested"][0]["confidence"] == "high"

    class OtherRanker:
        def rerank(self, q, docs):
            return [0.1, 0.9]  # ranker says candidate 1, LLM says 0

    out = run(
        dj.suggest_joins(SOURCE, adapter, reranker=OtherRanker(), llm_pick=llm_zero)
    )
    assert out["suggested"][0]["confidence"] == "low"
    assert out["suggested"][0]["to_table"] == "customers"


def test_llm_fallback_emits_high_without_a_ranker(pipeline):
    pipeline["hits"] = HITS
    adapter = adapter_with({("orders", "customer_id"): [9], ("customers", "id"): [9]})
    out = run(dj.suggest_joins(SOURCE, adapter, reranker=None, llm_pick=llm_zero))
    assert out["suggested"][0]["confidence"] == "high"


async def llm_none(q, docs):
    return None


def test_no_llm_means_no_agreement_so_low(pipeline):
    pipeline["hits"] = HITS
    adapter = adapter_with({("orders", "customer_id"): [9], ("customers", "id"): [9]})
    out = run(dj.suggest_joins(SOURCE, adapter, reranker=None, llm_pick=llm_none))
    assert out["suggested"][0]["confidence"] == "low"


def test_failed_containment_is_rejected_not_proposed(pipeline):
    pipeline["hits"] = HITS
    adapter = adapter_with({
        ("orders", "customer_id"): [50, 60, 70],
        ("customers", "id"): [1, 2],
        ("orders", "order_no"): ["A1"],
    })
    out = run(dj.suggest_joins(SOURCE, adapter, reranker=None, llm_pick=llm_zero))
    assert out["suggested"] == []
    assert out["rejected"][0]["from_col"] == "customer_id"
    assert out["rejected"][0]["containment"] == 0.0
    # the pick was checked first, then the shortlist walked down
    assert ("customers", "id") in adapter.distinct_calls


def test_another_shortlist_candidate_is_verified_instead(pipeline):
    pipeline["hits"] = HITS
    adapter = adapter_with({
        ("orders", "customer_id"): [50, 60],
        ("customers", "id"): [1, 2],
        ("orders", "order_no"): [50, 60, 70],
    })
    out = run(dj.suggest_joins(SOURCE, adapter, reranker=None, llm_pick=llm_zero))
    found = out["suggested"][0]
    assert (found["to_table"], found["to_col"]) == ("orders", "order_no")
    assert found["confidence"] == "low"  # not the LLM's pick


def test_uncheckable_candidates_propose_low(pipeline):
    pipeline["hits"] = HITS
    adapter = adapter_with({
        ("orders", "customer_id"): RuntimeError("no access"),
        ("customers", "id"): RuntimeError("no access"),
    })
    out = run(dj.suggest_joins(SOURCE, adapter, reranker=None, llm_pick=llm_zero))
    assert out["suggested"][0]["confidence"] == "low"
    assert out["suggested"][0]["containment"] is None


def test_no_row_access_skips_verification(pipeline):
    pipeline["hits"] = HITS
    adapter = adapter_with()
    out = run(
        dj.suggest_joins(
            SOURCE, adapter, verify=False, reranker=None, llm_pick=llm_zero
        )
    )
    assert out["suggested"][0]["containment"] is None
    assert adapter.distinct_calls == []


def test_approved_join_columns_are_not_recandidated(pipeline):
    pipeline["hits"] = HITS
    pipeline["joined"] = True
    adapter = adapter_with()
    out = run(dj.suggest_joins(SOURCE, adapter, reranker=None, llm_pick=llm_zero))
    assert out["suggested"] == [] and adapter.distinct_calls == []


# -- emit --------------------------------------------------------------------------


def test_emit_suggested_routes_tiers(pipeline, monkeypatch):
    calls = {}

    async def auto_approve(source, **kw):
        calls["auto"] = kw
        return {"version": 2, "status": "approved"}

    async def propose(source, **kw):
        calls["propose"] = kw
        return {"version": 3, "status": "draft"}

    monkeypatch.setattr(dd, "auto_approve", auto_approve)
    monkeypatch.setattr(dd, "propose", propose)
    suggestions = [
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
    ]
    out = run(dj.emit_suggested(SOURCE, suggestions, by="alice"))
    assert out["approved"]["status"] == "approved" and out["proposed"]["version"] == 3
    assert (
        calls["auto"]["by"] == "auto:suggest_joins"
        and calls["auto"]["origin"] == "study"
    )
    assert calls["propose"]["by"] == "alice" and calls["propose"]["origin"] == "study"
    join = calls["auto"]["tables"]["orders"]["joins"][0]
    assert join == {
        "to": "customers",
        "on": "orders.customer_id = customers.id",
        "note": "suggest_joins: containment 0.97",
    }


def test_merge_join_dedupes_and_appends():
    entry = {
        "meaning": "m",
        "joins": [{"to": "customers", "on": "orders.customer_id = customers.id"}],
    }
    same = {
        "from_table": "orders",
        "from_col": "customer_id",
        "to_table": "customers",
        "to_col": "id",
        "containment": 1.0,
    }
    assert len(dj._merge_join(entry, same)["joins"]) == 1
    other = dict(same, to_col="uuid")
    merged = dj._merge_join(entry, other)
    assert len(merged["joins"]) == 2 and merged["meaning"] == "m"


# -- real SQLite: distinct_values + a full run --------------------------------------


@pytest.fixture
def shop_db(tmp_path, monkeypatch):
    root = tmp_path / "data-sources"
    root.mkdir()
    from hermes_cli import db_connections

    monkeypatch.setattr(db_connections, "sqlite_roots", lambda: [root.resolve()])
    path = root / "shop.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, joined_on TEXT);
        CREATE TABLE orders (order_no TEXT PRIMARY KEY, customer_id INTEGER, amount REAL);
        INSERT INTO customers VALUES (1, 'Ann', '2026-01-02'), (2, 'Ben', '2026-01-03');
        INSERT INTO orders VALUES ('A1', 1, 10.5), ('A2', 2, 20), ('A3', 1, 5);
        """
    )
    conn.commit()
    conn.close()
    return path


def test_distinct_values_and_profile_fields_on_a_real_adapter(shop_db):
    adapter = de.SqliteAdapter({"path": str(shop_db)})
    assert sorted(run(adapter.distinct_values("orders", "customer_id"))) == [1, 2]
    table = run(adapter.describe_table("orders"))
    cols = {c["name"]: c for c in table["columns"]}
    assert cols["customer_id"]["distinct_ratio"] == 0.6667
    customers = run(adapter.describe_table("customers"))
    ccols = {c["name"]: c for c in customers["columns"]}
    assert ccols["joined_on"]["date_format"] == "%Y-%m-%d"
    with pytest.raises(de.EngineError):
        run(adapter.distinct_values("orders", "nope"))


def test_full_run_against_a_real_adapter(shop_db, pipeline):
    pipeline["hits"] = HITS
    adapter = de.SqliteAdapter({"path": str(shop_db)})
    out = run(dj.suggest_joins(SOURCE, adapter, reranker=None, llm_pick=llm_zero))
    assert out["suggested"] == [
        {
            "from_table": "orders",
            "from_col": "customer_id",
            "to_table": "customers",
            "to_col": "id",
            "containment": 1.0,
            "confidence": "high",
        }
    ]
