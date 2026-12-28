"""Link parity for ``hermes app clone compare`` and person-approved link replacements.

Every link observed on the original must do the same thing in the clone. A
person can approve a different behaviour for one link with ``hermes app clone
link-override``; that approval lives in the clone's private record, never in
the app repo, so the coder building the app cannot grant it to itself.
"""

from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qsl, urlparse

from hermes_cli.app_clone_spec import (
    LINK_EXTERNAL,
    LINK_FRAGMENT,
    LINK_PLACEHOLDER,
    LINK_SAME_ORIGIN,
    LINK_UNKNOWN,
    _md_cell,
    classify_link,
    redact_text,
)
from hermes_cli.app_clone_store import AppCloneStore, EvidenceStore

COVERED = "covered"
REPLACED = "replaced"
NO_TARGET = "no_target"
UNVERIFIED = "unverified"
MISSING = "missing"
DEAD = "dead"
_FAILED = (MISSING, DEAD)

_NUMERIC_SEG_RE = re.compile(r"/\d+(?=/|$)")
_UUID_SEG_RE = re.compile(
    r"/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?=/|$)",
    re.IGNORECASE,
)


def app_path(path: str, slug: Optional[str]) -> str:
    """Strip ``/apps-dev/<slug>`` or ``/apps/<slug>`` from *path*, keeping record ids."""
    p = (path or "/").strip()
    if not p.startswith("/"):
        p = "/" + p
    if slug:
        for prefix in (f"/apps-dev/{slug}", f"/apps/{slug}"):
            if p == prefix or p == prefix + "/":
                return "/"
            if p.startswith(prefix + "/"):
                p = p[len(prefix) :]
                break
    return p.rstrip("/") or "/"


def strip_clone_prefix(path: str, slug: Optional[str]) -> str:
    """Normalize ``/apps-dev/<slug>/foo/1`` or ``/apps/<slug>/foo/1`` to ``/foo/{id}``."""
    p = app_path(path, slug)
    p = _UUID_SEG_RE.sub("/{id}", p)
    p = _NUMERIC_SEG_RE.sub("/{id}", p)
    return re.sub(r"/:[A-Za-z_][A-Za-z0-9_]*", "/{id}", p)


def _label_key(link: Mapping[str, Any]) -> str:
    return " ".join(str(link.get("label") or "").split()).casefold()


def _kind(link: Mapping[str, Any]) -> str:
    return str(link.get("kind") or LINK_UNKNOWN)


def _shown_target(link: Mapping[str, Any]) -> str:
    return str(link.get("url") or link.get("path") or "")


def _url_key(url: str) -> Tuple[Any, ...]:
    """Compare URLs ignoring http/https, a trailing slash, and redacted query values."""
    parsed = urlparse(url)
    scheme = "http" if parsed.scheme in ("http", "https") else parsed.scheme
    query = sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if v != "[REDACTED]")
    return (scheme, parsed.netloc.lower(), parsed.path.rstrip("/"), tuple(query), parsed.fragment)


def _is_target(link: Mapping[str, Any], target: str) -> bool:
    if link.get("url"):
        return _url_key(str(link["url"])) == _url_key(target)
    path = str(link.get("path") or "")
    return path == target or path.rstrip("/") == urlparse(target).path.rstrip("/")


def _destination(link: Mapping[str, Any], slug: Optional[str]) -> Tuple[Any, ...]:
    """In-app route, query and fragment a same-origin link opens."""
    key = _url_key(_shown_target(link))
    return (strip_clone_prefix(urlparse(_shown_target(link)).path, slug), *key[3:])


def _is_dead(link: Mapping[str, Any]) -> bool:
    return _kind(link) == LINK_PLACEHOLDER or (
        _kind(link) == LINK_FRAGMENT and link.get("target_exists") is False
    )


