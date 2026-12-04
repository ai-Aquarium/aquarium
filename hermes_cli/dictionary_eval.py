"""Eval harness for the data dictionary (auto-ontology plan, PR 5).

``eval_questions`` holds per-source ``(question, expected)`` pairs where
``expected`` is either a full ``SELECT`` (executed and its rows compared) or a
plain-text expectation matched as a case-insensitive substring against the
generated SQL and the returned rows.

``hermes data-dictionary eval <source>`` answers each question twice:

- **with** — the normal flow: ``check_answerable`` retrieval injects the
  approved entry text (meaning, columns, joins, metrics, examples) of the
  matched tables; catalog-only matches contribute bare columns.
- **without** — the bare-schema path: the model sees only the raw
  ``table: columns`` listing a ``describe`` call would give it — no retrieval,
  no dictionary text, no identifier grounding.

Each arm's generated SQL runs against the source adapter and is scored against
the expectation; the report is the per-question pass/fail plus the aggregate
accuracy lift of the dictionary arm over the bare arm. Eval queries go through
``adapter.query`` directly — never ``run_query`` — so the synthetic workload
never pollutes the ``data_source_queries`` mining substrate.

Text-to-SQL is the ``dictionary_eval`` auxiliary task (config.yaml
``auxiliary.dictionary_eval``). Seeding is ``eval-seed``: ``--add
"question|expected"`` pairs plus questions mined from the successful-query
log, where the cluster's own query becomes the expectation.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from hermes_cli import data_dictionary as dd
from hermes_cli import data_dictionary_search as dds
from hermes_cli import data_engines as de
from hermes_cli import dictionary_mining as dm

logger = logging.getLogger(__name__)

QUESTION_CHARS = 2_000
EXPECTED_CHARS = 8_000
#: Rows compared per side of an expected-SQL question.
EVAL_MAX_ROWS = 500
_LLM_MAX_TOKENS = 1_200
#: Prompt budgets: retrieved dictionary context / the whole bare schema.
_CONTEXT_CHARS = 8_000
_SCHEMA_CHARS = 12_000
#: eval-seed reads this many logged queries and keeps at most this many mined questions.
_SEED_ROWS = 10_000
SEED_QUESTIONS = 25

_FENCE_RE = re.compile(r"```\w*\s*\n(.*?)```", re.DOTALL)
_START_RE = re.compile(r"\b(?:select|with)\b", re.IGNORECASE)
_PARAM_RE = re.compile(r"(?<![:\w])[:@][A-Za-z_]\w*")


# -- expectations --------------------------------------------------------------


def expected_sql(expected: Any, engine: str) -> Optional[str]:
    """The expectation as a runnable SELECT, or None when it is plain text."""
    try:
        return de.check_read_only(expected, engine)
    except de.EngineError:
        return None


def _has_params(sql: str, engine: str) -> bool:
    """``:name``/``@name`` placeholders in code — an unrunnable expectation."""
    try:
        for kind, piece in de._segments(sql, engine):
            if kind == "code" and _PARAM_RE.search(piece):
                return True
    except de.EngineError:
        pass
    return False


def rows_equal(a: Sequence[Any], b: Sequence[Any]) -> bool:
    """Row-multiset equality on JSON-normalised rows (order-insensitive)."""
    dump = lambda rows: sorted(
        json.dumps(r, ensure_ascii=False, default=str, sort_keys=True) for r in rows
    )
    return dump(a) == dump(b)


def score(
    expected: Any,
    *,
    sql: Any,
    result: Mapping[str, Any],
    expected_rows: Optional[Sequence[Any]] = None,
    expected_error: Optional[str] = None,
    engine: str = "postgres",
) -> Dict[str, Any]:
    """``{mode, passed}`` for one answered arm.

    SELECT expectations compare the arm's rows to the executed expected
    query's rows; text expectations match a case-insensitive substring against
    the generated SQL plus the returned columns/rows.
    """
    if expected_sql(expected, engine):
        if expected_error:
            return {
                "mode": "sql",
                "passed": False,
                "error": f"expected: {expected_error}",
            }
        return {
            "mode": "sql",
            "passed": rows_equal(result.get("rows") or [], expected_rows or []),
        }
    needle = str(expected or "").strip().lower()
    hay = (
        str(sql or "")
        + "\n"
        + json.dumps(
            {"columns": result.get("columns"), "rows": result.get("rows")},
            ensure_ascii=False,
            default=str,
        )
    ).lower()
    return {"mode": "substring", "passed": bool(needle) and needle in hay}


# -- context for the two arms -----------------------------------------------------


def _schema_context(schema: Mapping[str, Any], *, budget: int = _SCHEMA_CHARS) -> str:
    """The bare arm's context: one ``table: columns`` line per table, budget-capped."""
    lines: List[str] = ["Database schema (table: columns):"]
    used = len(lines[0])
    tables = sorted(str(t) for t in schema or {})
    for table in tables:
        line = f"{table}: {', '.join(sorted(str(c) for c in schema[table]))}"
        if used + len(line) + 1 > budget:
            lines.append(f"… {len(tables) - len(lines) + 1} more tables")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


