"""Parity comparison and clean-room copy check for ``hermes app clone``.

Implements Phase 2 (plan §§4.2, 5):

* **Parity report** (:func:`build_parity_report`): compares original REA Evidence
  (or ``clone-spec.json``) against a capture of the built clone at
  ``/apps-dev/<slug>/``, reporting route coverage, API endpoint coverage,
  REA ``compare-web-captures`` alignment/diffs, and per-screen
  ``compare-web-screenshots`` pixel metrics.
* **Clean-room copy check** (:func:`run_copy_check`): scans a clone app repo
  for (1) raw REA Evidence leakage, (2) copied bundle JS/CSS via exact SHA-256
  and token-shingle containment against captured scripts, (3) identical image
  or font asset SHA-256 hashes, and (4) the original app's brand name or logo
  references when the requester does not own the original. Emits structured
  findings and ``review_warnings`` for the review card.
* **CLI verb** (``hermes app clone compare <slug>``): wired into
  :mod:`hermes_cli.app_clone_cmd` via :func:`register_clone_verb`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from hermes_cli.app_clone_spec import (
    build_clone_spec,
    load_evidence_payloads,
    unwrap_evidence_records,
)
from hermes_cli.app_clone_store import (
    AppCloneStore,
    EvidenceStore,
    unwrap_evidence_record,
)

COMPARE_SCHEMA_VERSION = "1.0"

_SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".next",
        "dist",
        "build",
        ".turbo",
        ".vercel",
        "__pycache__",
        ".venv",
        "venv",
    }
)
_CODE_EXTS = frozenset({".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".css"})
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".avif"})
_FONT_EXTS = frozenset({".woff", ".woff2", ".ttf", ".otf", ".eot"})
_TEXT_SCAN_EXTS = _CODE_EXTS | frozenset({".html", ".htm", ".json", ".md", ".txt", ".yml", ".yaml"})

_TOKEN_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*|\d+|==|!=|<=|>=|=>|[{}()\[\].,;:+\-*/=<>!&|?]")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"(?<!:)//[^\n]*")
_NUMERIC_SEG_RE = re.compile(r"/\d+(?=/|$)")
_UUID_SEG_RE = re.compile(
    r"/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?=/|$)",
    re.IGNORECASE,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _strip_clone_prefix(path: str, slug: Optional[str]) -> str:
    """Normalize ``/apps-dev/<slug>/foo`` or ``/apps/<slug>/foo`` back to ``/foo``."""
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
    p = _UUID_SEG_RE.sub("/{id}", p)
    p = _NUMERIC_SEG_RE.sub("/{id}", p)
    p = re.sub(r"/:[A-Za-z_][A-Za-z0-9_]*", "/{id}", p)
    if len(p) > 1 and p.endswith("/"):
        p = p.rstrip("/")
    return p or "/"


def _coerce_spec(
    source: Any,
    *,
    clone_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Accept a pre-built clone-spec dict, path to clone-spec.json, or raw REA Evidence."""
    if isinstance(source, Mapping) and "routes" in source and "endpoints" in source and "schema_version" in source:
        return dict(source)
    if isinstance(source, (str, Path)):
        p = Path(source)
        if p.is_file():
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, Mapping) and "routes" in loaded and "endpoints" in loaded and "schema_version" in loaded:
                return dict(loaded)
            return build_clone_spec([loaded], clone_id=clone_id)
        if p.is_dir():
            return build_clone_spec([p], clone_id=clone_id)
    if isinstance(source, Sequence) and not isinstance(source, (str, bytes)):
        return build_clone_spec(list(source), clone_id=clone_id)
    if isinstance(source, Mapping):
        return build_clone_spec([source], clone_id=clone_id)
    return build_clone_spec([], clone_id=clone_id)


# ---------------------------------------------------------------------------
# REA compare-web-captures & compare-web-screenshots parsers
# ---------------------------------------------------------------------------


