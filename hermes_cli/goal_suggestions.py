"""``goal_suggestions`` — the Goal Atlas suggestion engine (Tier-2 edges).

Observed edges (:mod:`hermes_cli.goal_correlations`) are facts; this module
produces the *candidates* a human activates or declines on the Atlas page
(plans/2026-12-01-goal-atlas-correlation-ui.md, v7). Each suggestion is one
``goal_suggestions`` row keyed ``(goal_id, sid)`` with a per-goal ``S#``
sequence; graph-shaped suggestions (link_project / bind_playbook /
adopt_input / assign_agent) also land a ``edge_source='suggested'`` row in
``goal_correlations`` so the graph can draw them dashed. ``observed`` rows
are never touched.

Generators (all read-only collectors + pure ranking):

* **Coverage gaps** (deterministic, every pass): an active sub-goal with no
  linked projects → ``link_project``; a goal with fewer than two measurable
  metrics → ``new_metric``; a goal with ≥3 unparented bound tasks and no
  children → ``new_sub_goal``; a data ref on a project whose terms overlap
  the goal's bound work → ``adopt_input``.
* **Outcome attribution** (marked goals only): an unlinked project with an
  active playbook and a high user score → ``bind_playbook``.
* **Embedding matching** (marked goals, skipped when
  :func:`data_dictionary_search.get_embedder` returns None): unlinked
  projects ranked against sub-goal titles+metric names pick
  ``attach_goal_id``; unlinked bound-task titles greedily clustered at
  cosine ≥0.8 → ``new_sub_goal``; profile capability descriptions matched
  to unassigned bound work → ``assign_agent``.
* **Unlinked projects** (project-centric, every pass): an active project
  with recent runs but no ``project_links(kind='goal')`` row ranks the
  visible goals by term overlap + (when configured) embedding cosine →
  ``link_project`` at the best goal, or a ``new_sub_goal`` landing spot
  under the best-fit (else entity/root) goal.

``declined`` rows are tombstones — a candidate whose
``(goal_id, type, attach_goal_id, attach_ref-or-title)`` was declined is
never re-created; still-``suggested`` rows are updated in place when the
evidence changes. Every *new* row raises a ``goal_atlas`` needs-you entry
(dedupe-keyed, so re-runs collapse rather than stack).

Cadence: :func:`run_suggestion_pass` runs from the weekly
``run_review_pass`` — marked goals (``correlation_marks``) get the full
generator set, every active goal gets the cheap coverage arms. Marks are
*peeked*, never drained here: draining stays with the correlations writer
whose refresh the marks exist for.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import (
    Any,
    Awaitable,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
)

from hermes_cli.access import Principal, apply_scope_rls
from hermes_cli.goal_correlations import GOAL_CORRELATIONS_TABLE

logger = logging.getLogger(__name__)

GOAL_SUGGESTIONS_TABLE = "goal_suggestions"

SUGGESTION_TYPES = (
    "new_sub_goal",
    "new_metric",
    "link_project",
    "bind_playbook",
    "adopt_input",
    "assign_agent",
)
SUGGESTION_STATUSES = ("suggested", "active", "declined")

#: suggestion type → ``goal_correlations.kind``. The two structural types
#: (new_sub_goal / new_metric) describe no graph element and write no row.
SUGGESTION_EDGE_KINDS = {
    "link_project": "project",
    "bind_playbook": "playbook",
    "adopt_input": "data",
    "assign_agent": "agent",
}

#: needs-you ``source`` for suggestion entries + notification dedupe prefix.
NEEDS_YOU_SOURCE = "goal_atlas"

#: cosine floors for the embedding arms.
MATCH_COSINE = 0.5
CLUSTER_COSINE = 0.8

#: deterministic-arm thresholds.
NEW_METRIC_MIN_MEASURABLE = 2
ORPHAN_TASK_MIN = 3
PLAYBOOK_MIN_RUNS = 2
PLAYBOOK_MIN_SCORE = 4.0
_MAX_LINK_CANDIDATES = 3
# Hard ceiling on pending rows per (goal, suggestion type) — enforced at
# write time so a prolific arm (one adopt_input per data_ref was 353 rows in
# a single pass) can never flood the decision list. Updates to existing
# pending rows don't consume slots; only new inserts do.
_MAX_PENDING_PER_TYPE = 20

#: the unlinked-project arm: a project counts as active when a run
#: started or ended inside this window — anything older is dormant, not
#: "unlinked". Matches the review pass's monthly-ish sweep scale.
UNLINKED_PROJECT_WINDOW_DAYS = 30

#: shared terms that count as a full-strength token match before the
#: overlap half of the unlinked-project score saturates at 1.0 (one
#: shared term scores 1/3 — a candidate below the link floor; two score
#: 2/3 — a link).
UNLINKED_LINK_OVERLAP_SCALE = 3

#: combined score (embedding cosine or shared/UNLINKED_LINK_OVERLAP_SCALE,
#: whichever is stronger) at which the unlinked-project arm proposes a
#: ``link_project`` rather than a landing ``new_sub_goal`` — the same
#: floor the per-goal embedding link arm uses.
UNLINKED_LINK_SCORE = MATCH_COSINE

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {GOAL_SUGGESTIONS_TABLE} (
    goal_id      UUID NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    sid          TEXT NOT NULL,
    type         TEXT NOT NULL
        CHECK (type IN ({", ".join(f"'{t}'" for t in SUGGESTION_TYPES)})),
    status       TEXT NOT NULL DEFAULT 'suggested'
        CHECK (status IN ('suggested', 'active', 'declined')),
    attach_goal_id UUID NULL REFERENCES goals(id) ON DELETE SET NULL,
    attach_ref   TEXT,
    payload_json   JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    evidence_json  JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    confidence   REAL NOT NULL DEFAULT 0,
    owner_user_id TEXT NOT NULL,
    visibility   TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at  TIMESTAMPTZ,
    resolved_by  TEXT,
    PRIMARY KEY (goal_id, sid)
);
CREATE INDEX IF NOT EXISTS {GOAL_SUGGESTIONS_TABLE}_status_idx
    ON {GOAL_SUGGESTIONS_TABLE} (goal_id, status);
"""

