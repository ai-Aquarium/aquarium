"""Join-verified foreign-key discovery (auto-ontology adoption, Phase 2).

For every key-named column with no declared FK and no approved join, the
pipeline mirrors auto-ontology's ``semantic_fk``: the Phase 1 catalog index
shortlists candidate target columns, a reranker orders them (the LLM pick is
the fallback when no ``/rerank`` route is deployed) and the chosen candidate
is *verified by containment* — at least :data:`CONTAINMENT_MIN` of the
column's sampled distinct values must appear in the target's. That check is
the deterministic gate carrying the correctness; the models only rank.

Verified candidates become proposals in two confidence tiers: ``high``
(containment met AND ranker+LLM agree — auto-approved as
``auto:suggest_joins``) and ``low`` (verified but not agreed, or unverifiable
— drafted for the source owner's review). A candidate the check ran on and
failed is evidence *against* the join: it is reported under ``rejected``, not
proposed.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence

from hermes_cli import data_dictionary as dd
from hermes_cli import data_dictionary_search as dds

logger = logging.getLogger(__name__)

#: Fraction of the column's sampled distinct values the target must contain.
CONTAINMENT_MIN = 0.9
#: catalog_column hits shortlisted per candidate column.
SHORTLIST = 10
#: Distinct values sampled per side of the containment check.
DISTINCT_LIMIT = 200
#: Candidates containment-verified per column (the pick first, then the rest
#: of the shortlist until one passes).
MAX_CHECKS = 3
#: Key-named columns tried in one run — bounds the describe_table calls.
MAX_FK_COLUMNS = 30

#: Column names that look like references: ``*_id``, ``*_key``, ``*_no``,
#: ``*_code`` (and bare ``id``) — the declared-FK columns' shape.
_KEY_NAME_RE = re.compile(r"(?:^|_)(?:id|key|no|code)$", re.IGNORECASE)
#: ``table.column`` references inside an approved join's ``on`` text.
_JOIN_REF_RE = re.compile(r"\b([A-Za-z_][\w$#@]*)\.([A-Za-z_][\w$#@]*)\b")


def get_reranker() -> Any:
    """The local reranker (``memory.rerank``), or None when none is deployed."""
    try:
        from hermes_cli.config import load_config_readonly
        from plugins.memory.supabase_pgvector.rerank import get_reranker as configured

        return configured(load_config_readonly() or {})
    except Exception:  # noqa: BLE001 - no reranker: the LLM pick still decides
        logger.warning("no reranker for suggest_joins", exc_info=True)
        return None


async def _llm_pick(query_text: str, docs: Sequence[str]) -> Optional[int]:
    """The reasoning model's index into ``docs``, or None when no model answers."""
    listing = "\n".join(f"{i + 1}. {d}" for i, d in enumerate(docs))
    messages = [
        {
            "role": "user",
            "content": (
                f"Which column is the most likely target of the {query_text}? "
                "Answer with just the candidate number.\n\n" + listing
            ),
        }
    ]
    try:
        from agent.auxiliary_client import async_call_llm

        response = await async_call_llm(
            task="suggest_joins", messages=messages, max_tokens=10
        )
        text = (response.choices[0].message.content or "") if response.choices else ""
        match = re.search(r"\d+", text)
        if match and 1 <= int(match.group(0)) <= len(docs):
            return int(match.group(0)) - 1
    except Exception:  # noqa: BLE001 - no pick: the ranker order still stands
        logger.debug("suggest_joins LLM pick failed", exc_info=True)
    return None


def _containment(
    source_values: Sequence[Any], target_values: Sequence[Any]
) -> Optional[float]:
    """Fraction of the source's sampled values present in the target's set.

    ``None`` when the source sample is empty — nothing to verify against. On a
    low raw score the values are retried as text (auto-ontology's ``::text``
    cast retry for integer-vs-string key pairs).
    """
    if not source_values:
        return None
    target = set(target_values)
    ratio = sum(1 for v in source_values if v in target) / len(source_values)
    if ratio < CONTAINMENT_MIN:
        as_text = {str(v) for v in target}
        ratio = max(
            ratio,
            sum(1 for v in source_values if str(v) in as_text) / len(source_values),
        )
    return ratio


