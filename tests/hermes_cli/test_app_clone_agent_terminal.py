"""Tests for agent-terminal `hermes app clone spec|compare`, access control, and clone_source linking."""

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

from hermes_cli import app_clone_api, app_clone_cmd, app_clone_compare, app_clone_spec
from hermes_cli import principal_ticket as pt
from hermes_cli import project_templates, projects_db
from hermes_cli.app_clone_store import AppCloneStore, EvidenceStore
from hermes_cli.projects_links_apps import CLONE_SOURCE_LINK_KIND

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "rea-evidence"


def _load_tools_cli():
    path = REPO_ROOT / "deploy" / "hermes-tools-cli"
    loader = importlib.machinery.SourceFileLoader("hermes_tools_cli_clone_test", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _seed_clone(
    tmp_path: Path,
    *,
    requester: str = "user_alice",
    project: str | None = None,
    source_url: str = "https://example.com/",
) -> tuple[AppCloneStore, EvidenceStore, dict]:
    store = AppCloneStore(tmp_path / "clones.db")
    ev_store = EvidenceStore(tmp_path / "clones")
    rec = store.create(
        requester=requester,
        source_urls=[source_url],
        allowed_origins=["https://example.com"],
        permission_statement="I own this site.",
        project=project,
    )
    raw_bytes = (FIXTURES_DIR / "browser-scenario-orig.bundle.json").read_bytes()
    _, raw_digest = ev_store.write_raw(rec.id, "browser-scenario-orig.bundle.json", raw_bytes)
    store.record_evidence_digest(rec.id, "raw/browser-scenario-orig.bundle.json", raw_digest)
    derived_bytes = (FIXTURES_DIR / "js-app-struct.bundle.json").read_bytes()
    _, d_digest = ev_store.write_artifact(rec.id, "derived", "js-app-struct.bundle.json", derived_bytes)
    store.record_evidence_digest(rec.id, "derived/js-app-struct.bundle.json", d_digest)
    return store, ev_store, rec.to_dict()


def _set_agent_ticket(monkeypatch, home: Path, user_id: str, *, task_id: str | None = None) -> None:
    monkeypatch.setenv("HERMES_HOME", str(home))
    ticket = pt.issue(user_id, ttl_seconds=300)
    monkeypatch.setenv(pt.ENV_VAR, ticket)
    monkeypatch.setenv("HERMES_TOOLS_CLI", "app clone spec")
    if task_id is not None:
        monkeypatch.setenv("HERMES_KANBAN_TASK", task_id)
    else:
        monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)


# ---------------------------------------------------------------------------
# 1. deploy/hermes-tools-cli --app-dir restriction
# ---------------------------------------------------------------------------


def test_tools_cli_check_app_dir_restricts_to_tools_root(tmp_path: Path):
    cli = _load_tools_cli()
    home = tmp_path / "hermes-home"
    tools_root = home / "tools"
    demo_app = tools_root / "demo-app"
    demo_app.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    escape_link = tools_root / "escape"
    escape_link.symlink_to(outside)

    # Valid app dir under <HERMES_HOME>/tools/<slug>
    cli.check_app_dir(
        ["app", "clone", "spec"],
        ["app", "clone", "spec", "clone_123", "--app-dir", str(demo_app)],
        str(home),
    )
    cli.check_app_dir(
        ["app", "clone", "compare"],
        ["app", "clone", "compare", "demo-app", "--clone-id", "clone_123", f"--app-dir={demo_app}"],
        str(home),
    )

    # Refused paths: relative, .., tools root itself, clones dir, outside dir, symlink escape
    for bad in (
        "demo-app",
        str(tools_root / "demo-app" / ".." / ".." / "clones"),
        str(tools_root),
        str(home / "clones" / "clone_123"),
        str(outside),
        str(escape_link),
    ):
        with pytest.raises(cli.Refused):
            cli.check_app_dir(
                ["app", "clone", "spec"],
                ["app", "clone", "spec", "clone_123", "--app-dir", bad],
                str(home),
            )


# ---------------------------------------------------------------------------
# 2. spec export: clean-room only, no raw evidence, app-dir & symlink checks
# ---------------------------------------------------------------------------


