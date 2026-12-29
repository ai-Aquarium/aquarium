"""Link parity for ``hermes app clone compare`` and person-approved link replacements.

Every link observed on the original must do the same thing in the clone. An
owner or admin can approve a different behaviour for one link in agent-home
(Needs you) or with ``hermes app clone link-override``; that approval lives in
the clone's private record, never in the app repo, so the coder building the
app cannot grant it to itself.
"""

from __future__ import annotations

import argparse
import re
import string
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import ParseResult, parse_qsl, quote, urlparse

from hermes_cli.app_clone_clicks import INCONCLUSIVE, NAVIGATED, NO_EFFECT, NOT_CLICKABLE
from hermes_cli.app_clone_spec import (
    LINK_EXTERNAL,
    LINK_FRAGMENT,
    LINK_PLACEHOLDER,
    LINK_SAME_ORIGIN,
    LINK_UNKNOWN,
    _md_cell,
    classify_link,
    is_plain_external,
    redact_text,
)
from hermes_cli.app_clone_store import AppCloneRecord, AppCloneStore, EvidenceStore

COVERED = "covered"
REPLACED = "replaced"
NO_TARGET = "no_target"
UNVERIFIED = "unverified"
MISSING = "missing"
DEAD = "dead"
NO_VISIBLE_EFFECT = "no_effect"
_FAILED = (MISSING, DEAD, NO_VISIBLE_EFFECT)

KEEP = "keep"
REPLACE = "replace"
REMOVE = "remove"
LINK_ACTIONS = (KEEP, REPLACE, REMOVE)
KEPT_BY_DEFAULT = "kept original target by default"
# Contact links open an app rather than a site, and are copied without asking.
_CONTACT_SCHEMES = ("mailto", "tel", "sms")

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


_STATUS_WORDS = {NO_VISIBLE_EFFECT: "No visible effect from"}


def _label_key(link: Mapping[str, Any]) -> str:
    return " ".join(str(link.get("label") or "").split()).casefold()


def _kind(link: Mapping[str, Any]) -> str:
    return str(link.get("kind") or LINK_UNKNOWN)


def _shown_target(link: Mapping[str, Any]) -> str:
    return str(link.get("url") or link.get("path") or "")


_REDACTED_RE = re.compile(r"\[REDACTED[^\]]*\]")
_ESCAPE_RE = re.compile(r"%[0-9a-fA-F]{2}")


def _encoded(text: str) -> str:
    """Percent-encode as a browser does, leaving existing escapes: ``%2F`` is not ``/``."""
    return _ESCAPE_RE.sub(lambda m: m.group().upper(), quote(text, safe=string.punctuation))


def _fragment_key(fragment: str) -> Tuple[str, Tuple[str, ...]]:
    """``(section or hash route, its parameters in order)`` without redacted values."""
    route, sep, query = fragment.partition("?")
    if not sep and "=" in route:
        route, query = "", route
    pairs = tuple(p for p in _encoded(query).split("&") if p and not _REDACTED_RE.search(p))
    return _REDACTED_RE.sub("", _encoded(route)), pairs


def _parse_url(url: str) -> ParseResult:
    """``urlparse`` that keeps an unparseable address (``http://[broken``) as an opaque path."""
    try:
        return urlparse(url)
    except ValueError:
        return ParseResult("", "", url, "", "", "")


def _url_key(url: str) -> Tuple[Any, ...]:
    """Compare URLs ignoring http/https, a trailing slash, how non-ASCII is written, and redacted values."""
    parsed = _parse_url(url)
    scheme = "http" if parsed.scheme in ("http", "https") else parsed.scheme
    pairs = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if not _REDACTED_RE.search(v)
    ]
    return (
        scheme,
        parsed.netloc.lower(),
        _REDACTED_RE.sub("", _encoded(parsed.path)).rstrip("/"),
        tuple(sorted(pairs, key=lambda kv: kv[0])),
        _fragment_key(parsed.fragment),
    )