_SID_RE = re.compile(r"^S(\d+)$")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP = frozenset({
    "the", "and", "for", "with", "from", "this", "that", "into", "our",
    "your", "their", "are", "all", "any", "per", "via", "each",
})


def _tokens(text: str) -> Set[str]:
    return {
        tok
        for tok in _TOKEN_RE.findall((text or "").lower())
        if len(tok) > 2 and tok not in _STOP
    }


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


def _cluster(
    vectors: List[List[float]], threshold: float = CLUSTER_COSINE
) -> List[List[int]]:
    """Greedy cosine clusters: each vector joins the cluster whose first
    member it is most similar to, at ``threshold`` or better."""
    clusters: List[List[int]] = []
    for i, vec in enumerate(vectors):
        best_cluster, best_sim = -1, threshold
        for c_idx, members in enumerate(clusters):
            sim = _cosine(vec, vectors[members[0]])
            if sim >= best_sim:
                best_cluster, best_sim = c_idx, sim
        if best_cluster >= 0:
            clusters[best_cluster].append(i)
        else:
            clusters.append([i])
    return clusters


# ---------------------------------------------------------------------------
# Suggestion model + facts
# ---------------------------------------------------------------------------


@dataclass
class Suggestion:
    """One candidate a generator wants written (dedupe key = type + attach)."""

    type: str
    title: str
    description: str = ""
    target: Any = None
    attach_goal_id: Optional[str] = None
    attach_ref: Optional[str] = None
    evidence: Dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.5
    #: extra ``payload_json`` keys (e.g. ``project_slug`` on a landing
    #: ``new_sub_goal``) — the core keys always win on collision.
    payload_extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def dedupe_key(self) -> Tuple[str, Optional[str], str]:
        return (
            self.type,
            self.attach_goal_id,
            self.attach_ref or self.title,
        )

    @property
    def payload(self) -> Dict[str, Any]:
        return {
            **self.payload_extra,
            "title": self.title,
            "description": self.description,
            "target": self.target,
        }


@dataclass
class GoalFacts:
    """Everything the generators read — assembled across both stores.

    ``children`` rows carry ``id``, ``title``, ``metric_names``,
    ``task_ids``, ``task_titles`` and ``linked_projects`` (slugs observed or
    linked for that child). ``projects`` are candidate (not-yet-linked)
    projects with ``slug``, ``name``, ``description``, ``task_ids``,
    ``output_titles``, ``runs``, ``score_user_avg``, ``playbook_rev``,
    ``data_refs`` and ``linked_goal_ids``. ``orphan_tasks`` are goal-bound
    tasks with no parent: ``{id, title, assignee}``.
    """

    goal_id: str
    goal_title: str = ""
    metrics: List[Dict[str, Any]] = field(default_factory=list)
    children: List[Dict[str, Any]] = field(default_factory=list)
    orphan_tasks: List[Dict[str, Any]] = field(default_factory=list)
    bound_task_ids: Set[str] = field(default_factory=set)
    agent_stats: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    linked_projects: Set[str] = field(default_factory=set)
    projects: List[Dict[str, Any]] = field(default_factory=list)
    profiles: List[Dict[str, Any]] = field(default_factory=list)


def _goal_tokens(*parts: Any) -> Set[str]:
    tokens: Set[str] = set()
    for part in parts:
        if isinstance(part, str):
            tokens |= _tokens(part)
        elif part:
            for item in part:
                tokens |= _tokens(str(item))
    return tokens


# ---------------------------------------------------------------------------
# Generators (pure over GoalFacts; embed_fn optional)
# ---------------------------------------------------------------------------

EmbedFn = Callable[[List[str]], Awaitable[Optional[List[List[float]]]]]