async def _with_context(
    source: dd.Source,
    approved: Optional[Mapping[str, Any]],
    question: str,
    schema: Mapping[str, Any],
    *,
    db: Any = None,
    top_k: int = dds.TOP_K,
) -> str:
    """The dictionary arm's context: ``check_answerable`` matches — the approved
    entry text for described tables, bare columns for catalog-only ones."""
    try:
        found = await dds.answerable(source, approved, question, top_k=top_k, db=db)
        matches, coverage = found["matches"], found["coverage"]
    except Exception:  # noqa: BLE001 - a broken index leaves a weaker context, not a failed eval
        logger.debug("check_answerable failed for source %s", source.id, exc_info=True)
        matches, coverage = [], "none"
    entries = ((approved or {}).get("entries") or {}).get("tables") or {}
    parts = [f"Table coverage for the question: {coverage}"]
    for match in matches:
        name = match["name"]
        entry = entries.get(name)
        if entry is not None:
            parts.append(dds.table_text(name, entry))
        else:
            cols = ", ".join(sorted(str(c) for c in schema.get(name) or ()))
            parts.append(f"Table {name} (not described). Columns: {cols}")
    return "\n\n".join(parts)[:_CONTEXT_CHARS]


# -- text-to-SQL --------------------------------------------------------------------


def _sql_start(body: str) -> Optional[int]:
    """Offset of the first SELECT/WITH beginning a line (else the first at all)."""
    first = None
    for match in _START_RE.finditer(body):
        if first is None:
            first = match.start()
        line_start = body.rfind("\n", 0, match.start()) + 1
        if not body[line_start : match.start()].strip():
            return match.start()
    return first


def extract_sql(text: Any, engine: str = "postgres") -> str:
    """The model's SQL: the first fenced block, else from the first SELECT/WITH on."""
    body = str(text or "")
    match = _FENCE_RE.search(body)
    if match:
        body = match.group(1)
    start = _sql_start(body)
    if start is None:
        return ""
    sql = body[start:]
    try:
        parts: List[str] = []
        for kind, piece in de._segments(sql, engine):
            if kind == "code" and ";" in piece:
                parts.append(piece.split(";", 1)[0])
                break
            parts.append(piece)
        sql = "".join(parts)
    except de.EngineError:
        sql = sql.split(";", 1)[0]
    sql = re.sub(r"`{3,}\s*$", "", sql).strip()
    return sql.split("\n\n", 1)[0].strip()


async def _llm_sql(question: str, context: str, *, engine: str) -> str:
    """Aux-model text-to-SQL (``auxiliary.dictionary_eval`` in config.yaml)."""
    messages = [
        {
            "role": "user",
            "content": (
                f"Write one read-only {engine} SQL query that answers the question. "
                "Return the SQL only.\n\n"
                f"Question: {question}\n\n{context}"
            ),
        }
    ]
    from agent.auxiliary_client import async_call_llm, extract_content_or_reasoning

    response = await async_call_llm(
        task="dictionary_eval", messages=messages, max_tokens=_LLM_MAX_TOKENS
    )
    return extract_sql(extract_content_or_reasoning(response), engine)


# -- the run ----------------------------------------------------------------------


def _cli_principal() -> Any:
    """The CLI run's stand-in: site adapters ignore it, connection sources
    resolve to their owner inside ``adapter_for``."""
    from hermes_cli.access import Principal

    return Principal(user_id="cli:data-dictionary-eval", display="cli", role="member")


