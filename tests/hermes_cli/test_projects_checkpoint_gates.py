"""Named phase gate metadata (gate_name, gate_criteria) on playbook checkpoints.

Verifies:
- optional gate_name and gate_criteria validation & omission when absent/blank;
- preservation across save/draft/rebase, project duplication, and templates;
- checkpoint_wait_info returns gate_name/gate_criteria (and None for legacy
  checkpoints) while keeping project_runs.status == 'running';
- notify_if_awaiting_checkpoint formats named gates + criteria and stays
  fail-open when the approval store is unavailable;
- projects_api._checkpoint_wait_payload and _mark_checkpoint_holds surface
  gate_name and gate_criteria cleanly.
"""

from __future__ import annotations

import pytest

from hermes_cli import (
    kanban_db,
    project_templates,
    projects_api,
    projects_db,
    projects_run,
)


GUIDE_CFG = {
    "max_skills": 5,
    "guidance_max_directives": 20,
    "guidance_max_chars": 4000,
    "brief_max_chars": 1200,
}


class _RecordingApprovalStore:
    def __init__(self):
        self.calls: list[dict] = []

    async def initialize(self):
        pass

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return object()


@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(tmp_path / "projects.db"))
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "kanban.db"))
    recorder = _RecordingApprovalStore()
    monkeypatch.setattr("hermes_cli.datastore.get_store", lambda *a, **k: object())
    monkeypatch.setattr(
        projects_run,
        "_approval_store",
        lambda app_store, *, config: recorder,
    )
    monkeypatch.setattr(
        projects_run,
        "_enabled_toolsets_for_profile",
        lambda profile: ["research", "web"],
    )
    monkeypatch.setattr(
        projects_run,
        "_available_skill_names",
        lambda profile: ["digest"],
    )
    monkeypatch.setattr(
        projects_run, "projects_runtime_config", lambda: dict(GUIDE_CFG)
    )
    return recorder


def _make_active_project(conn, *, owner="leo", autonomy="supervised"):
    pid = projects_db.create_full_project(
        conn,
        goal="Ship a clean release with phase gates",
        description="End-to-end release pipeline with human sign-off gates.",
        owner_user_id=owner,
        cadence="one_off",
        autonomy=autonomy,
    )
    projects_db.add_project_profile(conn, project_id=pid, profile="default", role="host")
    projects_db.add_project_member(conn, project_id=pid, user_id=owner, role="lead")
    projects_db.add_project_output(
        conn,
        project_id=pid,
        title="Release package",
        spec="Signed build",
        required=True,
    )
    projects_db.update_project_fields(conn, pid, {"max_in_progress": 4})
    projects_db.set_project_status(conn, pid, "active")
    return projects_db.get_project(conn, pid)


def test_validate_playbook_steps_accepts_and_normalizes_gate_metadata():
    steps = projects_db.validate_playbook_steps(
        [
            {
                "key": "design",
                "title": "Draft the design",
                "checkpoint": True,
                "gate_name": "  Design Sign-off  ",
                "gate_criteria": "  - Wireframes approved\n- Copy reviewed  ",
            },
            {
                "key": "legacy",
                "title": "Legacy checkpoint",
                "depends_on": ["design"],
                "checkpoint": True,
            },
            {
                "key": "blank",
                "title": "Blank gate fields",
                "depends_on": ["legacy"],
                "checkpoint": True,
                "gate_name": "   ",
                "gate_criteria": "",
            },
        ]
    )
    assert steps[0]["gate_name"] == "Design Sign-off"
    assert steps[0]["gate_criteria"] == "- Wireframes approved\n- Copy reviewed"
    assert "gate_name" not in steps[1]
    assert "gate_criteria" not in steps[1]
    assert "gate_name" not in steps[2]
    assert "gate_criteria" not in steps[2]


@pytest.mark.parametrize(
    "bad_step,field",
    [
        ({"key": "a", "title": "A", "checkpoint": True, "gate_name": 123}, "gate_name"),
        (
            {"key": "a", "title": "A", "checkpoint": True, "gate_criteria": ["x"]},
            "gate_criteria",
        ),
    ],
)
def test_validate_playbook_steps_rejects_non_string_gate_metadata(bad_step, field):
    with pytest.raises(ValueError, match=field):
        projects_db.validate_playbook_steps([bad_step])