def parse_capture_comparison(evidence: Any) -> Optional[Dict[str, Any]]:
    """Parse REA ``compare-web-captures`` Evidence (bundle or record)."""
    if evidence is None:
        return None
    if isinstance(evidence, (str, Path)):
        evidence = json.loads(Path(evidence).read_text(encoding="utf-8"))
    try:
        rec = unwrap_evidence_record(evidence)
    except ValueError:
        return None
    nr = rec.get("normalized_result")
    if not isinstance(nr, Mapping):
        return None
    alignment = nr.get("alignment") if isinstance(nr.get("alignment"), Mapping) else {}
    artifact_diffs = nr.get("artifact_diffs") if isinstance(nr.get("artifact_diffs"), Mapping) else {}
    steps_raw = nr.get("steps") if isinstance(nr.get("steps"), list) else []
    step_summaries: List[Dict[str, Any]] = []
    for idx, step in enumerate(steps_raw):
        if not isinstance(step, Mapping):
            continue
        step_summaries.append(
            {
                "index": idx,
                "step_id": step.get("step_id") or step.get("id") or f"step-{idx}",
                "status": step.get("status") or step.get("overall_status") or "unknown",
                "diff_count": len(step.get("diffs") or []) if isinstance(step.get("diffs"), list) else int(step.get("diff_count") or 0),
            }
        )
    return {
        "evidence_id": rec.get("evidence_id"),
        "comparison_kind": nr.get("comparison_kind") or "browser_scenario",
        "overall_status": nr.get("overall_status") or "unknown",
        "alignment_status": alignment.get("status") or "unknown",
        "aligned_steps": int(alignment.get("aligned_steps") or 0),
        "before_only_steps": list(alignment.get("before_only") or []),
        "after_only_steps": list(alignment.get("after_only") or []),
        "alignment_failures": list(alignment.get("failures") or []),
        "artifact_diffs_total": int(artifact_diffs.get("total") or 0),
        "steps": step_summaries,
        "limitations": [str(x) for x in (nr.get("limitations") or [])],
    }


def parse_screenshot_comparison(
    evidence: Any,
    *,
    screen: str = "screen-0",
) -> Optional[Dict[str, Any]]:
    """Parse REA ``compare-web-screenshots`` Evidence (bundle or record)."""
    if evidence is None:
        return None
    if isinstance(evidence, (str, Path)):
        p = Path(evidence)
        if screen == "screen-0":
            screen = p.stem
        evidence = json.loads(p.read_text(encoding="utf-8"))
    try:
        rec = unwrap_evidence_record(evidence)
    except ValueError:
        return None
    nr = rec.get("normalized_result")
    if not isinstance(nr, Mapping):
        return None
    before = nr.get("before") if isinstance(nr.get("before"), Mapping) else {}
    after = nr.get("after") if isinstance(nr.get("after"), Mapping) else {}
    return {
        "screen": screen,
        "evidence_id": rec.get("evidence_id"),
        "status": nr.get("status") or "unknown",
        "compared_pixels": int(nr.get("compared_pixels") or 0),
        "changed_pixels": int(nr.get("changed_pixels") or 0),
        "changed_ratio": round(float(nr.get("changed_ratio") or 0.0), 6),
        "maximum_channel_delta": float(nr.get("maximum_channel_delta") or 0.0),
        "mean_absolute_channel_delta": round(float(nr.get("mean_absolute_channel_delta") or 0.0), 4),
        "before_dimensions": {"width": before.get("width"), "height": before.get("height")},
        "after_dimensions": {"width": after.get("width"), "height": after.get("height")},
        "limitations": [str(x) for x in (nr.get("limitations") or [])],
    }


# ---------------------------------------------------------------------------
# Clean-room copy check (plan §5)
# ---------------------------------------------------------------------------


def _tokenize_code(text: str) -> List[str]:
    stripped = _BLOCK_COMMENT_RE.sub(" ", text)
    stripped = _LINE_COMMENT_RE.sub(" ", stripped)
    return _TOKEN_RE.findall(stripped)


def _code_shingles(text: str, *, k: int = 8) -> Set[Tuple[str, ...]]:
    tokens = _tokenize_code(text)
    if len(tokens) < k:
        return set()
    return {tuple(tokens[i : i + k]) for i in range(len(tokens) - k + 1)}


