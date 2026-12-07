"""The aquarium-data skill only points at tools, areas and commands that exist."""

import importlib.machinery
import importlib.util
import re
import shlex
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / "skills" / "data-science" / "aquarium-data" / "SKILL.md"


def _read() -> str:
    return SKILL.read_text(encoding="utf-8")


def _cli():
    path = REPO / "deploy" / "hermes-tools-cli"
    loader = importlib.machinery.SourceFileLoader("hermes_tools_cli_skill", str(path))
    spec = importlib.util.spec_from_loader("hermes_tools_cli_skill", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_frontmatter_name_and_description():
    content = _read()
    name = re.search(r"^name: (.+)$", content, re.MULTILINE)
    description = re.search(r"^description: (.+)$", content, re.MULTILINE)
    assert name and name.group(1).strip() == "aquarium-data"
    assert description
    text = description.group(1).strip()
    assert len(text) <= 60, len(text)
    assert text.endswith(".")


def test_modern_sections_in_order():
    content = _read()
    sections = ["# Aquarium Data Skill", "## When to Use", "## Prerequisites", "## How to Run",
                "## Quick Reference", "## Procedure", "## Pitfalls", "## Verification"]
    positions = [content.index(s) for s in sections]
    assert positions == sorted(positions)


def test_every_hermes_command_it_names_is_on_the_terminal_allowlist():
    cli = _cli()
    commands = re.findall(r"`?hermes ((?:[a-z-]+ ?)+)", _read())
    assert commands
    for words in commands:
        argv = shlex.split(words)
        path, node = [], {"subs": cli.COMMANDS}
        for word in argv:
            if "subs" not in node:
                break
            assert word in node["subs"], f"hermes {' '.join(path + [word])} is not allowed"
            path.append(word)
            node = node["subs"][word]


def test_every_site_db_action_and_area_it_names_exists():
    from hermes_cli import app_data
    from tools import site_db_tool

    content = _read()
    for action in ("app_describe", "app_query", "admin_query"):
        assert f"`{action}`" in content
        assert action in site_db_tool.ACTIONS
    areas = set(app_data.schema())
    for name in re.findall(r"`(inbox|files|todos|goals|knowledge_documents|knowledge_chunks)`",
                           content):
        assert name in areas, name