def test_gate_metadata_preserved_across_draft_rebase_duplicate_and_template(stores):
    steps = [
        {
            "key": "spec",
            "title": "Write spec",
            "checkpoint": True,
            "gate_name": "Spec Review",
            "gate_criteria": "Verify scope and acceptance criteria",
        },
        {
            "key": "build",
            "title": "Build feature",
            "depends_on": ["spec"],
        },
    ]
    with projects_db.connect_closing() as conn:
        project = _make_active_project(conn)
        rev1 = projects_db.save_playbook_rev(
            conn, project_id=project.id, body="v1", steps=steps, created_by="leo"
        )
        projects_db.activate_playbook_rev(conn, project.id, rev1)

        # Draft -> patch -> save preserves gate metadata
        projects_db.put_playbook_draft(
            conn,
            project_id=project.id,
            user_id="leo",
            body="v1 draft",
            steps=steps,
        )
        projects_db.patch_playbook_draft_step(
            conn,
            project_id=project.id,
            user_id="leo",
            key="spec",
            fields={"gate_name": "Architecture Sign-off"},
        )
        draft = projects_db.get_playbook_draft(conn, project.id, "leo")
        assert draft["steps"][0]["gate_name"] == "Architecture Sign-off"
        assert draft["steps"][0]["gate_criteria"] == "Verify scope and acceptance criteria"
        rev2 = projects_db.save_playbook_draft(
            conn,
            project_id=project.id,
            user_id="leo",
            steps=projects_db.validate_playbook_steps(draft["steps"]),
        )

        # Rebase preserves gate metadata onto a new active revision
        rev3 = projects_db.save_playbook_rev(
            conn,
            project_id=project.id,
            body="v1",
            steps=[
                *steps,
                {"key": "verify", "title": "Verify build", "depends_on": ["build"]},
            ],
            created_by="leo",
            base_rev=rev1,
        )
        projects_db.activate_playbook_rev(conn, project.id, rev3)
        rebased = projects_db.rebase_playbook_rev(
            conn, project.id, rev2, created_by="leo"
        )
        assert "rev" in rebased
        rebased_pb = projects_db.get_playbook(conn, project.id, rev=rebased["rev"])
        rebased_spec = next(s for s in rebased_pb["steps"] if s["key"] == "spec")
        assert rebased_spec["gate_name"] == "Architecture Sign-off"
        assert rebased_spec["gate_criteria"] == "Verify scope and acceptance criteria"
        projects_db.activate_playbook_rev(conn, project.id, rebased["rev"])

        # Project duplication preserves gate metadata
        dup_id = projects_db.duplicate_project(
            conn, project.id, owner_user_id="leo", name="Duplicated Release"
        )
        dup_pb = projects_db.get_playbook(conn, dup_id)
        dup_spec = next(s for s in dup_pb["steps"] if s["key"] == "spec")
        assert dup_spec["gate_name"] == "Architecture Sign-off"
        assert dup_spec["gate_criteria"] == "Verify scope and acceptance criteria"

        # Template creation from project & instantiation preserve gate metadata
        tpl_id = project_templates.template_from_project(
            conn,
            project.id,
            name="Gated Release Template",
            created_by="leo",
        )
        from_tpl_id = project_templates.use_template(
            conn,
            tpl_id,
            owner_user_id="leo",
            name="From Template Release",
        )
        tpl_pb = projects_db.get_playbook(conn, from_tpl_id)
        tpl_spec = next(s for s in tpl_pb["steps"] if s["key"] == "spec")
        assert tpl_spec["gate_name"] == "Architecture Sign-off"
        assert tpl_spec["gate_criteria"] == "Verify scope and acceptance criteria"


def test_checkpoint_wait_info_and_api_payload_for_named_and_legacy_gates(stores):
    with projects_db.connect_closing() as conn, kanban_db.connect_closing() as bconn:
        # Named gate project
        p_named = _make_active_project(conn)
        rev_named = projects_db.save_playbook_rev(
            conn,
            project_id=p_named.id,
            body="Named gate",
            steps=[
                {
                    "key": "design",
                    "title": "Produce mockups",
                    "checkpoint": True,
                    "gate_name": "Design Sign-off",
                    "gate_criteria": "- Mobile & desktop layouts checked\n- Tokens match",
                },
                {"key": "ship", "title": "Implement UI", "depends_on": ["design"]},
            ],
            created_by="leo",
        )
        projects_db.activate_playbook_rev(conn, p_named.id, rev_named)
        started = projects_run.start_run(conn, bconn, project=p_named, trigger="manual")
        run = started["run"]
        assert run["status"] == "running"
        bconn.execute("UPDATE tasks SET status = 'done' WHERE id = ?", (started["cards"]["design"],))
        bconn.commit()

        cards = projects_run.run_cards_brief(conn, bconn, run)
        info = projects_run.checkpoint_wait_info(conn, p_named, run, cards)
        assert info is not None
        assert info["gate_name"] == "Design Sign-off"
        assert info["gate_criteria"] == "- Mobile & desktop layouts checked\n- Tokens match"
        # State machine invariant: run.status remains 'running'
        fresh_run = projects_db.get_project_run_by_id(conn, run["id"])
        assert fresh_run["status"] == "running"

        # API payload + brief row surfacing
        wait_payload = projects_api._checkpoint_wait_payload(conn, bconn, p_named, run, cards)
        assert wait_payload["gate_name"] == "Design Sign-off"
        assert wait_payload["gate_criteria"] == "- Mobile & desktop layouts checked\n- Tokens match"
        brief = [{"run_no": run["run_no"], "status": "running"}]
        projects_api._mark_checkpoint_holds(conn, p_named, brief)
        assert brief[0]["awaiting_continue"] is True
        assert brief[0]["gate_name"] == "Design Sign-off"
        assert brief[0]["gate_criteria"] == "- Mobile & desktop layouts checked\n- Tokens match"

        # Legacy checkpoint project (no gate_name / gate_criteria)
        p_legacy = _make_active_project(conn)
        rev_legacy = projects_db.save_playbook_rev(
            conn,
            project_id=p_legacy.id,
            body="Legacy gate",
            steps=[
                {"key": "review", "title": "Draft pricing", "checkpoint": True},
                {"key": "send", "title": "Send quote", "depends_on": ["review"]},
            ],
            created_by="leo",
        )
        projects_db.activate_playbook_rev(conn, p_legacy.id, rev_legacy)
        started_legacy = projects_run.start_run(conn, bconn, project=p_legacy, trigger="manual")
        run_legacy = started_legacy["run"]
        bconn.execute("UPDATE tasks SET status = 'done' WHERE id = ?", (started_legacy["cards"]["review"],))
        bconn.commit()

        cards_legacy = projects_run.run_cards_brief(conn, bconn, run_legacy)
        info_legacy = projects_run.checkpoint_wait_info(conn, p_legacy, run_legacy, cards_legacy)
        assert info_legacy is not None
        assert info_legacy["gate_name"] is None
        assert info_legacy["gate_criteria"] is None
        wait_legacy = projects_api._checkpoint_wait_payload(
            conn, bconn, p_legacy, run_legacy, cards_legacy
        )
        assert wait_legacy["gate_name"] is None
        assert wait_legacy["gate_criteria"] is None


