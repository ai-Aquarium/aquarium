"""google-workspace SKILL.md points chat at the gateway tool, never at tokens."""

from __future__ import annotations

import re
from pathlib import Path

from agent.skill_utils import parse_frontmatter

SKILL = Path(__file__).resolve().parents[2] / "skills/productivity/google-workspace"


def _skill():
    return parse_frontmatter(SKILL.joinpath("SKILL.md").read_text(encoding="utf-8"))


def test_description_is_short():
    fm, _ = _skill()
    assert len(fm["description"]) <= 60 and fm["description"].endswith(".")


def test_documents_every_tool_action_with_the_real_tool_name():
    from tools.google_workspace_tool import ACTIONS, SCHEMA

    _, body = _skill()
    assert f"`{SCHEMA['name']}`" in body
    for action in ACTIONS:
        assert f"`{action}`" in body, action


def test_chat_path_never_points_at_tokens_or_the_database():
    _, body = _skill()
    assert "$GAPI" not in body and "$GSETUP" not in body
    for forbidden in ("DATABASE_URL", "app_prod.credentials", "google_token.json"):
        for para in body.split("\n\n"):
            if forbidden in para:
                assert re.search(r"\b(not|never)\b", para, re.I), para


def test_modern_section_order():
    _, body = _skill()
    order = ["When to Use", "Prerequisites", "How to Run", "Quick Reference",
             "Procedure", "Pitfalls", "Verification"]
    found = [h for h in re.findall(r"^## (.+)$", body, re.M) if h in order]
    assert found == order


def test_cli_fallback_reference_exists():
    _, body = _skill()
    assert "references/cli.md" in body
    assert SKILL.joinpath("references/cli.md").is_file()