def _iter_repo_files(repo_dir: Path) -> Iterable[Path]:
    for path in sorted(repo_dir.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(repo_dir).parts
        if any(part in _SKIP_DIRS for part in rel_parts):
            continue
        yield path


def _load_reference_scripts(
    captured_scripts: Optional[Sequence[Any]],
    *,
    shingle_size: int = 8,
) -> List[Dict[str, Any]]:
    refs: List[Dict[str, Any]] = []
    if not captured_scripts:
        return refs
    items: List[Tuple[str, bytes]] = []
    for entry in captured_scripts:
        if isinstance(entry, (str, Path)):
            p = Path(entry)
            if p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and child.suffix.lower() in _CODE_EXTS:
                        items.append((child.name, child.read_bytes()))
            elif p.is_file():
                items.append((p.name, p.read_bytes()))
            else:
                # Treat as inline script text if not an existing path
                raw = str(entry).encode("utf-8")
                items.append((f"inline-script-{len(items)}", raw))
        elif isinstance(entry, Mapping):
            name = str(entry.get("name") or f"script-{len(items)}")
            content = str(entry.get("content") or "").encode("utf-8")
            items.append((name, content))
    for name, raw in items:
        text = raw.decode("utf-8", errors="ignore")
        refs.append(
            {
                "name": name,
                "sha256": _sha256_bytes(raw),
                "shingles": _code_shingles(text, k=shingle_size),
            }
        )
    return refs


def _load_reference_asset_hashes(
    captured_assets: Optional[Sequence[Any]],
) -> Dict[str, str]:
    """Return mapping of ``sha256 -> reference_label`` for captured images/fonts."""
    hashes: Dict[str, str] = {}
    if not captured_assets:
        return hashes
    for entry in captured_assets:
        if isinstance(entry, (str, Path)):
            s = str(entry).strip()
            p = Path(s)
            if p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and child.suffix.lower() in (_IMAGE_EXTS | _FONT_EXTS):
                        hashes[_sha256_file(child)] = child.name
            elif p.is_file():
                hashes[_sha256_file(p)] = p.name
            elif re.fullmatch(r"[0-9a-fA-F]{64}", s):
                hashes[s.lower()] = f"sha256:{s[:12]}"
        elif isinstance(entry, Mapping):
            digest = str(entry.get("sha256") or "").strip().lower()
            if digest:
                hashes[digest] = str(entry.get("name") or f"sha256:{digest[:12]}")
    return hashes


def run_copy_check(
    app_repo_dir: Path | str,
    *,
    captured_scripts: Optional[Sequence[Any]] = None,
    captured_assets: Optional[Sequence[Any]] = None,
    original_brand_names: Optional[Sequence[str]] = None,
    original_logo_filenames: Optional[Sequence[str]] = None,
    owns_original: bool = False,
    shingle_size: int = 8,
    shingle_threshold: float = 0.35,
    min_shingles: int = 12,
) -> Dict[str, Any]:
    """Scan a clone app repository for clean-room violations (plan §5).

    Returns a structured report with ``findings``, ``review_warnings`` (strings
    suitable for the Aquarium review card), and ``passed``.
    """
    repo = Path(app_repo_dir)
    if not repo.is_dir():
        raise FileNotFoundError(f"App repository directory not found: {repo}")

    script_refs = _load_reference_scripts(captured_scripts, shingle_size=shingle_size)
    asset_hashes = _load_reference_asset_hashes(captured_assets)

    brand_patterns: List[Tuple[str, re.Pattern[str]]] = []
    if not owns_original and original_brand_names:
        for name in original_brand_names:
            cleaned = str(name or "").strip()
            if len(cleaned) >= 2:
                brand_patterns.append(
                    (cleaned, re.compile(rf"(?<!\w){re.escape(cleaned)}(?!\w)", re.IGNORECASE))
                )
    logo_names = {
        Path(str(n)).name.lower()
        for n in (original_logo_filenames or [])
        if str(n or "").strip()
    }

    findings: List[Dict[str, Any]] = []
    files_scanned = 0

    for path in _iter_repo_files(repo):
        files_scanned += 1
        rel = path.relative_to(repo).as_posix()
        ext = path.suffix.lower()
        is_spec_doc = rel.startswith("docs/clone-spec/")

        # 1. Raw REA Evidence leakage check (never allowed in app repo)
        if not is_spec_doc and (
            path.name.endswith(".evidence.json")
            or path.name.endswith(".bundle.json")
            or path.name.startswith("browser-scenario")
        ):
            findings.append(
                {
                    "kind": "raw_evidence_leak",
                    "severity": "error",
                    "file": rel,
                    "detail": "Raw REA Evidence file found inside app repo; keep raw captures in private store.",
                }
            )

        # 2. Identical image/font asset hash check
        if ext in (_IMAGE_EXTS | _FONT_EXTS):
            file_hash = _sha256_file(path)
            asset_kind = "image" if ext in _IMAGE_EXTS else "font"
            if file_hash in asset_hashes:
                findings.append(
                    {
                        "kind": f"copied_{asset_kind}_asset",
                        "severity": "error",
                        "file": rel,
                        "matched_reference": asset_hashes[file_hash],
                        "sha256": file_hash,
                        "detail": (
                            f"Identical {asset_kind} asset SHA-256 matches captured original "
                            f"({asset_hashes[file_hash]})."
                        ),
                    }
                )
            if not owns_original and path.name.lower() in logo_names:
                findings.append(
                    {
                        "kind": "original_logo_file",
                        "severity": "warning",
                        "file": rel,
                        "matched_reference": path.name,
                        "detail": f"Asset filename matches original logo {path.name!r}.",
                    }
                )

        # 3. Copied bundle code check (exact SHA-256 + shingle containment)
        if ext in _CODE_EXTS and script_refs and not is_spec_doc:
            raw_bytes = path.read_bytes()
            file_hash = _sha256_bytes(raw_bytes)
            text = raw_bytes.decode("utf-8", errors="ignore")
            shingles = _code_shingles(text, k=shingle_size)

            for ref in script_refs:
                if file_hash == ref["sha256"]:
                    findings.append(
                        {
                            "kind": "copied_bundle_code",
                            "severity": "error",
                            "match_type": "exact_hash",
                            "file": rel,
                            "matched_reference": ref["name"],
                            "similarity": 1.0,
                            "detail": f"Exact SHA-256 match against captured script {ref['name']!r}.",
                        }
                    )
                    break
                ref_shingles: Set[Tuple[str, ...]] = ref["shingles"]
                if len(shingles) >= min_shingles and len(ref_shingles) >= min_shingles:
                    overlap = len(shingles & ref_shingles)
                    containment = overlap / min(len(shingles), len(ref_shingles))
                    if containment >= shingle_threshold:
                        findings.append(
                            {
                                "kind": "copied_bundle_code",
                                "severity": "error" if containment >= 0.7 else "warning",
                                "match_type": "shingle_overlap",
                                "file": rel,
                                "matched_reference": ref["name"],
                                "similarity": round(containment, 4),
                                "detail": (
                                    f"Code shingle overlap {containment:.0%} with captured script "
                                    f"{ref['name']!r} (threshold {shingle_threshold:.0%})."
                                ),
                            }
                        )
                        break

        # 4. Original brand / logo name references (skip docs/clone-spec/)
        if not owns_original and not is_spec_doc and ext in _TEXT_SCAN_EXTS and (brand_patterns or logo_names):
            try:
                content = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                content = ""
            for brand_name, pat in brand_patterns:
                if pat.search(content):
                    findings.append(
                        {
                            "kind": "original_brand_reference",
                            "severity": "warning",
                            "file": rel,
                            "matched_reference": brand_name,
                            "detail": (
                                f"Contains original brand name {brand_name!r}; replace with "
                                "new branding unless the requester owns the original."
                            ),
                        }
                    )
            for lname in sorted(logo_names):
                if lname in content.lower():
                    findings.append(
                        {
                            "kind": "original_logo_reference",
                            "severity": "warning",
                            "file": rel,
                            "matched_reference": lname,
                            "detail": f"References original logo filename {lname!r}.",
                        }
                    )

    review_warnings: List[str] = []
    for f in findings:
        prefix = "BLOCKER" if f["severity"] == "error" else "WARNING"
        review_warnings.append(f"[{prefix}] {f['file']}: {f['detail']}")

    error_count = sum(1 for f in findings if f["severity"] == "error")
    warning_count = sum(1 for f in findings if f["severity"] == "warning")
    return {
        "repo_dir": str(repo),
        "files_scanned": files_scanned,
        "owns_original": bool(owns_original),
        "passed": len(findings) == 0,
        "error_count": error_count,
        "warning_count": warning_count,
        "findings": findings,
        "review_warnings": review_warnings,
    }


# ---------------------------------------------------------------------------
# Parity report builder
# ---------------------------------------------------------------------------


def build_parity_report(
    original_sources: Any,
    clone_sources: Any,
    *,
    slug: str,
    clone_id: Optional[str] = None,
    capture_compare_evidence: Any = None,
    screenshot_compare_evidences: Optional[Sequence[Any] | Mapping[str, Any]] = None,
    copy_check_report: Optional[Mapping[str, Any]] = None,
    app_repo_dir: Optional[Path | str] = None,
    captured_scripts: Optional[Sequence[Any]] = None,
    captured_assets: Optional[Sequence[Any]] = None,
    original_brand_names: Optional[Sequence[str]] = None,
    original_logo_filenames: Optional[Sequence[str]] = None,
    owns_original: bool = False,
) -> Dict[str, Any]:
    """Build a parity report comparing original Evidence/spec against a clone capture."""
    orig_spec = _coerce_spec(original_sources, clone_id=clone_id)
    clone_spec = _coerce_spec(clone_sources, clone_id=clone_id)

    # Route coverage
    orig_routes = sorted(
        {_strip_clone_prefix(str(r.get("path") or "/"), None) for r in (orig_spec.get("routes") or [])}
    )
    clone_routes = sorted(
        {_strip_clone_prefix(str(r.get("path") or "/"), slug) for r in (clone_spec.get("routes") or [])}
    )
    orig_route_set = set(orig_routes)
    clone_route_set = set(clone_routes)
    covered_routes = sorted(orig_route_set & clone_route_set)
    missing_routes = sorted(orig_route_set - clone_route_set)
    extra_routes = sorted(clone_route_set - orig_route_set)
    route_coverage = round(len(covered_routes) / len(orig_route_set), 4) if orig_route_set else 1.0

    # Endpoint coverage (normalize method + path; ANY matches any method on same path)
    orig_ep_list = orig_spec.get("endpoints") or []
    clone_ep_list = clone_spec.get("endpoints") or []

    def _ep_key(ep: Mapping[str, Any], strip_slug: Optional[str]) -> Tuple[str, str]:
        method = str(ep.get("method") or "ANY").upper()
        path = _strip_clone_prefix(str(ep.get("path") or "/"), strip_slug)
        return (method, path)

    orig_eps = sorted({_ep_key(ep, None) for ep in orig_ep_list})
    clone_eps = sorted({_ep_key(ep, slug) for ep in clone_ep_list})
    clone_ep_set = set(clone_eps)
    clone_ep_paths = {p for _, p in clone_eps}

    covered_eps: List[str] = []
    missing_eps: List[str] = []
    for method, path in orig_eps:
        label = f"{method} {path}"
        if (method, path) in clone_ep_set or (method == "ANY" and path in clone_ep_paths) or ("ANY", path) in clone_ep_set:
            covered_eps.append(label)
        else:
            missing_eps.append(label)
    orig_ep_paths = {p for _, p in orig_eps}
    orig_ep_set = set(orig_eps)
    extra_eps = [
        f"{m} {p}"
        for m, p in clone_eps
        if (m, p) not in orig_ep_set and not (m == "ANY" and p in orig_ep_paths) and ("ANY", p) not in orig_ep_set
    ]
    endpoint_coverage = round(len(covered_eps) / len(orig_eps), 4) if orig_eps else 1.0

    # Capture comparison (REA compare-web-captures)
    capture_cmp = parse_capture_comparison(capture_compare_evidence)

    # Per-screen screenshot diffs (REA compare-web-screenshots)
    screenshots: List[Dict[str, Any]] = []
    if isinstance(screenshot_compare_evidences, Mapping):
        for screen_name, ev in screenshot_compare_evidences.items():
            parsed = parse_screenshot_comparison(ev, screen=str(screen_name))
            if parsed is not None:
                screenshots.append(parsed)
    elif screenshot_compare_evidences:
        for idx, item in enumerate(screenshot_compare_evidences):
            if isinstance(item, Mapping) and "evidence" in item:
                parsed = parse_screenshot_comparison(
                    item["evidence"], screen=str(item.get("screen") or f"screen-{idx}")
                )
            else:
                parsed = parse_screenshot_comparison(item, screen=f"screen-{idx}")
            if parsed is not None:
                screenshots.append(parsed)

    # Copy check
    copy_check: Optional[Dict[str, Any]] = dict(copy_check_report) if copy_check_report is not None else None
    if copy_check is None and app_repo_dir is not None:
        copy_check = run_copy_check(
            app_repo_dir,
            captured_scripts=captured_scripts,
            captured_assets=captured_assets,
            original_brand_names=original_brand_names,
            original_logo_filenames=original_logo_filenames,
            owns_original=owns_original,
        )

    review_warnings: List[str] = list((copy_check or {}).get("review_warnings") or [])
    if missing_routes:
        review_warnings.append(f"[PARITY] Missing routes: {', '.join(missing_routes)}")
    if missing_eps:
        review_warnings.append(f"[PARITY] Missing endpoints: {', '.join(missing_eps)}")

    copy_errors = int((copy_check or {}).get("error_count") or 0)
    passed = (not missing_routes) and (not missing_eps) and (copy_errors == 0)

    return {
        "schema_version": COMPARE_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "clone_id": clone_id or orig_spec.get("clone_id"),
        "slug": slug,
        "clone_dev_path": f"/apps-dev/{slug}/",
        "routes": {
            "original_count": len(orig_routes),
            "covered_count": len(covered_routes),
            "covered": covered_routes,
            "missing": missing_routes,
            "extra": extra_routes,
            "coverage_ratio": route_coverage,
        },
        "endpoints": {
            "original_count": len(orig_eps),
            "covered_count": len(covered_eps),
            "covered": covered_eps,
            "missing": missing_eps,
            "extra": extra_eps,
            "coverage_ratio": endpoint_coverage,
        },
        "capture_comparison": capture_cmp,
        "screenshots": screenshots,
        "copy_check": copy_check,
        "review_warnings": review_warnings,
        "summary": {
            "route_coverage": route_coverage,
            "endpoint_coverage": endpoint_coverage,
            "screens_compared": len(screenshots),
            "copy_error_count": copy_errors,
            "copy_warning_count": int((copy_check or {}).get("warning_count") or 0),
            "passed": passed,
        },
    }


def render_parity_report_markdown(report: Mapping[str, Any]) -> str:
    """Render a parity report as human-readable Markdown."""
    summary = report.get("summary") or {}
    routes = report.get("routes") or {}
    endpoints = report.get("endpoints") or {}
    lines: List[str] = [
        f"# Clone Parity Report — `{report.get('slug', '')}`",
        "",
        f"- **Clone ID:** `{report.get('clone_id') or 'n/a'}`",
        f"- **Clone dev URL path:** `{report.get('clone_dev_path', '')}`",
        f"- **Generated at:** `{report.get('generated_at', '')}`",
        f"- **Verdict:** `{'PASS' if summary.get('passed') else 'NEEDS ATTENTION'}`",
        "",
        "## Coverage Summary",
        "",
        "| Dimension | Covered | Original | Ratio |",
        "| --- | ---: | ---: | ---: |",
        f"| Routes | {routes.get('covered_count', 0)} | {routes.get('original_count', 0)} | {routes.get('coverage_ratio', 0):.0%} |",
        f"| API Endpoints | {endpoints.get('covered_count', 0)} | {endpoints.get('original_count', 0)} | {endpoints.get('coverage_ratio', 0):.0%} |",
        "",
    ]
    if routes.get("missing"):
        lines += ["### Missing Routes", ""] + [f"- `{r}`" for r in routes["missing"]] + [""]
    if endpoints.get("missing"):
        lines += ["### Missing Endpoints", ""] + [f"- `{e}`" for e in endpoints["missing"]] + [""]

    cap_cmp = report.get("capture_comparison")
    if isinstance(cap_cmp, Mapping):
        lines += [
            "## Capture Comparison (`compare-web-captures`)",
            "",
            f"- **Overall status:** `{cap_cmp.get('overall_status')}` (alignment: `{cap_cmp.get('alignment_status')}`, aligned steps: {cap_cmp.get('aligned_steps')})",
            f"- **Artifact diffs:** {cap_cmp.get('artifact_diffs_total', 0)}",
            f"- **Evidence ID:** `{cap_cmp.get('evidence_id') or 'n/a'}`",
            "",
        ]

    shots = report.get("screenshots") or []
    if shots:
        lines += [
            "## Per-Screen Screenshot Diffs (`compare-web-screenshots`)",
            "",
            "| Screen | Status | Changed Ratio | Mean Channel Delta | Max Delta | Evidence |",
            "| --- | --- | ---: | ---: | ---: | --- |",
        ]
        for s in shots:
            lines.append(
                f"| `{s.get('screen')}` | `{s.get('status')}` | {float(s.get('changed_ratio') or 0):.2%} "
                f"| {s.get('mean_absolute_channel_delta', 0)} | {s.get('maximum_channel_delta', 0)} "
                f"| `{str(s.get('evidence_id') or 'n/a')[:18]}` |"
            )
        lines.append("")

    warnings = report.get("review_warnings") or []
    lines += ["## Review Card Warnings", ""]
    if warnings:
        for w in warnings:
            lines.append(f"- {w}")
    else:
        lines.append("_No clean-room or parity warnings._")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Store & CLI integration (`hermes app clone compare <slug>`)
# ---------------------------------------------------------------------------


def compare_clone_to_app(
    slug: str,
    *,
    clone_id: str,
    clone_capture: Any,
    store: Optional[AppCloneStore] = None,
    evidence_store: Optional[EvidenceStore] = None,
    capture_compare_evidence: Any = None,
    screenshot_compare_evidences: Optional[Sequence[Any] | Mapping[str, Any]] = None,
    app_repo_dir: Optional[Path | str] = None,
    captured_scripts: Optional[Sequence[Any]] = None,
    captured_assets: Optional[Sequence[Any]] = None,
    original_brand_names: Optional[Sequence[str]] = None,
    original_logo_filenames: Optional[Sequence[str]] = None,
    owns_original: bool = False,
) -> Dict[str, Any]:
    """Run parity + copy check against a stored clone and persist results under ``compare/``."""
    clone_store = store or AppCloneStore()
    ev_store = evidence_store or EvidenceStore()
    record = clone_store.get(clone_id)
    if record is None:
        raise KeyError(f"Clone {clone_id!r} not found")

    # Prefer generated spec/clone-spec.json if present; otherwise load raw+derived Evidence.
    original_source: Any = None
    try:
        original_source = ev_store.read_artifact_json(clone_id, "spec", "clone-spec.json")
    except Exception:
        payloads: List[Dict[str, Any]] = []
        for bucket in ("raw", "derived"):
            for rel in ev_store.list_artifacts(clone_id, bucket=bucket):
                if not rel.endswith(".json"):
                    continue
                name = rel.split("/", 1)[1]
                try:
                    data = (
                        ev_store.read_raw_json(clone_id, name)
                        if bucket == "raw"
                        else ev_store.read_artifact_json(clone_id, bucket, name)
                    )
                except Exception:
                    continue
                if isinstance(data, Mapping):
                    payloads.append(dict(data))
        original_source = payloads

    report = build_parity_report(
        original_source,
        clone_capture,
        slug=slug,
        clone_id=clone_id,
        capture_compare_evidence=capture_compare_evidence,
        screenshot_compare_evidences=screenshot_compare_evidences,
        app_repo_dir=app_repo_dir,
        captured_scripts=captured_scripts,
        captured_assets=captured_assets,
        original_brand_names=original_brand_names,
        original_logo_filenames=original_logo_filenames,
        owns_original=owns_original,
    )
    report_json_text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    report_md_text = render_parity_report_markdown(report)

    json_path, json_digest = ev_store.write_artifact(
        clone_id, "compare", f"{slug}-parity-report.json", report_json_text
    )
    md_path, md_digest = ev_store.write_artifact(
        clone_id, "compare", f"{slug}-PARITY_REPORT.md", report_md_text
    )
    clone_store.record_evidence_digest(clone_id, f"compare/{slug}-parity-report.json", json_digest)
    clone_store.record_evidence_digest(clone_id, f"compare/{slug}-PARITY_REPORT.md", md_digest)
    if not record.target_app_slug:
        clone_store.set_target_app(clone_id, slug)
    clone_store.update_metadata(clone_id, {"last_parity_summary": report["summary"]})

    return {
        "clone_id": clone_id,
        "slug": slug,
        "report": report,
        "store_json_path": str(json_path),
        "store_markdown_path": str(md_path),
        "digests": {
            f"compare/{slug}-parity-report.json": json_digest,
            f"compare/{slug}-PARITY_REPORT.md": md_digest,
        },
    }


def _build_compare_subparser(clone_sub: argparse._SubParsersAction) -> None:
    from hermes_cli.app_clone_cmd import _add_as_user_arg, cmd_app

    p_cmp = clone_sub.add_parser(
        "compare",
        help="Compare original clone Evidence against a capture of /apps-dev/<slug>/ and run copy check",
    )
    _add_as_user_arg(p_cmp)
    p_cmp.add_argument("slug", help="Target app slug (dev path /apps-dev/<slug>/)")
    p_cmp.add_argument("--clone-id", required=True, help="Clone ID from `hermes app clone start`")
    p_cmp.add_argument(
        "--clone-capture",
        required=True,
        help="Path to REA browser-scenario Evidence JSON (or directory) captured from /apps-dev/<slug>/",
    )
    p_cmp.add_argument(
        "--compare-captures",
        default=None,
        help="Optional path to REA compare-web-captures Evidence JSON",
    )
    p_cmp.add_argument(
        "--compare-screenshot",
        action="append",
        default=None,
        help="Optional path to REA compare-web-screenshots Evidence JSON (repeatable)",
    )
    p_cmp.add_argument(
        "--app-dir",
        default=None,
        help="Optional path to clone app repo directory for clean-room copy check",
    )
    p_cmp.add_argument(
        "--captured-scripts",
        action="append",
        default=None,
        help="Optional path to captured original script file/directory for copy check (repeatable)",
    )
    p_cmp.add_argument(
        "--captured-assets",
        action="append",
        default=None,
        help="Optional path to captured original image/font file/directory for copy check (repeatable)",
    )
    p_cmp.add_argument(
        "--brand",
        action="append",
        default=None,
        help="Original brand name to flag in copy check (repeatable)",
    )
    p_cmp.add_argument(
        "--logo-name",
        action="append",
        default=None,
        help="Original logo filename to flag in copy check (repeatable)",
    )
    p_cmp.add_argument(
        "--owns-original",
        action="store_true",
        help="Requester owns the original brand/logo (disables brand/logo warning)",
    )
    p_cmp.add_argument("--json", action="store_true", help="Output JSON")
    p_cmp.set_defaults(func=cmd_app, app_action="clone", clone_verb="compare")


def cmd_clone_compare(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
    evidence_store: Optional[EvidenceStore] = None,
) -> int:
    from hermes_cli.app_clone_cmd import _emit, _resolve_actor

    _resolve_actor(getattr(args, "as_user", None))
    try:
        result = compare_clone_to_app(
            args.slug,
            clone_id=args.clone_id,
            clone_capture=args.clone_capture,
            store=store,
            evidence_store=evidence_store,
            capture_compare_evidence=getattr(args, "compare_captures", None),
            screenshot_compare_evidences=getattr(args, "compare_screenshot", None),
            app_repo_dir=getattr(args, "app_dir", None),
            captured_scripts=getattr(args, "captured_scripts", None),
            captured_assets=getattr(args, "captured_assets", None),
            original_brand_names=getattr(args, "brand", None),
            original_logo_filenames=getattr(args, "logo_name", None),
            owns_original=bool(getattr(args, "owns_original", False)),
        )
    except (KeyError, ValueError, FileNotFoundError) as exc:
        raise SystemExit(str(exc)) from exc

    payload = {
        "clone_id": result["clone_id"],
        "slug": result["slug"],
        "summary": result["report"]["summary"],
        "review_warnings": result["report"]["review_warnings"],
        "store_json_path": result["store_json_path"],
        "store_markdown_path": result["store_markdown_path"],
        "digests": result["digests"],
    }
    _emit(payload, as_json=bool(getattr(args, "json", False)))
    return 0


__all__ = [
    "COMPARE_SCHEMA_VERSION",
    "build_parity_report",
    "cmd_clone_compare",
    "compare_clone_to_app",
    "parse_capture_comparison",
    "parse_screenshot_comparison",
    "render_parity_report_markdown",
    "run_copy_check",
]
