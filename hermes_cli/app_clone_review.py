"""The parity report as agent-home's clone review payload (``CloneReviewData``)."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlparse

from hermes_cli.app_clone_links import (
    COVERED,
    DEAD,
    KEPT_BY_DEFAULT,
    MISSING,
    NO_TARGET,
    NO_VISIBLE_EFFECT,
    REPLACED,
    UNVERIFIED,
    awaits_rebuild,
    decision_for,
    override_action,
)
from hermes_cli.app_clone_store import AppCloneRecord, AppCloneStore, EvidenceStore, app_clones_db_path

logger = logging.getLogger(__name__)

_LINK_STATUS = {
    COVERED: "matched",
    REPLACED: "replaced",
    MISSING: "missing",
    DEAD: "dead",
    NO_VISIBLE_EFFECT: "no_effect",
    UNVERIFIED: "unverified",
    NO_TARGET: "no_target",
}

_COPY_TITLES = {
    "copied_bundle_code": "Copied JS/CSS code",
    "copied_image_asset": "Copied image",
    "copied_font_asset": "Copied font",
    "original_logo_file": "Original logo file found",
    "raw_evidence_leak": "Raw capture data in the app",
    "original_brand_reference": "Original brand name found",
    "original_logo_reference": "Original logo file name found",
}


def _link_payload(record: AppCloneRecord, report: Mapping[str, Any], item: Mapping[str, Any]) -> Dict[str, Any]:
    decision = decision_for(record, item)
    waiting = awaits_rebuild(decision, report)
    return {
        "label": item.get("label") or "",
        "screen": item.get("screen") or "/",
        "original_target": item.get("target") or "",
        "clone_target": item.get("clone_target"),
        "status": _LINK_STATUS.get(str(item.get("status")), "unverified"),
        "detail": item.get("detail") or None,
        "approval": item.get("approval"),
        "kept_by_default": decision is None and item.get("detail") == KEPT_BY_DEFAULT,
        "decision": {
            "action": override_action(decision),
            "replacement": decision.get("replacement"),
            "approved_by": str(decision["approved_by"]),
            "reason": str(decision["reason"]),
            "approved_at": decision.get("approved_at"),
        }
        if decision is not None
        else None,
        "rebuild": ("queued" if decision.get("rebuild_queued") else "waiting") if waiting else None,
    }


def clone_review_payload(record: AppCloneRecord, report: Mapping[str, Any], viewer: Any = None) -> Dict[str, Any]:
    from hermes_cli.needs_you import is_clone_approver

    routes, endpoints = report.get("routes") or {}, report.get("endpoints") or {}
    findings = (report.get("copy_check") or {}).get("findings") or []
    kinds = [str(f.get("kind")) for f in findings]
    links = [_link_payload(record, report, i) for i in (report.get("links") or {}).get("items") or []]
    source = record.source_urls[0] if record.source_urls else ""
    return {
        "clone_id": record.id,
        "source_site": urlparse(source).hostname or source,
        "passed": bool((report.get("summary") or {}).get("passed")),
        "generated_at": report.get("generated_at"),
        "screens": [],
        "routes_implemented": int(routes.get("covered_count") or 0),
        "routes_total": int(routes.get("original_count") or 0),
        "routes_note": f"Missing: {', '.join(routes['missing'])}" if routes.get("missing") else None,
        "endpoints_implemented": int(endpoints.get("covered_count") or 0),
        "endpoints_total": int(endpoints.get("original_count") or 0),
        "endpoints_note": f"Missing: {', '.join(endpoints['missing'])}" if endpoints.get("missing") else None,
        "copy_checked": report.get("copy_check") is not None,
        "copy_warnings": [
            {
                "title": _COPY_TITLES.get(str(f.get("kind")), str(f.get("kind") or "").replace("_", " ").capitalize()),
                "detail": str(f.get("detail") or ""),
                "file": f.get("file"),
            }
            for f in findings
        ],
        "copied_js_css_chunks": kinds.count("copied_bundle_code"),
        "copied_images_fonts": sum(k.startswith("copied_") and k.endswith("_asset") for k in kinds),
        "links": links,
        "can_change_links": is_clone_approver(viewer),
        "links_clicked": bool((report.get("links") or {}).get("click_tested")),
    }


def _may_view(record: AppCloneRecord, viewer: Any) -> bool:
    from hermes_cli.app_clone_api import _can_view, _principal_identity

    return viewer is not None and _can_view(record, *_principal_identity(viewer))


def clone_reviews_by_app(
    slugs: Optional[List[str]] = None,
    *,
    project: Optional[str] = None,
    viewer: Any = None,
    store: Optional[AppCloneStore] = None,
    evidence_store: Optional[EvidenceStore] = None,
) -> Dict[str, Dict[str, Any]]:
    """Latest review payload per target app slug, for clones that have a parity report.

    Seeing an app is not enough to see its clone review. With *slugs*, only clones
    of *project* (whose readers the caller has already checked) or clones *viewer*
    requested or administers are returned.
    """
    if store is None and not app_clones_db_path().exists():
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    try:
        ev_store = evidence_store or EvidenceStore()
        for record in (store or AppCloneStore()).list(project=project if slugs is None else None, limit=500):
            slug = record.target_app_slug
            if not slug or slug in out or (slugs is not None and slug not in slugs):
                continue
            if slugs is not None and not (
                (project and record.project == project) or _may_view(record, viewer)
            ):
                continue
            try:
                report = ev_store.read_artifact_json(record.id, "compare", f"{slug}-parity-report.json")
            except (FileNotFoundError, ValueError):
                continue
            out[slug] = clone_review_payload(record, report, viewer)
    except Exception:
        logger.warning("clone reviews unavailable", exc_info=True)
    return out


def clone_launch_block(slug: str) -> Optional[str]:
    """Why app *slug* cannot go live yet: a person changed a link and the clone does not do that yet."""
    if not app_clones_db_path().exists():
        return None
    ev_store = EvidenceStore()
    for record in AppCloneStore().list(limit=500):
        if record.target_app_slug != slug:
            continue
        try:
            report = ev_store.read_artifact_json(record.id, "compare", f"{slug}-parity-report.json")
        except FileNotFoundError:
            continue
        overrides = (record.metadata or {}).get("link_overrides") or []
        if any(awaits_rebuild(o, report) for o in overrides):
            return (
                "A link in this clone was changed. It can go live after the clone is rebuilt "
                "and the parity check has run again."
            )
        for item in (report.get("links") or {}).get("items") or []:
            decision = decision_for(record, item)
            if decision and decision.get("changed_at") and item.get("status") in (MISSING, DEAD, NO_VISIBLE_EFFECT):
                return (
                    f"The link {item.get('label') or item.get('target')!r} does not do what "
                    f"{decision['approved_by']} chose yet: {item.get('detail')}. Rebuild the clone and run "
                    "the parity check again."
                )
        return None
    return None