def test_cmd_clone_spec_exports_clean_room_spec_only_and_restricts_app_dir(
    tmp_path: Path, monkeypatch
):
    home = tmp_path / ".hermes"
    app_dir = home / "tools" / "demo-clone"
    app_dir.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()

    store, ev_store, rec = _seed_clone(home, requester="user_alice")
    _set_agent_ticket(monkeypatch, home, "user_alice")

    # Happy path: exports ONLY CLONE_SPEC.md and clone-spec.json
    args = argparse.Namespace(
        clone_id=rec["id"],
        app_dir=str(app_dir),
        out=None,
        as_user="user_alice",
        json=True,
    )
    assert app_clone_spec.cmd_clone_spec(args, store=store, evidence_store=ev_store) == 0

    spec_dir = app_dir / "docs" / "clone-spec"
    exported_files = sorted(p.name for p in spec_dir.iterdir())
    assert exported_files == ["CLONE_SPEC.md", "clone-spec.json"]
    # No raw/derived evidence files leaked anywhere in app_dir
    all_rel = [str(p.relative_to(app_dir)) for p in app_dir.rglob("*") if p.is_file()]
    assert all_rel == ["docs/clone-spec/CLONE_SPEC.md", "docs/clone-spec/clone-spec.json"] or sorted(
        all_rel
    ) == ["docs/clone-spec/CLONE_SPEC.md", "docs/clone-spec/clone-spec.json"]
    # Ensure no raw evidence directory copied
    assert not (app_dir / "raw").exists()
    assert not (app_dir / "derived").exists()

    # Refused: --out is blocked from agent terminal
    out_args = argparse.Namespace(
        clone_id=rec["id"],
        app_dir=None,
        out=str(outside),
        as_user="user_alice",
        json=True,
    )
    with pytest.raises(SystemExit, match="--out"):
        app_clone_spec.cmd_clone_spec(out_args, store=store, evidence_store=ev_store)

    # Refused: --app-dir outside <HERMES_HOME>/tools
    bad_dir_args = argparse.Namespace(
        clone_id=rec["id"],
        app_dir=str(outside),
        out=None,
        as_user="user_alice",
        json=True,
    )
    with pytest.raises(SystemExit, match="--app-dir"):
        app_clone_spec.cmd_clone_spec(bad_dir_args, store=store, evidence_store=ev_store)

    # Refused: symlink at <app-dir>/docs/clone-spec pointing outside
    sym_app = home / "tools" / "sym-app"
    (sym_app / "docs").mkdir(parents=True)
    (sym_app / "docs" / "clone-spec").symlink_to(outside)
    sym_args = argparse.Namespace(
        clone_id=rec["id"],
        app_dir=str(sym_app),
        out=None,
        as_user="user_alice",
        json=True,
    )
    with pytest.raises(SystemExit, match="symlink"):
        app_clone_spec.cmd_clone_spec(sym_args, store=store, evidence_store=ev_store)


# ---------------------------------------------------------------------------
# 3. Access control: requester OR matching kanban card project
# ---------------------------------------------------------------------------


def test_spec_and_compare_enforce_requester_or_card_project_access(tmp_path: Path, monkeypatch):
    home = tmp_path / ".hermes"
    app_dir = home / "tools" / "proj-app"
    app_dir.mkdir(parents=True)

    store, ev_store, rec = _seed_clone(
        home, requester="user_alice", project="clone-example-com"
    )
    # Different user, NO matching card project -> refused for spec and compare
    _set_agent_ticket(monkeypatch, home, "user_bob")
    spec_args = argparse.Namespace(
        clone_id=rec["id"], app_dir=str(app_dir), out=None, as_user="user_bob", json=True
    )
    with pytest.raises(SystemExit, match="not found"):
        app_clone_spec.cmd_clone_spec(spec_args, store=store, evidence_store=ev_store)

    cmp_args = argparse.Namespace(
        slug="proj-app",
        clone_id=rec["id"],
        clone_capture=None,
        compare_captures=None,
        compare_screenshot=None,
        app_dir=str(app_dir),
        captured_scripts=None,
        captured_assets=None,
        brand=None,
        logo_name=None,
        owns_original=False,
        as_user="user_bob",
        json=True,
    )
    with pytest.raises(SystemExit, match="not found"):
        app_clone_compare.cmd_clone_compare(cmp_args, store=store, evidence_store=ev_store)

    # Different user WITH a kanban card belonging to the clone's project -> allowed!
    _set_agent_ticket(monkeypatch, home, "user_bob", task_id="task_123")
    monkeypatch.setattr(
        app_clone_cmd,
        "_card_project_context",
        lambda: {"project_id": "p_1", "project_slug": "clone-example-com", "task_id": "task_123"},
    )
    assert app_clone_spec.cmd_clone_spec(spec_args, store=store, evidence_store=ev_store) == 0

    # Card belonging to a DIFFERENT project -> refused!
    monkeypatch.setattr(
        app_clone_cmd,
        "_card_project_context",
        lambda: {"project_id": "p_other", "project_slug": "other-project", "task_id": "task_123"},
    )
    with pytest.raises(SystemExit, match="not found"):
        app_clone_spec.cmd_clone_spec(spec_args, store=store, evidence_store=ev_store)


