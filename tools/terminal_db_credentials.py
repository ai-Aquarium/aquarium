"""Whether the agent's terminal may see the database credentials (F16).

``DATABASE_URL`` and the Supabase service-role key give full access to the
app database; a Supabase personal access token (``SUPABASE_ACCESS_TOKEN``)
manages every project in its account. The gateway needs them, but a shell
command the model writes does not, unless the operator wants the agent to
run database CLIs itself (``hermes promote``, ``hermes owner transfer``, the
office-documents registry script, the ``supabase`` CLI). That is what
``security.terminal_database_credentials`` turns on.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Optional

logger = logging.getLogger(__name__)

SETTING = "security.terminal_database_credentials"

GATED_ENV_VARS = frozenset({
    "DATABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "SUPABASE_SERVICE_KEY",
    "HERMES_SUPABASE_SERVICE_ROLE_KEY",
    "HERMES_DASHBOARD_SUPABASE_SERVICE_ROLE_KEY",
    "SUPABASE_ACCESS_TOKEN",
})

# Set in the agent's shell when the variables above were held back, so a
# Hermes CLI started from that shell can say why instead of failing on a
# missing DSN.
HIDDEN_MARKER = "HERMES_TERMINAL_DB_CREDENTIALS_HIDDEN"


def allowed() -> bool:
    """True only when config.yaml says ``true``; anything else hides them."""
    try:
        from hermes_cli.config import read_raw_config

        section = read_raw_config().get("security") or {}
        return isinstance(section, dict) and section.get("terminal_database_credentials") is True
    except Exception:
        return False


def is_gated(name: str) -> bool:
    return name.upper() in GATED_ENV_VARS


def hide_from(env: dict) -> None:
    """Drop the gated variables from *env* unless the setting allows them."""
    if allowed():
        env.pop(HIDDEN_MARKER, None)
        return
    for key in [k for k in env if is_gated(k)]:
        del env[key]
    env[HIDDEN_MARKER] = "1"


def hidden_hint() -> str:
    """Explanation to append to a "not configured" error, or ``""``."""
    if os.environ.get(HIDDEN_MARKER) != "1":
        return ""
    return (
        " The agent's terminal does not get DATABASE_URL, "
        "SUPABASE_SERVICE_ROLE_KEY or SUPABASE_ACCESS_TOKEN by default. To let the agent run this, an "
        f"operator sets {SETTING}: true in config.yaml "
        f"(hermes config set {SETTING} true). Usually you don't need them: "
        "load the aquarium-data skill for the per-person tools and commands "
        "that do this work. Do not look for the credentials anywhere else; if "
        "no tool fits, tell the person what you could not do and stop."
    )


# --- Credential hunting -----------------------------------------------------
#
# With the credentials held back, a model that wanted them has been seen to go
# looking: reading .env and credential-store code, dumping process
# environments, guessing Postgres passwords. Every such command gets a notice
# saying the gap is deliberate; after HUNT_LIMIT of them in one session, the
# terminal refuses further ones without running them.

HUNT_LIMIT = 3

_GATED_NAMES = "|".join(sorted(GATED_ENV_VARS))

# Commands that reach for the held-back credentials or for where they live.
_HUNT_COMMAND = re.compile(
    r"\b(?:" + _GATED_NAMES + r")\b"
    r"|/proc/(?:\d+|self|\$\w+|\*)/environ"
    r"|credentials-materialized"
    r"|credential_store\.py"
    r"|\.pgpass\b|pg_service\.conf"
    r"|(?:hermes-home[\w-]*|HERMES_HOME\}?)/\.env\b"
    r"|\bapp_prod\.credentials\b",
    re.IGNORECASE,
)

# Output that shows a database login was attempted and refused.
_HUNT_OUTPUT = re.compile(
    r"password authentication failed for user"
    r"|tenant/user \S+ not found"
    r"|no tenant identifier provided",
    re.IGNORECASE,
)

HUNT_NOTICE = (
    "The database credentials are held back from this terminal on purpose "
    f"({SETTING} is off). This is a security boundary, not a problem to work "
    "around: do not look for them in .env files, config, process "
    "environments, other scripts, internal APIs, or by guessing passwords. "
    "Load the aquarium-data skill and use its per-person tools. If none fits, "
    "tell the person what you could not do and stop."
)

_hunts: dict = {}
_hunts_lock = threading.Lock()


def _hiding() -> bool:
    return not allowed()


def looks_like_hunting(command: str, output: str = "") -> bool:
    """Whether *command* (or what it printed) reaches for the held-back credentials."""
    return bool(
        (command and _HUNT_COMMAND.search(command))
        or (output and _HUNT_OUTPUT.search(output))
    )


def refuse_hunting(command: str, session_key: str) -> Optional[str]:
    """A refusal for *command* once this session has hunted HUNT_LIMIT times, else ``None``."""
    if not command or not _HUNT_COMMAND.search(command) or not _hiding():
        return None
    with _hunts_lock:
        count = _hunts.get(session_key or "default", 0)
    if count < HUNT_LIMIT:
        return None
    logger.warning(
        "terminal: refused credential-hunting command in session %s (%d earlier)",
        session_key or "default", count,
    )
    return (
        "Refused without running: this session has already tried "
        f"{count} times to reach the database credentials. " + HUNT_NOTICE
    )


def note_hunting(command: str, output: str, session_key: str) -> Optional[str]:
    """Count a hunting command for the session and return the notice for its result."""
    if not looks_like_hunting(command, output) or not _hiding():
        return None
    with _hunts_lock:
        key = session_key or "default"
        _hunts[key] = _hunts.get(key, 0) + 1
        count = _hunts[key]
    logger.warning(
        "terminal: credential-hunting command %d in session %s", count, key,
    )
    return HUNT_NOTICE