class _CloneLinks:
    """The clone's captured links, indexed by screen."""

    def __init__(
        self,
        clone_spec: Mapping[str, Any],
        *,
        slug: str,
        served_routes: Set[str],
        error_paths: Set[str],
    ) -> None:
        self.slug = slug
        self.served_routes = served_routes
        self.error_paths = error_paths
        self.by_screen: Dict[str, List[Dict[str, Any]]] = {}
        prefixes = (f"/apps-dev/{slug}", f"/apps/{slug}")
        for screen in clone_spec.get("screens") or []:
            raw_path = str(screen.get("path") or "/")
            prefix = next((p for p in prefixes if raw_path == p or raw_path.startswith(p + "/")), None)
            links = self.by_screen.setdefault(strip_clone_prefix(raw_path, slug), [])
            for link in screen.get("nav_links") or []:
                path = str(link.get("path") or "")
                leaves_app = bool(
                    prefix
                    and _kind(link) == LINK_SAME_ORIGIN
                    and path != prefix
                    and not path.startswith(prefix + "/")
                )
                links.append({**link, "leaves_app": leaves_app})
        self.all = [link for links in self.by_screen.values() for link in links]

    def route(self, link: Mapping[str, Any]) -> str:
        return strip_clone_prefix(str(link.get("path") or "/"), self.slug)

    def broken_reason(self, link: Mapping[str, Any]) -> Optional[str]:
        if _is_dead(link):
            return f"clone link goes nowhere (`{link.get('path')}`)"
        if link.get("leaves_app"):
            return f"clone link `{link.get('path')}` leaves the app's base path"
        path = app_path(str(link.get("path") or "/"), self.slug)
        if _kind(link) == LINK_SAME_ORIGIN and path in self.error_paths:
            return f"clone page `{path}` returns an error"
        return None

    def reaches(self, link: Mapping[str, Any], original: Mapping[str, Any]) -> bool:
        """True when clone *link* works and goes to the original link's target."""
        if self.broken_reason(link):
            return False
        kind = _kind(original)
        if kind == LINK_EXTERNAL:
            return _kind(link) == LINK_EXTERNAL and _is_target(link, str(original["url"]))
        if kind == LINK_SAME_ORIGIN:
            return (
                _kind(link) == LINK_SAME_ORIGIN
                and _destination(link, self.slug) == _destination(original, None)
                and (link.get("target_exists") is not False or original.get("target_exists") is False)
            )
        if kind == LINK_FRAGMENT:
            return _kind(link) == LINK_FRAGMENT and link.get("path") == original.get("path")
        path = str(original.get("path") or "")
        if _kind(link) == LINK_SAME_ORIGIN:
            return _destination(link, self.slug) == _destination(original, None)
        return path.rstrip("/") == str(link.get("path") or "").rstrip("/")

    def has_replacement(self, links: Sequence[Mapping[str, Any]], replacement: str) -> bool:
        for link in links:
            if self.broken_reason(link):
                continue
            if replacement.startswith("#"):
                if _kind(link) == LINK_FRAGMENT and link.get("path") == replacement:
                    return True
            elif replacement.startswith("/"):
                if (
                    _kind(link) == LINK_SAME_ORIGIN
                    and _destination(link, self.slug) == _destination({"path": replacement}, None)
                    and self.route(link) in self.served_routes
                    and link.get("target_exists") is not False
                ):
                    return True
            elif _is_target(link, replacement):
                return True
        return False


def _matching_override(
    link: Mapping[str, Any], screen: str, overrides: Sequence[Mapping[str, Any]]
) -> Optional[Mapping[str, Any]]:
    matches = [
        o
        for o in overrides
        if o.get("target")
        and o.get("replacement")
        and o.get("reason")
        and o.get("approved_by")
        and o.get("screen") in (None, screen)
        and _is_target(link, str(o["target"]))
    ]
    return next((o for o in matches if o.get("screen")), matches[0] if matches else None)