def test_notify_if_awaiting_checkpoint_formats_gate_metadata_and_fails_open(
    stores, monkeypatch
):
    recorder = stores
    with projects_db.connect_closing() as conn, kanban_db.connect_closing() as bconn:
        project = _make_active_project(conn)
        rev = projects_db.save_playbook_rev(
            conn,
            project_id=project.id,
            body="Named gate notify",
            steps=[
                {
                    "key": "design",
                    "title": "Produce mockups",
                    "checkpoint": True,
                    "gate_name": "Design Sign-off",
                    "gate_criteria": "All accessibility checks pass",
                },
                {"key": "ship", "title": "Ship", "depends_on": ["design"]},
            ],
            created_by="leo",
        )
        projects_db.activate_playbook_rev(conn, project.id, rev)
        started = projects_run.start_run(conn, bconn, project=project, trigger="manual")
        run = started["run"]
        bconn.execute("UPDATE tasks SET status = 'done' WHERE id = ?", (started["cards"]["design"],))
        bconn.commit()
        kanban_db.add_comment(bconn, started["cards"]["design"], author="agent", body="Mockups ready.")

        assert projects_run.notify_if_awaiting_checkpoint(
            conn, bconn, project=project, run=run
        )
        assert len(recorder.calls) == 1
        call = recorder.calls[0]
        assert "Design Sign-off" in call["title"]
        assert 'Phase gate "Design Sign-off" ("Produce mockups")' in call["body"]
        assert "Gate criteria:\nAll accessibility checks pass" in call["body"]
        assert "Mockups ready." in call["body"]

        # Fail-open when approval store is unavailable
        def _boom(*a, **k):
            raise RuntimeError("approval store unavailable")

        monkeypatch.setattr(projects_run, "_open_approval_store", _boom)
        assert (
            projects_run.notify_if_awaiting_checkpoint(
                conn, bconn, project=project, run=run
            )
            is True
        )


def test_change_draft_carries_forward_saved_gate_metadata():
    from hermes_cli import projects_changes_api

    base_steps = [
        {
            "key": "design",
            "title": "Produce mockups",
            "checkpoint": True,
            "gate_name": "Design Sign-off",
            "gate_criteria": "- Check mobile\n- Check contrast",
        },
        {
            "key": "qa",
            "title": "Run QA",
            "checkpoint": True,
            "gate_name": "QA Gate",
            "gate_criteria": "All tests pass",
        },
    ]
    draft_steps = [
        {"key": "design", "title": "Produce mockups v2", "checkpoint": True},
        {"key": "qa", "title": "Run QA", "checkpoint": False},
        {
            "key": "release",
            "title": "Release",
            "checkpoint": True,
            "gate_name": "Launch Gate",
        },
    ]
    merged = projects_changes_api._carry_forward_gate_metadata(draft_steps, base_steps)
    assert merged[0]["gate_name"] == "Design Sign-off"
    assert merged[0]["gate_criteria"] == "- Check mobile\n- Check contrast"
    assert "gate_name" not in merged[1]
    assert "gate_criteria" not in merged[1]
    assert merged[2]["gate_name"] == "Launch Gate"

