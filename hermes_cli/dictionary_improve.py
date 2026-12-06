""""Improve dictionary": run the dictionary tools on one source by hand.

agent-home's Improve button starts a background run of any of three tools —
join discovery (``suggest_joins``), query-history mining and the accuracy
eval. Everything a run finds goes into the open draft for review: unlike the
agent's ``suggest_joins``, a run never approves joins on its own. The eval
only reports. A source has at most one run at a time; the latest run per
source is kept in memory so the page can show its progress and result.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from hermes_cli import data_dictionary as dd
from hermes_cli import site_sources as ss

logger = logging.getLogger(__name__)

TOOLS = ("joins", "mine", "eval")
NOT_ALLOWED = "Only the source's owner, an admin or the box owner can improve this dictionary."
NOT_ALLOWED_APP = "Only the box owner or an admin can improve Aquarium's own data."
REVIEW_NOTE = "Improve dictionary: join suggestions for review"
_LEFT_OUT_SHOWN = 50


def can_improve(access: Optional[str], principal: Any, kind: Optional[str] = None) -> bool:
    """The source's owner (``manage``), a profile admin or the box owner.

    Aquarium's own data (``kind="app"``) is the box owner's or an admin's only:
    query-history mining copies everyone's logged SQL, values included.
    """
    if access is None:
        return False
    return ss._is_profile_admin(principal) or (access == "manage" and kind != "app")


@dataclass
class Run:
    id: str
    source_id: str
    tools: List[str]
    started_by: str
    schemas: List[str] = field(default_factory=list)
    status: str = "running"
    step: Optional[str] = None
    progress: Dict[str, int] = field(default_factory=dict)
    results: Dict[str, Any] = field(default_factory=dict)
    started_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None

    def view(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "tools": list(self.tools),
            "schemas": list(self.schemas),
            "started_by": self.started_by,
            "status": self.status,
            "step": self.step,
            "progress": dict(self.progress) or None,
            "results": dict(self.results),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


_runs: Dict[str, Run] = {}
_tasks: Dict[str, "asyncio.Task[Any]"] = {}


def current(source_id: str) -> Optional[Run]:
    return _runs.get(source_id)


def is_running(source_id: str) -> bool:
    run = _runs.get(source_id)
    return run is not None and run.status == "running"


async def availability(source: dd.Source, *, db: Any = None) -> Dict[str, Any]:
    """Whether each tool has anything to work on, and why not."""
    async with dd._Conn(db) as conn:
        queries = await conn.fetchval(
            "SELECT count(*) FROM public.data_source_queries "
            "WHERE source_id = $1::uuid AND ok AND sql IS NOT NULL",
            source.id,
        )
        questions = await conn.fetchval(
            "SELECT count(*) FROM public.eval_questions WHERE source_id = $1::uuid",
            source.id,
        )
    return {
        "joins": {"available": True},
        "mine": {"available": bool(queries), "queries": int(queries or 0)},
        "eval": {"available": bool(questions), "questions": int(questions or 0)},
    }


def _clean_tools(tools: Any) -> List[str]:
    if not isinstance(tools, list) or not tools:
        raise ss.SiteError("Pick at least one tool to run.")
    wanted = [str(t) for t in tools]
    unknown = [t for t in wanted if t not in TOOLS]
    if unknown:
        raise ss.SiteError("Unknown tool: " + ", ".join(unknown))
    return [t for t in TOOLS if t in wanted]


def _clean_schemas(schemas: Any) -> List[str]:
    if schemas is None:
        return []
    if not isinstance(schemas, list) or not all(isinstance(s, str) for s in schemas):
        raise ss.SiteError("schemas must be a list of schema names")
    return sorted({s.strip() for s in schemas if s.strip()})


def start(
    source: dd.Source,
    principal: Any,
    tools: Any,
    *,
    schemas: Any = None,
    available: Optional[Dict[str, Any]] = None,
    db: Any = None,
) -> Run:
    """Start a background run; refused while one is already running for ``source``.

    The check and the claim happen with no ``await`` between them, so two
    clicks (or two people) can't both start one.
    """
    chosen = _clean_tools(tools)
    picked = _clean_schemas(schemas)
    if available:
        off = [t for t in chosen if not (available.get(t) or {}).get("available", True)]
        if off:
            raise ss.SiteError("Nothing to work on yet for: " + ", ".join(off), 409)
    if is_running(source.id):
        raise ss.SiteError("This dictionary is already being improved. Wait for that run, or stop it.", 409)
    run = Run(
        id=str(uuid.uuid4()),
        source_id=source.id,
        tools=chosen,
        schemas=picked,
        started_by=principal.user_id,
    )
    _runs[source.id] = run
    _tasks[source.id] = asyncio.create_task(_drive(run, source, principal, db=db))
    return run


def stop(source_id: str) -> Optional[Run]:
    run = _runs.get(source_id)
    task = _tasks.get(source_id)
    if run is None or run.status != "running":
        return run
    if task is not None and not task.done():
        task.cancel()
    run.status = "stopped"
    run.step = None
    run.finished_at = time.time()
    return run


async def _drive(run: Run, source: dd.Source, principal: Any, *, db: Any = None) -> None:
    steps = {"joins": _joins, "mine": _mine, "eval": _eval}
    try:
        for tool in run.tools:
            run.step = tool
            run.progress = {}
            try:
                run.results[tool] = await steps[tool](run, source, principal, db=db)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - one tool failing never stops the next
                logger.warning("improve %s: %s failed", source.id, tool, exc_info=True)
                run.results[tool] = {"error": str(exc) or exc.__class__.__name__}
        failed = all("error" in (run.results.get(t) or {}) for t in run.tools)
        run.status = "failed" if failed else "done"
    except asyncio.CancelledError:
        run.status = "stopped"
    finally:
        run.step = None
        run.finished_at = run.finished_at or time.time()
        if _tasks.get(source.id) is asyncio.current_task():
            _tasks.pop(source.id, None)


async def _row_access(source: dd.Source, principal: Any, *, db: Any = None) -> bool:
    """Whether the runner may sample a site source's rows (Sites › Sharing)."""
    if source.kind != "site":
        return True
    site = await ss.get_site(source.site_id, db=db) if source.site_id else None
    if site is None:
        return False
    grant = await ss.grant_for(site.id, principal.user_id, db=db)
    return ss.access_level(site, principal, grant) is not None