async def generate_suggestions(
    facts: GoalFacts,
    *,
    embed_fn: Optional[EmbedFn] = None,
    full: bool = True,
) -> List[Suggestion]:
    """Rank candidates for one goal.

    ``full=False`` runs only the cheap deterministic coverage arms (the
    weekly pass's light sweep); embedding and outcome-attribution arms are
    reserved for goals whose correlations just moved.
    """
    out: List[Suggestion] = []

    # -- coverage: measurable metrics ------------------------------------- #
    measurable = sum(1 for m in facts.metrics if m.get("target") is not None)
    if measurable < NEW_METRIC_MIN_MEASURABLE:
        out.append(
            Suggestion(
                type="new_metric",
                title=f"Give {facts.goal_title or 'this goal'} a measurable target",
                description=(
                    f"{measurable} of {len(facts.metrics)} metrics carry a "
                    "target — a goal needs at least two measured numbers for "
                    "the score to mean anything."
                ),
                evidence={
                    "measurable": measurable,
                    "metrics": [m["name"] for m in facts.metrics],
                },
                confidence=0.6,
            )
        )

    # -- coverage: orphan tasks → sub-goal -------------------------------- #
    if not facts.children and len(facts.orphan_tasks) >= ORPHAN_TASK_MIN:
        titles = [t["title"] for t in facts.orphan_tasks][:5]
        out.append(
            Suggestion(
                type="new_sub_goal",
                title=(
                    f"Group {len(facts.orphan_tasks)} unlinked tasks "
                    "under a sub-goal"
                ),
                description="; ".join(titles),
                evidence={
                    "task_ids": [t["id"] for t in facts.orphan_tasks],
                    "task_titles": titles,
                },
                confidence=0.55,
            )
        )

    # -- coverage: uncovered nodes → link_project -------------------------- #
    nodes = list(facts.children) + [
        {
            "id": facts.goal_id,
            "title": facts.goal_title,
            "metric_names": [m["name"] for m in facts.metrics],
            "task_titles": [t["title"] for t in facts.orphan_tasks],
            "linked_projects": facts.linked_projects,
        }
    ]
    for node in nodes:
        if node["linked_projects"]:
            continue
        query = _goal_tokens(
            node["title"], node["metric_names"], node["task_titles"]
        )
        candidates: List[Tuple[int, Dict[str, Any], List[str]]] = []
        for project in facts.projects:
            if node["id"] in project["linked_goal_ids"]:
                continue
            shared = query & _goal_tokens(
                project["name"],
                project.get("description"),
                project["output_titles"],
            )
            if shared:
                candidates.append((len(shared), project, sorted(shared)))
        candidates.sort(key=lambda item: -item[0])
        for overlap, project, shared in candidates[:_MAX_LINK_CANDIDATES]:
            out.append(
                Suggestion(
                    type="link_project",
                    attach_goal_id=node["id"],
                    attach_ref=project["slug"],
                    title=f"Link {project['name']} to “{node['title']}”",
                    description=(
                        f"“{node['title']}” has no linked projects; "
                        f"{project['name']} overlaps on "
                        f"{', '.join(shared[:5])}."
                    ),
                    evidence={
                        "project_slug": project["slug"],
                        "shared_terms": shared,
                        "via": "term_overlap",
                    },
                    confidence=min(0.8, 0.4 + 0.08 * overlap),
                )
            )

    # -- coverage: adopt data inputs -------------------------------------- #
    goal_terms = _goal_tokens(
        facts.goal_title,
        [m["name"] for m in facts.metrics],
        [t["title"] for t in facts.orphan_tasks],
    )
    for project in facts.projects:
        if not project["data_refs"]:
            continue
        shared = goal_terms & _goal_tokens(
            project["name"], project.get("description")
        )
        if not shared:
            continue
        for ref in project["data_refs"]:
            out.append(
                Suggestion(
                    type="adopt_input",
                    attach_goal_id=facts.goal_id,
                    attach_ref=ref,
                    title=f"Adopt {ref} as an input for “{facts.goal_title}”",
                    description=(
                        f"{project['name']} already reads it and overlaps "
                        f"this goal on {', '.join(sorted(shared)[:5])}."
                    ),
                    evidence={
                        "project_slug": project["slug"],
                        "shared_terms": sorted(shared),
                        "via": "term_overlap",
                    },
                    confidence=min(0.7, 0.35 + 0.08 * len(shared)),
                )
            )

    if not full:
        return out

    # -- outcome attribution: bind a proven playbook ----------------------- #
    for project in facts.projects:
        if facts.goal_id in project["linked_goal_ids"]:
            continue
        if not project["playbook_rev"]:
            continue
        avg = project.get("score_user_avg")
        if (
            avg is None
            or avg < PLAYBOOK_MIN_SCORE
            or project["runs"] < PLAYBOOK_MIN_RUNS
        ):
            continue
        out.append(
            Suggestion(
                type="bind_playbook",
                attach_goal_id=facts.goal_id,
                attach_ref=f"{project['slug']}#rev{project['playbook_rev']}",
                title=(
                    f"Bind {project['name']} playbook "
                    f"rev{project['playbook_rev']} to “{facts.goal_title}”"
                ),
                description=(
                    f"{project['runs']} runs at user score {avg}/5 — "
                    "a proven method the goal doesn't draw on yet."
                ),
                evidence={
                    "project_slug": project["slug"],
                    "rev": project["playbook_rev"],
                    "runs": project["runs"],
                    "score_user_avg": avg,
                },
                confidence=min(0.9, 0.55 + 0.1 * (avg - PLAYBOOK_MIN_SCORE)),
            )
        )

    # -- assign_agent fallback: reuse a proven agent on this goal ---------- #
    unassigned = [t for t in facts.orphan_tasks if not t.get("assignee")]
    if unassigned and embed_fn is None and facts.agent_stats:
        best = max(
            facts.agent_stats.items(),
            key=lambda kv: (
                kv[1].get("done") or kv[1].get("completed") or 0,
                kv[1].get("runs") or 0,
            ),
        )
        out.append(
            Suggestion(
                type="assign_agent",
                attach_goal_id=facts.goal_id,
                attach_ref=best[0],
                title=f"Assign {best[0]} to the goal's unowned work",
                description=(
                    f"{len(unassigned)} bound tasks have no assignee; "
                    f"{best[0]} already works this goal."
                ),
                evidence={
                    "task_ids": [t["id"] for t in unassigned],
                    "agent_stats": best[1],
                    "via": "agent_edges",
                },
                confidence=0.5,
            )
        )

    # -- embedding arms ---------------------------------------------------- #
    if embed_fn is not None:
        out.extend(await _embedding_suggestions(facts, unassigned, embed_fn))

    return out