async def _key_columns(
    adapter: Any, schema: Mapping[str, Any], joined: set, *, limit: int
) -> List[tuple]:
    """``(table, column, type)`` for key-named columns with no declared FK, not
    the table's own key and not already in an approved join."""
    out = []
    for table in sorted(schema):
        names = [c for c in sorted(schema[table]) if _KEY_NAME_RE.search(str(c))]
        if not names:
            continue
        try:
            detail = await adapter.describe_table(table, samples=0)
        except Exception:  # noqa: BLE001 - no key/FK info: still a candidate
            detail = {}
        primary = set(detail.get("key") or [])
        declared = {
            c
            for fk in detail.get("foreign_keys") or []
            for c in fk.get("columns") or []
        }
        types = {c["name"]: c.get("type") for c in detail.get("columns") or []}
        for col in names:
            if col in primary or col in declared or f"{table}.{col}" in joined:
                continue
            out.append((table, col, types.get(col)))
            if len(out) >= limit:
                return out
    return out


def _suggestion(
    table: str, col: str, target: Mapping[str, Any], ratio: Any, confidence: str
) -> Dict[str, Any]:
    return {
        "from_table": table,
        "from_col": col,
        "to_table": target["name"],
        "to_col": target["column"],
        "containment": round(ratio, 4) if ratio is not None else None,
        "confidence": confidence,
    }


async def suggest_joins(
    source: dd.Source,
    adapter: Any,
    *,
    verify: bool = True,
    tables: Any = None,
    db: Any = None,
    reranker: Any = "config",
    llm_pick: Any = None,
    on_progress: Any = None,
) -> Dict[str, Any]:
    """Verified join suggestions for ``source``: ``{"suggested": [...], "rejected": [...]}``.

    ``verify=False`` skips the containment sampling entirely (a data-only
    grantee sees a site source's structure, not its rows) — every suggestion
    then lands ``low`` for owner review. ``tables`` limits the candidate
    columns to the named tables. ``on_progress(done, total)`` is called as
    each candidate column is settled.
    """
    if reranker == "config":
        reranker = get_reranker()
    schema = await adapter.schema()
    if isinstance(tables, list) and tables:
        wanted = {str(t) for t in tables}
        schema = {t: c for t, c in schema.items() if t in wanted}
    approved = (await dd.dictionary(source, db=db)).get("approved") or {}
    joined = set()
    for entry in ((approved.get("entries") or {}).get("tables") or {}).values():
        for join in entry.get("joins") or []:
            for t, c in _JOIN_REF_RE.findall(str(join.get("on") or "")):
                joined.add(f"{t}.{c}")
    suggested: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    candidates = await _key_columns(adapter, schema, joined, limit=MAX_FK_COLUMNS)
    for done, (table, col, ctype) in enumerate(candidates):
        if on_progress is not None:
            on_progress(done, len(candidates))
        try:
            hits = await dds.catalog_rank(
                source, f"{col} {ctype or ''}".strip(), top_k=SHORTLIST, db=db
            )
        except Exception:  # noqa: BLE001 - no shortlist: this column is skipped
            logger.warning(
                "catalog shortlist failed for %s.%s", table, col, exc_info=True
            )
            continue
        targets: List[Mapping[str, Any]] = []
        seen = set()
        for hit in hits:
            key = (hit.get("name"), hit.get("column"))
            if (
                hit.get("kind") != "catalog_column"
                or key in seen
                or key == (table, col)
            ):
                continue
            seen.add(key)
            targets.append(hit)
        if not targets:
            continue
        docs = [
            f"Column {t['column']} of table {t['name']} ({t['name']}.{t['column']})"
            for t in targets
        ]
        query_text = f"foreign key {table}.{col} references"
        order = list(range(len(targets)))
        ranker_pick = None
        if reranker is not None:
            try:
                scores = await asyncio.to_thread(reranker.rerank, query_text, docs)
                if len(scores) == len(docs):
                    order.sort(key=lambda i: -scores[i])
                    ranker_pick = order[0]
            except Exception:  # noqa: BLE001 - LLM pick is the fallback anyway
                logger.warning(
                    "reranker failed for %s.%s; LLM pick only",
                    table,
                    col,
                    exc_info=True,
                )
        llm_choice = await (llm_pick or _llm_pick)(query_text, docs)
        pick = (
            llm_choice
            if llm_choice is not None
            else ranker_pick
            if ranker_pick is not None
            else order[0]
        )
        if not verify:
            suggested.append(_suggestion(table, col, targets[pick], None, "low"))
            continue
        verified = None  # (index, ratio) that passed containment
        best = None  # (index, ratio) closest miss, for the rejected note
        checked = 0
        for i in [pick] + [i for i in order if i != pick]:
            if checked >= MAX_CHECKS or verified is not None:
                break
            checked += 1
            try:
                sv = await adapter.distinct_values(table, col, limit=DISTINCT_LIMIT)
                tv = await adapter.distinct_values(
                    targets[i]["name"], targets[i]["column"], limit=DISTINCT_LIMIT
                )
                ratio = _containment(sv, tv)
            except Exception:  # noqa: BLE001 - unverifiable, not a failed check
                ratio = None
            if ratio is None:
                continue
            if best is None or ratio > best[1]:
                best = (i, ratio)
            if ratio >= CONTAINMENT_MIN:
                verified = (i, ratio)
        if verified is not None:
            i, ratio = verified
            agreed = (
                llm_choice is not None
                and i == llm_choice
                and (ranker_pick is None or llm_choice == ranker_pick)
            )
            suggested.append(
                _suggestion(table, col, targets[i], ratio, "high" if agreed else "low")
            )
        elif best is None:
            # Every check was unrunnable or the source sample was empty —
            # nothing to reject on; the pick queues for owner review.
            suggested.append(_suggestion(table, col, targets[pick], None, "low"))
        else:
            i, ratio = best
            rejected.append(_suggestion(table, col, targets[i], ratio, "failed"))
    if on_progress is not None:
        on_progress(len(candidates), len(candidates))
    return {"suggested": suggested, "rejected": rejected}


