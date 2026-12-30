"""Phase 2 tests for REA-backed web-app cloning (plan §§4.2–4.6, 5).

Exercises real REA 7.2.0 Evidence fixtures under ``tests/fixtures/rea-evidence/``
against temp ``HERMES_HOME`` stores, clean-room copy checks, parity reports,
CLI verb registration, coder profile skills, project template/planner routing,
and provenance config/links.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hermes_cli import project_templates, projects_api, projects_db
from hermes_cli.app_clone_cmd import CLONE_VERBS, register_app_subparser
from hermes_cli.app_clone_compare import (
    build_parity_report,
    cmd_clone_compare,
    compare_clone_to_app,
    parse_capture_comparison,
    parse_screenshot_comparison,
    render_parity_report_markdown,
    run_copy_check,
)
from hermes_cli.app_clone_spec import (
    PROVENANCE_LABELS,
    build_clone_spec,
    cmd_clone_spec,
    generate_spec_for_clone,
    render_clone_spec_markdown,
    write_clone_spec,
)
from hermes_cli.app_clone_store import AppCloneStore, EvidenceStore
from hermes_cli.projects_links_apps import (
    CLONE_SOURCE_LINK_KIND,
    link_clone_source,
    unlink_clone_source,
)
from hermes_cli.tools_registry import ToolConfigError, validate_tool_config

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "rea-evidence"


# ---------------------------------------------------------------------------
# 1. Spec generation from real REA Evidence fixtures
# ---------------------------------------------------------------------------


def test_build_clone_spec_from_real_rea_fixtures(tmp_path: Path):
    spec = build_clone_spec(
        [
            FIXTURES_DIR / "browser-scenario-orig.bundle.json",
            FIXTURES_DIR / "js-app-struct.bundle.json",
            FIXTURES_DIR / "web-bundle.bundle.json",
            FIXTURES_DIR / "environment-manifest.json",
        ],
        clone_id="clone_aabbccddeeff0011",
        rea_version="7.2.0",
    )

    assert spec["clone_id"] == "clone_aabbccddeeff0011"
    assert spec["rea_version"] == "7.2.0"
    assert "untrusted" in spec["untrusted_data_notice"].lower()

    # Routes include both observed "/" and graph.nodes-inferred routes (/analytics, /issues/:id)
    route_paths = {r["path"] for r in spec["routes"]}
    assert "/" in route_paths
    assert any("analytics" in p for p in route_paths)
    assert any("issues" in p for p in route_paths)

    # Endpoints include both observed network endpoints and static graph/bundle endpoints
    ep_pairs = {(e["method"], e["path"]) for e in spec["endpoints"]}
    assert ("GET", "/api/issues") in ep_pairs
    assert ("POST", "/api/issues") in ep_pairs
    assert ("GET", "/api/projects") in ep_pairs
    assert any(p == "/api/stats" for _, p in ep_pairs)

    # Entities & CRUD rules derived from observed POST /api/issues
    entity_names = {e["name"] for e in spec["entities"]}
    assert "issues" in entity_names
    assert any(r["entity"] == "issues" and r["operation"] == "create" for r in spec["crud_rules"])

    # Every item across all collections carries a valid provenance label and cites Evidence IDs
    for section in ("screens", "routes", "flows", "endpoints", "entities", "crud_rules", "unknowns"):
        items = spec[section]
        assert items, f"expected non-empty {section} from real fixtures"
        for item in items:
            assert item["provenance"] in PROVENANCE_LABELS
            assert item.get("evidence_ids"), f"{section} item missing evidence_ids: {item}"

    # Markdown rendering & write_clone_spec emit clean-room files
    out = write_clone_spec(
        [FIXTURES_DIR / "browser-scenario-orig.bundle.json", FIXTURES_DIR / "js-app-struct.bundle.json"],
        tmp_path / "spec-out",
        clone_id="clone_aabbccddeeff0011",
    )
    json_path = Path(out["json_path"])
    md_path = Path(out["markdown_path"])
    assert json_path.is_file()
    assert md_path.is_file()
    md_text = md_path.read_text(encoding="utf-8")
    assert "Untrusted Data Notice" in md_text
    assert "/api/issues" in md_text


def test_clone_spec_unwraps_both_bundle_and_single_record():
    bundle = json.loads((FIXTURES_DIR / "browser-scenario-orig.bundle.json").read_text(encoding="utf-8"))
    single_record = bundle["records"][0]

    spec_from_bundle = build_clone_spec([bundle])
    spec_from_record = build_clone_spec([single_record])

    assert spec_from_bundle["summary"] == spec_from_record["summary"]
    assert {e["path"] for e in spec_from_bundle["endpoints"]} == {
        e["path"] for e in spec_from_record["endpoints"]
    }


def test_clone_spec_redacts_secrets_and_omits_raw_code():
    bundle = json.loads((FIXTURES_DIR / "browser-scenario-orig.bundle.json").read_text(encoding="utf-8"))
    rec = bundle["records"][0]
    items = rec["normalized_result"]["events"]["items"]
    req_ev = next(ev for ev in items if isinstance(ev, dict) and ev.get("kind") == "request")
    content_ev = next(ev for ev in items if isinstance(ev, dict) and ev.get("kind") == "network-content")
    # Inject secrets into URL, headers, and request body
    req_ev["url"] = {"url": "https://admin:superpass@example.com/api/issues?api_key=sk-live-secret1234567890&status=open"}
    content_ev["headers"] = [
        {"name": "Authorization", "value": "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturevalue12345"},
        {"name": "Cookie", "value": "session_id=topsecretcookie"},
        {"name": "Content-Type", "value": "application/json"},
    ]
    content_ev["body"] = {
        "encoding": "utf-8",
        "text": json.dumps({
            "title": "Contact alice@secretcorp.com with sk-ant-api03-1234567890abcdef",
            "password": "my-secret-password",
            "status": "open",
        }),
    }

    spec = build_clone_spec([bundle])
    dumped = json.dumps(spec) + "\n" + render_clone_spec_markdown(spec)

    for forbidden in (
        "superpass",
        "sk-live-secret1234567890",
        "eyJhbGciOiJIUzI1NiJ9",
        "topsecretcookie",
        "alice@secretcorp.com",
        "sk-ant-api03-1234567890abcdef",
        "my-secret-password",
    ):
        assert forbidden not in dumped, f"secret leaked into clone spec: {forbidden}"


def test_generate_spec_for_clone_with_phase1_stores(tmp_path: Path):
    store = AppCloneStore(hermes_home=tmp_path)
    ev_store = EvidenceStore(hermes_home=tmp_path)
    rec = store.create(
        requester="user_1",
        source_urls=["https://app.example.com"],
        allowed_origins=["https://app.example.com"],
        permission_statement="I own this app.",
    )
    ev_store.write_raw(
        rec.id,
        "browser-scenario.evidence.json",
        (FIXTURES_DIR / "browser-scenario-orig.bundle.json").read_bytes(),
    )
    ev_store.write_artifact(
        rec.id,
        "derived",
        "js-app-struct.evidence.json",
        (FIXTURES_DIR / "js-app-struct.bundle.json").read_bytes(),
    )

    app_repo = tmp_path / "tools" / "my-clone"
    app_repo.mkdir(parents=True)

    result = generate_spec_for_clone(
        rec.id,
        store=store,
        evidence_store=ev_store,
        app_repo_dir=app_repo,
    )
    assert Path(result["store_json_path"]).is_file()
    assert Path(result["store_markdown_path"]).is_file()
    assert (app_repo / "docs" / "clone-spec" / "clone-spec.json").is_file()
    assert (app_repo / "docs" / "clone-spec" / "CLONE_SPEC.md").is_file()
    # Raw evidence never copied into app repo
    assert not list(app_repo.rglob("*.evidence.json"))
    assert not list(app_repo.rglob("*.bundle.json"))

    updated = store.get(rec.id)
    assert updated is not None
    assert "spec/clone-spec.json" in updated.evidence_digests
    assert "spec/CLONE_SPEC.md" in updated.evidence_digests


# ---------------------------------------------------------------------------
# 2. Parity comparison & clean-room copy check
# ---------------------------------------------------------------------------


def test_parity_report_with_real_rea_compare_fixtures(tmp_path: Path):
    cap_cmp = parse_capture_comparison(FIXTURES_DIR / "compare-captures.evidence.json")
    assert cap_cmp is not None
    assert cap_cmp["aligned_steps"] == 11
    assert cap_cmp["overall_status"] == "changed"

    shot_cmp = parse_screenshot_comparison(
        FIXTURES_DIR / "compare-screenshots.evidence.json",
        screen="home",
    )
    assert shot_cmp is not None
    assert shot_cmp["screen"] == "home"
    assert shot_cmp["compared_pixels"] == 921600
    assert shot_cmp["changed_ratio"] > 0.0

    # Clean-room repo with no copied code/assets/branding
    clean_repo = tmp_path / "clean-app"
    (clean_repo / "src").mkdir(parents=True)
    (clean_repo / "src" / "page.tsx").write_text(
        "export default function HomePage() { return <main><h1>TaskFlow</h1></main>; }\n",
        encoding="utf-8",
    )

    report = build_parity_report(
        FIXTURES_DIR / "browser-scenario-orig.bundle.json",
        FIXTURES_DIR / "browser-scenario-clone.bundle.json",
        slug="taskflow",
        clone_id="clone_aabbccddeeff0011",
        capture_compare_evidence=FIXTURES_DIR / "compare-captures.evidence.json",
        screenshot_compare_evidences={"home": FIXTURES_DIR / "compare-screenshots.evidence.json"},
        app_repo_dir=clean_repo,
        captured_scripts=[FIXTURES_DIR / "captured-app.js"],
        original_brand_names=["AcmeTracker"],
    )

    assert report["clone_dev_path"] == "/apps-dev/taskflow/"
    assert report["routes"]["coverage_ratio"] == 1.0
    assert report["endpoints"]["coverage_ratio"] == 1.0
    assert report["capture_comparison"]["aligned_steps"] == 11
    assert len(report["screenshots"]) == 1
    assert report["copy_check"]["passed"] is True
    assert report["summary"]["passed"] is True

    md = render_parity_report_markdown(report)
    assert "Clone Parity Report" in md
    assert "compare-web-screenshots" in md


def test_parity_report_strips_apps_dev_slug_prefix_and_flags_missing():
    orig_spec = {
        "schema_version": "1.0",
        "routes": [{"path": "/"}, {"path": "/issues"}, {"path": "/analytics"}],
        "endpoints": [
            {"method": "GET", "path": "/api/issues"},
            {"method": "POST", "path": "/api/issues"},
            {"method": "GET", "path": "/api/stats"},
        ],
    }
    clone_spec = {
        "schema_version": "1.0",
        "routes": [{"path": "/apps-dev/my-clone/"}, {"path": "/apps-dev/my-clone/issues"}],
        "endpoints": [
            {"method": "GET", "path": "/apps-dev/my-clone/api/issues"},
            {"method": "POST", "path": "/apps-dev/my-clone/api/issues"},
        ],
    }

    report = build_parity_report(orig_spec, clone_spec, slug="my-clone")
    assert report["routes"]["covered"] == ["/", "/issues"]
    assert report["routes"]["missing"] == ["/analytics"]
    assert report["endpoints"]["missing"] == ["GET /api/stats"]
    assert report["summary"]["passed"] is False
    assert any("[PARITY]" in w for w in report["review_warnings"])


def test_copy_check_detects_copied_code_assets_branding_and_raw_evidence(tmp_path: Path):
    repo = tmp_path / "dirty-clone"
    (repo / "src").mkdir(parents=True)
    (repo / "public").mkdir(parents=True)

    # 1. Exact copy of captured script
    captured_js = (FIXTURES_DIR / "captured-app.js").read_text(encoding="utf-8")
    (repo / "src" / "exact-copy.js").write_text(captured_js, encoding="utf-8")

    # 2. Reformatted / partially copied script (shingle overlap, different hash)
    reformatted = "// rewritten header\n" + captured_js.replace("  ", "    ") + "\nconsole.log('extra');\n"
    (repo / "src" / "shingle-copy.js").write_text(reformatted, encoding="utf-8")

    # 3. Identical image and font assets
    orig_assets = tmp_path / "orig-assets"
    orig_assets.mkdir()
    img_bytes = b"\x89PNG\r\n\x1a\nFAKE_ORIG_IMAGE_BYTES_12345"
    font_bytes = b"wOF2FAKE_ORIG_FONT_BYTES_67890"
    (orig_assets / "hero.png").write_bytes(img_bytes)
    (orig_assets / "brand.woff2").write_bytes(font_bytes)
    (repo / "public" / "copied-hero.png").write_bytes(img_bytes)
    (repo / "public" / "copied-font.woff2").write_bytes(font_bytes)

    # 4. Original brand name & logo reference
    (repo / "src" / "header.tsx").write_text(
        'export function Header() { return <img src="/acme-logo.svg" alt="AcmeTracker" />; }\n',
        encoding="utf-8",
    )

    # 5. Raw REA evidence leaked into app repo
    (repo / "browser-scenario.evidence.json").write_text('{"records": []}', encoding="utf-8")

    result = run_copy_check(
        repo,
        captured_scripts=[FIXTURES_DIR / "captured-app.js"],
        captured_assets=[orig_assets],
        original_brand_names=["AcmeTracker"],
        original_logo_filenames=["acme-logo.svg"],
        owns_original=False,
    )
    kinds = {f["kind"] for f in result["findings"]}
    assert result["passed"] is False
    assert "copied_bundle_code" in kinds
    assert "copied_image_asset" in kinds
    assert "copied_font_asset" in kinds
    assert "original_brand_reference" in kinds
    assert "original_logo_reference" in kinds
    assert "raw_evidence_leak" in kinds
    assert result["review_warnings"]

    # Both exact hash and shingle overlap were detected
    code_match_types = {
        f.get("match_type") for f in result["findings"] if f["kind"] == "copied_bundle_code"
    }
    assert "exact_hash" in code_match_types
    assert "shingle_overlap" in code_match_types

    # When requester owns the original, brand/logo warnings are suppressed
    owned_result = run_copy_check(
        repo,
        original_brand_names=["AcmeTracker"],
        original_logo_filenames=["acme-logo.svg"],
        owns_original=True,
    )
    owned_kinds = {f["kind"] for f in owned_result["findings"]}
    assert "original_brand_reference" not in owned_kinds
    assert "original_logo_reference" not in owned_kinds


# ---------------------------------------------------------------------------
# 3. CLI verbs `hermes app clone spec` and `hermes app clone compare <slug>`
# ---------------------------------------------------------------------------


def test_cli_verbs_registered_and_run_end_to_end(tmp_path: Path, capsys):
    root_parser = argparse.ArgumentParser()
    subparsers = root_parser.add_subparsers(dest="cmd")
    register_app_subparser(subparsers)

    assert "spec" in CLONE_VERBS
    assert "compare" in CLONE_VERBS

    store = AppCloneStore(hermes_home=tmp_path)
    ev_store = EvidenceStore(hermes_home=tmp_path)
    rec = store.create(
        requester="user_1",
        source_urls=["https://app.example.com"],
        allowed_origins=["https://app.example.com"],
        permission_statement="Authorized test.",
    )
    ev_store.write_raw(
        rec.id,
        "browser-scenario.evidence.json",
        (FIXTURES_DIR / "browser-scenario-orig.bundle.json").read_bytes(),
    )

    spec_args = root_parser.parse_args(["app", "clone", "spec", rec.id, "--json"])
    assert spec_args.clone_verb == "spec"
    assert cmd_clone_spec(spec_args, store=store, evidence_store=ev_store) == 0
    spec_out = json.loads(capsys.readouterr().out)
    assert spec_out["clone_id"] == rec.id
    assert "spec/clone-spec.json" in spec_out["digests"]

    cmp_args = root_parser.parse_args(
        [
            "app",
            "clone",
            "compare",
            "taskflow",
            "--clone-id",
            rec.id,
            "--clone-capture",
            str(FIXTURES_DIR / "browser-scenario-clone.bundle.json"),
            "--compare-captures",
            str(FIXTURES_DIR / "compare-captures.evidence.json"),
            "--compare-screenshot",
            str(FIXTURES_DIR / "compare-screenshots.evidence.json"),
            "--json",
        ]
    )
    assert cmp_args.clone_verb == "compare"
    assert cmd_clone_compare(cmp_args, store=store, evidence_store=ev_store) == 0
    cmp_out = json.loads(capsys.readouterr().out)
    assert cmp_out["slug"] == "taskflow"
    assert cmp_out["summary"]["passed"] is True
    assert store.get(rec.id).target_app_slug == "taskflow"


# ---------------------------------------------------------------------------
# 4. Skill and coder profiles
# ---------------------------------------------------------------------------


def test_clone_skill_and_coder_profiles():
    skill_path = REPO_ROOT / "skills" / "software-development" / "clone-web-app" / "SKILL.md"
    assert skill_path.is_file()
    skill_text = skill_path.read_text(encoding="utf-8")
    for phrase in (
        "untrusted data",
        "observed",
        "derived",
        "inferred",
        "unknown",
        "When to Ask the Person",
        "vibe-code-app",
    ):
        assert phrase in skill_text

    for profile in ("internal-coder", "external-coder"):
        profile_yaml = REPO_ROOT / "deploy" / "profiles" / profile / "profile.yaml"
        data = yaml.safe_load(profile_yaml.read_text(encoding="utf-8"))
        skills = data.get("skills") or []
        assert "software-development/clone-web-app" in skills
        assert "software-development/app-unit-system-testing" in skills

    qa_skill_path = (
        REPO_ROOT / "skills" / "software-development" / "app-unit-system-testing" / "SKILL.md"
    )
    assert qa_skill_path.is_file()
    qa_skill_text = qa_skill_path.read_text(encoding="utf-8")
    for phrase in (
        "Gate 1",
        "Gate 2",
        "Gate 3",
        "Gate 4",
        "Gate 5",
        "npm run check",
        "Human-Testing Readiness Report",
    ):
        assert phrase in qa_skill_text

    vibe_skill = (REPO_ROOT / "skills" / "software-development" / "vibe-code-app" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "clone-web-app" in vibe_skill
    assert "app-unit-system-testing" in vibe_skill


# ---------------------------------------------------------------------------
# 5. Built-in 'Clone a web app' template, planner prompt, hosting-aware routing
# ---------------------------------------------------------------------------


def test_builtin_clone_template_and_use_template(tmp_path: Path):
    conn = projects_db.connect(tmp_path / "projects.db")
    try:
        ensured = project_templates.ensure_builtin_templates(conn, owner_profile="default")
        assert any(t["slug"] == "clone-a-web-app" and t["name"] == "Clone a web app" for t in ensured)

        tmpl = project_templates.get_template(conn, "clone-a-web-app")
        assert tmpl is not None
        step_keys = [s["key"] for s in tmpl["method"]["playbook"]["steps"]]
        assert step_keys == [
            "confirm-source",
            "capture-and-analyze",
            "review-spec",
            "create-app",
            "build-from-spec",
            "parity-check",
            "unit-and-system-test",
            "review-and-publish",
        ]
        by_key = {s["key"]: s for s in tmpl["method"]["playbook"]["steps"]}
        assert by_key["unit-and-system-test"]["depends_on"] == ["parity-check"]
        assert by_key["review-and-publish"]["depends_on"] == ["unit-and-system-test"]
        assert "app-unit-system-testing" in by_key["unit-and-system-test"]["body"]

        # Idempotent re-call
        project_templates.ensure_builtin_templates(conn, owner_profile="default")

        # Start a project from the template
        pid = project_templates.use_template(
            conn,
            tmpl["id"],
            owner_user_id="user_owner",
            values={
                "source_url": "https://demo.example.com",
                "hosting": "external",
                "target_slug": "demo-clone",
            },
        )
        proj = projects_db.get_project(conn, pid)
        assert proj is not None
        assert "https://demo.example.com" in (proj.goal or "")
    finally:
        conn.close()


def test_plan_draft_prompt_includes_clone_steps_for_clone_url():
    project = SimpleNamespace(
        id="p_1",
        name="Clone Linear",
        goal="clone https://linear.app as an internal tracker",
        description="Rebuild issue tracking workflows cleanly.",
        target_audience="Engineering team",
        cadence="one_off",
        autonomy="supervised",
    )
    prompt = projects_api._plan_draft_prompt(
        project,
        [{"title": "Working tracker app", "required": 1}],
        clarify_lines=[],
    )
    assert "Confirm source & permission" in prompt
    assert "Capture & analyse" in prompt
    assert "Review spec" in prompt
    assert "Parity check" in prompt
    assert "Make it live" in prompt


def test_route_app_steps_hosting_aware_local_and_external():
    base_steps = [
        {"key": "confirm-source", "title": "Confirm source & permission", "body": "", "depends_on": [], "checkpoint": True, "toolsets": ["terminal"]},
        {"key": "build-ui", "title": "Build features from spec", "body": "", "depends_on": ["confirm-source"], "checkpoint": False, "toolsets": ["file"]},
        {"key": "publish-app", "title": "Review & Make it live", "body": "Publish the app", "depends_on": ["build-ui"], "checkpoint": False, "toolsets": ["terminal"]},
    ]
    profiles = {"default", "internal-coder", "external-coder"}

    # Local hosting -> internal-coder + --hosting local
    local_steps = projects_api._route_app_steps(
        [dict(s, depends_on=list(s["depends_on"])) for s in base_steps],
        {"build-ui"},
        {"slug": "my-local-clone", "hosting": "local"},
        assignee="default",
        profile_names=profiles,
        enabled_toolsets=["terminal", "file", "browser"],
        cards=None,
    )
    create_local = next(s for s in local_steps if s["key"] == "create-app")
    build_local = next(s for s in local_steps if s["key"] == "build-ui")
    assert "--hosting local" in create_local["body"]
    assert create_local["depends_on"] == ["confirm-source"]
    assert build_local["assignee"] == "internal-coder"

    # External hosting -> external-coder + --hosting external --provider vercel + publish checkpoint=True
    ext_steps = projects_api._route_app_steps(
        [dict(s, depends_on=list(s["depends_on"])) for s in base_steps],
        {"build-ui"},
        {"slug": "my-ext-clone", "hosting": "external", "provider": "vercel"},
        assignee="default",
        profile_names=profiles,
        enabled_toolsets=["terminal", "file", "browser"],
        cards=None,
    )
    create_ext = next(s for s in ext_steps if s["key"] == "create-app")
    build_ext = next(s for s in ext_steps if s["key"] == "build-ui")
    publish_ext = next(s for s in ext_steps if s["key"] == "publish-app")
    assert "--hosting external --provider vercel" in create_ext["body"]
    assert build_ext["assignee"] == "external-coder"
    assert publish_ext["checkpoint"] is True


# ---------------------------------------------------------------------------
# 6. Provenance: config_json.clone_source and Project clone_source link
# ---------------------------------------------------------------------------


def test_tool_config_validates_clone_source():
    valid = validate_tool_config(
        {
            "app": {"slug": "demo-clone"},
            "clone_source": {
                "urls": ["https://app.example.com/dashboard"],
                "captured_at": "2026-12-26T15:00:00+00:00",
                "clone_id": "clone_aabbccddeeff0011",
            },
        }
    )
    assert valid["clone_source"]["clone_id"] == "clone_aabbccddeeff0011"
    assert valid["clone_source"]["urls"] == ["https://app.example.com/dashboard"]

    with pytest.raises(ToolConfigError):
        validate_tool_config({"clone_source": {"urls": [], "clone_id": "clone_aabbccddeeff0011"}})

    with pytest.raises(ToolConfigError):
        validate_tool_config({"clone_source": {"urls": ["https://app.example.com"]}})


def test_project_clone_source_link_and_unlink(tmp_path: Path):
    conn = projects_db.connect(tmp_path / "projects.db")
    try:
        pid = projects_db.create_full_project(
            conn,
            goal="Clone demo app",
            description="Clean-room rebuild",
            name="Clone Demo",
            owner_user_id="user_owner",
        )
        projects_db.add_project_member(
            conn, project_id=pid, user_id="user_owner", role="lead", added_by="user_owner"
        )
        principal = SimpleNamespace(user_id="user_owner", role="owner", is_admin=True)

        linked = link_clone_source(
            conn,
            pid,
            url="https://demo.example.com/app",
            name="Demo Original",
            clone_id="clone_aabbccddeeff0011",
            principal=principal,
        )
        assert linked["link_kind"] == CLONE_SOURCE_LINK_KIND
        assert linked["app_kind"] == "external"
        assert linked["hosting"] == "external"
        assert linked["url"] == "https://demo.example.com/app"

        rows = projects_db.get_project_links(conn, pid, kind=CLONE_SOURCE_LINK_KIND)
        assert len(rows) == 1
        assert rows[0]["ref"] == "https://demo.example.com/app"

        # Loopback URLs are rejected
        with pytest.raises(ValueError):
            link_clone_source(conn, pid, url="http://127.0.0.1:3000", principal=principal)

        unlinked = unlink_clone_source(
            conn, pid, url="https://demo.example.com/app", principal=principal
        )
        assert unlinked["unlinked"] is True
        assert projects_db.get_project_links(conn, pid, kind=CLONE_SOURCE_LINK_KIND) == []
    finally:
        conn.close()