async def _joins(run: Run, source: dd.Source, principal: Any, *, db: Any = None) -> Dict[str, Any]:
    from hermes_cli import data_engines as de
    from hermes_cli import dictionary_joins as dj

    adapter = await de.adapter_for(source, principal, agent=False, db=db)
    tables: Optional[List[str]] = None
    if run.schemas:
        wanted = set(run.schemas)
        tables = [t["name"] for t in await adapter.list_tables() if t.get("schema") in wanted]
        if not tables:
            return {"confirmed": 0, "likely": 0, "left_out": [], "left_out_count": 0, "draft_version": None}

    def progress(done: int, total: int) -> None:
        run.progress = {"done": done, "total": total}

    found = await dj.suggest_joins(
        source,
        adapter,
        verify=await _row_access(source, principal, db=db),
        tables=tables,
        db=db,
        on_progress=progress,
    )
    suggested = found["suggested"]
    proposed = await dj.propose_suggested(source, suggested, by=principal.user_id, note=REVIEW_NOTE, db=db)
    rejected = found["rejected"]
    return {
        "confirmed": sum(1 for s in suggested if s.get("confidence") == "high"),
        "likely": sum(1 for s in suggested if s.get("confidence") != "high"),
        "left_out": [_left_out(s) for s in rejected[:_LEFT_OUT_SHOWN]],
        "left_out_count": len(rejected),
        "draft_version": proposed and proposed["version"],
    }


def _left_out(s: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "from": f"{s.get('from_table')}.{s.get('from_col')}",
        "to": f"{s.get('to_table')}.{s.get('to_col')}",
        "containment": s.get("containment"),
    }


async def _mine(run: Run, source: dd.Source, principal: Any, *, db: Any = None) -> Dict[str, Any]:
    from hermes_cli import dictionary_mining as dm

    found = await dm.mine_queries(source, by=principal.user_id, db=db)
    mined = (found.get("mined") or {}).values()
    proposed = found.get("proposed")
    return {
        "queries": found.get("queries", 0),
        "metrics": sum(len(m.get("metrics") or []) for m in mined),
        "examples": sum(len(m.get("examples") or []) for m in mined),
        "draft_version": proposed and proposed.get("version"),
    }


async def _eval(run: Run, source: dd.Source, principal: Any, *, db: Any = None) -> Dict[str, Any]:
    from hermes_cli import dictionary_eval as dev

    found = await dev.run_eval(source, principal=principal, db=db)
    return {
        "questions": found["questions"],
        "with": found["with"]["accuracy"],
        "without": found["without"]["accuracy"],
        "lift": found["lift"],
        "broken": sum(1 for i in found["items"] if i.get("expected_error")),
        "items": [
            {
                "id": i["id"],
                "question": i["question"],
                "with": bool(i["with"]["passed"]),
                "without": bool(i["without"]["passed"]),
                "broken": bool(i.get("expected_error")),
            }
            for i in found["items"]
        ],
    }


def _reset_for_tests(runs: Sequence[str] = ()) -> None:
    for sid in list(runs or _runs):
        _runs.pop(sid, None)
        task = _tasks.pop(sid, None)
        if task is not None and not task.done():
            task.cancel()


__all__ = ["NOT_ALLOWED", "TOOLS", "Run", "availability", "can_improve", "current", "is_running", "start", "stop"]
