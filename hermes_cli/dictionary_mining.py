"""Query-history mining → dictionary metrics/examples (auto-ontology plan, PR 4).

``run_query`` logs every query against a data source into
``data_source_queries`` (the SQL text only for the successful ones). Mining
clusters those rows by shape — literals stripped so repeated runs of one
query land together — and turns them into ``metrics`` (aggregate SELECT
expressions) and ``examples`` (the representative query).

Proposals land in the open draft via ``dd.propose(origin="query_history")``;
the source owner approves them in agent-home. The entry point is the CLI
(`hermes data-dictionary mine`), runnable by hand or on a cron job — no new
model-tool surface.

Names and questions are heuristic by default: the aggregate's alias or
``expr_N``, a question shaped from the tables and repeat count. When an aux
model is configured (``auxiliary.mine_queries`` in config.yaml) one call
labels the clusters with real names and question text; without it the
heuristics stand, so mining works with no LLM at all.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence

from hermes_cli import data_dictionary as dd
from hermes_cli import data_engines as de
from hermes_cli import site_sources as ss

logger = logging.getLogger(__name__)

#: Logged queries read in one mining run (most recent first).
MINE_ROWS = 10_000
#: Metric/example candidates kept per table ("first N, not most-used").
MINE_PER_TABLE = 10
#: Clusters sent to the aux model for naming in one call.
_LLM_CLUSTERS = 25
_LLM_MAX_TOKENS = 1500

_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_OP_RE = re.compile(r"\s*([=<>!()+*/,.;:-])\s*")
_AGG_FUNCS = frozenset(("count", "sum", "avg", "min", "max"))
_SELECT_STOP = frozenset(("from", "into", "where"))


# -- SQL shapes ----------------------------------------------------------------


def sql_signature(sql: Any, engine: str = "postgres") -> str:
    """The query's shape: literals and numbers → ``?``, comments dropped,
    whitespace and case folded. Re-runs of one query cluster together."""
    try:
        parts = [
            ("?" if kind == "string" else text)
            for kind, text in de._segments(str(sql or ""), engine)
            if kind != "comment"
        ]
    except de.EngineError:
        parts = [str(sql or "")]
    code = " ".join("".join(parts).split()).lower()
    return _NUMBER_RE.sub("?", _OP_RE.sub(r"\1", code))


def _tables(sql: str, engine: str) -> List[str]:
    """Distinct table refs in first-use order (CTE names excluded)."""
    try:
        tokens = de._sql_tokens(sql, engine)
    except de.EngineError:
        return []
    ctes = {n.lower() for n in de._cte_names(tokens)}
    out: List[str] = []
    for ref in de._table_refs(tokens):
        if ref.rsplit(".", 1)[-1].lower() in ctes or ref in out:
            continue
        out.append(ref)
    return out


def _untokenize(tokens: Sequence[str]) -> str:
    """Tokens back to compact SQL text (``sum ( a , b )`` → ``sum(a,b)``)."""
    out: List[str] = []
    for t in tokens:
        if out and t not in ("(", ")", ",", ".") and out[-1] not in ("(", ".", ","):
            out.append(" ")
        out.append(t)
    return "".join(out)


def _select_start(tokens: Sequence[str]) -> Optional[int]:
    """Index of the outer SELECT's keyword (past a leading WITH clause)."""
    i, n = 0, len(tokens)
    if i < n and tokens[i].lower() == "with":
        i += 1
        if i < n and tokens[i].lower() == "recursive":
            i += 1
        while i < n:
            i += 1  # the CTE name
            if i < n and tokens[i] == "(":  # optional column list
                i = de._past_parens(tokens, i)
            if i < n and tokens[i].lower() == "as":
                i += 1
                if i < n and tokens[i] == "(":  # the CTE's subquery
                    i = de._past_parens(tokens, i)
            if i < n and tokens[i] == ",":
                i += 1
                continue
            break
    while i < n and tokens[i].lower() != "select":
        i += 1
    return i if i < n else None


