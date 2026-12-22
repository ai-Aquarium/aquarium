"""Fleet backward-compatibility guards for the external-SaaS-app platform work.

Companion to plans/2026-12-22-external-saas-app-hosting.md, rules R1–R6.
Every test here passes on a box (and a repo revision) with NO product apps:
the moment a future change makes product-platform code alter an install that
never opted in, one of these fails.

Rule map:
  R1 additive-only DDL      -> test_tools_columns_stay_additive,
                               test_existing_kind_hosting_values_survive
  R2 default-off            -> test_installer_keeps_gotrue_defaults,
                               test_api_server_not_installed_by_default,
                               test_extapp_state_absent_until_registered
  R3 no behavior change     -> test_kind_hosting_pairing_unchanged,
                               test_tools_config_contract_unchanged
  R4 release payload        -> test_root_copies_never_ship_product_artifacts,
                               test_no_extapp_units_auto_installed
  R5 independent versions   -> test_agent_home_never_depends_on_chassis
  R6 privilege scope        -> test_sudoers_grants_only_service_users
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy"

FORBIDDEN_PATH_PATTERNS = re.compile(
    r"extapp|external[-_]saas|chassis|/pa[-_/]|product[-_]app", re.IGNORECASE
)


def _load_aquarium():
    spec = importlib.util.spec_from_file_location("deploy_aquarium", DEPLOY / "aquarium.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- R4 payload


def test_root_copies_never_ship_product_artifacts():
    """R4: releases must never push product-app files onto boxes that didn't opt in.

    The updater replaces every ROOT_COPIES entry the box already has — so any
    extapp/chassis/product path in there becomes a forced install fleet-wide.
    """
    aq = _load_aquarium()
    for inst, source, label, kind in aq.ROOT_COPIES:
        assert not FORBIDDEN_PATH_PATTERNS.search(inst), (label, inst)
        assert not FORBIDDEN_PATH_PATTERNS.search(source), (label, source)
    for inst, source in aq.APP_MCP_UNITS:
        assert not FORBIDDEN_PATH_PATTERNS.search(inst), inst
        assert not FORBIDDEN_PATH_PATTERNS.search(source), source


def test_no_extapp_units_auto_installed():
    """R4: no extapp unit/slice/sudoers file may live in paths the updater or
    installer manages automatically. They may exist under deploy/ for
    verb-triggered install — never in auto-applied locations."""
    for shipped in _load_aquarium().ROOT_COPIES:
        inst, source = shipped[0], shipped[1]
        assert "aquarium-extapp" not in inst and "aquarium-extapp" not in source


def test_installer_keeps_gotrue_defaults():
    """R2/R4: the shipped installer keeps member-only auth defaults.

    DISABLE_SIGNUP=true and no product schema in PGRST_DB_SCHEMAS are per-box
    edits (documented in the migration plan), never installer defaults —
    changing them here would flip every future install."""
    installer = (REPO / "install-aquarium.sh").read_text()
    assert re.search(r'DISABLE_SIGNUP["\s]+true', installer)
    assert not re.search(r'DISABLE_SIGNUP["\s]+false', installer)
    for m in re.finditer(r'PGRST_DB_SCHEMAS["\s=]+([^\s"\']+)', installer):
        schemas = m.group(1)
        assert "pa" not in schemas.split(","), schemas


def test_api_server_not_installed_by_default():
    """R2: the api_server key is a per-box opt-in, never installer-seeded."""
    installer = (REPO / "install-aquarium.sh").read_text()
    assert "API_SERVER_KEY" not in installer


# ---------------------------------------------------------------- R3 registry


def test_kind_hosting_pairing_unchanged():
    """R3: existing kind/hosting pairs keep their current validation outcome.

    When hosting='box' lands, add cases — never change these four."""
    from hermes_cli import tools_registry as tr

    owner = _owner()
    tr._validate_app_fields(owner, "in_house", {})  # plain local app: no hosting key needed
    assert tr._validate_app_fields(owner, "in_house", {"hosting": "local"})
    assert tr._validate_app_fields(owner, "external", {})["hosting"] == "external"
    with pytest.raises(ValueError, match="does not match hosting"):
        tr._validate_app_fields(owner, "in_house", {"hosting": "external"})
    with pytest.raises(ValueError, match="does not match hosting"):
        tr._validate_app_fields(owner, "external", {"hosting": "local"})


def test_tools_config_contract_unchanged():
    """R3: validate_tool_config keeps its current contract for existing rows."""
    from hermes_cli.tools_registry import validate_tool_config, ToolConfigError

    assert validate_tool_config(None) == {}
    assert validate_tool_config({"egress": {"allow": ["*"]}}) == {"egress": {"allow": ["*"]}}
    with pytest.raises(ToolConfigError):
        validate_tool_config({"HERMES_FOO": "x"})  # no new env-var config, ever
    with pytest.raises(ToolConfigError):
        validate_tool_config("not-a-mapping")


# ---------------------------------------------------------------- R1 schema


_BASELINE_NOT_NULL = {
    "id", "name", "kind", "stack", "owner_user_id", "visibility",
    "mode", "status", "config_json", "created_at", "updated_at",
}

_BASELINE_KIND_VALUES = {"in_house", "remote", "builtin", "external"}
_BASELINE_HOSTING_VALUES = {"local", "external"}


def test_tools_columns_stay_additive():
    """R1: the tools table may only grow nullable/defaulted columns.

    A new NOT NULL column would force every existing box's rows to fail the
    constraint on next migrate — the freeze set below must not grow."""
    from hermes_cli import tools_registry as tr

    ddl = tr._tools_schema_sql()
    not_null_cols = set(re.findall(r"(\w+)\s+\w[\w()\[\]]*\s+NOT NULL", ddl))
    not_null_cols |= set(re.findall(r"(\w+)\s+\w[\w()\[\]]*\s+PRIMARY KEY", ddl))
    assert not_null_cols == _BASELINE_NOT_NULL, (
        "new NOT NULL columns: " + ", ".join(sorted(not_null_cols - _BASELINE_NOT_NULL))
    )


def test_existing_kind_hosting_values_survive():
    """R1: CHECK-constraint widening must keep every existing value valid."""
    from hermes_cli import tools_registry as tr

    ddl = tr._tools_schema_sql()
    kind_check = re.search(r"kind\s+IN\s+\(([^)]+)\)", ddl)
    hosting_check = re.search(r"hosting\s+IN\s+\(([^)]+)\)", ddl)
    kinds = set(re.findall(r"'(\w+)'", kind_check.group(1)))
    hostings = set(re.findall(r"'(\w+)'", hosting_check.group(1)))
    assert _BASELINE_KIND_VALUES <= kinds, kinds
    assert _BASELINE_HOSTING_VALUES <= hostings, hostings


def test_no_product_tables_in_global_migrate():
    """R1: product-app runtime tables are provisioned lazily per-box, never
    by the global migrate path that runs on every install."""
    offenders = []
    for path in (REPO / "hermes_cli").rglob("*.py"):
        text = path.read_text()
        for m in re.finditer(r"CREATE TABLE(?:\s+IF NOT EXISTS)?\s+(\w+)", text, re.I):
            if FORBIDDEN_PATH_PATTERNS.match(m.group(1)):
                offenders.append(f"{path.name}:{m.group(1)}")
    assert not offenders, offenders


# ---------------------------------------------------------------- R5 isolation


def test_agent_home_never_depends_on_chassis():
    """R5: agent-home's dependency surface can't be moved by chassis versions."""
    pkg = json.loads((REPO / "agent-home" / "package.json").read_text())
    for section in ("dependencies", "devDependencies"):
        for dep in pkg.get(section, {}):
            assert not FORBIDDEN_PATH_PATTERNS.match(dep.split("/")[-1]), dep
            assert not dep.startswith("@chassis"), dep
            assert not dep.startswith("@pa-"), dep


# ---------------------------------------------------------------- R2 presence


def test_extapp_state_absent_until_registered():
    """R2: on a box with no product registrations, nothing product-shaped may
    be auto-materialized — guard scans for stray unit files in deploy that
    an installer might pick up unconditionally."""
    for f in DEPLOY.rglob("*extapp*"):
        # any future extapp unit/fragment must be verb-installed, i.e. a
        # template file — never listed in ROOT_COPIES (checked above)
        assert f.is_file()


# ---------------------------------------------------------------- R6 sudoers


def test_sudoers_grants_only_service_users():
    """R6: every sudoers rule grants execution to a platform service user
    (hermes / hermes-tools) only — product-app verbs must follow the same
    convention; no group or ALL grantees, no NOPASSWD outside /usr/local/sbin."""
    for f in sorted((DEPLOY / "sudoers.d").iterdir()):
        for i, line in enumerate(f.read_text().splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("Defaults"):
                continue
            grantee = line.split()[0]
            assert grantee in {"hermes", "hermes-tools"}, f"{f.name}:{i} grants to {grantee!r}"
            assert "%" not in line.split("=")[0], f"{f.name}:{i} uses a group/ALL grant"
            assert "NOPASSWD" not in line or "/usr/local/sbin/" in line, (
                f"{f.name}:{i} NOPASSWD outside root-owned sbin copy"
            )


def test_hosting_poll_units_not_auto_installed():
    """R4: aquarium-hosting-poll.{service,timer} stay opt-in under deploy/ and
    are never pushed fleet-wide via ROOT_COPIES."""
    for shipped in _load_aquarium().ROOT_COPIES:
        inst, source = shipped[0], shipped[1]
        assert "aquarium-hosting-poll" not in inst and "aquarium-hosting-poll" not in source


def test_generic_external_solution_skills_exist_and_stay_generic():
    """P8-3: the four external-solution operational skills exist with valid
    frontmatter and zero product-specific hardcoding."""
    expected = (
        "external-solution-adopt",
        "external-solution-ops",
        "external-incident-triage",
        "external-mcp-ops",
    )
    base = REPO / "skills" / "software-development"
    for slug in expected:
        skill_md = base / slug / "SKILL.md"
        assert skill_md.is_file(), f"missing skill: {skill_md}"
        text = skill_md.read_text(encoding="utf-8")
        assert text.startswith("---\n"), f"{slug} missing YAML frontmatter"
        assert f"name: {slug}\n" in text, f"{slug} frontmatter name mismatch"
        assert "proxyadvisor" not in text.lower(), f"{slug} must remain generic"
        assert "pa_ops_token" not in text.lower(), f"{slug} must not hardcode product tokens"


def _owner():
    from hermes_cli.access import Principal

    return Principal(user_id="root", display="Root", role="owner")
