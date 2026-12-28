"""The parity report as agent-home's clone review payload (``CloneReviewData``)."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlparse

from hermes_cli.app_clone_links import COVERED, DEAD, MISSING, NO_TARGET, NO_VISIBLE_EFFECT, REPLACED, UNVERIFIED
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


def clone_review_payload(record: AppCloneRecord, report: Mapping[str, Any]) -> Dict[str, Any]:
    routes, endpoints = report.get("routes") or {}, report.get("endpoints") or {}
    findings = (report.get("copy_check") or {}).get("findings") or []
    kinds = [str(f.get("kind")) for f in findings]
    links: List[Dict[str, Any]] = [
        {
            "label": i.get("label") or "",
            "screen": i.get("screen") or "/",
            "original_target": i.get("target") or "",
            "clone_target": i.get("clone_target"),
            "status": _LINK_STATUS.get(str(i.get("status")), "unverified"),
            "detail": i.get("detail") or None,
            "approval": i.get("approval"),
        }
        for i in (report.get("links") or {}).get("items") or []
    ]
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
            out[slug] = clone_review_payload(record, report)
    except Exception:
        logger.warning("clone reviews unavailable", exc_info=True)
    return out