def _select_items(tokens: Sequence[str]) -> List[List[str]]:
    """Top-level comma-separated items of the outer SELECT list."""
    start = _select_start(tokens)
    if start is None:
        return []
    items: List[List[str]] = []
    depth = 0
    current: List[str] = []
    for token in tokens[start + 1 :]:
        low = token.lower()
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        if depth == 0 and low in _SELECT_STOP:
            break
        if depth == 0 and token == ",":
            items.append(current)
            current = []
        else:
            current.append(token)
    if current:
        items.append(current)
    return items


def _metric(item: Sequence[str]) -> Optional[Dict[str, str]]:
    """``{name, sql}`` when the select item is an aggregate expression."""
    expr = list(item)
    name = ""
    lows = [t.lower() for t in expr]
    if "as" in lows:
        cut = lows.index("as")
        name = " ".join(expr[cut + 1 :]) if cut + 1 < len(expr) else ""
        expr, lows = expr[:cut], lows[:cut]
    elif len(expr) > 1 and expr[-2] == ")" and de._WORD_RE.fullmatch(expr[-1]):
        name = expr.pop()
        lows.pop()
    if not expr or not any(
        low in _AGG_FUNCS and i + 1 < len(expr) and expr[i + 1] == "("
        for i, low in enumerate(lows)
    ):
        return None
    return {"name": name, "sql": _untokenize(expr)}


def _candidates(sql: str, engine: str) -> Dict[str, Any]:
    """One query's mined pieces: its table refs and aggregate expressions."""
    try:
        tokens = de._sql_tokens(sql, engine)
    except de.EngineError:
        return {"tables": [], "metrics": []}
    ctes = {n.lower() for n in de._cte_names(tokens)}
    tables = [
        ref
        for ref in de._table_refs(tokens)
        if ref.rsplit(".", 1)[-1].lower() not in ctes
    ]
    metrics = [m for m in (_metric(item) for item in _select_items(tokens)) if m]
    return {"tables": list(dict.fromkeys(tables)), "metrics": metrics}


def cluster_queries(
    sqls: Sequence[str], engine: str = "postgres"
) -> List[Dict[str, Any]]:
    """Repeated shapes in first-seen order: ``{signature, sql, count, tables, metrics}``."""
    clusters: Dict[str, Dict[str, Any]] = {}
    for sql in sqls:
        text = str(sql or "").strip()
        if not text:
            continue
        signature = sql_signature(text, engine)
        if signature not in clusters:
            clusters[signature] = {
                "signature": signature,
                "sql": text,
                "count": 0,
                **_candidates(text, engine),
            }
        clusters[signature]["count"] += 1
    return list(clusters.values())


# -- candidates → table entries ------------------------------------------------


def _parse_labels(text: Any) -> Dict[int, Dict[str, Any]]:
    """``{cluster index: {question?, metrics: [...]}}`` from the model's JSON."""
    match = re.search(r"\{.*\}", str(text or ""), re.DOTALL)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return {}
    out: Dict[int, Dict[str, Any]] = {}
    for item in (data.get("items") if isinstance(data, Mapping) else []) or []:
        i = item.get("i") if isinstance(item, Mapping) else None
        if isinstance(i, int) and i >= 1:
            out[i - 1] = item
    return out


async def _llm_labels(
    clusters: Sequence[Mapping[str, Any]],
) -> Dict[int, Dict[str, Any]]:
    """Aux-model names/questions per cluster; ``{}`` whenever no model answers —
    the heuristic labels stand then (``auxiliary.mine_queries`` in config.yaml)."""
    picked = [
        (i, c) for i, c in enumerate(clusters) if c.get("metrics") or c.get("tables")
    ][:_LLM_CLUSTERS]
    if not picked:
        return {}
    listing = "\n".join(
        f"{i + 1}. tables {', '.join(c['tables'])}; used {c['count']}x; "
        f"metric expressions {[m['sql'] for m in c['metrics']]}:\n"
        f"   {str(c['sql'])[:500]}"
        for i, c in picked
    )
    messages = [
        {
            "role": "user",
            "content": (
                "These logged analytics queries repeat. For each numbered one give "
                "question — the short business question it answers — and, for each "
                "listed metric expression, a snake_case name and a one-line "
                "definition. JSON only, shaped "
                '{"items":[{"i":1,"question":"...","metrics":[{"name":"...","definition":"..."}]}]}'
                "\n\n" + listing
            ),
        }
    ]
    try:
        from agent.auxiliary_client import async_call_llm, extract_content_or_reasoning

        response = await async_call_llm(
            task="mine_queries", messages=messages, max_tokens=_LLM_MAX_TOKENS
        )
        return _parse_labels(extract_content_or_reasoning(response))
    except Exception:  # noqa: BLE001 - heuristic labels stand
        logger.debug("mine_queries LLM labels failed", exc_info=True)
    return {}