async def _answer(
    adapter: Any,
    gen: Any,
    question: str,
    context: str,
    *,
    expected: Any,
    expected_rows: Optional[Sequence[Any]],
    expected_error: Optional[str],
    engine: str,
) -> Dict[str, Any]:
    """One arm of one question: generate SQL, run it, score it."""
    try:
        produced = gen(question, context)
        sql = await produced if asyncio.iscoroutine(produced) else produced
    except Exception as exc:  # noqa: BLE001 - a generation failure is a failed arm
        return {"passed": False, "error": f"generate: {exc}"}
    sql = str(sql or "").strip()
    if not sql:
        return {"passed": False, "error": "no SQL generated"}
    try:
        result = await adapter.query(sql, max_rows=EVAL_MAX_ROWS)
    except Exception as exc:  # noqa: BLE001 - the engine error is the arm's failure
        return {"sql": sql, "passed": False, "error": str(exc)}
    return {
        "sql": sql,
        "row_count": result.get("row_count"),
        **score(
            expected,
            sql=sql,
            result=result,
            expected_rows=expected_rows,
            expected_error=expected_error,
            engine=engine,
        ),
    }


async def run_eval(
    source: dd.Source,
    *,
    adapter: Any = None,
    principal: Any = None,
    db: Any = None,
    limit: Optional[int] = None,
    generate_fn: Any = None,
    top_k: int = dds.TOP_K,
) -> Dict[str, Any]:
    """Run the source's eval questions with and without dictionary context.

    ``generate_fn`` (question, context) → SQL overrides the
    ``dictionary_eval`` aux model — pass a stub in tests. ``adapter`` overrides
    the source's own engine adapter likewise.
    """
    engine = source.engine or "postgres"
    questions = await eval_questions(source, db=db, limit=limit)
    if adapter is None:
        adapter = await de.adapter_for(source, principal or _cli_principal(), db=db)
    schema = await adapter.schema()
    bare = _schema_context(schema)
    approved = (await dd.dictionary(source, db=db)).get("approved")
    gen = generate_fn or (lambda q, c: _llm_sql(q, c, engine=engine))
    items: List[Dict[str, Any]] = []
    for row in questions:
        expected = row["expected"]
        runs = expected_sql(expected, engine)
        expected_rows: Optional[Sequence[Any]] = None
        expected_error = None
        if runs:
            try:
                got = await adapter.query(runs, max_rows=EVAL_MAX_ROWS)
                expected_rows = got.get("rows") or []
            except Exception as exc:  # noqa: BLE001 - flagged on the item, every arm fails
                expected_error = str(exc)
        context = await _with_context(
            source, approved, row["question"], schema, db=db, top_k=top_k
        )
        with_arm, bare_arm = await asyncio.gather(
            *(
                _answer(
                    adapter,
                    gen,
                    row["question"],
                    ctx,
                    expected=expected,
                    expected_rows=expected_rows,
                    expected_error=expected_error,
                    engine=engine,
                )
                for ctx in (context, bare)
            )
        )
        item: Dict[str, Any] = {
            "id": row["id"],
            "question": row["question"],
            "expected": expected,
            "mode": "sql" if runs else "substring",
            "with": with_arm,
            "without": bare_arm,
            "delta": int(with_arm["passed"]) - int(bare_arm["passed"]),
        }
        if expected_error:
            item["expected_error"] = expected_error
        items.append(item)
    total = len(items)
    passed = {
        arm: sum(1 for i in items if i[arm]["passed"]) for arm in ("with", "without")
    }
    return {
        "source": source.view(),
        "questions": total,
        "items": items,
        "with": {
            "passed": passed["with"],
            "accuracy": passed["with"] / total if total else None,
        },
        "without": {
            "passed": passed["without"],
            "accuracy": passed["without"] / total if total else None,
        },
        "lift": (passed["with"] - passed["without"]) / total if total else None,
    }


# -- the question store ------------------------------------------------------------