def _merge_join(
    entry: Mapping[str, Any], suggestion: Mapping[str, Any]
) -> Dict[str, Any]:
    out = dict(entry or {})
    joins = [dict(j) for j in out.get("joins") or []]
    join = {
        "to": str(suggestion["to_table"]),
        "on": f"{suggestion['from_table']}.{suggestion['from_col']} = "
        f"{suggestion['to_table']}.{suggestion['to_col']}",
        "note": (
            f"suggest_joins: containment {suggestion['containment']}"
            if suggestion.get("containment") is not None
            else "suggest_joins candidate"
        ),
    }
    if not any(j.get("to") == join["to"] and j.get("on") == join["on"] for j in joins):
        joins.append(join)
    out["joins"] = joins[-dd._MAX_ITEMS :]
    return out


async def _join_entries(
    source: dd.Source,
    suggestions: Sequence[Mapping[str, Any]],
    *,
    draft: bool = False,
    db: Any = None,
) -> Dict[str, Any]:
    """``{table: entry}`` with the suggestions merged as ``joins`` items — on top
    of the open draft's text when ``draft`` (so pending edits aren't clobbered)."""
    found = await dd.dictionary(source, draft=draft, db=db)
    base = (found.get("draft") if draft else None) or found.get("approved") or {}
    tables = (base.get("entries") or {}).get("tables") or {}
    removed = dd.removed_in_draft(found) if draft else set()
    out: Dict[str, Any] = {}
    for s in suggestions:
        name = str(s["from_table"])
        if name in removed:
            continue
        out[name] = _merge_join(out.get(name) or tables.get(name) or {}, s)
    return out


async def emit_suggested(
    source: dd.Source,
    suggested: Sequence[Mapping[str, Any]],
    *,
    by: str,
    db: Any = None,
) -> Dict[str, Any]:
    """Land suggestions: ``high`` straight to a new approved version
    (``approved_by: auto:suggest_joins``), ``low`` into the open draft."""
    high = [s for s in suggested if s.get("confidence") == "high"]
    low = [s for s in suggested if s.get("confidence") != "high"]
    out: Dict[str, Any] = {}
    if high:
        out["approved"] = await dd.auto_approve(
            source,
            tables=await _join_entries(source, high, db=db),
            origin="study",
            note="suggest_joins: containment verified and ranker+LLM agree",
            by="auto:suggest_joins",
            db=db,
        )
    drafted = await _join_entries(source, low, draft=True, db=db) if low else {}
    if drafted:
        out["proposed"] = await dd.propose(
            source,
            tables=drafted,
            origin="study",
            note="suggest_joins candidates for owner review",
            by=by,
            db=db,
        )
    return out


async def propose_suggested(
    source: dd.Source,
    suggested: Sequence[Mapping[str, Any]],
    *,
    by: str,
    note: str = "suggest_joins candidates for owner review",
    db: Any = None,
) -> Optional[Dict[str, Any]]:
    """Land every suggestion, ``high`` included, in the open draft for review."""
    tables = await _join_entries(source, suggested, draft=True, db=db) if suggested else {}
    if not tables:
        return None
    return await dd.propose(
        source,
        tables=tables,
        origin="study",
        note=note,
        by=by,
        db=db,
    )


__all__ = [
    "CONTAINMENT_MIN",
    "DISTINCT_LIMIT",
    "SHORTLIST",
    "emit_suggested",
    "get_reranker",
    "propose_suggested",
    "suggest_joins",
]