# A logged statement longer than the dictionary's sql field can't be stored;
# skipping it here keeps the slot for the next candidate.
_SQL_CHARS = dict(dd._LISTS["examples"])["sql"]


def mined_tables(
    clusters: Sequence[Mapping[str, Any]],
    existing: Optional[Mapping[str, Any]] = None,
    *,
    limit: int = MINE_PER_TABLE,
    min_count: int = 1,
    labels: Optional[Mapping[int, Mapping[str, Any]]] = None,
) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """``{table: {metrics, examples}}`` — the first ``limit`` candidates per
    table, deduped against each other and the table's current dictionary entry."""
    out: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    seen_metric: Dict[str, set] = {}
    seen_example: Dict[str, set] = {}
    for ci, cluster in enumerate(clusters):
        if cluster["count"] < min_count or not cluster["tables"]:
            continue
        table = cluster["tables"][0]
        slot = out.setdefault(table, {"metrics": [], "examples": []})
        entry = (existing or {}).get(table) or {}
        known = seen_metric.setdefault(table, set())
        for old in entry.get("metrics") or []:
            known.update((
                sql_signature(old.get("sql")),
                str(old.get("name") or "").lower(),
            ))
        label = (labels or {}).get(ci) or {}
        named = label.get("metrics") or []
        for mi, metric in enumerate(cluster["metrics"]):
            if len(slot["metrics"]) >= limit:
                break
            extra = (
                named[mi] if mi < len(named) and isinstance(named[mi], Mapping) else {}
            )
            name = str(extra.get("name") or metric["name"] or "").strip()
            if not name:
                n = 1
                while f"expr_{n}" in known:
                    n += 1
                name = f"expr_{n}"
            if len(metric["sql"]) > _SQL_CHARS:
                continue
            key = sql_signature(metric["sql"])
            if key in known or name.lower() in known:
                continue
            known.update((key, name.lower()))
            slot["metrics"].append({
                "name": name[:120],
                "definition": str(extra.get("definition") or metric["sql"])[:1000],
                "sql": metric["sql"],
            })
        seen = seen_example.setdefault(
            table, {sql_signature(e.get("sql")) for e in entry.get("examples") or []}
        )
        if (
            len(slot["examples"]) < limit
            and cluster["signature"] not in seen
            and len(cluster["sql"]) <= _SQL_CHARS
        ):
            seen.add(cluster["signature"])
            question = str(label.get("question") or "").strip() or (
                f"Query used {cluster['count']} times over {', '.join(cluster['tables'])}"
            )
            slot["examples"].append({
                "question": question[:500],
                "sql": cluster["sql"],
                "count": cluster["count"],
            })
    return out


def merge_mined(entry: Mapping[str, Any], mined: Mapping[str, Any]) -> Dict[str, Any]:
    """The table's current entry with the mined items appended (caps kept)."""
    out = dict(entry or {})
    for key in ("metrics", "examples"):
        items = [dict(i) for i in out.get(key) or []]
        items.extend(
            {k: v for k, v in i.items() if k != "count"}
            for i in mined.get(key) or []
        )
        out[key] = items[-dd._MAX_ITEMS :]
    return out


# -- the run -------------------------------------------------------------------