async def eval_questions(
    source: dd.Source, *, db: Any = None, limit: Optional[int] = None
) -> List[Dict[str, Any]]:
    """The source's eval questions, oldest first."""
    sql = (
        "SELECT id, question, expected, created_at FROM public.eval_questions "
        "WHERE source_id = $1::uuid ORDER BY created_at, id"
    )
    args: List[Any] = [source.id]
    if limit:
        sql += " LIMIT $2"
        args.append(int(limit))
    async with dd._Conn(db) as conn:
        rows = await conn.fetch(sql, *args)
    return [
        {
            "id": str(r["id"]),
            "question": r["question"],
            "expected": r["expected"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]


async def add_eval_questions(
    source: dd.Source, items: Sequence[Mapping[str, Any]], *, db: Any = None
) -> Dict[str, int]:
    """Insert ``{question, expected}`` pairs; existing question text dedupes."""
    rows = [
        (str(i.get("question") or "").strip(), str(i.get("expected") or "").strip())
        for i in items or ()
    ]
    rows = [(q, e) for q, e in rows if q and e]
    async with dd._Conn(db) as conn:
        have = {
            str(r["question"]).strip().lower()
            for r in await conn.fetch(
                "SELECT question FROM public.eval_questions WHERE source_id = $1::uuid",
                source.id,
            )
        }
        todo: List[Tuple[Any, ...]] = []
        for question, expected in rows:
            if question.lower() in have:
                continue
            have.add(question.lower())
            todo.append((
                uuid.uuid4(),
                source.id,
                question[:QUESTION_CHARS],
                expected[:EXPECTED_CHARS],
            ))
        if todo:
            await conn.executemany(
                "INSERT INTO public.eval_questions (id, source_id, question, expected) "
                "VALUES ($1, $2::uuid, $3, $4)",
                todo,
            )
    return {"added": len(todo), "skipped": len(rows) - len(todo)}


def _question_pair(question: Any, expected: Any) -> Tuple[str, str]:
    question, expected = str(question or "").strip(), str(expected or "").strip()
    if not question:
        raise dd.SiteError("Give the question.")
    if not expected:
        raise dd.SiteError("Give the answer you expect: a value or a SQL query.")
    if len(question) > QUESTION_CHARS:
        raise dd.SiteError(f"A question can be at most {QUESTION_CHARS} characters.")
    if len(expected) > EXPECTED_CHARS:
        raise dd.SiteError(f"An expected answer can be at most {EXPECTED_CHARS} characters.")
    return question, expected


def _question_view(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(row["id"]),
        "question": row["question"],
        "expected": row["expected"],
        "created_at": dd.jsonable(row["created_at"]),
    }


async def add_eval_question(
    source: dd.Source, question: Any, expected: Any, *, db: Any = None
) -> Dict[str, Any]:
    """One test question typed in by a person; the same question text twice is refused."""
    question, expected = _question_pair(question, expected)
    async with dd._Conn(db) as conn:
        dup = await conn.fetchval(
            "SELECT 1 FROM public.eval_questions WHERE source_id = $1::uuid "
            "AND lower(btrim(question)) = lower($2)",
            source.id,
            question,
        )
        if dup:
            raise dd.SiteError("That question is already in the list.", 409)
        row = await conn.fetchrow(
            "INSERT INTO public.eval_questions (id, source_id, question, expected) "
            "VALUES ($1, $2::uuid, $3, $4) RETURNING id, question, expected, created_at",
            uuid.uuid4(),
            source.id,
            question,
            expected,
        )
    return _question_view(row)


async def update_eval_question(
    source: dd.Source, question_id: str, question: Any, expected: Any, *, db: Any = None
) -> Dict[str, Any]:
    question, expected = _question_pair(question, expected)
    try:
        qid = uuid.UUID(str(question_id))
    except ValueError:
        raise dd.SiteError("No such test question.", 404) from None
    async with dd._Conn(db) as conn:
        dup = await conn.fetchval(
            "SELECT 1 FROM public.eval_questions WHERE source_id = $1::uuid AND id <> $2 "
            "AND lower(btrim(question)) = lower($3)",
            source.id,
            qid,
            question,
        )
        if dup:
            raise dd.SiteError("That question is already in the list.", 409)
        row = await conn.fetchrow(
            "UPDATE public.eval_questions SET question = $3, expected = $4 "
            "WHERE source_id = $1::uuid AND id = $2 RETURNING id, question, expected, created_at",
            source.id,
            qid,
            question,
            expected,
        )
    if row is None:
        raise dd.SiteError("No such test question.", 404)
    return _question_view(row)


async def delete_eval_question(source: dd.Source, question_id: str, *, db: Any = None) -> bool:
    try:
        qid = uuid.UUID(str(question_id))
    except ValueError:
        return False
    async with dd._Conn(db) as conn:
        result = await conn.execute(
            "DELETE FROM public.eval_questions WHERE source_id = $1::uuid AND id = $2",
            source.id,
            qid,
        )
    return str(result).endswith(" 1")


async def seed_eval(
    source: dd.Source,
    *,
    db: Any = None,
    adds: Sequence[str] = (),
    limit: int = SEED_QUESTIONS,
    min_count: int = 1,
    label_fn: Any = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Candidate eval questions: ``--add "q|expected"`` pairs plus questions
    mined from the successful-query log — the aux labels give the question
    text and the cluster's own query is the expectation. Parametrised logged
    queries can't be replayed, so they're skipped."""
    engine = source.engine or "postgres"
    candidates: List[Dict[str, str]] = []
    for item in adds or ():
        question, _, expected = str(item).partition("|")
        if question.strip() and expected.strip():
            candidates.append({
                "question": question.strip()[:QUESTION_CHARS],
                "expected": expected.strip()[:EXPECTED_CHARS],
                "from": "added",
            })
    async with dd._Conn(db) as conn:
        rows = await conn.fetch(
            "SELECT sql FROM public.data_source_queries "
            "WHERE source_id = $1::uuid AND ok AND sql IS NOT NULL "
            "ORDER BY created_at DESC LIMIT $2",
            source.id,
            _SEED_ROWS,
        )
    clusters = dm.cluster_queries([r["sql"] for r in reversed(rows)], engine)
    labels: Dict[int, Dict[str, Any]] = {}
    if label_fn is not False:
        try:
            produced = (label_fn or dm._llm_labels)(clusters)
            labels = await produced if asyncio.iscoroutine(produced) else produced or {}
        except Exception:  # noqa: BLE001 - only --add pairs seed then
            logger.warning(
                "eval-seed labeling failed for source %s", source.id, exc_info=True
            )
    mined = 0
    for ci, cluster in enumerate(clusters):
        if mined >= limit:
            break
        if cluster["count"] < min_count or _has_params(cluster["sql"], engine):
            continue
        question = str((labels.get(ci) or {}).get("question") or "").strip()
        if question:
            mined += 1
            candidates.append({
                "question": question[:QUESTION_CHARS],
                "expected": cluster["sql"][:EXPECTED_CHARS],
                "from": "query_log",
            })
    seen: set = set()
    unique = [
        c
        for c in candidates
        if not (c["question"].lower() in seen or seen.add(c["question"].lower()))
    ]
    out: Dict[str, Any] = {
        "queries": len(rows),
        "shapes": len(clusters),
        "labeled": bool(labels),
        "candidates": unique,
        "added": 0,
        "skipped": 0,
    }
    if not dry_run and unique:
        out.update(await add_eval_questions(source, unique, db=db))
    return out


# -- CLI -------------------------------------------------------------------------


def _sources(ref: Any) -> Optional[List[dd.Source]]:
    try:
        found = asyncio.run(dm.mine_sources(ref))
    except Exception as exc:  # noqa: BLE001 - surface the store's own message
        print(str(exc), file=sys.stderr)
        return None
    if not found:
        print(f"No data sources match {ref!r}.", file=sys.stderr)
        return None
    return found


def eval_command(args: argparse.Namespace) -> int:
    """``hermes data-dictionary eval``: run each matching source's eval set."""
    sources = _sources(args.source_flag or args.source or "all")
    if sources is None:
        return 1
    failed = 0
    for source in sources:
        try:
            if args.dry_run:
                rows = asyncio.run(eval_questions(source, limit=args.limit))
                print(
                    f"{source.name} ({source.kind}): {len(rows)} eval questions (dry run)"
                )
                for row in rows:
                    print(f"  {row['question'][:90]} -> {str(row['expected'])[:90]}")
                continue
            out = asyncio.run(run_eval(source, limit=args.limit))
        except Exception as exc:  # noqa: BLE001 - one bad source never stops the run
            failed += 1
            print(f"FAILED  {source.name}: {exc}", file=sys.stderr)
            continue
        total = out["questions"]
        if not total:
            print(
                f"{source.name} ({source.kind}): no eval questions — seed them with "
                "`hermes data-dictionary eval-seed`"
            )
            continue
        w, b = out["with"]["passed"], out["without"]["passed"]
        print(
            f"{source.name} ({source.kind}): {w}/{total} with dictionary vs "
            f"{b}/{total} bare (lift {out['lift']:+.0%})"
        )
        for item in out["items"]:
            mark = lambda arm: "PASS" if item[arm]["passed"] else "FAIL"  # noqa: E731
            suffix = ""
            if item.get("expected_error"):
                suffix = f"  [expected error: {item['expected_error'][:60]}]"
            print(
                f"  with {mark('with')} / bare {mark('without')}  "
                f"{item['question'][:100]}{suffix}"
            )
    return 1 if failed else 0


def seed_command(args: argparse.Namespace) -> int:
    """``hermes data-dictionary eval-seed``: seed each matching source's eval set."""
    sources = _sources(args.source_flag or args.source or "all")
    if sources is None:
        return 1
    label_fn = False if args.no_llm else None
    failed = 0
    for source in sources:
        try:
            out = asyncio.run(
                seed_eval(
                    source,
                    adds=args.add,
                    limit=args.limit,
                    min_count=args.min_count,
                    label_fn=label_fn,
                    dry_run=args.dry_run,
                )
            )
        except Exception as exc:  # noqa: BLE001 - one bad source never stops the run
            failed += 1
            print(f"FAILED  {source.name}: {exc}", file=sys.stderr)
            continue
        outcome = (
            f"dry run, {len(out['candidates'])} candidates"
            if args.dry_run
            else f"added {out['added']}, skipped {out['skipped']} dupes"
        )
        print(
            f"{source.name} ({source.kind}): {out['queries']} queries, "
            f"{out['shapes']} shapes -> {outcome}"
        )
        if args.dry_run:
            for c in out["candidates"]:
                print(f"  [{c['from']}] {c['question'][:80]} -> {c['expected'][:80]}")
    return 1 if failed else 0


def register_eval_subparsers(sub: argparse._SubParsersAction) -> None:
    """The ``eval`` and ``eval-seed`` subcommands (called by the group parser)."""
    ev = sub.add_parser(
        "eval",
        help="Run the source's eval questions with and without dictionary context",
        description=(
            "Answer each eval question twice — once with check_answerable "
            "dictionary context, once from the bare schema — run the SQL, score "
            "it against the expectation and report the accuracy lift."
        ),
    )
    ev.add_argument(
        "source",
        nargs="?",
        default=None,
        help="site slug, app, <engine>:<connection>, a source id, or all (default)",
    )
    ev.add_argument(
        "--source",
        dest="source_flag",
        default=None,
        help="same as the positional source",
    )
    ev.add_argument(
        "--limit", type=int, default=None, help="most eval questions run per source"
    )
    ev.add_argument(
        "--dry-run",
        action="store_true",
        help="list the questions and expectations without answering anything",
    )
    ev.set_defaults(func=eval_command)
    seed = sub.add_parser(
        "eval-seed",
        help="Seed eval questions from --add pairs and the query log",
        description=(
            'Insert eval questions: explicit --add "question|expected" pairs '
            "plus questions labelled from the source's successful-query log "
            "(the logged query becomes the expectation)."
        ),
    )
    seed.add_argument(
        "source",
        nargs="?",
        default=None,
        help="site slug, app, <engine>:<connection>, a source id, or all (default)",
    )
    seed.add_argument(
        "--source",
        dest="source_flag",
        default=None,
        help="same as the positional source",
    )
    seed.add_argument(
        "--add",
        action="append",
        default=[],
        metavar='"question|expected"',
        help="one eval question and its SQL or substring expectation; repeatable",
    )
    seed.add_argument(
        "--limit",
        type=int,
        default=SEED_QUESTIONS,
        help=f"most mined questions seeded per run (default {SEED_QUESTIONS})",
    )
    seed.add_argument(
        "--min-count",
        type=int,
        default=1,
        help="only query-log shapes seen at least this many times (default 1)",
    )
    seed.add_argument(
        "--dry-run", action="store_true", help="show candidates without inserting"
    )
    seed.add_argument(
        "--no-llm",
        action="store_true",
        help="only the --add pairs; skip the aux-model question labels",
    )
    seed.set_defaults(func=seed_command)


__all__ = [
    "EVAL_MAX_ROWS",
    "SEED_QUESTIONS",
    "add_eval_question",
    "add_eval_questions",
    "delete_eval_question",
    "eval_command",
    "eval_questions",
    "expected_sql",
    "extract_sql",
    "register_eval_subparsers",
    "rows_equal",
    "run_eval",
    "score",
    "seed_command",
    "seed_eval",
    "update_eval_question",
]