# ---------------------------------------------------------------------------
# 4. compare built-in /apps-dev/<slug>/ local preview capture
# ---------------------------------------------------------------------------


def test_cmd_clone_compare_captures_local_dev_preview_automatically(
    tmp_path: Path, monkeypatch
):
    home = tmp_path / ".hermes"
    app_dir = home / "tools" / "demo-clone"
    app_dir.mkdir(parents=True)
    (app_dir / "package.json").write_text('{"name": "demo-clone"}\n', encoding="utf-8")

    store, ev_store, rec = _seed_clone(home, requester="user_alice")
    _set_agent_ticket(monkeypatch, home, "user_alice")

    # Fake REA binary and subprocess that writes a valid browser-scenario evidence bundle
    fake_rea_prefix = tmp_path / "rea"
    fake_rea_bin = fake_rea_prefix / "node_modules" / ".bin" / "rea"
    fake_rea_bin.parent.mkdir(parents=True)
    fake_rea_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_rea_bin.chmod(0o755)

    captured_scenarios: list[dict] = []

    class _FakeHelper:
        def call(self, verb: str, **spec):
            assert verb == "status"
            assert spec == {"slug": "demo-clone", "mode": "dev"}
            return {"active_state": "active", "port": 39123, "base_path": "/apps-dev/demo-clone"}

    def _fake_run_rea(argv, *, env, timeout_seconds=300, cwd=None, stdin_text=None):
        scen_path = Path(argv[2])
        out_path = Path(argv[argv.index("--evidence_output") + 1])
        scen = json.loads(scen_path.read_text(encoding="utf-8"))
        captured_scenarios.append(scen)
        sample = json.loads((FIXTURES_DIR / "browser-scenario-orig.bundle.json").read_text(encoding="utf-8"))
        # Rewrite URLs in sample evidence to the local dev origin so redirect audit passes
        text = json.dumps(sample).replace("https://127.0.0.1", "http://127.0.0.1:39123/apps-dev/demo-clone")
        text = re.sub(r"http://127\.0\.0\.1:\d+", "http://127.0.0.1:39123", text)
        out_path.write_text(text, encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, stdout='{"ok": true}', stderr="")

    monkeypatch.setattr(app_clone_cmd, "_run_rea_subprocess", _fake_run_rea)

    args = argparse.Namespace(
        slug="demo-clone",
        clone_id=rec["id"],
        clone_capture=None,
        compare_captures=None,
        compare_screenshot=None,
        app_dir=str(app_dir),
        captured_scripts=None,
        captured_assets=None,
        brand=None,
        logo_name=None,
        owns_original=False,
        as_user="user_alice",
        json=True,
    )
    rc = app_clone_compare.cmd_clone_compare(
        args,
        store=store,
        evidence_store=ev_store,
        helper=_FakeHelper(),
        config={"apps": {"clone": {"enabled": True, "rea_prefix": str(fake_rea_prefix)}}},
    )
    assert rc == 0
    assert len(captured_scenarios) == 1
    assert captured_scenarios[0]["start_url"]["url"] == "http://127.0.0.1:39123/apps-dev/demo-clone/"
    # Captured preview stored in private Evidence store under compare/, never in app_dir
    compare_artifacts = ev_store.list_artifacts(rec["id"], bucket="compare")
    assert "compare/demo-clone-dev-capture.evidence.json" in compare_artifacts
    assert "compare/demo-clone-parity-report.json" in compare_artifacts
    assert not any(app_dir.rglob("*evidence*"))

    # Refused when dev app is not running
    class _StoppedHelper:
        def call(self, verb: str, **spec):
            return {"active_state": "inactive", "port": 39123}

    with pytest.raises(SystemExit, match="hermes tool start demo-clone"):
        app_clone_compare.cmd_clone_compare(
            args,
            store=store,
            evidence_store=ev_store,
            helper=_StoppedHelper(),
            config={"apps": {"clone": {"enabled": True, "rea_prefix": str(fake_rea_prefix)}}},
        )

    # Refused when agent tries to pass --clone-capture
    args.clone_capture = "/etc/passwd"
    with pytest.raises(SystemExit, match="--clone-capture"):
        app_clone_compare.cmd_clone_compare(args, store=store, evidence_store=ev_store)