async def mine_queries(
    source: dd.Source,
    *,
    db: Any = None,
    limit: int = MINE_PER_TABLE,
    min_count: int = 1,
    dry_run: bool = False,
    label_fn: Any = None,
    by: str = "auto:query_history",
) -> Dict[str, Any]:
    """Mine ``source``'s successful-query log into metrics/examples draft proposals.

    ``label_fn`` names the clusters (default: the ``mine_queries`` aux model);
    pass ``False`` for heuristics only. ``dry_run`` returns the candidates
    without touching the draft.
    """
    async with dd._Conn(db) as conn:
        rows = await conn.fetch(
            "SELECT sql FROM public.data_source_queries "
            "WHERE source_id = $1::uuid AND ok AND sql IS NOT NULL "
            "ORDER BY created_at DESC LIMIT $2",
            source.id,
            MINE_ROWS,
        )
    # Chronological: cluster order is first-seen order.
    clusters = cluster_queries(
        [r["sql"] for r in reversed(rows)], source.engine or "postgres"
    )
    labels: Dict[int, Dict[str, Any]] = {}
    if label_fn is not False:
        try:
            produced = (label_fn or _llm_labels)(clusters)
            labels = await produced if asyncio.iscoroutine(produced) else produced or {}
        except Exception:  # noqa: BLE001 - heuristic labels stand
            logger.warning(
                "mine_queries labeling failed for source %s", source.id, exc_info=True
            )
    found = await dd.dictionary(source, draft=True, db=db)
    base = (found.get("draft") or found.get("approved") or {}).get("entries") or {}
    existing = base.get("tables") or {}
    removed = dd.removed_in_draft(found)
    mined = {
        t: m
        for t, m in mined_tables(
            clusters, existing, limit=limit, min_count=min_count, labels=labels
        ).items()
        if t not in removed
    }
    tables = {
        t: merge_mined(existing.get(t) or {}, m)
        for t, m in mined.items()
        if m["metrics"] or m["examples"]
    }
    out: Dict[str, Any] = {
        "queries": len(rows),
        "shapes": len(clusters),
        "mined": mined,
        "labeled": bool(labels),
        "proposed": None,
    }
    if dry_run or not tables:
        return out
    out["proposed"] = await dd.propose(
        source,
        tables=tables,
        origin="query_history",
        note=f"query-history mining: {len(rows)} queries, {len(clusters)} shapes",
        by=by,
        db=db,
    )
    return out


async def mine_sources(ref: Any, *, db: Any = None) -> List[dd.Source]:
    """The sources ``ref`` names: ``all`` (default), ``app``, a site slug, a
    connection ref (``engine:name``) or a source id — in the current profile."""
    profile = ss.current_profile()
    await dd.sync_sources(profile, db=db)
    ref = str(ref or "all").strip() or "all"
    cols = dd._SOURCE_COLUMNS
    async with dd._Conn(db) as conn:
        if ref == "all":
            rows = await conn.fetch(
                f"SELECT {cols} FROM public.data_sources WHERE profile = $1 ORDER BY kind, name",
                profile,
            )
            return [dd._source(r) for r in rows]
        row = None
        if ref == "app":
            row = await conn.fetchrow(
                f"SELECT {cols} FROM public.data_sources WHERE kind = 'app' AND profile = $1",
                profile,
            )
        elif ":" in ref:
            engine, _, name = ref.partition(":")
            row = await conn.fetchrow(
                f"SELECT {cols} FROM public.data_sources WHERE kind = 'connection' "
                "AND profile = $1 AND engine = $2 AND connection_name = $3",
                profile,
                engine,
                name,
            )
        else:
            ds_cols = ", ".join(f"ds.{c}" for c in cols.split(", "))
            row = await conn.fetchrow(
                f"SELECT {ds_cols} FROM public.data_sources ds "
                "JOIN public.site_sources s ON s.id = ds.site_id "
                "WHERE s.slug = $1 AND ds.profile = $2",
                ref,
                profile,
            )
            if row is None:
                try:
                    uuid.UUID(ref)
                except ValueError:
                    pass
                else:
                    row = await conn.fetchrow(
                        f"SELECT {cols} FROM public.data_sources WHERE id = $1::uuid AND profile = $2",
                        ref,
                        profile,
                    )
    return [dd._source(row)] if row else []