def _is_target(link: Mapping[str, Any], target: str) -> bool:
    if link.get("url"):
        return _url_key(str(link["url"])) == _url_key(target)
    path = str(link.get("path") or "")
    return path == target or path.rstrip("/") == _parse_url(target).path.rstrip("/")


def _destination(link: Mapping[str, Any], slug: Optional[str]) -> Tuple[Any, ...]:
    """In-app route, query and fragment a same-origin link opens."""
    key = _url_key(_shown_target(link))
    return (strip_clone_prefix(_parse_url(_shown_target(link)).path, slug), *key[3:])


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

    def find_replacement(
        self, links: Sequence[Mapping[str, Any]], replacement: str
    ) -> Optional[Mapping[str, Any]]:
        for link in links:
            if self.broken_reason(link):
                continue
            if replacement.startswith("#"):
                if _kind(link) == LINK_FRAGMENT and link.get("path") == replacement:
                    return link
            elif replacement.startswith("/"):
                if (
                    _kind(link) == LINK_SAME_ORIGIN
                    and _destination(link, self.slug) == _destination({"path": replacement}, None)
                    and self.route(link) in self.served_routes
                    and link.get("target_exists") is not False
                ):
                    return link
            elif _is_target(link, replacement):
                return link
        return None


def override_action(override: Mapping[str, Any]) -> str:
    """Records written before keep/remove existed carry no action and are replacements."""
    return str(override.get("action") or REPLACE)


def _matching_override(
    link: Mapping[str, Any], screen: str, overrides: Sequence[Mapping[str, Any]]
) -> Optional[Mapping[str, Any]]:
    public = bool(link.get("url")) and not _REDACTED_RE.search(str(link["url"]))
    matches = [
        o
        for o in overrides
        if o.get("target")
        and (o.get("replacement") or override_action(o) != REPLACE)
        and o.get("reason")
        and o.get("approved_by")
        and o.get("screen") in (None, screen)
        and _is_target(link, str(o["target"]))
        # A decision about a private link does not cover its public counterpart.
        and not (public and _REDACTED_RE.search(str(o["target"])))
    ]
    # URLs that differ only by a trailing slash or scheme can carry different decisions.
    shown = _shown_target(link)
    return max(matches, key=lambda o: (o["target"] == shown, bool(o.get("screen"))), default=None)


def _stands_for(
    clone: _CloneLinks,
    candidate: Mapping[str, Any],
    original: Mapping[str, Any],
    override: Optional[Mapping[str, Any]],
) -> bool:
    if override is not None and override_action(override) == REPLACE:
        if clone.find_replacement([candidate], str(override["replacement"])) is not None:
            return True
    return clone.reaches(candidate, original)