# ---------------------------------------------------------------------------
# 5. Automatic clone_source project link (created once + backfill)
# ---------------------------------------------------------------------------


def test_clone_source_link_created_once_on_project_creation_and_backfilled(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr("hermes_cli.project_templates_api._known_profiles", lambda: {"default"})

    store = AppCloneStore(tmp_path / "clones.db")
    rec = store.create(
        requester="user_alice",
        source_urls=["https://example.com/"],
        allowed_origins=["https://example.com"],
        permission_statement="I own example.com.",
        target_app_slug="example-clone",
        target_hosting="local",
    )

    slug = app_clone_api._create_project_from_clone_sync(rec)
    rec = store.set_project(rec.id, slug)

    with projects_db.connect_closing() as conn:
        proj = projects_db.get_project(conn, slug)
        assert proj is not None
        links = projects_db.get_project_links(conn, proj.id, kind=CLONE_SOURCE_LINK_KIND)
        assert len(links) == 1
        assert links[0]["ref"] == "https://example.com/"

        # Calling ensure_clone_source_link again is idempotent (still 1 link)
        assert app_clone_api.ensure_clone_source_link(rec, conn=conn) is False
        links_after = projects_db.get_project_links(conn, proj.id, kind=CLONE_SOURCE_LINK_KIND)
        assert len(links_after) == 1

    # Simulate a pre-existing clone record with a project that predates auto-linking
    with projects_db.connect_closing() as conn:
        legacy_pid = projects_db.create_project(
            conn, name="Legacy Clone", slug="legacy-clone", owner_user_id="user_alice"
        )
        legacy_rec = store.create(
            requester="user_alice",
            source_urls=["https://legacy.example.org/app"],
            allowed_origins=["https://legacy.example.org"],
            permission_statement="Owner",
            project="legacy-clone",
        )
        # Before backfill, no link exists yet
        assert projects_db.get_project_links(conn, legacy_pid, kind=CLONE_SOURCE_LINK_KIND) == []

        # Backfill creates it once
        assert app_clone_api.backfill_clone_source_links(store=store, conn=conn) == 1
        legacy_links = projects_db.get_project_links(conn, legacy_pid, kind=CLONE_SOURCE_LINK_KIND)
        assert len(legacy_links) == 1
        assert legacy_links[0]["ref"] == "https://legacy.example.org/app"

        # Second backfill is a no-op
        assert app_clone_api.backfill_clone_source_links(store=store, conn=conn) == 0
        assert len(projects_db.get_project_links(conn, legacy_pid, kind=CLONE_SOURCE_LINK_KIND)) == 1


# ---------------------------------------------------------------------------
# 6. clone-a-web-app template steps only name allowlisted commands
# ---------------------------------------------------------------------------


def test_clone_template_steps_only_name_allowlisted_hermes_commands():
    cli = _load_tools_cli()
    [tmpl] = [
        t for t in project_templates.BUILTIN_TEMPLATES
        if t["slug"] == project_templates.CLONE_WEB_APP_TEMPLATE_SLUG
    ]
    steps = tmpl["method"]["playbook"]["steps"]
    for step in steps:
        body = step["body"]
        assert "hermes projects link" not in body
        assert "--clone-capture" not in body
        # Check every `hermes <cmd> <sub> [sub2]` mentioned in step body
        for m in re.finditer(r"`hermes ([a-z]+) ([a-z]+)(?: ([a-z]+))?", body):
            cmd, sub1, sub2 = m.group(1), m.group(2), m.group(3)
            assert cmd in cli.COMMANDS, f"Step {step['key']!r} names unallowlisted command {cmd!r}"
            node = cli.COMMANDS[cmd]["subs"]
            assert sub1 in node, f"Step {step['key']!r} names unallowlisted subcommand {cmd} {sub1}"
            if "subs" in node[sub1]:
                assert sub2 in node[sub1]["subs"], (
                    f"Step {step['key']!r} names unallowlisted verb {cmd} {sub1} {sub2}"
                )