# -- CLI ------------------------------------------------------------------------


def data_dictionary_command(args: argparse.Namespace) -> int:
    """``hermes data-dictionary mine``: mine each matching source, print one line."""
    ref = args.source_flag or args.source or "all"
    try:
        sources = asyncio.run(mine_sources(ref))
    except Exception as exc:  # noqa: BLE001 - surface the store's own message
        print(str(exc), file=sys.stderr)
        return 1
    if not sources:
        print(f"No data sources match {ref!r}.", file=sys.stderr)
        return 1
    label_fn = False if args.no_llm else None
    failed = 0
    for source in sources:
        try:
            out = asyncio.run(
                mine_queries(
                    source,
                    min_count=args.min_count,
                    limit=args.limit,
                    dry_run=args.dry_run,
                    label_fn=label_fn,
                )
            )
        except Exception as exc:  # noqa: BLE001 - one bad source never stops the run
            failed += 1
            print(f"FAILED  {source.name}: {exc}", file=sys.stderr)
            continue
        metrics = sum(len(m["metrics"]) for m in out["mined"].values())
        examples = sum(len(m["examples"]) for m in out["mined"].values())
        proposed = out.get("proposed")
        outcome = (
            f"draft v{proposed['version']}"
            if proposed
            else "dry run"
            if metrics or examples
            else "nothing new"
        )
        print(
            f"{source.name} ({source.kind}): {out['queries']} queries, "
            f"{out['shapes']} shapes -> {metrics} metrics, {examples} examples ({outcome})"
        )
        if args.dry_run:
            for table, mined in out["mined"].items():
                for m in mined["metrics"]:
                    print(f"  metric   {table}.{m['name']}: {m['sql']}")
                for e in mined["examples"]:
                    print(
                        f"  example  {table}: {e['question']} -> {str(e['sql'])[:120]}"
                    )
    return 1 if failed else 0


def register_dictionary_subparser(subparsers: argparse._SubParsersAction) -> None:
    """Register ``hermes data-dictionary`` (the ``mine`` subcommand)."""
    parser = subparsers.add_parser(
        "data-dictionary",
        help="Data dictionary maintenance (mine the query log into proposals)",
        description="Data-dictionary maintenance over this profile's data sources.",
    )
    sub = parser.add_subparsers(dest="data_dictionary_command", required=True)
    mine = sub.add_parser(
        "mine",
        help="Propose metrics/examples mined from the successful-query log",
        description=(
            "Read the source's logged successful queries, cluster repeated SQL "
            "shapes, and draft metrics/examples entries for the source owner to "
            "approve in agent-home."
        ),
    )
    mine.add_argument(
        "source",
        nargs="?",
        default=None,
        help="site slug, app, <engine>:<connection>, a source id, or all (default)",
    )
    mine.add_argument(
        "--source",
        dest="source_flag",
        default=None,
        help="same as the positional source",
    )
    mine.add_argument(
        "--min-count",
        type=int,
        default=1,
        help="only shapes seen at least this many times (default 1)",
    )
    mine.add_argument(
        "--limit",
        type=int,
        default=MINE_PER_TABLE,
        help=f"most metrics/examples proposed per table (default {MINE_PER_TABLE})",
    )
    mine.add_argument(
        "--dry-run",
        action="store_true",
        help="print what would be proposed without touching the draft",
    )
    mine.add_argument(
        "--no-llm",
        action="store_true",
        help="heuristic names only; skip the auxiliary-model labeling",
    )
    mine.set_defaults(func=data_dictionary_command)
    from hermes_cli import dictionary_eval

    dictionary_eval.register_eval_subparsers(sub)


__all__ = [
    "MINE_PER_TABLE",
    "MINE_ROWS",
    "cluster_queries",
    "data_dictionary_command",
    "merge_mined",
    "mine_queries",
    "mine_sources",
    "mined_tables",
    "register_dictionary_subparser",
    "sql_signature",
]