async def _embedding_suggestions(
    facts: GoalFacts,
    unassigned: List[Dict[str, Any]],
    embed_fn: EmbedFn,
) -> List[Suggestion]:
    out: List[Suggestion] = []

    # LINK PROJECT — rank uncovered projects against sub-goal texts.
    if facts.children:
        node_ids = {c["id"] for c in facts.children}
        child_texts = [
            f"{c['title']} {' '.join(c['metric_names'])}"
            for c in facts.children
        ]
        candidates = [
            p for p in facts.projects if not (p["linked_goal_ids"] & node_ids)
        ]
        if candidates:
            texts = child_texts + [
                f"{p['name']} {p.get('description') or ''}"
                for p in candidates
            ]
            vecs = await embed_fn(texts)
            if vecs:
                child_vecs = vecs[: len(child_texts)]
                for i, project in enumerate(candidates):
                    pvec = vecs[len(child_texts) + i]
                    best_idx, best_sim = -1, MATCH_COSINE
                    for c_idx, cvec in enumerate(child_vecs):
                        sim = _cosine(pvec, cvec)
                        if sim >= best_sim:
                            best_idx, best_sim = c_idx, sim
                    if best_idx >= 0:
                        child = facts.children[best_idx]
                        out.append(
                            Suggestion(
                                type="link_project",
                                attach_goal_id=child["id"],
                                attach_ref=project["slug"],
                                title=(
                                    f"Link {project['name']} to "
                                    f"“{child['title']}”"
                                ),
                                description=(
                                    f"Semantic match (cosine {best_sim:.2f}) "
                                    f"to “{child['title']}”."
                                ),
                                evidence={
                                    "project_slug": project["slug"],
                                    "cosine": round(best_sim, 4),
                                    "via": "embedding",
                                },
                                confidence=best_sim,
                            )
                        )

    # NEW SUB-GOAL — cluster unlinked bound tasks; a coherent cluster no
    # existing child covers is a candidate.
    if facts.orphan_tasks:
        texts = [t["title"] for t in facts.orphan_tasks] + [
            c["title"] for c in facts.children
        ]
        vecs = await embed_fn(texts)
        if vecs:
            task_vecs = vecs[: len(facts.orphan_tasks)]
            child_vecs = vecs[len(facts.orphan_tasks) :]
            for members in _cluster(task_vecs):
                if len(members) < 2:
                    continue
                rep = task_vecs[members[0]]
                if any(
                    _cosine(rep, cvec) >= CLUSTER_COSINE for cvec in child_vecs
                ):
                    continue
                titles = [facts.orphan_tasks[i]["title"] for i in members]
                out.append(
                    Suggestion(
                        type="new_sub_goal",
                        title=f"Sub-goal: {titles[0]}",
                        description="; ".join(titles[:5]),
                        evidence={
                            "task_ids": [
                                facts.orphan_tasks[i]["id"] for i in members
                            ],
                            "task_titles": titles,
                            "via": "embedding",
                        },
                        confidence=0.6,
                    )
                )

    # ASSIGN AGENT — profile capability text vs the unassigned bound work.
    if unassigned and facts.profiles:
        profile_texts = [
            f"{p['name']} {p.get('description') or ''}".strip()
            for p in facts.profiles
        ]
        work = "; ".join(t["title"] for t in unassigned[:10])
        vecs = await embed_fn(profile_texts + [work])
        if vecs:
            best_idx, best_sim = -1, MATCH_COSINE
            for i, pvec in enumerate(vecs[:-1]):
                sim = _cosine(pvec, vecs[-1])
                if sim >= best_sim:
                    best_idx, best_sim = i, sim
            if best_idx >= 0:
                profile = facts.profiles[best_idx]
                out.append(
                    Suggestion(
                        type="assign_agent",
                        attach_goal_id=facts.goal_id,
                        attach_ref=profile["name"],
                        title=(
                            f"Assign {profile['name']} to the goal's "
                            "unowned work"
                        ),
                        description=(
                            f"{len(unassigned)} bound tasks have no "
                            f"assignee; {profile['name']} is the closest "
                            f"capability match (cosine {best_sim:.2f})."
                        ),
                        evidence={
                            "task_ids": [t["id"] for t in unassigned],
                            "cosine": round(best_sim, 4),
                            "via": "embedding",
                        },
                        confidence=best_sim,
                    )
                )
    return out


def make_embed_fn() -> Optional[EmbedFn]:
    """The ``memory.embedding`` embedder as an async fn, or None when off."""
    from hermes_cli.data_dictionary_search import get_embedder

    embedder = get_embedder()
    if embedder is None:
        return None

    async def embed(texts: List[str]) -> Optional[List[List[float]]]:
        try:
            return await asyncio.to_thread(embedder.embed_batch, texts)
        except Exception:  # noqa: BLE001 - embedding arms degrade off
            logger.warning("suggestions: embed call failed", exc_info=True)
            return None

    return embed


# ---------------------------------------------------------------------------
# SQLite candidate collector (read-only)
# ---------------------------------------------------------------------------


def _project_candidates(
    pconn: sqlite3.Connection, scope_goal_ids: Set[str]
) -> List[Dict[str, Any]]:
    """Candidate projects with their stats; ``linked_goal_ids`` marks which
    goals in scope already own a ``project_links(kind='goal')`` row."""
    linked: Dict[str, Set[str]] = {}
    for row in pconn.execute(
        "SELECT project_id, ref FROM project_links WHERE kind = 'goal'"
    ):
        linked.setdefault(row["project_id"], set()).add(row["ref"])

    candidates: List[Dict[str, Any]] = []
    for p in pconn.execute(
        "SELECT id, slug, name, description FROM projects WHERE archived = 0"
    ):
        pid = p["id"]
        task_ids = {
            row["task_id"]
            for row in pconn.execute(
                "SELECT DISTINCT prc.task_id FROM project_run_cards prc "
                "JOIN project_runs pr ON pr.id = prc.run_id "
                "WHERE pr.project_id = ?",
                (pid,),
            )
        }
        runs = pconn.execute(
            "SELECT status, score_user FROM project_runs WHERE project_id = ?",
            (pid,),
        ).fetchall()
        scored = [r["score_user"] for r in runs if r["score_user"]]
        playbook = pconn.execute(
            "SELECT rev FROM project_playbook "
            "WHERE project_id = ? AND active = 1 ORDER BY rev DESC LIMIT 1",
            (pid,),
        ).fetchone()
        data_refs = [
            r["ref"]
            for r in pconn.execute(
                "SELECT ref FROM project_links WHERE project_id = ? "
                "AND kind IN ('file', 'sample', 'reference')",
                (pid,),
            )
        ]
        data_refs += [
            r["link_ref"]
            for r in pconn.execute(
                "SELECT DISTINCT pod.link_ref FROM project_output_deliveries "
                "pod JOIN project_outputs po ON po.id = pod.output_id "
                "WHERE po.project_id = ? AND pod.link_kind IN "
                "('file', 'attachment') AND pod.link_ref IS NOT NULL",
                (pid,),
            )
        ]
        output_titles = [
            r["title"]
            for r in pconn.execute(
                "SELECT title FROM project_outputs WHERE project_id = ?",
                (pid,),
            )
        ]
        candidates.append(
            {
                "slug": p["slug"],
                "name": p["name"],
                "description": p["description"] or "",
                "task_ids": task_ids,
                "output_titles": output_titles,
                "runs": len(runs),
                "done": sum(1 for r in runs if r["status"] == "done"),
                "score_user_avg": (
                    round(sum(scored) / len(scored), 2) if scored else None
                ),
                "playbook_rev": playbook["rev"] if playbook else None,
                "data_refs": data_refs,
                "linked_goal_ids": linked.get(pid, set()) & scope_goal_ids,
            }
        )
    return candidates


def _profiles() -> List[Dict[str, Any]]:
    try:
        from hermes_cli.profiles import list_profiles

        return [
            {"name": p.name, "description": p.description}
            for p in list_profiles()
        ]
    except Exception:  # noqa: BLE001 - agent arm just has no candidates
        logger.debug("suggestions: profile scan failed", exc_info=True)
        return []


# ---------------------------------------------------------------------------
# Unlinked-project arm (project-centric scan)
# ---------------------------------------------------------------------------


