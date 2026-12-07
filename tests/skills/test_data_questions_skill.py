"""Standards tests for the bundled data-questions skill (SKILL.md only)."""

import re
from pathlib import Path

from hermes_cli import app_data

SKILL = Path(__file__).resolve().parents[2] / "skills" / "data-science" / "data-questions" / "SKILL.md"


def _read() -> str:
    return SKILL.read_text(encoding="utf-8")


def test_frontmatter_name_and_description():
    content = _read()
    name = re.search(r"^name: (.+)$", content, re.MULTILINE)
    description = re.search(r"^description: (.+)$", content, re.MULTILINE)
    assert name and name.group(1).strip() == "data-questions"
    assert description, "description is required"
    text = description.group(1).strip().strip('"')
    assert len(text) <= 60, len(text)
    assert text.endswith(".")


def test_modern_sections_in_order():
    content = _read()
    sections = (
        "# Data Questions Skill",
        "## When to Use",
        "## Prerequisites",
        "## How to Run",
        "## Quick Reference",
        "## Procedure",
        "## Pitfalls",
        "## Verification",
    )
    positions = [content.find(s) for s in sections]
    assert all(p >= 0 for p in positions), dict(zip(sections, positions))
    assert positions == sorted(positions)


def test_names_every_app_area_the_tool_offers():
    content = _read()
    for area in app_data.schema():
        assert f"`{area}`" in content, f"skill does not name area {area}"


def test_documents_the_columns_it_names_for_each_area():
    content = _read()
    schema = app_data.schema()
    rows = re.findall(r"^\| `([a-z_]+)`[^|]*\| (.+) \|$", content, re.MULTILINE)
    documented = {area: cols for area, cols in rows if area in schema}
    assert documented, "quick reference table lists no areas"
    for area, cols in documented.items():
        for col in re.findall(r"`([a-z_]+)`", cols):
            if not col.endswith("_") and col != "app_describe":
                assert col in schema[area] or col in {"to", "cc", "folder", "is_group", "media_type"}, (area, col)


def test_says_to_use_site_db_and_never_database_keys():
    content = _read()
    assert "`site_db`" in content
    for action in ("app_describe", "app_query"):
        assert action in content
    assert "Never" in content and "DATABASE_URL" in content
    assert "`rag_search`" in content
    assert str(app_data.CHUNK_TEXT_CHARS) in content