def _check_link(
    link: Mapping[str, Any],
    screen: str,
    clone: _CloneLinks,
    override: Optional[Mapping[str, Any]],
    kept: Sequence[Tuple[Mapping[str, Any], Optional[Mapping[str, Any]]]] = (),
) -> Tuple[str, str, Optional[Mapping[str, Any]]]:
    """Return ``(status, detail, clone_link)`` for one link observed on the original.

    *kept* are the screen's other links that stay, so a removal is not blamed on them.
    """
    here = clone.by_screen.get(screen, [])
    label = _label_key(link)
    same_label = [c for c in here if label and _label_key(c) == label]
    shown = same_label[0] if same_label else None

    if override is not None and override_action(override) == REMOVE:
        left = next(
            (
                c
                for c in here
                if (c in same_label or clone.reaches(c, link))
                and not any(_stands_for(clone, c, other, decision) for other, decision in kept)
            ),
            None,
        )
        if left is None:
            return REPLACED, f"removed, approved by {override['approved_by']}: {override['reason']}", None
        return MISSING, f"{override['approved_by']} asked to remove this link, but the clone still has it", left

    if _is_dead(link) and (override is None or override_action(override) == KEEP):
        return NO_TARGET, "the original link has no working target", shown

    if override is not None and override_action(override) == REPLACE:
        replacement = str(override["replacement"])
        others = {_label_key(other) for other, _ in kept} - {""}
        unclaimed = [c for c in here if _label_key(c) not in others]
        # Links without a label can only be told apart by where they go.
        unlabeled = [c for c in here if not label and not _label_key(c)]
        unchanged = any(
            clone.reaches(c, link)
            and clone.find_replacement([c], replacement) is None
            and not any(other is not link and _stands_for(clone, c, other, decision) for other, decision in kept)
            for c in unlabeled
        )
        found = None if unchanged else clone.find_replacement(same_label or unclaimed, replacement)
        if found is not None:
            return (
                REPLACED,
                f"replaced with `{replacement}`, approved by {override['approved_by']}: {override['reason']}",
                found,
            )

    kind = _kind(link)
    unbuilt = override is not None and override_action(override) == REPLACE
    matches = [] if unbuilt else [c for c in here if clone.reaches(c, link)]
    if matches:
        detail = KEPT_BY_DEFAULT if override is None and is_plain_external(link) else ""
        return COVERED, detail, next((c for c in matches if _label_key(c) == label), matches[0])

    for candidate in same_label:
        reason = clone.broken_reason(candidate)
        if reason:
            return DEAD, reason, candidate
        if kind != LINK_FRAGMENT and _kind(candidate) == LINK_FRAGMENT:
            return (
                DEAD,
                f"in-page anchor `{candidate.get('path')}` is substituted for the real target",
                candidate,
            )

    if override is not None and override_action(override) == REPLACE:
        return MISSING, f"approved replacement `{override['replacement']}` is not a working link in the clone", shown

    route = strip_clone_prefix(str(link.get("path") or "/"), None)
    if kind == LINK_SAME_ORIGIN:
        if app_path(str(link.get("path") or "/"), None) in clone.error_paths:
            return DEAD, f"clone route `{route}` returns an error", shown
        if route in clone.served_routes and not same_label:
            return COVERED, "", None
    if screen not in clone.by_screen:
        elsewhere = next((c for c in clone.all if clone.reaches(c, link)), None)
        if elsewhere is not None:
            return COVERED, "this screen was not captured; the link is present on another screen", elsewhere
    if kind == LINK_FRAGMENT and shown:
        return COVERED, f"clone link goes to `{_shown_target(shown)}`", shown
    if kind == LINK_UNKNOWN and shown:
        return (
            UNVERIFIED,
            "the spec does not say whether this link is same-site or external; "
            "re-run `hermes app clone spec` to check it",
            shown,
        )
    if shown and any(c.get("target_exists") is False for c in same_label):
        return DEAD, f"the section in `{_shown_target(shown)}` does not exist in the clone", shown
    if shown:
        return MISSING, f"clone link goes to `{_shown_target(shown)}` instead", shown
    return MISSING, "no working link or route in the clone", None


def _click_problem(
    clone_link: Mapping[str, Any],
    screen: str,
    clicks: Sequence[Mapping[str, Any]],
    slug: str,
) -> Optional[Tuple[str, str]]:
    """Why clicking *clone_link* in a real browser failed, or ``None`` when it visibly worked."""
    target, shown = _shown_target(clone_link), _clone_target(clone_link, slug)
    same = [c for c in clicks if c.get("url") == target]
    same = [c for c in same if strip_clone_prefix(str(c.get("page")), slug) == screen] or same
    same = [c for c in same if _label_key(c)[:60] == _label_key(clone_link)[:60]] or same
    if not same:
        return UNVERIFIED, "the click test did not find this link in the preview"
    for click in same:
        effect, opened = click.get("effect"), str(click.get("opened") or "")
        if effect in (NO_EFFECT, NOT_CLICKABLE, INCONCLUSIVE):
            continue
        if effect == NAVIGATED and opened.startswith("http") and _url_key(opened) != _url_key(target):
            continue
        return None
    effects = {c.get("effect") for c in same}
    if INCONCLUSIVE in effects:
        return UNVERIFIED, "the click test could not tell whether clicking this link does anything"
    if NAVIGATED in effects:
        opened = next(str(c.get("opened")) for c in same if c.get("effect") == NAVIGATED)
        return DEAD, f"clicking it opens `{opened}` instead of `{shown}`"
    if effects == {NOT_CLICKABLE}:
        return NO_VISIBLE_EFFECT, f"`{shown}` is hidden or covered in the clone, so it cannot be clicked"
    return NO_VISIBLE_EFFECT, (
        f"clicking `{shown}` does nothing visible: no navigation, scroll, change in view, or focus/highlight"
    )