def _unlinked_projects(
    pconn: sqlite3.Connection,
    *,
    days: int = UNLINKED_PROJECT_WINDOW_DAYS,
) -> List[Dict[str, Any]]:
    """Active projects doing work but claimed by no goal.

    "Active" is a ``project_runs`` row started or ended inside the
    window; ``project_run_cards`` activity rides on its run's clock —
    cards carry no timestamp of their own. Any ``project_links`` row of
    ``kind='goal'`` (hand-linked or activated) takes the project out of
    this arm entirely.
    """
    cutoff = int(time.time()) - days * 86400
    rows = pconn.execute(
        """
        SELECT p.id, p.slug, p.name, p.description,
               MAX(COALESCE(pr.ended_at, pr.started_at)) AS last_activity
        FROM projects p
        JOIN project_runs pr ON pr.project_id = p.id
        WHERE p.archived = 0
          AND (pr.started_at >= ? OR pr.ended_at >= ?)
          AND NOT EXISTS (
              SELECT 1 FROM project_links pl
              WHERE pl.project_id = p.id AND pl.kind = 'goal'
          )
        GROUP BY p.id
        ORDER BY last_activity DESC
        """,
        (cutoff, cutoff),
    ).fetchall()
    return [
        {
            "slug": str(r["slug"]),
            "name": str(r["name"]),
            "description": str(r["description"] or ""),
            "last_activity": r["last_activity"],
        }
        for r in rows
    ]


def _root_goal(goals: Iterable[Any]) -> Optional[Any]:
    """The goal an orphaned landing spot hangs under: the locally
    authored entity goal, else the first parentless goal in pass order.
    Published copies are skipped — a suggestion belongs on the authored
    root, not a read-only mirror."""
    pool = [
        g for g in goals if not getattr(g, "published_from_profile", None)
    ] or list(goals)
    for goal in pool:
        if str(getattr(goal, "tier", "")) == "entity":
            return goal
    for goal in pool:
        if not getattr(goal, "parent_goal_id", None):
            return goal
    return None


def _landing_suggestion(
    project: Mapping[str, Any],
    parent: Any,
    *,
    evidence: Dict[str, Any],
) -> Suggestion:
    """The ``new_sub_goal`` fallback: a landing spot for the project."""
    name = str(project["name"])
    slug = str(project["slug"])
    parent_title = str(getattr(parent, "title", "") or "the goal tree")
    return Suggestion(
        type="new_sub_goal",
        attach_goal_id=str(parent.id),
        attach_ref=slug,
        title=f"Sub-goal: {name}",
        description=(
            f"{name} is doing work but no goal claims it — a sub-goal "
            f"under “{parent_title}” becomes its landing spot so the "
            "project can be linked."
        ),
        payload_extra={
            "project_slug": slug,
            "note": (
                "activating creates this project's landing spot — "
                "link the project to it"
            ),
        },
        evidence={"project_slug": slug, "via": "unlinked_scan", **evidence},
        confidence=0.45,
    )


def _decide_unlinked_project(
    project: Mapping[str, Any],
    contexts: Sequence[Mapping[str, Any]],
    *,
    cosines: Optional[Sequence[float]] = None,
) -> Optional[Tuple[Any, Suggestion]]:
    """Rank the visible goals for one unlinked project and decide.

    ``contexts`` carries ``{"goal", "tokens"}`` per visible goal in pass
    order; ``cosines`` (same order, when an embedder ran) is the
    project↔goal similarity. Returns ``(owning_goal, suggestion)`` — the
    row hangs off the goal it attaches to — or ``None`` when no goal can
    own a suggestion at all.
    """
    ptokens = _goal_tokens(project["name"], project.get("description"))
    ranked: List[Tuple[float, int, float, Set[str], Any]] = []
    for i, ctx in enumerate(contexts):
        shared = ptokens & ctx["tokens"]
        cosine = cosines[i] if cosines else 0.0
        # A goal is a candidate on either signal: a shared term, or a
        # semantic match at the floor the other arms use.
        if not shared and cosine < MATCH_COSINE:
            continue
        score = max(
            cosine,
            min(1.0, len(shared) / UNLINKED_LINK_OVERLAP_SCALE),
        )
        ranked.append((score, len(shared), cosine, shared, ctx["goal"]))
    if not ranked:
        root = _root_goal(ctx["goal"] for ctx in contexts)
        if root is None:
            return None
        return root, _landing_suggestion(
            project, root, evidence={"reason": "no_goal_match"}
        )
    ranked.sort(key=lambda r: (-r[0], -r[1], str(r[4].id)))
    score, overlap, cosine, shared, goal = ranked[0]
    slug = str(project["slug"])
    name = str(project["name"])
    if score >= UNLINKED_LINK_SCORE:
        goal_title = str(getattr(goal, "title", "") or goal.id)
        reasons = []
        if shared:
            reasons.append("shares " + ", ".join(sorted(shared)[:5]))
        if cosine >= MATCH_COSINE:
            reasons.append(f"semantic match (cosine {cosine:.2f})")
        return goal, Suggestion(
            type="link_project",
            attach_goal_id=str(goal.id),
            attach_ref=slug,
            title=f"Link {name} to “{goal_title}”",
            description=(
                f"{name} is doing work but is linked to no goal; it "
                f"{' and '.join(reasons)} with “{goal_title}”."
            ),
            evidence={
                "project_slug": slug,
                "shared_terms": sorted(shared),
                "cosine": round(cosine, 4),
                "score": round(score, 4),
                "via": "unlinked_scan",
            },
            confidence=min(0.9, 0.5 + 0.4 * score),
        )
    # Below the link floor but a nonzero candidate exists: land the
    # project as a sub-goal under the best fit anyway.
    return goal, _landing_suggestion(
        project,
        goal,
        evidence={
            "shared_terms": sorted(shared),
            "cosine": round(cosine, 4),
            "score": round(score, 4),
        },
    )


# ---------------------------------------------------------------------------
# Postgres store
# ---------------------------------------------------------------------------


