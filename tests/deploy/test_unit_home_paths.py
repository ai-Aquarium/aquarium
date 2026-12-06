"""A unit shipped for every box must start on every box. Each box has one
HERMES_HOME (``/opt/data/hermes-home`` or ``/opt/data/hermes-home-staging``),
and systemd refuses to start a unit whose sandbox path is missing
(226/NAMESPACE), so home paths in a unit's sandbox lists must be optional
(``-`` prefix). The same goes for the app settings file, whose name
differs by box layout and which holds the database address."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
UNITS = sorted((REPO / "deploy").glob("*.service"))
SANDBOX_LIST = re.compile(
    r"^(?:ReadWritePaths|ReadOnlyPaths|InaccessiblePaths|ExecPaths|NoExecPaths)=(?P<paths>.*)$",
    re.M,
)
HOME = re.compile(r"^/opt/data/hermes-home(?:-[\w-]+)?/?$")


def _home_entries():
    for unit in UNITS:
        for match in SANDBOX_LIST.finditer(unit.read_text()):
            for entry in match.group("paths").split():
                path = entry.lstrip("-+")
                if HOME.match(path):
                    yield unit.name, entry


def test_units_reference_a_home():
    assert any(True for _ in _home_entries())


@pytest.mark.parametrize(("unit", "entry"), list(_home_entries()))
def test_home_sandbox_paths_are_optional(unit, entry):
    assert entry.startswith("-"), (
        f"{unit}: {entry} must be '-{entry}' — a box without that home "
        "fails the unit with 226/NAMESPACE"
    )


HOME_ENV = "EnvironmentFile=-/etc/aquarium/hermes-home.env"
APP_ENVS = (
    "EnvironmentFile=-/opt/data/hermes.env",
    "EnvironmentFile=-/opt/data/hermes-staging.env",
)
HOME_UNITS = [unit for unit in UNITS if HOME_ENV in unit.read_text()]


def test_units_load_the_home_override():
    assert HOME_UNITS


@pytest.mark.parametrize("unit", HOME_UNITS, ids=lambda unit: unit.name)
def test_home_units_load_the_app_settings_before_the_home_override(unit):
    lines = unit.read_text().splitlines()
    for app_env in APP_ENVS:
        assert app_env in lines, f"{unit.name} must load {app_env}"
        assert lines.index(app_env) < lines.index(HOME_ENV), (
            f"{unit.name}: {app_env} must come before {HOME_ENV} so the override wins"
        )


DB_UNITS = [unit for unit in UNITS if APP_ENVS[0] in unit.read_text().splitlines()]


def test_units_load_the_database_address():
    assert DB_UNITS


@pytest.mark.parametrize("unit", DB_UNITS, ids=lambda unit: unit.name)
def test_database_units_hide_home_with_an_empty_tmpfs(unit):
    # libpq stats ~/.postgresql/postgresql.key on connect. ProtectHome=yes makes
    # that EACCES (fatal) when the service user's home is under /home, as on
    # installer-built boxes; an empty tmpfs makes it ENOENT (skipped).
    assert "ProtectHome=yes" not in unit.read_text().splitlines(), (
        f"{unit.name} loads the database address, so it needs ProtectHome=tmpfs"
    )