def _clone_target(link: Mapping[str, Any], slug: str) -> str:
    if _kind(link) == LINK_SAME_ORIGIN:
        parsed = _parse_url(_shown_target(link))
        tail = (f"?{parsed.query}" if parsed.query else "") + (f"#{parsed.fragment}" if parsed.fragment else "")
        return app_path(parsed.path, slug) + tail
    if _kind(link) in (LINK_FRAGMENT, LINK_PLACEHOLDER):
        return str(link.get("path") or "")
    return _shown_target(link)


def build_link_parity(
    orig_spec: Mapping[str, Any],
    clone_spec: Mapping[str, Any],
    *,
    slug: str,
    served_routes: Set[str],
    error_paths: Set[str],
    overrides: Optional[Sequence[Mapping[str, Any]]] = None,
    clicks: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Check that every link observed on the original has a working counterpart in the clone.

    *clicks* are the preview's click-test results; ``None`` means links were not clicked.
    """
    clone = _CloneLinks(clone_spec, slug=slug, served_routes=served_routes, error_paths=error_paths)
    items: List[Dict[str, Any]] = []
    original_labels: Set[Tuple[str, str]] = set()
    for screen in orig_spec.get("screens") or []:
        screen_path = strip_clone_prefix(str(screen.get("path") or "/"), None)
        decided = [
            (link, _matching_override(link, screen_path, overrides or [])) for link in screen.get("nav_links") or []
        ]
        kept = [(link, o) for link, o in decided if o is None or override_action(o) != REMOVE]
        for link, override in decided:
            original_labels.add((screen_path, _label_key(link)))
            status, detail, found = _check_link(link, screen_path, clone, override, kept)
            if clicks is not None and found is not None and status in (COVERED, REPLACED):
                problem = _click_problem(found, screen_path, clicks, slug)
                if problem:
                    status, detail = problem
            approval = None
            if status == REPLACED and override is not None:
                approval = {
                    "action": override_action(override),
                    "approved_by": str(override["approved_by"]),
                    "reason": str(override["reason"]),
                    "approved_at": override.get("approved_at"),
                }
            items.append(
                {
                    "screen": screen_path,
                    "label": str(link.get("label") or ""),
                    "target": _shown_target(link),
                    "clone_target": _clone_target(found, slug) if found is not None else None,
                    "approval": approval,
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
        f"[PARITY] {_STATUS_WORDS.get(i['status'], i['status'].capitalize())} link {i['label']!r} -> {i['target']} on {i['screen']}: {i['detail']}"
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
        "click_tested": clicks is not None,
        "review_warnings": warnings,
    }


def render_link_parity_markdown(links: Mapping[str, Any]) -> List[str]:
    items = links.get("items") or []
    if not items:
        return []
    lines = [
        "## Links",
        "",
        "| Screen | Label | Original target | Clone target | Kind | Status | Detail |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for i in items:
        lines.append(
            f"| `{_md_cell(i['screen'])}` | {_md_cell(i['label'])} | `{_md_cell(i['target'])}` "
            f"| `{_md_cell(i.get('clone_target') or '-')}` | {i['kind']} "
            f"| **{i['status']}** | {_md_cell(i['detail'])} |"
        )
    lines.append("")
    return lines


# ---------------------------------------------------------------------------
# Person-approved link decisions (agent-home Needs you, `link-override`)
# ---------------------------------------------------------------------------


def _is_owner_site(host: str, source_hosts: Iterable[str]) -> bool:
    host = host.lower().removeprefix("www.")
    return any(
        host == s or host.endswith("." + s) or s.endswith("." + host)
        for s in (h.lower().removeprefix("www.") for h in source_hosts if h)
    )


def link_decisions(
    spec: Mapping[str, Any],
    overrides: Optional[Sequence[Mapping[str, Any]]] = None,
    *,
    source_urls: Sequence[str] = (),
    pending_only: bool = True,
) -> List[Dict[str, Any]]:
    """Links a person must decide on before the build, one row per target.

    Those are links that cannot be copied as they are: a redacted, unresolvable or
    non-web target. Plain external links, the original owner's other sites included,
    keep their target by default and are only listed with ``pending_only=False``,
    so that a person can still decide on them. Specs without link kinds ask nothing.
    """
    source_hosts = [_parse_url(u).hostname or "" for u in source_urls]
    rows: Dict[str, Dict[str, Any]] = {}
    for screen in spec.get("screens") or []:
        path = strip_clone_prefix(str(screen.get("path") or "/"), None)
        for link in screen.get("nav_links") or []:
            url = _shown_target(link)
            plain = is_plain_external(link)
            if plain and pending_only:
                continue
            scheme = _parse_url(url).scheme
            if not url or scheme in _CONTACT_SCHEMES:
                continue
            redacted = bool(link.get("url") and _REDACTED_RE.search(url))
            unsafe = link.get("kind") == LINK_UNKNOWN or (
                _kind(link) == LINK_EXTERNAL and scheme not in ("http", "https")
            )
            if not (plain or redacted or unsafe):
                continue
            off_site = _kind(link) == LINK_EXTERNAL
            decided = _matching_override(link, path, overrides or [])
            if pending_only and decided is not None and decided["target"] == url:
                continue
            row = rows.setdefault(
                url,
                {
                    "target": url,
                    "labels": [],
                    "screens": [],
                    "owner_site": off_site and _is_owner_site(_parse_url(url).hostname or "", source_hosts),
                    "redacted": redacted,
                },
            )
            label = str(link.get("label") or "").strip()
            if label and label not in row["labels"]:
                row["labels"].append(label)
            if path not in row["screens"]:
                row["screens"].append(path)
    return sorted(rows.values(), key=lambda r: not r["owner_site"])


def pending_link_decisions(record: Any, evidence_store: Optional[EvidenceStore] = None) -> List[Dict[str, Any]]:
    """Undecided links of clone *record*; empty until its spec exists."""
    try:
        spec = (evidence_store or EvidenceStore()).read_artifact_json(record.id, "spec", "clone-spec.json")
    except FileNotFoundError:
        return []
    return link_decisions(spec, (record.metadata or {}).get("link_overrides"), source_urls=record.source_urls)


def section_suggestions(spec: Mapping[str, Any]) -> List[str]:
    """``#section`` names a replacement can jump to, taken from the original's headings."""
    out: List[str] = []
    for screen in spec.get("screens") or []:
        for heading in screen.get("headings") or []:
            slug = re.sub(r"[^a-z0-9]+", "-", str(heading).lower()).strip("-")[:60]
            if slug and f"#{slug}" not in out:
                out.append(f"#{slug}")
    return out[:20]


def prepare_link_decisions(
    record: AppCloneRecord,
    decisions: Sequence[Mapping[str, Any]],
    *,
    approved_by: str,
    approved_by_id: Optional[str] = None,
    evidence_store: EvidenceStore,
) -> List[Dict[str, Any]]:
    """Validate a person's answers for any link in the spec; raises when one is invalid.

    ``changed_at`` is when the clone's required behaviour last changed: saving the
    same choice again, or keeping a link that was kept by default, carries it over.
    """
    try:
        spec = evidence_store.read_artifact_json(record.id, "spec", "clone-spec.json")
    except FileNotFoundError:
        raise ValueError("This clone has no spec yet.") from None
    links: Dict[str, List[Tuple[Mapping[str, Any], str]]] = {}
    for screen in spec.get("screens") or []:
        for link in screen.get("nav_links") or []:
            path = strip_clone_prefix(str(screen.get("path") or "/"), None)
            links.setdefault(_shown_target(link), []).append((link, path))
    needs_answer = {row["target"] for row in link_decisions(spec)}
    earlier = (record.metadata or {}).get("link_overrides") or []
    approved_at = datetime.now(timezone.utc).isoformat()
    overrides: Dict[str, Dict[str, Any]] = {}
    for decision in decisions:
        target = str(decision.get("target") or "")
        action = str(decision.get("action") or "")
        if not target or target not in links:
            raise ValueError(f"No link in the spec goes to {target!r}.")
        if action not in LINK_ACTIONS:
            raise ValueError(f"Unknown link action {action!r}.")
        reason = redact_text(str(decision.get("reason") or "")).strip()
        if not reason and action != KEEP:
            raise ValueError(f"Say why {target} is changed.")
        replacement = None
        if action == REPLACE:
            replacement = str(decision.get("replacement") or "").strip()
            if not re.fullmatch(r"#[A-Za-z0-9_][\w.:-]{0,99}", replacement):
                raise ValueError(f"The section to jump to must look like #about, got {replacement!r}.")
        before = [_matching_override(link, path, earlier) for link, path in links[target]]
        required = {(override_action(o), o.get("replacement")) if o else (KEEP, None) for o in before}
        same = required == {(action, replacement)} and not (None in before and target in needs_answer)
        decided = [o for o in before if o]
        same = same and not any(o.get("rebuild_failed") for o in decided)
        overrides[target] = {
            "target": target,
            "action": action,
            "replacement": replacement,
            "screen": None,
            "reason": reason or "Keep the original target",
            "approved_by": approved_by,
            "approved_by_id": approved_by_id or approved_by,
            "approved_at": approved_at,
            "changed_at": link_changed_at(decided) if same else approved_at,
            "rebuild_queued": same and any(o.get("rebuild_queued") for o in decided),
        }
    if not overrides:
        raise ValueError("No link decisions were given.")
    return list(overrides.values())


def record_link_decisions(
    clone_id: str,
    decisions: Sequence[Mapping[str, Any]],
    *,
    approved_by: str,
    approved_by_id: Optional[str] = None,
    store: AppCloneStore,
    evidence_store: EvidenceStore,
) -> List[Dict[str, Any]]:
    """Validate and store a person's answers. Nothing is stored when one of them is invalid."""
    record = store.get(clone_id)
    if record is None:
        raise KeyError(f"Clone {clone_id!r} not found")
    overrides = prepare_link_decisions(
        record,
        decisions,
        approved_by=approved_by,
        approved_by_id=approved_by_id,
        evidence_store=evidence_store,
    )
    store.replace_link_overrides(clone_id, overrides)
    return overrides


def link_changed_at(overrides: Optional[Sequence[Mapping[str, Any]]]) -> Optional[str]:
    """When a person last changed what the clone's links must do."""
    return max((str(o["changed_at"]) for o in overrides or [] if o.get("changed_at")), default=None)


def decision_for(record: AppCloneRecord, item: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """The person's current decision about a parity report's link *item*, if any."""
    return _matching_override(
        {"url": item.get("target")}, str(item.get("screen") or "/"), (record.metadata or {}).get("link_overrides") or []
    )


def awaits_rebuild(override: Optional[Mapping[str, Any]], report: Mapping[str, Any]) -> bool:
    """True when *override* changed the link after the decisions parity *report* was checked against."""
    changed = str((override or {}).get("changed_at") or "")
    checked = report["link_changed_at"] if "link_changed_at" in report else report.get("generated_at")
    return changed > str(checked or "")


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
        "action": REPLACE,
        "replacement": replacement,
        "screen": screen,
        "reason": reason,
        "approved_by": actor,
        "approved_at": datetime.now(timezone.utc).isoformat(),
    }
    clone_store.add_link_override(args.clone_id, override)
    _emit({"clone_id": args.clone_id, "link_override": override}, as_json=bool(getattr(args, "json", False)))
    return 0
