"""A unit shipped for every box must start on every box. Each box has one
HERMES_HOME (``/opt/data/hermes-home`` or ``/opt/data/hermes-home-staging``),
and systemd refuses to start a unit whose sandbox path is missing
(226/NAMESPACE), so home paths in a unit's sandbox lists must be optional
(``-`` prefix)."""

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
