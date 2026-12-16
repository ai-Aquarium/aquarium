"""Where a cron job's ``script`` may live, and which user runs it.

Owner-placed scripts live in ``<HERMES_HOME>/scripts/`` and run as the
gateway's own user. When ``terminal.run_as`` names a separate user (the
agent's terminal runs as ``hermes-tools``), the agent cannot write to that
folder, and must not: anything there runs with the gateway's rights. Such a
box also accepts the full path of a script in ``<HERMES_HOME>/workspaces/``;
it runs as the ``terminal.run_as`` user, so a scheduled script never has more
access than the agent's own terminal.
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path
from typing import Optional


def scripts_dir() -> Path:
    from hermes_constants import get_hermes_home

    return get_hermes_home() / "scripts"


def workspaces_dir() -> Path:
    from hermes_constants import get_hermes_home

    return get_hermes_home() / "workspaces"


def agent_user() -> str:
    """The ``terminal.run_as`` user, or ``""`` when the agent runs as us."""
    try:
        from tools import terminal_user

        return terminal_user.configured_user()
    except Exception:
        return ""


def workspace_script(raw: str) -> Optional[Path]:
    """Resolved path when *raw* names a script in the agent's workspaces.

    Only on boxes with ``terminal.run_as`` set, and only for an absolute path
    that still lies inside ``<HERMES_HOME>/workspaces/`` once symlinks are
    resolved. ``None`` otherwise.
    """
    raw = (raw or "").strip()
    if not raw.startswith("/") or not agent_user():
        return None
    root = workspaces_dir().resolve()
    path = Path(raw).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def where_scripts_go() -> str:
    """One sentence naming the folder(s) a cron script may live in."""
    owner = f"Owner scripts go in {scripts_dir()}/ and are named by filename only."
    if agent_user():
        return (
            f"{owner} A script you write yourself must instead be saved under "
            f"{workspaces_dir()}/ and given by its full path; it runs as "
            f"{agent_user()!r}, like your terminal."
        )
    return f"Scripts go in {scripts_dir()}/ and are named by filename only."


def run_preview(raw: str) -> str:
    """The command the scheduler will run for *raw*, and as which user."""
    path = workspace_script(raw)
    user = agent_user() if path is not None else ""
    if path is None:
        candidate = Path((raw or "").strip()).expanduser()
        path = candidate if candidate.is_absolute() else scripts_dir() / candidate
    if not user:
        try:
            user = getpass.getuser()
        except Exception:
            user = "the gateway user"
    interpreter = "bash" if path.suffix.lower() in {".sh", ".bash"} else sys.executable
    return f"{interpreter} {path} (as {user})"