def _check_link(
    link: Mapping[str, Any],
    screen: str,
    clone: _CloneLinks,
    override: Optional[Mapping[str, Any]],
) -> Tuple[str, str]:
    """Return ``(status, detail)`` for one link observed on the original."""
    if _is_dead(link):
        return NO_TARGET, "the original link has no working target"

    here = clone.by_screen.get(screen, [])
    label = _label_key(link)
    same_label = [c for c in here if label and _label_key(c) == label]

    if override is not None:
        replacement = str(override["replacement"])
        if clone.has_replacement(same_label or here, replacement):
            return REPLACED, (
                f"replaced with `{replacement}`, approved by {override['approved_by']}: {override['reason']}"
            )

    kind = _kind(link)
    if any(clone.reaches(c, link) for c in here):
        return COVERED, ""

    for candidate in same_label:
        reason = clone.broken_reason(candidate)
        if reason:
            return DEAD, reason
        if kind != LINK_FRAGMENT and _kind(candidate) == LINK_FRAGMENT:
            return DEAD, f"in-page anchor `{candidate.get('path')}` is substituted for the real target"

    route = strip_clone_prefix(str(link.get("path") or "/"), None)
    if kind == LINK_SAME_ORIGIN:
        if app_path(str(link.get("path") or "/"), None) in clone.error_paths:
            return DEAD, f"clone route `{route}` returns an error"
        if route in clone.served_routes and not same_label:
            return COVERED, ""
    if screen not in clone.by_screen and any(clone.reaches(c, link) for c in clone.all):
        return COVERED, "this screen was not captured; the link is present on another screen"
    if kind == LINK_FRAGMENT and same_label:
        return COVERED, f"clone link goes to `{_shown_target(same_label[0])}`"
    if override is not None:
        return MISSING, f"approved replacement `{override['replacement']}` is not a working link in the clone"
    if kind == LINK_UNKNOWN and same_label:
        return UNVERIFIED, (
            "the spec does not say whether this link is same-site or external; "
            "re-run `hermes app clone spec` to check it"
        )
    if any(c.get("target_exists") is False for c in same_label):
        return DEAD, f"the section in `{_shown_target(same_label[0])}` does not exist in the clone"
    if same_label:
        return MISSING, f"clone link goes to `{_shown_target(same_label[0])}` instead"
    return MISSING, "no working link or route in the clone"