class GoalSuggestionStore:
    """Writes suggestion rows + their ``suggested`` correlation edges.

    Rows copy ``owner_user_id``/``visibility`` from their goal so the shared
    C2 policy reads them exactly like ``goal_links``; a correlation edge
    attached to a sub-goal copies *that* goal's scope.
    """

    def __init__(self, store: "Any") -> None:
        self._store = store

    async def _connect(self) -> "Any":
        connection = await self._store.connect()
        await connection.execute(
            f'CREATE SCHEMA IF NOT EXISTS "{self._store.schema}"'
        )
        return connection

    async def initialize(self, *, connection: Optional["Any"] = None) -> None:
        from hermes_cli.goal_correlations import GoalCorrelationStore

        own = connection is None
        conn = connection or await self._connect()
        try:
            # Suggestions write ``suggested`` edges into goal_correlations —
            # its table must exist even where the rollup's own store was
            # never initialized.
            await GoalCorrelationStore(self._store).initialize(
                connection=conn
            )
            await conn.execute(_SCHEMA_SQL)
            await apply_scope_rls(conn, GOAL_SUGGESTIONS_TABLE)
        finally:
            if own:
                await conn.close()

    async def list_suggestions(
        self,
        principal: Principal,
        goal_id: str,
        *,
        connection: Optional["Any"] = None,
    ) -> List[Dict[str, Any]]:
        """Suggestions for a goal the principal may read (C2, like list_links)."""
        from hermes_cli.goal_registry import GoalRegistryStore

        goal = await GoalRegistryStore(self._store).get_goal(
            principal, goal_id, connection=connection
        )
        if goal is None:
            return []
        own = connection is None
        conn = connection or await self._connect()
        try:
            rows = await conn.fetch(
                f"""
                SELECT goal_id, sid, type, status, attach_goal_id, attach_ref,
                       payload_json, evidence_json, confidence,
                       created_at, resolved_at, resolved_by
                FROM {GOAL_SUGGESTIONS_TABLE}
                WHERE goal_id = $1
                ORDER BY created_at, sid
                """,
                goal_id,
            )
            out = []
            for row in rows:
                item = dict(row)
                item["goal_id"] = str(item["goal_id"])
                item["attach_goal_id"] = (
                    str(item["attach_goal_id"])
                    if item["attach_goal_id"] is not None
                    else None
                )
                for key in ("payload_json", "evidence_json"):
                    if isinstance(item[key], str):
                        item[key] = json.loads(item[key])
                out.append(item)
            return out
        finally:
            if own:
                await conn.close()

    async def _facts(
        self, conn: "Any", goal_row: "Any", *, pconn: Optional[sqlite3.Connection]
    ) -> GoalFacts:
        from hermes_cli import projects_db

        goal_id = str(goal_row.id)
        children_rows = await conn.fetch(
            "SELECT id, title FROM goals "
            "WHERE parent_goal_id = $1 AND status = 'active' "
            "ORDER BY created_at",
            goal_id,
        )
        child_ids = [str(r["id"]) for r in children_rows]
        all_ids = [goal_id, *child_ids]
        metric_rows = await conn.fetch(
            "SELECT goal_id, name, target FROM goal_metrics "
            "WHERE goal_id = ANY($1::uuid[])",
            all_ids,
        )
        try:
            task_rows = await conn.fetch(
                """
                SELECT tg.goal_id, t.id, t.title, t.parent_task_id,
                       t.assignee_user_id, t.status
                FROM task_goals tg JOIN tasks t ON t.id = tg.task_id
                WHERE tg.goal_id = ANY($1::uuid[])
                  AND t.status NOT IN ('completed', 'cancelled')
                """,
                all_ids,
            )
        except Exception:
            # task_goals/tasks are the GTS registry — absent on installs
            # that never initialized it.
            logger.debug("suggestions: GTS task join skipped", exc_info=True)
            task_rows = []
        try:
            corr_rows = await conn.fetch(
                "SELECT goal_id, kind, ref, outcome_stats_json "
                f"FROM {GOAL_CORRELATIONS_TABLE} "
                "WHERE goal_id = ANY($1::uuid[])",
                all_ids,
            )
        except Exception:
            logger.debug("suggestions: correlations read skipped", exc_info=True)
            corr_rows = []

        metrics_by_goal: Dict[str, List[str]] = {}
        for m in metric_rows:
            metrics_by_goal.setdefault(str(m["goal_id"]), []).append(
                str(m["name"])
            )
        tasks_by_goal: Dict[str, List[Dict[str, Any]]] = {}
        for t in task_rows:
            tasks_by_goal.setdefault(str(t["goal_id"]), []).append(
                {
                    "id": str(t["id"]),
                    "title": str(t["title"]),
                    "parent": (
                        str(t["parent_task_id"])
                        if t["parent_task_id"]
                        else None
                    ),
                    "assignee": t["assignee_user_id"],
                }
            )
        projects_by_goal: Dict[str, Set[str]] = {}
        agent_stats: Dict[str, Dict[str, Any]] = {}
        for c in corr_rows:
            gid = str(c["goal_id"])
            if c["kind"] == "project":
                projects_by_goal.setdefault(gid, set()).add(str(c["ref"]))
            elif c["kind"] == "agent":
                stats = c["outcome_stats_json"]
                if isinstance(stats, str):
                    stats = json.loads(stats)
                agent_stats[str(c["ref"])] = (
                    dict(stats) if isinstance(stats, Mapping) else {}
                )

        children = [
            {
                "id": str(r["id"]),
                "title": str(r["title"]),
                "metric_names": metrics_by_goal.get(str(r["id"]), []),
                "task_ids": {
                    t["id"] for t in tasks_by_goal.get(str(r["id"]), [])
                },
                "task_titles": [
                    t["title"] for t in tasks_by_goal.get(str(r["id"]), [])
                ],
                "linked_projects": projects_by_goal.get(str(r["id"]), set()),
            }
            for r in children_rows
        ]
        goal_tasks = tasks_by_goal.get(goal_id, [])
        orphan_tasks = [t for t in goal_tasks if not t["parent"]]

        own = pconn is None
        conn_sqlite = pconn or projects_db.connect()
        try:
            projects = _project_candidates(
                conn_sqlite, {goal_id, *child_ids}
            )
        finally:
            if own:
                conn_sqlite.close()

        return GoalFacts(
            goal_id=goal_id,
            goal_title=str(goal_row.title),
            metrics=[
                {"name": str(m["name"]), "target": m["target"]}
                for m in metric_rows
                if str(m["goal_id"]) == goal_id
            ],
            children=children,
            orphan_tasks=orphan_tasks,
            bound_task_ids={t["id"] for t in goal_tasks},
            agent_stats=agent_stats,
            linked_projects=projects_by_goal.get(goal_id, set()),
            projects=projects,
            profiles=_profiles(),
        )

    async def _write(
        self, conn: "Any", goal_row: "Any", suggestions: List[Suggestion]
    ) -> List[Tuple[str, Suggestion]]:
        """Upsert candidates; returns ``(sid, suggestion)`` for new rows."""
        goal_id = str(goal_row.id)
        rows = await conn.fetch(
            f"SELECT sid, type, status, attach_goal_id, attach_ref, "
            f"payload_json FROM {GOAL_SUGGESTIONS_TABLE} WHERE goal_id = $1",
            goal_id,
        )
        seen: Dict[Tuple[str, Optional[str], str], Tuple[str, str]] = {}
        next_n = 0
        for r in rows:
            match = _SID_RE.fullmatch(str(r["sid"]))
            if match:
                next_n = max(next_n, int(match.group(1)))
            payload = r["payload_json"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            key = (
                str(r["type"]),
                str(r["attach_goal_id"]) if r["attach_goal_id"] else None,
                str(r["attach_ref"] or (payload or {}).get("title") or ""),
            )
            seen[key] = (str(r["sid"]), str(r["status"]))

        pending_by_type: Dict[str, int] = {}
        for r in rows:
            if r["status"] == "suggested":
                k = str(r["type"])
                pending_by_type[k] = pending_by_type.get(k, 0) + 1

        created: List[Tuple[str, Suggestion]] = []
        capped = 0
        async with conn.transaction():
            # Best-first so limited slots go to the highest-confidence rows.
            for s in sorted(suggestions, key=lambda c: -c.confidence):
                existing = seen.get(s.dedupe_key)
                if existing is not None:
                    sid, status = existing
                    if status != "suggested":
                        # Tombstoned (declined) or already activated — a
                        # re-derived candidate never resurrects either.
                        continue
                    await conn.execute(
                        f"UPDATE {GOAL_SUGGESTIONS_TABLE} SET "
                        "payload_json = $3::jsonb, evidence_json = $4::jsonb, "
                        "confidence = $5, attach_goal_id = $6 "
                        "WHERE goal_id = $1 AND sid = $2",
                        goal_id,
                        sid,
                        json.dumps(s.payload),
                        json.dumps(s.evidence),
                        s.confidence,
                        s.attach_goal_id,
                    )
                    await self._write_edge(
                        conn, goal_row, sid, s
                    )
                    continue
                if pending_by_type.get(s.type, 0) >= _MAX_PENDING_PER_TYPE:
                    capped += 1
                    continue
                next_n += 1
                sid = f"S{next_n}"
                await conn.execute(
                    f"""
                    INSERT INTO {GOAL_SUGGESTIONS_TABLE}
                        (goal_id, sid, type, status, attach_goal_id,
                         attach_ref, payload_json, evidence_json, confidence,
                         owner_user_id, visibility)
                    VALUES ($1, $2, $3, 'suggested', $4, $5, $6, $7, $8, $9, $10)
                    """,
                    goal_id,
                    sid,
                    s.type,
                    s.attach_goal_id,
                    s.attach_ref,
                    json.dumps(s.payload),
                    json.dumps(s.evidence),
                    s.confidence,
                    goal_row.owner_user_id,
                    goal_row.visibility,
                )
                seen[s.dedupe_key] = (sid, "suggested")
                await self._write_edge(conn, goal_row, sid, s)
                pending_by_type[s.type] = pending_by_type.get(s.type, 0) + 1
                created.append((sid, s))
        if capped:
            logger.info(
                "goal suggestions: %s capped %d candidate(s) at %d pending/type",
                goal_id, capped, _MAX_PENDING_PER_TYPE,
            )
        return created

    async def _write_edge(
        self, conn: "Any", goal_row: "Any", sid: str, s: Suggestion
    ) -> None:
        """Mirror a graph-shaped suggestion as a ``suggested`` correlation."""
        kind = SUGGESTION_EDGE_KINDS.get(s.type)
        if kind is None or not s.attach_ref:
            return
        target = s.attach_goal_id or str(goal_row.id)
        owner, visibility = goal_row.owner_user_id, goal_row.visibility
        if target != str(goal_row.id):
            trow = await conn.fetchrow(
                "SELECT owner_user_id, visibility FROM goals WHERE id = $1",
                target,
            )
            if trow is None:
                return
            owner, visibility = trow["owner_user_id"], trow["visibility"]
        await conn.execute(
            f"""
            INSERT INTO {GOAL_CORRELATIONS_TABLE}
                (goal_id, kind, ref, edge_source, owner_user_id, visibility,
                 evidence_json)
            VALUES ($1, $2, $3, 'suggested', $4, $5, $6)
            ON CONFLICT (goal_id, kind, ref, edge_source)
            DO UPDATE SET
                evidence_json = EXCLUDED.evidence_json,
                last_seen_at = NOW()
            """,
            target,
            kind,
            s.attach_ref,
            owner,
            visibility,
            json.dumps(
                {
                    "sid": sid,
                    "type": s.type,
                    "confidence": s.confidence,
                    **s.evidence,
                }
            ),
        )

    async def generate_for_goal(
        self,
        goal_row: "Any",
        *,
        full: bool = True,
        embed_fn: Optional[EmbedFn] = None,
        notifications: Optional["Any"] = None,
        pconn: Optional[sqlite3.Connection] = None,
    ) -> int:
        """Collect facts → rank → write; notify needs-you for new rows."""
        conn = await self._connect()
        try:
            facts = await self._facts(conn, goal_row, pconn=pconn)
            candidates = await generate_suggestions(
                facts, embed_fn=embed_fn, full=full
            )
            created = await self._write(conn, goal_row, candidates)
            await self._raise_needs_you(
                conn, notifications, goal_row, created
            )
        finally:
            await conn.close()
        return len(created)

    async def _raise_needs_you(
        self,
        conn: "Any",
        notifications: Optional["Any"],
        goal_row: "Any",
        created: List[Tuple[str, Suggestion]],
    ) -> None:
        """One ``goal_atlas`` needs-you entry per newly written row."""
        if notifications is None:
            return
        for sid, s in created:
            await notifications.create(
                kind="proactive_ask",
                target_user_id=goal_row.owner_user_id,
                title=f"Goal idea: {s.title}",
                body=s.description,
                command="hermes goal atlas",
                reversible=True,
                dedupe_key=f"{NEEDS_YOU_SOURCE}:{goal_row.id}:{sid}",
                context={
                    "goal_id": str(goal_row.id),
                    "sid": sid,
                    "type": s.type,
                },
                connection=conn,
            )

    async def generate_unlinked_project_suggestions(
        self,
        goals: Sequence["Any"],
        *,
        embed_fn: Optional[EmbedFn] = None,
        notifications: Optional["Any"] = None,
        pconn: Optional[sqlite3.Connection] = None,
    ) -> int:
        """Project-centric arm: unlinked projects with recent activity.

        The inverse of the goal-centric generators — each unlinked-but-
        active project ranks the *visible* goals (``goals`` is the same
        principal-resolved set the per-goal pass runs over) and produces
        at most one row: ``link_project`` at the best goal when the match
        clears :data:`UNLINKED_LINK_SCORE`, else a ``new_sub_goal``
        landing spot under the best-fit (or root) goal. Rows hang off the
        goal they attach to, so dedupe, ``S#`` sequencing, needs-you
        entries and ``suggested`` correlation mirrors are exactly the
        per-goal path's.
        """
        from hermes_cli import projects_db

        goals = list(goals)
        if not goals:
            return 0
        own = pconn is None
        conn_sqlite = pconn or projects_db.connect()
        try:
            projects = _unlinked_projects(conn_sqlite)
        finally:
            if own:
                conn_sqlite.close()
        if not projects:
            return 0

        conn = await self._connect()
        try:
            goal_ids = [str(g.id) for g in goals]
            metric_rows = await conn.fetch(
                "SELECT goal_id, name FROM goal_metrics "
                "WHERE goal_id = ANY($1::uuid[])",
                goal_ids,
            )
            metrics_by_goal: Dict[str, List[str]] = {}
            for m in metric_rows:
                metrics_by_goal.setdefault(str(m["goal_id"]), []).append(
                    str(m["name"])
                )
            contexts: List[Dict[str, Any]] = []
            for goal in goals:
                names = metrics_by_goal.get(str(goal.id), [])
                text = (
                    f"{goal.title} "
                    f"{getattr(goal, 'description', '') or ''} "
                    f"{' '.join(names)}"
                )
                contexts.append(
                    {"goal": goal, "tokens": _tokens(text), "text": text}
                )

            cosine_map: Dict[str, List[float]] = {}
            if embed_fn is not None:
                texts = [
                    f"{p['name']} {p['description']}" for p in projects
                ] + [ctx["text"] for ctx in contexts]
                vecs = await embed_fn(texts)
                if vecs:
                    goal_vecs = vecs[len(projects) :]
                    for i, project in enumerate(projects):
                        cosine_map[project["slug"]] = [
                            _cosine(vecs[i], gvec) for gvec in goal_vecs
                        ]

            by_owner: Dict[str, Tuple[Any, List[Suggestion]]] = {}
            for project in projects:
                decided = _decide_unlinked_project(
                    project,
                    contexts,
                    cosines=cosine_map.get(project["slug"]),
                )
                if decided is None:
                    continue
                owner, suggestion = decided
                bucket = by_owner.setdefault(str(owner.id), (owner, []))
                bucket[1].append(suggestion)

            total = 0
            for owner, sugs in by_owner.values():
                created = await self._write(conn, owner, sugs)
                await self._raise_needs_you(
                    conn, notifications, owner, created
                )
                total += len(created)
            return total
        finally:
            await conn.close()


async def run_suggestion_pass(
    store: "Any",
    goals: Iterable["Any"],
    *,
    marked: Optional[Set[str]] = None,
    deliver: bool = True,
) -> int:
    """One suggestion pass over active goals; returns new rows written.

    Marked goals (``correlation_marks``, i.e. projects that closed a run)
    get the full generator set — outcome attribution + embeddings; every
    goal gets the cheap deterministic coverage arms. ``marked`` is *peeked*
    when not supplied: the drain belongs to the correlations writer.
    ``deliver=False`` still writes rows but skips the needs-you raise.
    After the per-goal passes the project-centric arm runs once over the
    same goal set: unlinked projects with recent activity → link or
    landing ``new_sub_goal`` suggestions.
    """
    goals = list(goals)
    if not goals:
        return 0
    suggestions = GoalSuggestionStore(store)
    await suggestions.initialize()
    if marked is None:
        from hermes_cli.goal_correlations import marked_goal_ids

        marked = marked_goal_ids(drain=False)
    embed_fn = make_embed_fn()
    notifications = None
    if deliver:
        from hermes_cli.human_comms import NotificationStore

        notifications = NotificationStore(store)
        await notifications.initialize()
    total = 0
    for goal in goals:
        total += await suggestions.generate_for_goal(
            goal,
            full=str(goal.id) in marked,
            embed_fn=embed_fn,
            notifications=notifications,
        )
    # Project-centric arm (same cadence, after the per-goal passes):
    # unlinked projects with recent activity get a link or a landing
    # sub-goal suggestion on the goal they best match.
    total += await suggestions.generate_unlinked_project_suggestions(
        goals, embed_fn=embed_fn, notifications=notifications
    )
    return total


__all__ = [
    "CLUSTER_COSINE",
    "GOAL_SUGGESTIONS_TABLE",
    "MATCH_COSINE",
    "NEEDS_YOU_SOURCE",
    "SUGGESTION_EDGE_KINDS",
    "SUGGESTION_STATUSES",
    "SUGGESTION_TYPES",
    "UNLINKED_LINK_OVERLAP_SCALE",
    "UNLINKED_LINK_SCORE",
    "UNLINKED_PROJECT_WINDOW_DAYS",
    "GoalFacts",
    "GoalSuggestionStore",
    "Suggestion",
    "generate_suggestions",
    "make_embed_fn",
    "run_suggestion_pass",
]