def build_link_parity(
    orig_spec: Mapping[str, Any],
    clone_spec: Mapping[str, Any],
    *,
    slug: str,
    served_routes: Set[str],
    error_paths: Set[str],
    overrides: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Check that every link observed on the original has a working counterpart in the clone."""
    clone = _CloneLinks(clone_spec, slug=slug, served_routes=served_routes, error_paths=error_paths)
    items: List[Dict[str, Any]] = []
    original_labels: Set[Tuple[str, str]] = set()
    for screen in orig_spec.get("screens") or []:
        screen_path = strip_clone_prefix(str(screen.get("path") or "/"), None)
        for link in screen.get("nav_links") or []:
            original_labels.add((screen_path, _label_key(link)))
            override = _matching_override(link, screen_path, overrides or [])
            status, detail = _check_link(link, screen_path, clone, override)
            items.append(
                {
                    "screen": screen_path,
                    "label": str(link.get("label") or ""),
                    "target": _shown_target(link),
                    "kind": _kind(link),
                    "status": status,
                    "detail": detail,
                    "evidence_ids": list(link.get("evidence_ids") or screen.get("evidence_ids") or []),
                }
            )

    extra_dead = [
        {"screen": screen, "label": str(link.get("label") or ""), "target": str(link.get("path") or "")}
        for screen, links in sorted(clone.by_screen.items())
        for link in links
        if _is_dead(link) and (screen, _label_key(link)) not in original_labels
    ]

    counted = [i for i in items if i["status"] != NO_TARGET]
    covered = [i for i in counted if i["status"] in (COVERED, REPLACED)]
    failed = [i for i in items if i["status"] in _FAILED]
    warnings = [
        f"[PARITY] {i['status'].capitalize()} link {i['label']!r} -> {i['target']} on {i['screen']}: {i['detail']}"
        for i in items
        if i["status"] in (*_FAILED, UNVERIFIED)
    ]
    warnings += [
        f"[NOTE] Link {i['label']!r} -> {i['target']} on {i['screen']}: {i['detail']}"
        for i in items
        if i["status"] == REPLACED
    ]
    warnings += [
        f"[PARITY] Placeholder link {d['label']!r} (`{d['target']}`) on {d['screen']} was not in the original"
        for d in extra_dead
    ]
    return {
        "original_count": len(counted),
        "covered_count": len(covered),
        "failed_count": len(failed),
        "coverage_ratio": round(len(covered) / len(counted), 4) if counted else 1.0,
        "items": items,
        "extra_dead": extra_dead,
        "review_warnings": warnings,
    }


def render_link_parity_markdown(links: Mapping[str, Any]) -> List[str]:
    items = links.get("items") or []
    if not items:
        return []
    lines = [
        "## Links",
        "",
        "| Screen | Label | Original target | Kind | Status | Detail |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for i in items:
        lines.append(
            f"| `{_md_cell(i['screen'])}` | {_md_cell(i['label'])} | `{_md_cell(i['target'])}` | {i['kind']} "
            f"| **{i['status']}** | {_md_cell(i['detail'])} |"
        )
    lines.append("")
    return lines


# ---------------------------------------------------------------------------
# Person-approved replacements (`hermes app clone link-override`)
# ---------------------------------------------------------------------------


def _sanitized_target(raw: str) -> str:
    """Redact *raw* the same way the spec does, so the two compare equal."""
    link = classify_link(raw.strip(), page_url="")
    if link is None or link["kind"] != LINK_EXTERNAL:
        raise ValueError(f"--target must be the original link's full URL, got {raw!r}.")
    return link["url"]


def _sanitized_replacement(raw: str) -> str:
    text = raw.strip()
    if text.startswith("/") and not text.startswith("//"):
        return redact_text(text)
    if text.startswith("#") and len(text) > 1:
        return redact_text(text)
    link = classify_link(text, page_url="") if text else None
    if link is None or link["kind"] != LINK_EXTERNAL:
        raise ValueError(f"--replacement must be a #section, /route or full URL, got {raw!r}.")
    return link["url"]


def _build_link_override_subparser(clone_sub: argparse._SubParsersAction) -> None:
    from hermes_cli.app_clone_cmd import _add_as_user_arg, cmd_app

    p = clone_sub.add_parser(
        "link-override",
        help="Record a person's approval to replace one original link (operator shell only)",
    )
    _add_as_user_arg(p)
    p.add_argument("clone_id", help="Clone ID from `hermes app clone start`")
    p.add_argument("--target", required=True, help="Full URL of the original link, as listed in CLONE_SPEC.md")
    p.add_argument("--replacement", required=True, help="What the clone links to instead: #section, /route or URL")
    p.add_argument("--reason", required=True, help="Why the person chose to replace the link")
    p.add_argument("--screen", default=None, help="Limit to one screen path (default: every screen)")
    p.add_argument("--json", action="store_true", help="Output JSON")
    p.set_defaults(func=cmd_app, app_action="clone", clone_verb="link-override")


def cmd_clone_link_override(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
    evidence_store: Optional[EvidenceStore] = None,
) -> int:
    from hermes_cli.app_clone_cmd import _emit, _resolve_actor_context

    actor, is_ticket_restricted = _resolve_actor_context(getattr(args, "as_user", None))
    if is_ticket_restricted:
        raise SystemExit(
            "refused: a link replacement needs a person's approval and cannot be recorded "
            "from the agent's terminal. Ask the person, then have an operator run this command."
        )
    clone_store = store or AppCloneStore()
    if clone_store.get(args.clone_id) is None:
        raise SystemExit(f"Clone {args.clone_id!r} not found.")
    reason = redact_text(args.reason).strip()
    if not reason:
        raise SystemExit("--reason must not be empty.")
    screen = strip_clone_prefix(args.screen, None) if args.screen else None
    try:
        target = _sanitized_target(args.target)
        replacement = _sanitized_replacement(args.replacement)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    try:
        spec = (evidence_store or EvidenceStore()).read_artifact_json(args.clone_id, "spec", "clone-spec.json")
    except FileNotFoundError:
        raise SystemExit(f"Clone {args.clone_id!r} has no spec yet; run `hermes app clone spec` first.") from None
    observed = any(
        _is_target(link, target)
        for s in spec.get("screens") or []
        if screen in (None, strip_clone_prefix(str(s.get("path") or "/"), None))
        for link in s.get("nav_links") or []
    )
    if not observed:
        raise SystemExit(f"No observed link goes to {target}; check the Links section of CLONE_SPEC.md.")

    override = {
        "target": target,
        "replacement": replacement,
        "screen": screen,
        "reason": reason,
        "approved_by": actor,
        "approved_at": datetime.now(timezone.utc).isoformat(),
    }
    clone_store.add_link_override(args.clone_id, override)
    _emit({"clone_id": args.clone_id, "link_override": override}, as_json=bool(getattr(args, "json", False)))
    return 0
