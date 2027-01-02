#!/usr/bin/python3 -I
"""aquarium — the root-only admin command for an Aquarium server.

Installed as /usr/local/sbin/aquarium (root:root 0755) by install-aquarium.sh and
refreshed from each verified release. It is stdlib-only and never imports code
from the app tree as root; anything that needs the app's own code runs as the
service user through ``python -m hermes_cli.aquarium_probe``.

    aquarium status                          what is installed and running
    aquarium update [--version vX.Y.Z | --channel stable|beta]
    aquarium backup [--to DIR]               encrypted backup (database, data, settings)
    aquarium restore <file> [--test] [--yes] put a backup back (or only test it)
    aquarium doctor [--json]                 health checks with a plain-language fix each
    aquarium logs [service] [-n N] [-f]
    aquarium fleet <status|job|switch|probe>   managed boxes (fleet.json; for the dashboard)
    aquarium migrate-layout [--dry-run | --yes | --undo]
    aquarium uninstall [--yes] [--purge-data]

Layout (release layout):
    /opt/aquarium/releases/<version>   root-owned, read-only to the service user
    /opt/aquarium/current              -> releases/<version>
    /opt/data/hermes-agent             -> /opt/aquarium/current (old path kept working)
    /etc/aquarium/*.env                env files, root 0600 (systemd reads them as root)
    /etc/aquarium/aquarium.conf        settings for this command (KEY=VALUE, optional)
    /etc/aquarium/backup.key           backup passphrase, root 0600 — keep a copy off the server
    /var/backups/aquarium/             encrypted backups, root 0700

AQUARIUM_TEST_PREFIX (tests only) puts every absolute path under a fake root.
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import contextlib
import datetime as _dt
import errno
import fcntl
import gzip
import hashlib
import hmac
import importlib.machinery
import importlib.util
import http.client
import io
import json
import os
import pwd
import re
import secrets
import shutil
import signal
import socket
import stat
import sqlite3
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------- paths


def P(path: str) -> Path:
    """An absolute on-box path, under the fake root when tests set one."""
    return Path(os.environ.get("AQUARIUM_TEST_PREFIX", "") + path)


def test_mode() -> bool:
    return bool(os.environ.get("AQUARIUM_TEST_PREFIX"))


def real(path: Path) -> str:
    """The on-box path a P() path stands for (what goes into archives and units)."""
    prefix = os.environ.get("AQUARIUM_TEST_PREFIX", "")
    text = str(path)
    return text[len(prefix):] if prefix and text.startswith(prefix) else text


AQ = "/opt/aquarium"
ETC = "/etc/aquarium"
SYSTEMD = "/etc/systemd/system"
SELF_INSTALL = "/usr/local/sbin/aquarium"
VPN_HELPER = "/usr/local/sbin/hermes-vpn-helper"
CADDYFILE = "/etc/caddy/Caddyfile"
LOCK = "/run/aquarium.lock"
AUDIT_LOG = "/var/log/aquarium.log"
UV_PYTHON_DIR = "/usr/local/share/uv/python"
TOOLS_DIR = "/usr/local/lib/aquarium"  # the installer's pinned cosign lives here
ROOT_HELPERS = [  # root-run helpers `aquarium doctor` lists by name
    ("/usr/local/sbin/hermes-vpn-helper", "deploy/hermes-vpn-helper", "VPN helper"),
    ("/usr/local/sbin/hermes-wa-bridge-add", "deploy/hermes-wa-bridge-add", "WhatsApp bridge helper"),
    ("/usr/local/sbin/hermes-security-check", "deploy/hermes-security-check", "security check helper"),
]
#: Root-owned copies of files a release ships: (installed, source in the release, label, kind).
#: An upgrade replaces each one this box already has and never installs a missing one (that
#: would turn on a feature nobody set up). See root_copies() for the app runtime and self.
ROOT_COPIES = [
    *[(inst, source, label, "bin") for inst, source, label in ROOT_HELPERS],
    ("/usr/local/sbin/hermes-tools-exec", "deploy/hermes-tools-exec", "terminal helper", "bin"),
    ("/usr/local/sbin/hermes-tools-cli", "deploy/hermes-tools-cli", "terminal hermes allowlist", "bin"),
    ("/usr/local/lib/hermes-tools/bin/hermes", "deploy/hermes-tools-shim", "terminal hermes command", "bin"),
    *[(f"/etc/sudoers.d/{name}", f"deploy/sudoers.d/{name}", f"sudoers rule {name}", "sudoers") for name in (
        "hermes-tools", "hermes-vpn", "hermes-wa-bridge", "hermes-security-check", "hermes-backup",
        "aquarium-apps", "aquarium-upgrade", "aquarium-fleet")],
]
ROOT_COPY_MODE = {"bin": 0o755, "sudoers": 0o440, "unit": 0o644}
#: Units app-mcp comes with (installed, source): the exception to "never install a missing
#: copy" — an upgrade adds them on any box that runs app-mcp, and a rollback removes them.
APP_MCP_UNITS = [
    (f"{SYSTEMD}/app-mcp.service.d/50-coverage-ledger.conf", "deploy/app-mcp-ledger.conf"),
    (f"{SYSTEMD}/hermes-appmcp-hint-sweep.service", "deploy/hermes-appmcp-hint-sweep.service"),
    (f"{SYSTEMD}/hermes-appmcp-hint-sweep.timer", "deploy/hermes-appmcp-hint-sweep.timer"),
]
#: Optional sidecar units (audio-archive pipeline; see docs/deployment/local-stt.md).
#: Unlike APP_MCP_UNITS these are never force-installed: root_copies() ships an
#: entry only when its installed path already exists, so an update refreshes them
#: on a box that opted in (installer-built or set up by hand) and leaves every
#: other box alone. Like the other tracked units they carry this deployment's
#: paths verbatim — a box that moved them edits and commits its copy.
OPTIONAL_UNITS = [
    (f"{SYSTEMD}/hermes-stt.service", "deploy/hermes-stt.service"),
    (f"{SYSTEMD}/hermes-recordings-scan.service", "deploy/hermes-recordings-scan.service"),
    (f"{SYSTEMD}/hermes-recordings-scan.timer", "deploy/hermes-recordings-scan.timer"),
]
BUILD_CACHE = "/var/cache/aquarium"

VERSION_RE = re.compile(r"^v\d+\.\d+\.\d+(?:-[0-9A-Za-z][0-9A-Za-z.-]{0,40})?$")
LABEL_RE = re.compile(r"^(?:v\d+\.\d+\.\d+(?:-[0-9A-Za-z][0-9A-Za-z.-]{0,40})?|git-[0-9a-f]{7,40})$")
TARBALL = "aquarium-{version}-linux-x86_64.tar.gz"

# Must match install-aquarium.sh "Python dependencies" (a test keeps them equal).
PY_EXTRAS = "all,dev,messaging,app-push,documents,mssql,winrm,edge-tts,bedrock,sites"
PY_PINS = [
    "mcp>=1.26,<2", "websockets>=15,<16", "google-genai==2.13.0", "pymupdf==1.28.2",
    "pymysql==1.2.0", "pytesseract==0.3.13", "tabulate==0.10.0", "tornado==6.5.7", "numpy==2.4.3",
]

# Releases up to the move to ai-Aquarium were signed in the old repo; keep them installable.
LEGACY_REPOS = ("leolau/aquarium",)

DEFAULTS: Dict[str, str] = {
    "REPO": "ai-Aquarium/aquarium",
    "RELEASE_API": "",  # default https://api.github.com/repos/<REPO>
    "CHANNEL": "stable",
    # Same signer rule as install-aquarium.sh (deploy/install/lib.sh aq_release_identity):
    # this repo's release workflow, running for exactly the tag being installed.
    "RELEASE_WORKFLOW": "release.yml",
    "SIGNER_ISSUER": "https://token.actions.githubusercontent.com",
    "SERVICE_USER": "hermes",
    "DATA_ROOT": "/opt/data",
    "HERMES_HOMES": "",  # space-separated; default: HERMES_HOME of the service env files
    "SUPABASE_DIR": "/opt/data/supabase/docker",
    "DB_CONTAINER": "supabase-db",
    "BACKUP_DIR": "/var/backups/aquarium",
    "BACKUP_KEEP": "10",
    # An upgrade only backs up the changes since the newest background base backup when
    # that base is at most this old; otherwise it takes a full backup.
    "BACKUP_BASE_MAX_AGE_HOURS": "72",
    "KEEP_RELEASES": "3",
    "DASHBOARD_URL": "http://127.0.0.1:9119/",
    "AGENT_HOME_URL": "http://127.0.0.1:3100/login",
    "EMBED_URL": "http://127.0.0.1:8791/embed",
    "STT_URL": "http://127.0.0.1:8792/health",
    "HOME_DOMAIN": "",
    "DASHBOARD_DOMAIN": "",
    "HEALTH_WAIT_SECONDS": "120",
    "RESTART_SETTLE_SECONDS": "10",
    # FG-33 local apps: storage base path (decision 21) and the two apps database targets (decision 18)
    "APPS_BASE": "/var/lib/aquarium-apps",
    "APPS_DB_HOST": "127.0.0.1",
    "APPS_DB_PROD_CONTAINER": "supabase-apps-db",
    "APPS_DB_PROD_PORT": "54330",
    "APPS_DB_PROD_MEM": "512m",
    "APPS_DB_DEV_CONTAINER": "supabase-apps-dev-db",
    "APPS_DB_DEV_PORT": "54331",
    "APPS_DB_DEV_MEM": "384m",
    "APPS_DB_MAX_CONNECTIONS": "100",
    "APPS_DB_CONN_LIMIT": "5",
    # Copies in <APPS_BASE>/db-backups/ unused this many days are deleted (aquarium apps copies prune).
    "APPS_DB_COPY_KEEP_DAYS": "90",
    "APPS_DB_STATEMENT_TIMEOUT": "30s",
    "APPS_DB_CGROUP_PARENT": "aquarium-db.slice",
    "APPS_APPROVALS_SCHEMA": "app_prod",
}


class Fail(Exception):
    """A user-facing failure: message plus what to do about it."""

    def __init__(self, message: str, fix: str = "") -> None:
        super().__init__(message)
        self.fix = fix


# --------------------------------------------------------------------------- small utils


def say(text: str = "") -> None:
    print(text, flush=True)


def step(text: str) -> None:
    say(f"\n==> {text}")


def utcnow() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def audit(text: str) -> None:
    try:
        path = P(AUDIT_LOG)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{_dt.datetime.now(_dt.timezone.utc).isoformat(timespec='seconds')} {text}\n")
    except OSError:
        pass


def read_kv(path: Path) -> Dict[str, str]:
    """KEY=VALUE lines (systemd EnvironmentFile / .env style). Missing file -> {}."""
    out: Dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:]
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def load_config() -> Dict[str, str]:
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in read_kv(P(f"{ETC}/aquarium.conf")).items() if k in DEFAULTS})
    if not cfg["RELEASE_API"]:
        cfg["RELEASE_API"] = f"https://api.github.com/repos/{cfg['REPO']}"
    return cfg


def run(argv: Sequence[str], *, check: bool = True, capture: bool = True, input: Optional[bytes] = None,
        env: Optional[Dict[str, str]] = None, cwd: Optional[Path] = None, timeout: Optional[float] = None,
        as_service: Optional[str] = None) -> subprocess.CompletedProcess:
    preexec = None
    if as_service and os.geteuid() == 0:  # windows-footgun: ok — POSIX-only root admin tooling
        pw = pwd.getpwnam(as_service)

        def preexec() -> None:  # drop root before anything from the release runs
            os.setgid(pw.pw_gid)
            os.initgroups(pw.pw_name, pw.pw_gid)
            os.setuid(pw.pw_uid)
    try:
        proc = subprocess.run(
            list(argv), input=input, capture_output=capture, env=env, cwd=cwd,
            timeout=timeout, preexec_fn=preexec, check=False,
        )
    except FileNotFoundError:
        if check:
            raise Fail(f"`{argv[0]}` is not installed on this server")
        return subprocess.CompletedProcess(list(argv), 127, b"", b"")
    except subprocess.TimeoutExpired:
        if check:
            raise Fail(f"`{' '.join(argv[:3])}` did not finish in time")
        return subprocess.CompletedProcess(list(argv), 124, b"", b"")
    if check and proc.returncode != 0:
        tail = (proc.stderr or b"").decode(errors="replace").strip().splitlines()[-5:] if capture else []
        raise Fail(f"`{' '.join(str(a) for a in argv[:4])}` failed (exit {proc.returncode})"
                   + ("\n    " + "\n    ".join(tail) if tail else ""))
    return proc


def out(argv: Sequence[str], **kw) -> str:
    return run(argv, **kw).stdout.decode(errors="replace")


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def chown_tree(path: Path, user: str) -> None:
    """Give a whole tree to ``user`` (root for code, the service user for data).

    Without root (tests) ownership can't change, so this is skipped."""
    if os.geteuid() != 0:  # windows-footgun: ok — POSIX-only root admin tooling
        return
    pw = pwd.getpwnam(user)
    for root, dirs, files in os.walk(path):
        os.lchown(root, pw.pw_uid, pw.pw_gid)
        for name in dirs + files:
            os.lchown(os.path.join(root, name), pw.pw_uid, pw.pw_gid)


def drop_write_bits(path: Path) -> None:
    """Group/other may read code but never write it."""
    for root, dirs, files in os.walk(path):
        for name in [root] + [os.path.join(root, n) for n in dirs + files]:
            st = os.lstat(name)
            if not os.path.islink(name) and st.st_mode & 0o022:
                os.chmod(name, st.st_mode & ~0o022)


def write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def symlink_swap(link: Path, target: str) -> None:
    """Point ``link`` at ``target`` atomically (no moment without a link)."""
    tmp = link.with_name(f".{link.name}.tmp-{os.getpid()}")
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    os.symlink(target, tmp)
    os.replace(tmp, link)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@contextlib.contextmanager
def admin_lock() -> Iterator[None]:
    path = P(LOCK)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Fail("another `aquarium` command is already running", "Wait for it to finish and try again.")
        yield


def version_key(label: str) -> Tuple:
    m = re.match(r"^v(\d+)\.(\d+)\.(\d+)(?:-(.+))?$", label)
    if not m:
        return (-1,)
    pre = m.group(4)
    # A final release sorts above its own pre-releases.
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 1 if pre is None else 0, pre or "")


# --------------------------------------------------------------------------- state + layout


def state_path() -> Path:
    return P(f"{AQ}/state.json")


def load_state() -> Dict:
    try:
        return json.loads(state_path().read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: Dict) -> None:
    write_private(state_path(), (json.dumps(state, indent=2, sort_keys=True) + "\n").encode())


def compat_path(cfg: Dict[str, str]) -> Path:
    return P(f"{cfg['DATA_ROOT']}/hermes-agent")


def current_release() -> Optional[str]:
    link = P(f"{AQ}/current")
    try:
        return Path(os.readlink(link)).name
    except OSError:
        return None


def layout(cfg: Dict[str, str]) -> str:
    """'release', 'git' (old checkout at /opt/data/hermes-agent) or 'none'."""
    compat = compat_path(cfg)
    if compat.is_symlink() and current_release():
        return "release"
    if compat.is_dir() and not compat.is_symlink():
        return "git"
    return "none"


def code_dir(cfg: Dict[str, str]) -> Path:
    rel = current_release()
    if layout(cfg) == "release" and rel:
        return P(f"{AQ}/releases/{rel}")
    return compat_path(cfg)


# --------------------------------------------------------------------------- systemd


def systemctl(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return run(["systemctl", *args], check=check)


def enabled_units(pattern: str) -> List[str]:
    proc = systemctl("list-unit-files", pattern, "--state=enabled", "--no-legend", check=False)
    return [line.split()[0] for line in proc.stdout.decode().splitlines() if line.strip()]


def service_units() -> List[str]:
    """The long-running units an update restarts (same set as deploy/hermes-deploy.sh)."""
    units = enabled_units("hermes-*.service")
    units += [u for u in bridge_units() if u not in units]
    for extra in ("app-mcp.service", "agent-home.service"):
        if extra not in units and (enabled_units(extra) or extra == "agent-home.service"):
            units.append(extra)
    return units


def unit_text(unit: str) -> str:
    """The unit file; for a template instance (name@inst.service), the template with %i filled in."""
    try:
        return P(f"{SYSTEMD}/{unit}").read_text(encoding="utf-8")
    except OSError:
        pass
    m = re.match(r"^(.+@)(.+)(\.service)$", unit)
    if m:
        try:
            return P(f"{SYSTEMD}/{m.group(1)}{m.group(3)}").read_text(encoding="utf-8").replace("%i", m.group(2))
        except OSError:
            pass
    return ""


def unit_dropins(unit: str) -> List[Path]:
    d = P(f"{SYSTEMD}/{unit}.d")
    return sorted(d.glob("*.conf")) if d.is_dir() else []


def unit_env_files(unit: str) -> List[str]:
    """Effective EnvironmentFile= entries (with any leading '-'), drop-ins applied."""
    files: List[str] = []
    for text in [unit_text(unit)] + [p.read_text() for p in unit_dropins(unit)]:
        for line in text.splitlines():
            m = re.match(r"^\s*EnvironmentFile\s*=\s*(.*)$", line)
            if not m:
                continue
            value = m.group(1).strip()
            if not value:
                files = []
            else:
                files.extend(value.split())
    return files


def unit_session_dir(unit: str) -> Optional[str]:
    m = re.search(r"--session\s+(\S+)", unit_text(unit))
    return m.group(1) if m else None


def unit_port(unit: str) -> Optional[int]:
    text = unit_text(unit)
    m = re.search(r"--port\s+(\d+)", text)
    if m:
        return int(m.group(1))
    m = re.search(r"--port\s+\$\{?(\w+)\}?", text)  # template: port from its env file
    if not m:
        return None
    env: Dict[str, str] = {}
    for line in text.splitlines():
        e = re.match(r"^\s*Environment\s*=\s*(\w+)=(\S*)", line)
        if e:
            env[e.group(1)] = e.group(2)
    for f in unit_env_files(unit):
        env.update(read_kv(P(f.lstrip("-"))))
    value = env.get(m.group(1), "")
    return int(value) if value.isdigit() else None


def unit_log_file(unit: str) -> Optional[str]:
    m = re.search(r"^\s*StandardOutput\s*=\s*append:(\S+)", unit_text(unit), re.M)
    return m.group(1) if m else None


def restart_services(units: Sequence[str]) -> None:
    systemctl("daemon-reload")
    for unit in units:
        # app-mcp must restart on every update or new MCP tools are never registered.
        systemctl("restart", unit)


def bridge_units() -> List[str]:
    """Per-phone WhatsApp bridges: hand-made units and instances of hermes-wa-bridge@.service."""
    units = enabled_units("hermes-wa-bridge-*.service")
    proc = systemctl("list-units", "hermes-wa-bridge@*.service", "--all", "--no-legend", "--plain", check=False)
    for line in proc.stdout.decode().splitlines():
        parts = line.split()
        if parts and parts[0].endswith(".service") and "@" in parts[0] and parts[1:2] == ["loaded"]:
            if parts[0] not in units:
                units.append(parts[0])
    return units


# --------------------------------------------------------------------------- env


def service_env_files(cfg: Dict[str, str]) -> List[Path]:
    for unit in ("hermes-dashboard.service", "hermes-gateway.service"):
        files = unit_env_files(unit)
        if files:
            return [P(f.lstrip("-")) for f in files]
    return [P(f"{ETC}/hermes.env")]


def app_env(cfg: Dict[str, str], release: Path) -> Dict[str, str]:
    env: Dict[str, str] = {}
    for path in service_env_files(cfg):
        env.update(read_kv(path))
    env["PATH"] = f"{release}/.venv/bin:/usr/local/bin:/usr/bin:/bin"
    env.setdefault("HOME", "/nonexistent")
    if test_mode() and "HERMES_HOME" in env:
        env["HERMES_HOME"] = str(P(env["HERMES_HOME"]))
    return env


def hermes_homes(cfg: Dict[str, str]) -> List[str]:
    if cfg["HERMES_HOMES"].strip():
        return cfg["HERMES_HOMES"].split()
    homes: List[str] = []
    for unit in service_units() + ["hermes-dashboard.service", "hermes-gateway.service"]:
        for f in unit_env_files(unit):
            home = read_kv(P(f.lstrip("-"))).get("HERMES_HOME")
            if home and home not in homes:
                homes.append(home)
    return homes


# --------------------------------------------------------------------------- health


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):  # report 302 as 302
        return None


def http_status(url: str, *, data: Optional[bytes] = None, timeout: float = 10.0) -> Optional[int]:
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as error:
        return error.code
    except (urllib.error.URLError, OSError, ValueError):
        return None


def db_ready(cfg: Dict[str, str]) -> bool:
    return run(["docker", "exec", cfg["DB_CONTAINER"], "pg_isready", "-U", "postgres", "-h", "localhost"],
               check=False, timeout=30).returncode == 0


def health_checks(cfg: Dict[str, str], units: Sequence[str]) -> List[Tuple[str, Callable[[], bool]]]:
    """Same checks as install-aquarium.sh step 12 and PRODUCTION.md §5.7."""
    checks: List[Tuple[str, Callable[[], bool]]] = []
    for unit in units:
        checks.append((f"service {unit} active",
                       lambda u=unit: systemctl("is-active", "-q", u, check=False).returncode == 0))
    checks.append(("supabase containers healthy", lambda: run(
        ["docker", "ps", "--filter", "health=unhealthy", "-q"], check=False).stdout.strip() == b""))
    checks.append(("postgres ready", lambda: db_ready(cfg)))
    checks.append(("agent-home answers", lambda: http_status(cfg["AGENT_HOME_URL"]) == 200))
    checks.append(("dashboard answers", lambda: http_status(cfg["DASHBOARD_URL"]) in (200, 302, 401)))
    if "hermes-embed.service" in units:
        checks.append(("embedding service answers", lambda: http_status(
            cfg["EMBED_URL"], data=b'{"texts":["ok"]}', timeout=30) == 200))
    if "hermes-stt.service" in units:
        checks.append(("stt service answers",
                       lambda: http_status(cfg["STT_URL"], timeout=30) == 200))
    if cfg["HOME_DOMAIN"]:
        checks.append((f"https://{cfg['HOME_DOMAIN']}/login",
                       lambda: http_status(f"https://{cfg['HOME_DOMAIN']}/login") == 200))
    return checks


def running_units(units: Sequence[str]) -> List[str]:
    """The units that are up right now. A change is judged only on these: a unit that was
    already down before (e.g. a failed oneshot) must not turn a good update into a rollback."""
    up = [u for u in units if systemctl("is-active", "-q", u, check=False).returncode == 0]
    for u in units:
        if u not in up:
            say(f"  note: {u} was not running before this change; it is restarted but not required")
    return up


def wait_healthy(cfg: Dict[str, str], units: Sequence[str]) -> List[str]:
    """Retry until every check passes or HEALTH_WAIT_SECONDS runs out; returns failures."""
    deadline = time.monotonic() + float(cfg["HEALTH_WAIT_SECONDS"])
    time.sleep(float(cfg["RESTART_SETTLE_SECONDS"]))
    checks = health_checks(cfg, units)
    while True:
        failed = [name for name, fn in checks if not fn()]
        if not failed or time.monotonic() >= deadline:
            break
        time.sleep(min(5.0, max(0.0, deadline - time.monotonic())))
        checks = [(n, f) for n, f in checks if n in failed]
    for name, _ in health_checks(cfg, units):
        say(f"  {'FAIL' if name in failed else 'ok  '}  {name}")
    return failed


# --------------------------------------------------------------------------- releases


def api_get(url: str, timeout: float = 30.0) -> object:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "aquarium-admin"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise Fail(f"release not found ({url})", "Check the version number: `aquarium status` lists what is current.")
        raise Fail(f"GitHub answered HTTP {error.code} for {url}", "Try again in a few minutes.")
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise Fail(f"cannot reach GitHub ({error.__class__.__name__})",
                   "Check this server's internet connection and DNS, then try again.")


def pick_release(cfg: Dict[str, str], version: Optional[str], channel: Optional[str]) -> Dict:
    if version:
        if not VERSION_RE.match(version):
            raise Fail(f"'{version}' is not a version like v1.2.3")
        rel = api_get(f"{cfg['RELEASE_API']}/releases/tags/{version}")
        if not isinstance(rel, dict) or rel.get("draft"):
            raise Fail(f"release {version} is not published")
        return rel
    channel = channel or cfg["CHANNEL"]
    if channel not in ("stable", "beta"):
        raise Fail(f"unknown channel '{channel}' (use stable or beta)")
    releases = api_get(f"{cfg['RELEASE_API']}/releases?per_page=100")
    candidates = [
        r for r in (releases if isinstance(releases, list) else [])
        if not r.get("draft") and VERSION_RE.match(str(r.get("tag_name", "")))
        and (channel == "beta" or not r.get("prerelease"))
    ]
    if not candidates:
        raise Fail(f"no published {channel} release found")
    return max(candidates, key=lambda r: version_key(r["tag_name"]))


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "aquarium-admin", "Accept": "application/octet-stream"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as fh:
            shutil.copyfileobj(resp, fh, 1 << 20)
    except (urllib.error.URLError, OSError) as error:
        raise Fail(f"download failed: {dest.name} ({error.__class__.__name__})",
                   "Check the internet connection and try again.")
    os.replace(tmp, dest)


def find_cosign() -> Optional[str]:
    pinned = sorted(P(TOOLS_DIR).glob("cosign-v*"), key=lambda p: version_key(p.name[len("cosign-"):]))
    pinned = [p for p in pinned if os.access(p, os.X_OK)]
    if pinned:
        return str(pinned[-1])
    return shutil.which("cosign")


def verify_release(cfg: Dict[str, str], folder: Path, version: str) -> Path:
    """cosign keyless signature on SHA256SUMS, then the tarball's checksum. Fails closed."""
    expected = verify_sums(cfg, folder, version)
    name = TARBALL.format(version=version)
    tarball = folder / name
    if not tarball.is_file() or sha256_file(tarball) != expected:
        raise Fail(f"{name} does not match its checksum (corrupt or tampered download)",
                   "Nothing was installed. Run the update again to download it fresh.")
    return tarball


def verify_sums(cfg: Dict[str, str], folder: Path, version: str) -> str:
    """cosign keyless signature on SHA256SUMS; returns the tarball's expected sha256."""
    sums, sig, pem = folder / "SHA256SUMS", folder / "SHA256SUMS.sig", folder / "SHA256SUMS.pem"
    cosign = find_cosign()
    if not cosign:
        raise Fail("cosign is not installed, so the release signature can't be checked",
                   "Re-run install-aquarium.sh (it installs a pinned cosign) and run the update again. "
                   "Updates never skip this check.")
    for repo in dict.fromkeys([cfg["REPO"], DEFAULTS["REPO"], *LEGACY_REPOS]):
        identity = f"https://github.com/{repo}/.github/workflows/{cfg['RELEASE_WORKFLOW']}@refs/tags/{version}"
        proc = run([cosign, "verify-blob", "--certificate", str(pem), "--signature", str(sig),
                    "--certificate-identity", identity,
                    "--certificate-oidc-issuer", cfg["SIGNER_ISSUER"], str(sums)], check=False, timeout=180)
        if proc.returncode == 0:
            break
    else:
        raise Fail("the release signature is NOT valid — this download was not built by the Aquarium release workflow",
                   "Nothing was installed. Do not install this file; report it.")
    name = TARBALL.format(version=version)
    expected = None
    for line in sums.read_text().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            expected = parts[0].lower()
    if not expected:
        raise Fail(f"{name} is not listed in SHA256SUMS")
    return expected


def unpack(tarball: Path, dest: Path) -> None:
    """Extract with the 'data' filter: no absolute paths, no '..', no links out, no devices."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    try:
        with tarfile.open(tarball, "r:gz") as tar:
            tar.extractall(dest, filter="data")
    except (tarfile.TarError, OSError) as error:
        shutil.rmtree(dest, ignore_errors=True)
        raise Fail(f"the release tarball is unsafe or damaged ({error.__class__.__name__}: {error})",
                   "Nothing was installed. Report this release.")
    entries = list(dest.iterdir())
    if len(entries) == 1 and entries[0].is_dir() and not (dest / "pyproject.toml").exists():
        inner = entries[0]
        for child in list(inner.iterdir()):
            os.rename(child, dest / child.name)
        inner.rmdir()
    if not (dest / "pyproject.toml").exists():
        raise Fail("the release tarball does not look like Aquarium (no pyproject.toml)")


def build_release(cfg: Dict[str, str], rel: Path) -> None:
    """Build what the tarball doesn't ship, as the service user, then hand the tree to root."""
    user = cfg["SERVICE_USER"]
    cache = P(BUILD_CACHE)
    cache.mkdir(parents=True, exist_ok=True)
    chown_tree(cache, user)
    chown_tree(rel, user)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(cache), "UV_CACHE_DIR": str(cache / "uv"),
           "UV_PYTHON_INSTALL_DIR": UV_PYTHON_DIR, "npm_config_cache": str(cache / "npm"),
           "NEXT_TELEMETRY_DISABLED": "1"}
    if not (rel / ".venv/bin/python").exists():
        step("Python environment")
        run(["uv", "venv", "-q", str(rel / ".venv"), "--python", "3.11"], env=env, cwd=rel, as_service=user)
        run(["uv", "pip", "install", "-q", "--python", str(rel / ".venv/bin/python"),
             "-e", f"{rel}[{PY_EXTRAS}]", *PY_PINS], env=env, cwd=rel, as_service=user, timeout=3600)
    need_node = not (rel / "node_modules").is_dir() and (rel / "package-lock.json").exists()
    if need_node:
        step("Node dependencies")
        run(["npm", "ci", "--no-audit", "--no-fund"], env=env, cwd=rel, as_service=user, timeout=3600)
    if (rel / "agent-home").is_dir() and not (rel / "agent-home/.next/BUILD_ID").exists():
        step("Building agent-home")
        run(["npm", "run", "build", "--workspace", "agent-home"], env=env, cwd=rel, as_service=user, timeout=3600)
    if (rel / "web").is_dir() and not (rel / "hermes_cli/web_dist/index.html").exists():
        step("Building the dashboard")
        run(["npm", "run", "build"], env=env, cwd=rel / "web", as_service=user, timeout=3600)
    bridge = rel / "scripts/whatsapp-bridge"
    if (bridge / "package.json").exists() and not (bridge / "node_modules").is_dir():
        step("WhatsApp bridge dependencies")
        cmd = ["npm", "ci"] if (bridge / "package-lock.json").exists() else ["npm", "install"]
        run(cmd + ["--no-audit", "--no-fund"], env=env, cwd=bridge, as_service=user, timeout=1800)
    seal_release(cfg, rel)
    install_site_browser(cfg, rel)


def install_site_browser(cfg: Dict[str, str], rel: Path) -> None:
    """Chromium for site-source refreshes in the service user's ~/.cache/ms-playwright.

    Runs as the service user (release code never runs as root here); the system
    libraries come from install-aquarium.sh (deploy/install-site-browser). A no-op
    when that browser build is already there.
    """
    python = rel / ".venv/bin/python"
    if not python.exists():
        return
    user = cfg["SERVICE_USER"]
    try:
        home = pwd.getpwnam(user).pw_dir
    except KeyError:
        return
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": home}
    step("Site browser (Chromium)")
    proc = run([str(python), "-I", "-m", "playwright", "install", "chromium"], check=False,
               env=env, cwd=rel, as_service=user, timeout=900)
    if proc.returncode != 0:
        say("  warning: Chromium is not installed; site refreshes will fail with "
            "\"browser engine not installed\".")
        say(f"  Fix: sudo bash {AQ}/current/deploy/install-site-browser {AQ}/current/.venv/bin/python {user}")


def seal_release(cfg: Dict[str, str], rel: Path) -> None:
    """Code is root-owned and read-only to the service user (F13/F15); only .next is writable."""
    chown_tree(rel, "root")
    drop_write_bits(rel)
    next_dir = rel / "agent-home/.next"
    if next_dir.is_dir():
        # `next start` writes its cache here (agent-home.service ReadWritePaths).
        chown_tree(next_dir, cfg["SERVICE_USER"])


def run_probe(cfg: Dict[str, str], rel: Path, check: str, timeout: float = 600) -> Tuple[int, List[Dict]]:
    python = rel / ".venv/bin/python"
    if not python.exists():
        return 127, [{"check": check, "status": "warn", "message": "the installed release has no Python environment", "fix": ""}]
    argv, stdin = [str(python), "-I", "-m", "hermes_cli.aquarium_probe", check], None
    admin = P(f"{ETC}/db-admin.env")
    if check == "migrate" and admin.is_file():
        # Schema owner's address, over stdin so it never sits in the service user's env.
        argv.append("--dsn-stdin")
        stdin = admin.read_bytes()
    proc = run(argv, check=False, input=stdin,
               env=app_env(cfg, rel), cwd=rel, as_service=cfg["SERVICE_USER"], timeout=timeout)
    rows: List[Dict] = []
    for line in proc.stdout.decode(errors="replace").splitlines():
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    if proc.returncode != 0 and not rows:
        err = proc.stderr.decode(errors="replace").strip().splitlines()[-1:] or ["no output"]
        if "No module named hermes_cli.aquarium_probe" in proc.stderr.decode(errors="replace"):
            rows.append({"check": check, "status": "warn",
                         "message": "this release is too old to run the check", "fix": "Update with `aquarium update`."})
        else:
            rows.append({"check": check, "status": "fail", "message": f"check crashed: {err[0][:200]}", "fix": ""})
    return proc.returncode, rows


def read_role_refresh(cfg: Dict[str, str], rel: Path) -> None:
    """Re-grant the read-only agent-home role on tables new code created (installer does the same)."""
    if P(f"{ETC}/db-admin.env").is_file():
        return  # the migrate probe got the owner address and did it (hermes_cli/db_migrate.py)
    password = ""
    for f in (P(f"{ETC}/aquarium-secrets.env"), P(f"{cfg['DATA_ROOT']}/aquarium-secrets.env")):
        password = read_kv(f).get("HERMES_APP_READ_DB_PASSWORD", "") or password
    if not password or not (rel / ".venv/bin/hermes").exists():
        return
    env = app_env(cfg, rel)
    env["HERMES_APP_READ_DB_PASSWORD"] = password
    run([str(rel / ".venv/bin/hermes"), "owner", "read-role"], check=False, env=env, cwd=rel,
        as_service=cfg["SERVICE_USER"], timeout=300)


def prune_releases(cfg: Dict[str, str], state: Dict) -> None:
    keep = max(int(cfg["KEEP_RELEASES"]), 2)
    protected = {current_release(), state.get("previous")}
    rels = sorted((p for p in P(f"{AQ}/releases").iterdir() if p.is_dir() and LABEL_RE.match(p.name)),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    for old in rels[keep:]:
        if old.name not in protected:
            shutil.rmtree(old, ignore_errors=True)
            shutil.rmtree(P(f"{AQ}/downloads/{old.name}"), ignore_errors=True)


def refresh_self(rel: Path) -> None:
    """Install this command from the release just verified, if it changed."""
    src, dest = rel / "deploy/aquarium.py", P(SELF_INSTALL)
    if not src.exists() or (dest.exists() and src.read_bytes() == dest.read_bytes()):
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(".aquarium.new")
    shutil.copyfile(src, tmp)
    os.chmod(tmp, 0o755)
    if os.geteuid() == 0:  # windows-footgun: ok — POSIX-only root admin tooling
        os.chown(tmp, 0, 0)
    os.replace(tmp, dest)
    say(f"  updated {SELF_INSTALL} from the release")


def stale_helpers(rel: Path) -> List[Tuple[str, str]]:
    """(label, install command) for each installed root helper that differs from the release."""
    stale = []
    for installed, source, label in ROOT_HELPERS:
        have_it, reviewed = P(installed), rel / source
        if have_it.exists() and reviewed.exists() and have_it.read_bytes() != reviewed.read_bytes():
            stale.append((label, f"install -m 755 -o root -g root {real(reviewed)} {installed}"))
    return stale


def _root_copy_items(cfg: Dict[str, str], src: Path) -> List[Tuple[str, Path, str, str]]:
    items = [(inst, src / source, label, kind) for inst, source, label, kind in ROOT_COPIES]
    for f in sorted((src / "deploy").glob("aquarium*")):
        if f.name.endswith((".service", ".timer", ".slice")):
            items.append((f"{SYSTEMD}/{f.name}", f, f"app runtime unit {f.name}", "unit"))
        elif f.name.startswith("aquarium-app-"):
            items.append((f"/usr/local/sbin/{f.name}", f, f"app runtime helper {f.name}", "bin"))
    items.append((f"{cfg['DATA_ROOT']}/deploy-hermes.sh", src / "deploy/hermes-deploy.sh", "deploy script", "bin"))
    items += [(inst, src / source, f"app-mcp unit {Path(inst).name}", "unit") for inst, source in APP_MCP_UNITS]
    items += [(inst, src / source, f"optional unit {Path(inst).name}", "unit") for inst, source in OPTIONAL_UNITS]
    # Last: the job replacing this command keeps running the copy it loaded.
    items.append((SELF_INSTALL, src / "deploy/aquarium.py", "admin command", "bin"))
    return items


def root_copies(cfg: Dict[str, str], src: Path) -> List[Tuple[str, Path, str, str]]:
    """(installed, source, label, kind) for each root copy ``src`` ships that this box has installed
    (or, for ``APP_MCP_UNITS``, that this box should have: it runs app-mcp)."""
    app_mcp = P(f"{SYSTEMD}/app-mcp.service").exists()
    adds = {inst for inst, _source in APP_MCP_UNITS} if app_mcp else set()
    return [it for it in _root_copy_items(cfg, src)
            if it[1].is_file() and (P(it[0]).exists() or it[0] in adds)]


def _differs(dest: Path, source: Path) -> bool:
    return not dest.exists() or dest.read_bytes() != source.read_bytes()


def root_sources(cfg: Dict[str, str], tarball: Path, dest: Path) -> Path:
    """The release's deploy/ files, unpacked from the verified tarball into a root-only folder.

    Never from the release tree on disk: that tree belongs to the service user while it builds."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, mode=0o700)
    os.chmod(dest, 0o700)
    try:
        with tarfile.open(tarball, "r:gz") as tar:
            members = [m for m in tar.getmembers() if m.isfile() and "deploy" in m.name.split("/")[:2]]
            tar.extractall(dest, members=members, filter="data")
    except (tarfile.TarError, OSError) as error:
        shutil.rmtree(dest, ignore_errors=True)
        raise Fail(f"the release tarball is unsafe or damaged ({error.__class__.__name__}: {error})")
    inner = [p for p in dest.iterdir() if p.is_dir() and p.name != "deploy"]
    if len(inner) == 1 and not (dest / "deploy").exists():
        os.rename(inner[0] / "deploy", dest / "deploy")
        shutil.rmtree(inner[0])
    return dest


def _stage_copy(data: bytes, dest: Path, kind: str, label: str, *, mode: Optional[int] = None,
                owner: Tuple[int, int] = (0, 0)) -> Path:
    """Write ``data`` next to ``dest`` (a dotted name sudo and systemd ignore), owner and mode
    set, sudoers checked by visudo; ``os.replace`` then swaps it in atomically."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.aquarium-new")
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    if os.geteuid() == 0:  # windows-footgun: ok — POSIX-only root admin tooling
        os.chown(tmp, *owner)
    os.chmod(tmp, ROOT_COPY_MODE[kind] if mode is None else mode)
    if kind == "sudoers" and run(["visudo", "-cf", str(tmp)], check=False, timeout=60).returncode != 0:
        tmp.unlink()
        raise Fail(f"the {label} of this release did not pass `visudo -c`, so no system file was replaced",
                   "Report this release; the version you run now was kept.")
    return tmp


def install_root_copies(cfg: Dict[str, str], src: Path, save: Path) -> List[str]:
    """Replace each installed root copy that differs from ``src``; the old ones go to ``save``.

    Every new copy is staged and checked before the first one is swapped in."""
    todo = [(P(inst), source, label, kind) for inst, source, label, kind in root_copies(cfg, src)
            if _differs(P(inst), source)]
    if not todo:
        return []
    staged: List[Path] = []
    try:
        for dest, source, label, kind in todo:
            staged.append(_stage_copy(source.read_bytes(), dest, kind, label))
        save.mkdir(parents=True, exist_ok=True)
        os.chmod(save.parent, 0o700)
        os.chmod(save, 0o700)
        manifest = []
        for n, (dest, _source, label, kind) in enumerate(todo):
            if not dest.exists():  # new on this box: a rollback removes it
                manifest.append({"path": real(dest), "absent": True, "kind": kind, "label": label})
                continue
            st = dest.stat()
            keep = save / f"{n:02d}-{dest.name}"
            write_private(keep, dest.read_bytes())
            manifest.append({"path": real(dest), "file": keep.name, "mode": stat.S_IMODE(st.st_mode),
                             "uid": st.st_uid, "gid": st.st_gid, "kind": kind, "label": label})
        write_private(save / "manifest.json", json.dumps(manifest, indent=1).encode())
    except BaseException:
        for tmp in staged:
            with contextlib.suppress(OSError):
                tmp.unlink()
        raise
    step("Installing the system helpers of this release")
    added = [dest for dest, *_x in todo if not dest.exists()]
    try:
        for (dest, _source, label, _kind), tmp in zip(todo, staged):
            os.replace(tmp, dest)
            say(f"  installed {label} ({real(dest)})")
    except OSError as error:
        for tmp in staged:
            with contextlib.suppress(OSError):
                tmp.unlink()
        restore_root_copies(save)
        raise Fail(f"could not install the system helpers ({error}); the old ones were put back")
    if any(kind == "unit" for *_x, kind in todo):
        systemctl("daemon-reload", check=False)
    for timer in (d.name for d in added if d.name.endswith(".timer")):
        if systemctl("enable", "--now", timer, check=False).returncode != 0:
            say(f"  WARNING: could not start {timer}")
    return [label for _d, _s, label, _k in todo]


def restart_app_mcp_for_ledger(installed: List[str]) -> None:
    """For install paths with no service restart after the root copies: app-mcp picks up
    a newly added ledger drop-in only on restart, else it keeps the old ledger path."""
    if "app-mcp unit 50-coverage-ledger.conf" in installed:
        systemctl("try-restart", "app-mcp.service", check=False)


def restore_root_copies(save: Optional[str]) -> List[str]:
    """Put back the root copies an update saved (same bytes, owner and mode)."""
    if not save:
        return []
    folder = Path(save)
    try:
        manifest = json.loads((folder / "manifest.json").read_text())
    except (OSError, ValueError):
        return []
    restored = []
    for entry in manifest if isinstance(manifest, list) else []:
        dest = P(str(entry.get("path", "")))
        if entry.get("absent"):
            if dest.exists():
                if dest.name.endswith(".timer"):
                    systemctl("disable", "--now", dest.name, check=False)
                with contextlib.suppress(OSError):
                    dest.unlink()
                say(f"  removed {entry.get('label')} ({real(dest)})")
                restored.append(entry.get("kind"))
            continue
        try:
            data = (folder / str(entry["file"])).read_bytes()
            if dest.exists() and dest.read_bytes() == data:
                continue
            tmp = _stage_copy(data, dest, entry["kind"], entry["label"], mode=int(entry["mode"]),
                              owner=(int(entry["uid"]), int(entry["gid"])))
            os.replace(tmp, dest)
        except (OSError, KeyError, ValueError, Fail) as error:
            say(f"  WARNING: could not put back {real(dest)}: {error}")
            continue
        say(f"  put back {entry['label']} ({real(dest)})")
        restored.append(entry["kind"])
    if "unit" in restored:
        systemctl("daemon-reload", check=False)
    return restored


def root_copies_save_dir(cfg: Dict[str, str], version: str) -> Path:
    return P(cfg["BACKUP_DIR"]) / "root-copies" / f"{utcnow()}-{re.sub(r'[^A-Za-z0-9.-]', '_', version)}"


def prune_root_copies(cfg: Dict[str, str]) -> None:
    keep = max(int(cfg["BACKUP_KEEP"]), 2)
    base = P(cfg["BACKUP_DIR"]) / "root-copies"
    dirs = sorted(d for d in base.iterdir() if d.is_dir()) if base.is_dir() else []
    for old in dirs[:-keep]:
        shutil.rmtree(old, ignore_errors=True)


def root_copy_problems(cfg: Dict[str, str], src: Path) -> List[str]:
    """Installed root copies that do not match the release in ``src`` (bytes, root owner, mode)."""
    problems = []
    for inst, source, label, _kind in root_copies(cfg, src):
        dest = P(inst)
        if _differs(dest, source):
            problems.append(f"{label} does not match the release")
        elif not test_mode() and (dest.stat().st_uid != 0 or dest.stat().st_mode & 0o022):
            problems.append(f"{label} is not owned and writable only by root")
    return problems


_RUN_AS_RE = re.compile(r"^\s+run_as:\s*['\"]?([A-Za-z0-9_.-]*)['\"]?\s*(?:#.*)?$")


def terminal_users(cfg: Dict[str, str]) -> List[str]:
    """Users the agent terminal runs as (``terminal.run_as``) in any profile's config.yaml."""
    users: List[str] = []
    configs = []
    for home in hermes_homes(cfg):
        configs.append(P(home) / "config.yaml")
        configs.extend(sorted((P(home) / "profiles").glob("*/config.yaml")))
    for path in configs:
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        inside = False
        for line in lines:
            if line and not line[0].isspace() and not line.startswith("#"):
                inside = line.split("#", 1)[0].strip() == "terminal:"
                continue
            m = _RUN_AS_RE.match(line) if inside else None
            if m and m.group(1) and m.group(1) != cfg["SERVICE_USER"] and m.group(1) not in users:
                users.append(m.group(1))
    return users


#: Read-only allowlisted leaves the probe can run without a chat's requester ticket.
TERMINAL_PROBES = (["memory", "status", "--help"], ["cron", "list", "--help"])


def probe_words(src: Path) -> List[str]:
    """The first of TERMINAL_PROBES the release's own allowlist (its real parser) accepts
    and runs without a requester ticket."""
    allowlist = src / "deploy/hermes-tools-cli"
    try:
        loader = importlib.machinery.SourceFileLoader("hermes_tools_cli_probe", str(allowlist))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(mod)
    except (OSError, SyntaxError, ImportError):
        return TERMINAL_PROBES[0]
    for words in TERMINAL_PROBES:
        try:
            path = mod.check(list(words))
        except Exception:  # noqa: BLE001 - Refused, or an allowlist that changed shape
            continue
        if path[0] not in getattr(mod, "AS_REQUESTER", {}):
            return list(words)
    return TERMINAL_PROBES[0]


def terminal_probe(cfg: Dict[str, str], src: Path) -> List[str]:
    """Run an allowlisted ``hermes`` command the way the agent's terminal does when it runs as
    another user: hermes → sudo → hermes-tools-exec → the hermes shim → hermes-tools-cli."""
    users = terminal_users(cfg)
    if not users:
        return []
    command = "hermes " + " ".join(probe_words(src))
    failed = []
    for user in users:
        proc = run([shutil.which("sudo") or "/usr/bin/sudo", "-n", "-u", user, "/usr/local/sbin/hermes-tools-exec",
                    "bash", "-c", command], check=False, timeout=180, as_service=cfg["SERVICE_USER"],
                   env={"PATH": "/usr/local/sbin:/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
                        **{k: v for k, v in os.environ.items() if k.startswith("FAKE_") and test_mode()}})
        say(f"  {'ok  ' if proc.returncode == 0 else 'FAIL'}  agent terminal ({user}) runs `{command}`")
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or b"").decode(errors="replace").strip().splitlines()[-3:]
            for line in tail:
                say(f"        {line[:300]}")
            failed.append(f"the agent's terminal ({user}) cannot run `{command}`")
    return failed


def post_upgrade_problems(cfg: Dict[str, str], src: Optional[Path]) -> List[str]:
    """Beyond the services: the system helpers match the release and the restricted terminal works."""
    if src is None:
        return []
    step("Checking the system helpers and the agent's terminal")
    problems = root_copy_problems(cfg, src)
    for p in problems:
        say(f"  FAIL  {p}")
    return problems + terminal_probe(cfg, src)


def carry_forward(old: Path, new: Path) -> List[str]:
    """Env files the units read from inside the code tree (agent-home.env, app-mcp.env on a
    fresh install) are not part of a release; copy them into the new one, same owner and mode."""
    carried = []
    old_root = os.path.realpath(old)
    for unit in service_units():
        for f in unit_env_files(unit):
            src = os.path.realpath(P(f.lstrip("-")))
            if not src.startswith(old_root + "/") or not os.path.isfile(src):
                continue
            dest = new / os.path.relpath(src, old_root)
            if dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            st = os.stat(src)
            if os.geteuid() == 0:  # windows-footgun: ok — POSIX-only root admin tooling
                os.chown(dest, st.st_uid, st.st_gid)
            carried.append(os.path.relpath(src, old_root))
    return carried


# --------------------------------------------------------------------------- update


#: Raw channel stores and whole-database copies: the agent's terminal runs as
#: hermes-tools, so only their owner and the hermes group may enter (FG-38).
#: Mirrors deploy/hermes-close-data, which the git-checkout deploy runs.
CLOSED_DATA = ("email-messages", "whatsapp-messages", "telegram-messages", "calendar", "backups", "recordings")


def close_raw_stores(cfg: Dict[str, str]) -> None:
    import grp

    root = P(cfg["DATA_ROOT"])
    try:
        gid = grp.getgrnam("hermes").gr_gid
    except KeyError:
        gid = None
    for d in [root / n for n in CLOSED_DATA] + sorted(root.glob("restore-*")):
        if d.is_symlink() or not d.is_dir():
            continue
        st = d.stat()
        try:
            if gid is not None and not test_mode():
                owner = st.st_uid if st.st_uid in (0, _uid("hermes")) else 0
                os.chown(d, owner, gid)
            os.chmod(d, (stat.S_IMODE(st.st_mode) | 0o750) & ~0o027)
        except OSError as e:
            say(f"  WARNING: could not close {d}: {e}")


def lock_pg_net(cfg: Dict[str, str], rel: Path) -> None:
    """Close Supabase's pg_net schema to every login but its Supabase users
    (deploy/hermes-lock-pg-net, which the git-checkout deploy runs)."""
    script = rel / "deploy" / "hermes-lock-pg-net"
    if test_mode() or not script.is_file() or not db_running(cfg):
        return
    proc = run(["bash", str(script), "--container", cfg["DB_CONTAINER"]], check=False, timeout=300)
    if proc.returncode != 0:
        say("  WARNING: could not lock down pg_net; app-data questions stay refused")


def _uid(name: str) -> int:
    try:
        return pwd.getpwnam(name).pw_uid
    except KeyError:
        return -1


def cmd_update(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    # `aquarium upgrade run` passes a hook that marks each step for Settings → Software upgrade.
    mark: Callable[[str], None] = getattr(args, "progress", None) or (lambda key: None)
    with admin_lock():
        lay = layout(cfg)
        if lay == "git":
            raise Fail("this server still runs from a git checkout (/opt/data/hermes-agent)",
                       "Move it to the release layout once: `aquarium migrate-layout --dry-run`, then `--yes`.")
        if lay != "release":
            raise Fail("no Aquarium installation found", "Install it with install-aquarium.sh first.")
        # Also on a run that installs nothing: a store recreated world-readable
        # since the last update is closed again either way.
        close_raw_stores(cfg)
        state = load_state()
        before = current_release()
        previous_before = state.get("previous")
        release = pick_release(cfg, args.version, args.channel)
        version = release["tag_name"]
        say(f"Installed: {before}    Target: {version}")
        if version == before and not args.force:
            say("Already up to date.")
            return 0
        if version_key(version) < version_key(before or "") and not args.version:
            say(f"The {args.channel or cfg['CHANNEL']} channel's newest release ({version}) is older than what is installed; nothing to do.")
            return 0
        assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
        names = [TARBALL.format(version=version), "SHA256SUMS", "SHA256SUMS.sig", "SHA256SUMS.pem"]
        missing = [n for n in names if n not in assets]
        if missing:
            raise Fail(f"release {version} is missing {', '.join(missing)}")
        free = shutil.disk_usage(P(AQ) if P(AQ).exists() else P("/")).free / 2**30
        if free < 5:
            raise Fail(f"only {free:.1f} GB free disk", "Free some space (old backups in /var/backups/aquarium) and retry.")

        mark("download")
        step(f"Downloading {version}")
        folder = P(f"{AQ}/downloads/{version}")
        for n in names:
            download(assets[n], folder / n)
        step("Checking signature and checksum")
        tarball = verify_release(cfg, folder, version)
        say("  signature ok, checksum ok")
        src = root_sources(cfg, tarball, folder / "root-sources")

        if not args.no_backup:
            step("Backup before the update")
            base = pick_base(cfg)
            if getattr(args, "backup_plan", None):
                args.backup_plan(stamp_iso(base["created"]) if base else None)
            mark("backup")
            backup = make_backup(cfg, label=f"pre-update-{version}", base=base)
            state["last_backup"] = real(backup)
            args.backup_path = str(backup)

        mark("install")
        step(f"Unpacking into /opt/aquarium/releases/{version}")
        rel = P(f"{AQ}/releases/{version}")
        partial = P(f"{AQ}/releases/.{version}.partial")
        unpack(tarball, partial)
        mark("build")
        build_release(cfg, partial)
        for name in carry_forward(P(f"{AQ}/releases/{before}"), partial):
            say(f"  kept settings file {name}")
        if rel.exists():
            shutil.rmtree(rel)
        os.rename(partial, rel)

        units = service_units()
        required = running_units(units)
        config_copies = snapshot_configs(cfg, folder)
        mark("database")
        step("Migrating database and settings")
        code, rows = run_probe(cfg, rel, "migrate")
        for row in rows:
            say(f"  {row.get('status', '?'):4}  {row.get('message', '')}")
        if code != 0:
            restore_configs(config_copies)
            raise Fail("the migration step failed; the running version was not changed",
                       f"Nothing was switched. Details: journal above; the backup is in {cfg['BACKUP_DIR']}.")
        lock_pg_net(cfg, rel)
        saved = root_copies_save_dir(cfg, version)
        try:
            args.root_copies = str(saved) if install_root_copies(cfg, src, saved) else None
        except Fail:
            restore_configs(config_copies)
            raise

        mark("restart")
        step(f"Switching to {version} and restarting")
        audit(f"update {before} -> {version}: switching")
        symlink_swap(P(f"{AQ}/current"), f"releases/{version}")
        state.update(previous=before, current=version, layout="release")
        state.setdefault("history", []).append({"version": version, "from": before, "at": utcnow(), "result": "switched"})
        save_state(state)
        close_raw_stores(cfg)
        restart_services(units)
        mark("checks")
        step("Health check")
        failed = wait_healthy(cfg, required) or post_upgrade_problems(cfg, src)
        if failed:
            step(f"Health check failed ({', '.join(failed)}) — rolling back to {before}")
            symlink_swap(P(f"{AQ}/current"), f"releases/{before}")
            restore_configs(config_copies)
            restore_root_copies(getattr(args, "root_copies", None))
            restart_services(units)
            back = wait_healthy(cfg, required)
            state.update(current=before, previous=previous_before, failed=version)
            state["history"][-1]["result"] = "rolled back"
            save_state(state)
            audit(f"update {before} -> {version}: rolled back ({', '.join(failed)})")
            raise Fail(f"{version} did not pass the health check ({'; '.join(failed)}); rolled back to {before}"
                       + ("" if not back else f", but {', '.join(back)} still fail"),
                       f"Look at `aquarium logs` for the failing service. {version} stays in /opt/aquarium/releases for inspection.")
        read_role_refresh(cfg, rel)
        state["history"][-1]["result"] = "ok"
        state["root_copies_for"] = version
        state.pop("finish_failed", None)
        save_state(state)
        prune_releases(cfg, state)
        prune_root_copies(cfg)
        audit(f"update {before} -> {version}: ok")
        say(f"\nUpdated to {version}. Previous version {before} is kept for rollback.")
        if getattr(args, "progress", None) is None:  # an upgrade job starts it when it has finished
            start_base_backup(cfg, "update")
        return 0


def snapshot_configs(cfg: Dict[str, str], folder: Path) -> List[Tuple[Path, Path]]:
    copies = []
    for i, home in enumerate(hermes_homes(cfg)):
        src = P(home) / "config.yaml"
        if src.exists():
            dst = folder / f"config.yaml.before.{i}"
            shutil.copy2(src, dst)
            copies.append((src, dst))
    return copies


def restore_configs(copies: List[Tuple[Path, Path]]) -> None:
    for src, saved in copies:
        shutil.copy2(saved, src)


# --------------------------------------------------------------------------- backup

SKIP_DIRS = {"__pycache__", "node_modules", ".venv", "venv", ".npm", ".cache", ".next"}
# Inside a Hermes home: scratch folders whose files only live for one tool call.
# cache/vision and cache/video hold URL downloads that tools/vision_tools.py fetches, analyses and
# deletes again (should_cleanup). Nothing refers to them afterwards. The other cache/ folders
# (documents, images, audio, screenshots, delegation) hold files that conversations point to, so
# they stay in the backup.
SKIP_HOME_DIRS = ("cache/vision", "cache/video")
GZIP_LEVEL = 1  # level 9 costs several times the CPU for a few % smaller archives
BASE_UNIT = "aquarium-base-backup"
BASE_STATUS = "/var/lib/aquarium/base-backup-status.json"
BASE_LOCK = "/run/aquarium-base-backup.lock"
BASE_SUFFIX = "+base.tar.gz.gpg"
DELTA_RE = re.compile(r"\+base-(\d{8}T\d{6}Z)\.tar\.gz\.gpg$")
COUNT_SQL = (
    "SELECT table_schema||'.'||table_name, (xpath('/row/c/text()', query_to_xml("
    "format('select count(*) as c from %I.%I', table_schema, table_name), false, true, '')))[1]::text "
    "FROM information_schema.tables WHERE table_type='BASE TABLE' AND "
    "(table_schema LIKE 'app\\_%' OR table_schema IN ('auth','storage','public')) ORDER BY 1"
)


def backup_key(create: bool = True) -> Path:
    key = P(f"{ETC}/backup.key")
    if not key.exists():
        if not create:
            raise Fail(f"backup key {ETC}/backup.key is missing",
                       "Put back the copy of backup.key you saved when the first backup was made, or pass --key-file.")
        write_private(key, secrets.token_hex(32).encode() + b"\n")
        say(f"  created the backup key {ETC}/backup.key")
        say("  IMPORTANT: copy this file somewhere safe off this server. Backups can't be opened without it.")
    return key


def gpg_env() -> Dict[str, str]:
    home = tempfile.mkdtemp(prefix="aquarium-gpg-")
    os.chmod(home, 0o700)
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "GNUPGHOME": home}


def db_counts(cfg: Dict[str, str], dbname: str) -> Dict[str, int]:
    proc = run(["docker", "exec", cfg["DB_CONTAINER"], "psql", "-U", "supabase_admin", "-d", dbname,
                "-At", "-F", "|", "-c", COUNT_SQL], check=False, timeout=900)
    counts: Dict[str, int] = {}
    for line in proc.stdout.decode(errors="replace").splitlines():
        name, _, value = line.partition("|")
        if value.strip().isdigit():
            counts[name] = int(value)
    return counts


def db_running(cfg: Dict[str, str]) -> bool:
    return have("docker") and run(["docker", "inspect", "-f", "{{.State.Running}}", cfg["DB_CONTAINER"]],
                                  check=False).stdout.strip() == b"true"


def backup_sources(cfg: Dict[str, str]) -> List[str]:
    """Absolute on-box paths that go into a backup (files or whole folders)."""
    paths: List[str] = []

    def add(p: str) -> None:
        if p and p not in paths and P(p).exists():
            paths.append(p)

    units = set(service_units()) | set(bridge_units()) | {"agent-home.service", "app-mcp.service"}
    # every hermes-* unit on disk, timers and oneshots too (their env files hold secrets as well)
    units |= {p.name for p in P(SYSTEMD).glob("hermes-*") if p.name.endswith((".service", ".timer"))}
    # FG-33 local apps: templates, slices and timers; not per-instance units.
    units |= {
        p.name
        for p in P(SYSTEMD).glob("aquarium*")
        if p.name.endswith((".service", ".timer", ".slice"))
        and ("@" not in p.name or p.name.endswith("@.service"))
    }
    for unit in sorted(units):
        for f in unit_env_files(unit):
            add(f.lstrip("-"))
        add(f"{SYSTEMD}/{unit}")
        add(f"{SYSTEMD}/{unit}.d")
    for folder in (cfg["DATA_ROOT"], f"{cfg['DATA_ROOT']}/deploy"):
        for f in sorted(P(folder).glob("*.env")) if P(folder).is_dir() else []:
            add(real(f))
    add(ETC)
    add(f"{cfg['DATA_ROOT']}/aquarium-secrets.env")
    add(f"{cfg['SUPABASE_DIR']}/.env")
    add(f"{cfg['SUPABASE_DIR']}/docker-compose.override.yml")
    add(CADDYFILE)
    add("/etc/caddy/apps.d")
    sudoers = P("/etc/sudoers.d")
    if sudoers.is_dir():
        for f in sorted([*sudoers.glob("hermes*"), *sudoers.glob("aquarium*")]):
            add(real(f))
    homes = hermes_homes(cfg)
    for home in homes:
        add(home)
    for unit in bridge_units():  # WhatsApp login state, if kept outside HERMES_HOME
        session = unit_session_dir(unit)
        if session and not any(session.startswith(h.rstrip("/") + "/") for h in homes):
            add(session)
    # A folder inside another listed folder is already covered.
    return [p for p in paths if not any(p != q and p.startswith(q.rstrip("/") + "/") for q in paths)]


def _is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _sqlite_copy(path: Path, dest: Path) -> None:
    """A consistent copy of a live SQLite database (not byte by byte)."""
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()


def _add_file(tar: tarfile.TarFile, path: Path, arcname: str, manifest: Dict, *,
              tree: Optional[Dict] = None, base: Optional[Dict] = None,
              times: Optional[Dict[str, float]] = None) -> None:
    """Add one path. With ``tree``, record it there (type, size, mtime, sha256); with ``base`` (the
    tree of a base backup), skip a regular file whose size, mtime, mode and owner are unchanged since then."""
    info = tar.gettarinfo(str(path), arcname)
    entry: Optional[Dict] = None
    if info.isfile():
        st = path.lstat()
        entry = {"type": "file", "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                 "mode": stat.S_IMODE(st.st_mode), "uid": st.st_uid, "gid": st.st_gid}
        live_db = _is_sqlite(path)
        old = base.get(arcname) if base is not None else None
        if (old and not live_db and old.get("type") == "file" and old.get("sha256")
                and all(old.get(k) == entry[k] for k in ("size", "mtime_ns", "mode", "uid", "gid"))):
            entry["sha256"] = old["sha256"]
            if tree is not None:
                tree[arcname] = entry
            return
        digest = hashlib.sha256()
        spool = tempfile.SpooledTemporaryFile(max_size=64 << 20)
        began = time.monotonic()
        with contextlib.ExitStack() as stack:
            if live_db:
                tmp = stack.enter_context(tempfile.TemporaryDirectory())
                _sqlite_copy(path, Path(tmp) / "db")
                path = Path(tmp) / "db"
            with open(path, "rb") as fh:  # read once: hash while spooling
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
                    spool.write(chunk)
        if live_db and times is not None:
            times["sqlite"] = times.get("sqlite", 0.0) + time.monotonic() - began
        info.size = spool.tell()
        spool.seek(0)
        manifest["files"][arcname] = entry["sha256"] = digest.hexdigest()
        tar.addfile(info, spool)
        spool.close()
    elif info.isdir():
        entry = {"type": "dir"}
        tar.addfile(info)
    elif info.issym():
        entry = {"type": "symlink", "target": info.linkname}
        tar.addfile(info)
    if entry is not None and tree is not None:
        tree[arcname] = entry


def iter_tree(root: Path, skip: Sequence[Path] = ()) -> Iterator[Path]:
    """``root`` and everything below it (parents first), without following links."""
    yield root
    if root.is_dir() and not root.is_symlink():
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and Path(dirpath) / d not in skip)
            for name in dirs + sorted(files):
                yield Path(dirpath) / name


class _TimedWriter:
    """Counts the seconds spent handing data to compression + encryption."""

    def __init__(self, raw) -> None:
        self.raw, self.seconds = raw, 0.0

    def write(self, data) -> int:
        began = time.monotonic()
        n = self.raw.write(data)
        self.seconds += time.monotonic() - began
        return n


def _gpg_argv(key: Path, out: str) -> List[str]:
    # --compress-algo none: the tar stream is gzipped already; gpg would compress it a second time.
    return ["gpg", "--batch", "--yes", "--quiet", "--pinentry-mode", "loopback", "--passphrase-file", str(key),
            "--symmetric", "--cipher-algo", "AES256", "--compress-algo", "none", "-o", out]


def _gpg_write(data: bytes, key: Path, target: Path) -> None:
    genv = gpg_env()
    try:
        p = subprocess.run(_gpg_argv(key, str(target) + ".part"), input=data, env=genv, capture_output=True)
        if p.returncode != 0:
            raise Fail("encrypting failed: " + p.stderr.decode(errors="replace").strip()[-200:])
        os.chmod(str(target) + ".part", 0o600)
        os.replace(str(target) + ".part", target)
    finally:
        shutil.rmtree(genv["GNUPGHOME"], ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(str(target) + ".part")


def _gpg_read(path: Path, key: Path) -> Optional[bytes]:
    genv = gpg_env()
    try:
        p = subprocess.run(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase-file",
                            str(key), "--decrypt", str(path)], env=genv, capture_output=True)
        return p.stdout if p.returncode == 0 else None
    finally:
        shutil.rmtree(genv["GNUPGHOME"], ignore_errors=True)


def make_backup(cfg: Dict[str, str], *, label: str = "manual", to: Optional[Path] = None,
                progress: Optional[Callable[[str, int], None]] = None, base: Optional[Dict] = None,
                kind: str = "full") -> Path:
    """Write one encrypted backup. ``kind="base"`` is the background base backup; with ``base``
    (from pick_base) it holds only the files changed since that base, plus fresh database dumps."""
    report = progress or (lambda phase, percent: None)
    if not have("gpg"):
        raise Fail("gpg is not installed", "apt-get install -y gnupg")
    if kind != "base":
        stop_base_backup(cfg)  # never two backup writers at once; the foreground one wins
    key = backup_key()
    dest_dir = to or P(cfg["BACKUP_DIR"])
    dest_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(dest_dir, 0o700)
    stamp = utcnow()
    if kind == "base":
        name = f"aquarium-backup-{stamp}{BASE_SUFFIX}"
    elif base is not None:
        kind = "delta"
        name = (f"aquarium-backup-{stamp}-{re.sub(r'[^A-Za-z0-9.-]', '_', label)}"
                f"+base-{base['created']}.tar.gz.gpg")
    else:
        name = f"aquarium-backup-{stamp}-{re.sub(r'[^A-Za-z0-9.-]', '_', label)}.tar.gz.gpg"
    target = dest_dir / name
    staging = Path(tempfile.mkdtemp(prefix=".staging-base-" if kind == "base" else ".staging-", dir=dest_dir))
    manifest: Dict = {"format": 1, "created": stamp, "label": label, "release": current_release(),
                      "layout": layout(cfg), "hostname": socket.gethostname(), "files": {}, "paths": [],
                      "db": None, "apps_db": [], "kind": kind}
    tree: Optional[Dict] = {} if kind in ("base", "delta") else None
    if kind == "delta":
        manifest["base"] = {"name": base["name"], "sha256": base["sha256"], "created": base["created"]}
    times: Dict[str, float] = {}
    began = time.monotonic()
    genv = gpg_env()
    procs: List[subprocess.Popen] = []
    try:
        report("database", 5)
        t0 = time.monotonic()
        url_env = None if db_running(cfg) else db_admin_env()
        if url_env is not None:
            manifest["db"] = dump_with_admin_url(url_env, staging)
        elif db_running(cfg):
            say("  database dump")
            dbdir = staging / "db"
            dbdir.mkdir()
            with open(dbdir / "postgres.dump", "wb") as fh:
                p = subprocess.run(["docker", "exec", cfg["DB_CONTAINER"], "pg_dump", "-U", "supabase_admin",
                                    "-d", "postgres", "-Fc"], stdout=fh, stderr=subprocess.PIPE, check=False)
            if p.returncode != 0:
                raise Fail("the database dump failed: " + p.stderr.decode(errors="replace").strip()[-300:],
                           "Check `docker ps` — supabase-db must be running and healthy.")
            with open(dbdir / "globals.sql", "wb") as fh:
                subprocess.run(["docker", "exec", cfg["DB_CONTAINER"], "pg_dumpall", "-U", "supabase_admin",
                                "--globals-only"], stdout=fh, stderr=subprocess.PIPE, check=True)
            manifest["db"] = {"database": "postgres", "tables": db_counts(cfg, "postgres")}
        else:
            say("  database not running here: backing up files only")
        times["database"] = time.monotonic() - t0
        t0 = time.monotonic()
        manifest["apps_db"] = backup_app_dbs(cfg, staging)
        times["app_dbs"] = time.monotonic() - t0
        sources = backup_sources(cfg)
        manifest["paths"] = sources
        skip = [P(h) / d for h in hermes_homes(cfg) for d in SKIP_HOME_DIRS]
        report("files", 30)
        gpg = subprocess.Popen(_gpg_argv(key, str(target) + ".part"), stdin=subprocess.PIPE, env=genv)
        procs.append(gpg)
        assert gpg.stdin is not None
        if have("pigz"):  # all cores; same gzip format, so every restore path reads it
            pigz = subprocess.Popen(["pigz", f"-{GZIP_LEVEL}", "-c"], stdin=subprocess.PIPE, stdout=gpg.stdin)
            procs.append(pigz)
            gpg.stdin.close()
            assert pigz.stdin is not None
            sink, gz = pigz.stdin, None
        else:
            gz = gzip.GzipFile(fileobj=gpg.stdin, mode="wb", compresslevel=GZIP_LEVEL)
            sink = gz
        timed = _TimedWriter(sink)
        t0 = time.monotonic()
        with tarfile.open(fileobj=timed, mode="w|") as tar:
            if manifest["db"] is not None:
                for f in ("postgres.dump", "globals.sql"):
                    _add_file(tar, staging / "db" / f, f"db/{f}", manifest)
            for entry in manifest["apps_db"]:
                _add_file(tar, staging / entry["file"], entry["file"], manifest)
            base_tree = base["tree"] if base is not None else None
            for i, src in enumerate(sources):
                say(f"  {src}")
                report("files", 30 + 30 * i // max(len(sources), 1))
                for p in iter_tree(P(src), skip):
                    _add_file(tar, p, "root" + real(p), manifest, tree=tree, base=base_tree, times=times)
            files_end = time.monotonic()
            if tree is not None:
                manifest["tree"] = tree
            if kind == "delta":
                # "files" lists every file, as in a full backup, so an older `aquarium` (no delta
                # support) refuses this archive as damaged instead of restoring a partial tree.
                inherited = sorted(a for a, e in tree.items() if e["type"] == "file" and a not in manifest["files"])
                manifest["inherited"] = inherited
                manifest["files"].update({a: tree[a]["sha256"] for a in inherited})
            times["compress_encrypt"] = timed.seconds
            times["files"] = max(files_end - t0 - timed.seconds - times.get("sqlite", 0.0), 0.0)
            times.setdefault("sqlite", 0.0)
            manifest["timings"] = {k: round(v, 2) for k, v in times.items()}
            data = (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode()
            info = tarfile.TarInfo("manifest.json")
            info.size, info.mtime, info.mode = len(data), int(time.time()), 0o600
            tar.addfile(info, io.BytesIO(data))
        if gz is not None:
            gz.close()
            gpg.stdin.close()
        else:
            sink.close()
            if procs[1].wait() != 0:
                raise Fail("compressing the backup failed")
        if gpg.wait() != 0:
            raise Fail("encrypting the backup failed")
        os.chmod(str(target) + ".part", 0o600)
        os.replace(str(target) + ".part", target)
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(genv["GNUPGHOME"], ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(str(target) + ".part")
    times["total"] = time.monotonic() - began
    size = target.stat().st_size / 2**20
    what = (f"{len(manifest['files'])} changed of {sum(1 for e in tree.values() if e['type'] == 'file')} files"
            if kind == "delta" and tree is not None else f"{len(manifest['files'])} files")
    say(f"  backup written: {real(target)} ({size:.1f} MB, {what}"
        + (f", {len(manifest['db']['tables'])} tables" if manifest["db"] else "") + ")")
    say("  timings: " + ", ".join(f"{k} {v:.1f}s" for k, v in times.items()))
    if kind == "base":
        assert tree is not None
        index = {"format": 1, "name": name, "created": stamp, "size": target.stat().st_size,
                 "sha256": sha256_file(target), "layout": manifest["layout"], "hostname": manifest["hostname"],
                 "paths": manifest["paths"], "release": manifest["release"], "tree": tree}
        _gpg_write(json.dumps(index, sort_keys=True).encode(), key, Path(str(target) + ".index.gpg"))
    audit(f"backup {real(target)}")
    if to is None:
        prune_backups(cfg)
    return target


def db_admin_env() -> Optional[Dict[str, str]]:
    """libpq settings from the owner address in /etc/aquarium/db-admin.env, if that file exists.

    Used when the database is not the local supabase-db container (e.g. hosted Supabase or
    another Postgres); the local container is dumped as supabase_admin, which sees every schema."""
    url = read_kv(P(f"{ETC}/db-admin.env")).get("HERMES_DB_ADMIN_URL", "")
    parts = urllib.parse.urlsplit(url) if url else None
    if not parts or parts.scheme not in ("postgres", "postgresql") or not parts.hostname:
        return None
    env = {**os.environ, "PGHOST": parts.hostname,
           "PGPORT": str(parts.port or 5432), "PGUSER": urllib.parse.unquote(parts.username or "postgres"),
           "PGPASSWORD": urllib.parse.unquote(parts.password or ""),
           "PGDATABASE": urllib.parse.unquote(parts.path.lstrip("/")) or "postgres", "PGCONNECT_TIMEOUT": "20"}
    sslmode = urllib.parse.parse_qs(parts.query).get("sslmode")
    if sslmode:
        env["PGSSLMODE"] = sslmode[0]
    return env


def url_counts(env: Dict[str, str], dbname: str) -> Dict[str, int]:
    proc = run(["psql", "-d", dbname, "-At", "-F", "|", "-c", COUNT_SQL], check=False, timeout=900, env=env)
    counts: Dict[str, int] = {}
    for line in proc.stdout.decode(errors="replace").splitlines():
        name, _, value = line.partition("|")
        if value.strip().isdigit():
            counts[name] = int(value)
    return counts


def dump_with_admin_url(env: Dict[str, str], staging: Path) -> Dict:
    if not have("pg_dump"):
        raise Fail("pg_dump is not installed", "apt-get install -y postgresql-client")
    say("  database dump (owner address from db-admin.env)")
    dbdir = staging / "db"
    dbdir.mkdir()
    with open(dbdir / "postgres.dump", "wb") as fh:
        p = subprocess.run(["pg_dump", "-Fc", "-d", env["PGDATABASE"]], stdout=fh, stderr=subprocess.PIPE,
                           env=env, check=False)
    if p.returncode != 0:
        raise Fail("the database dump failed: " + p.stderr.decode(errors="replace").strip()[-300:],
                   "Check that the database in /etc/aquarium/db-admin.env is reachable.")
    with open(dbdir / "globals.sql", "wb") as fh:
        # roles without passwords: a hosted database does not let the owner read them
        subprocess.run(["pg_dumpall", "--globals-only", "--no-role-passwords"], stdout=fh,
                       stderr=subprocess.PIPE, env=env, check=False)
    return {"database": env["PGDATABASE"], "tables": url_counts(env, env["PGDATABASE"]), "via": "db-admin.env"}


def base_of(path: Path) -> Optional[str]:
    """The file name of the base backup a delta backup needs, from the delta's name."""
    m = DELTA_RE.search(path.name)
    return f"aquarium-backup-{m.group(1)}{BASE_SUFFIX}" if m else None


def prune_backups(cfg: Dict[str, str]) -> None:
    """Keep the newest BACKUP_KEEP backups, the newest base, and every base a kept delta needs."""
    keep = max(int(cfg["BACKUP_KEEP"]), 1)
    files = sorted(P(cfg["BACKUP_DIR"]).glob("aquarium-backup-*.tar.gz.gpg"))
    bases = [f for f in files if f.name.endswith(BASE_SUFFIX)]
    points = [f for f in files if f not in bases]
    for old in points[:-keep]:
        old.unlink()
    needed = {base_of(f) for f in points[-keep:]} | ({bases[-1].name} if bases else set())
    for b in bases:
        if b.name not in needed:
            for delta in P(cfg["BACKUP_DIR"]).glob(f"aquarium-backup-*+base-{b.name[16:32]}.tar.gz.gpg"):
                delta.unlink()  # unreachable: deltas older than every kept backup
            b.unlink()
            with contextlib.suppress(FileNotFoundError):
                Path(str(b) + ".index.gpg").unlink()


def _write_status(path: Path, st: Dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(st, fh, sort_keys=True)
    if os.geteuid() == 0:  # windows-footgun: ok — Linux-only server CLI
        # The dashboard (service user) reads progress and results; no secrets are in this file.
        with contextlib.suppress(KeyError):
            os.chown(tmp, 0, pwd.getpwnam(load_config()["SERVICE_USER"]).pw_gid)
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)


def load_base_status() -> Dict:
    try:
        st = json.loads(P(BASE_STATUS).read_text())
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def save_base_status(st: Dict) -> None:
    _write_status(P(BASE_STATUS), st)


def stamp_iso(stamp: str) -> str:
    return _dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(
        tzinfo=_dt.timezone.utc).isoformat(timespec="seconds")


def base_backup_units() -> Dict[str, str]:
    """The background base backup: a low-priority oneshot, started after each successful upgrade
    and nightly. Same text as deploy/aquarium-base-backup.{service,timer}."""
    return {
        f"{BASE_UNIT}.service": (
            "[Unit]\nDescription=Aquarium base backup (makes the next upgrade's backup quick)\n"
            "After=docker.service\n\n"
            f"[Service]\nType=oneshot\nExecStart={SELF_INSTALL} backup --base\n"
            "Nice=19\nIOSchedulingClass=idle\nPrivateTmp=yes\nNoNewPrivileges=yes\n"),
        f"{BASE_UNIT}.timer": (
            "[Unit]\nDescription=Nightly Aquarium base backup\n\n"
            "[Timer]\nOnCalendar=*-*-* 03:30:00\nPersistent=true\nRandomizedDelaySec=30min\n\n"
            "[Install]\nWantedBy=timers.target\n"),
    }


def _pid_state(pid: int) -> Optional[str]:
    """None when ``pid`` is gone or is not an aquarium process, else its /proc state letter."""
    try:
        if b"aquarium" not in Path(f"/proc/{pid}/cmdline").read_bytes():
            return None
        return Path(f"/proc/{pid}/stat").read_text(encoding="ascii").rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return None


def _terminate(pid: int) -> None:
    for sig, wait in ((signal.SIGTERM, 30.0), (signal.SIGKILL, 10.0)):
        if _pid_state(pid) in (None, "Z"):
            return
        with contextlib.suppress(OSError):
            os.kill(pid, sig)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and _pid_state(pid) not in (None, "Z"):
            time.sleep(0.1)


def stop_base_backup(cfg: Dict[str, str]) -> None:
    """Stop a queued/running background base backup and drop its partial files.

    Called by every foreground backup writer (upgrade, restore, manual and offsite backups) while
    it holds admin_lock(). The base job only switches to running while it holds admin_lock() too,
    so after this returns no base job writes until the caller's lock is released."""
    st = load_base_status()
    if st.get("state") in ("queued", "running"):
        say("  stopping the background base backup so this one can run")
        systemctl("stop", f"{BASE_UNIT}.service", check=False)
        pid = int(st.get("pid") or 0)
        if pid and pid != os.getpid():
            _terminate(pid)
        st.update(state="stopped", pid=None, finished=now_iso(),
                  error="stopped because another backup, restore or upgrade started")
        save_base_status(st)
    stop_base_parts(cfg)


def pick_base(cfg: Dict[str, str]) -> Optional[Dict]:
    """The newest usable base backup's index for an incremental backup, or None (take a full one)."""
    stop_base_backup(cfg)

    def full(why: str) -> None:
        say(f"  full backup: {why}")
        return None

    bases = sorted(P(cfg["BACKUP_DIR"]).glob(f"aquarium-backup-*{BASE_SUFFIX}"))
    if not bases:
        return full("no background base backup yet")
    path = bases[-1]
    index = Path(str(path) + ".index.gpg")
    try:
        key = backup_key(create=False)
    except Fail:
        return full("no backup key")
    raw = _gpg_read(index, key) if index.is_file() else None
    if raw is None:
        return full("the base backup's index is missing or does not open with the current backup key")
    try:
        idx = json.loads(raw)
        created = _dt.datetime.strptime(idx["created"], "%Y%m%dT%H%M%SZ").replace(tzinfo=_dt.timezone.utc)
    except (ValueError, KeyError, TypeError):
        return full("the base backup's index is damaged")
    if (idx.get("name") != path.name or idx.get("size") != path.stat().st_size or not idx.get("sha256")
            or not isinstance(idx.get("tree"), dict)):
        return full("the base backup does not match its index")
    if sha256_file(path) != idx["sha256"]:
        return full("the base backup is damaged (its checksum changed)")
    hours = (_dt.datetime.now(_dt.timezone.utc) - created).total_seconds() / 3600
    limit = float(cfg.get("BACKUP_BASE_MAX_AGE_HOURS") or DEFAULTS["BACKUP_BASE_MAX_AGE_HOURS"])
    if not -1 <= hours <= limit:
        return full(f"the base backup is {hours:.0f} hours old (limit {limit:.0f})")
    if (idx.get("layout") != layout(cfg) or idx.get("hostname") != socket.gethostname()
            or idx.get("paths") != backup_sources(cfg)):
        return full("the base backup was made for other folders or another server")
    say(f"  only the changes since the base backup of {stamp_iso(idx['created'])}")
    return idx


def start_base_backup(cfg: Dict[str, str], reason: str, after_job: Optional[str] = None) -> None:
    """Queue the background base backup. Never fails the caller: a base that never arrives only
    means the next upgrade takes a full backup."""
    try:
        changed = False
        for name, text in base_backup_units().items():
            path = P(f"{SYSTEMD}/{name}")
            if not path.is_file() or path.read_text() != text:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                os.chmod(path, 0o644)
                changed = True
        if changed:
            systemctl("daemon-reload", check=False)
            systemctl("enable", f"{BASE_UNIT}.timer", check=False)
            systemctl("start", f"{BASE_UNIT}.timer", check=False)
        prev = load_base_status()
        save_base_status({"state": "queued", "reason": reason, "after_job": after_job, "queued": now_iso(),
                          "last": prev.get("last")})
        proc = systemctl("start", "--no-block", f"{BASE_UNIT}.service", check=False)
        if proc.returncode != 0:
            raise Fail("systemd did not start " + BASE_UNIT)
        say("A background base backup is preparing the next upgrade.")
    except (Fail, OSError) as error:
        say(f"  WARN  background base backup not started: {error}")
        with contextlib.suppress(OSError):
            st = load_base_status()
            st.update(state="failed", finished=now_iso(), error=str(error), pid=None)
            save_base_status(st)


def run_base_backup(cfg: Dict[str, str]) -> int:
    """`aquarium backup --base`, in aquarium-base-backup.service (low priority). It never holds
    admin_lock() while it works, so it cannot make other aquarium commands fail."""
    lock_path = P(BASE_LOCK)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            say("a base backup is already running")
            return 0
        prev = load_base_status()
        queued = prev.get("state") == "queued"
        st = {"state": "queued", "pid": os.getpid(), "reason": prev.get("reason") if queued else "nightly",
              "after_job": prev.get("after_job") if queued else None,
              "queued": prev.get("queued") if queued else now_iso(), "last": prev.get("last")}
        save_base_status(st)

        def stop(signum, frame):
            raise SystemExit(128 + signum)

        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, stop)
        began = time.monotonic()
        try:
            while True:  # wait for a running upgrade/backup to finish; never block it
                try:
                    with admin_lock():
                        st.update(state="running", started=now_iso())
                        save_base_status(st)
                    break
                except Fail:
                    if time.monotonic() - began > 6 * 3600:
                        raise Fail("another aquarium command kept running for 6 hours")
                    time.sleep(5)
            step("Base backup")
            path = make_backup(cfg, label="base", kind="base")
        except (Fail, OSError, SystemExit) as error:
            cur = load_base_status()
            if cur.get("state") != "stopped":
                st.update(state="failed" if not isinstance(error, SystemExit) else "stopped", pid=None,
                          finished=now_iso(), error=str(error) or "stopped")
                save_base_status(st)
            stop_base_parts(cfg)
            if isinstance(error, SystemExit):
                return 1
            raise
        finished = now_iso()
        st.update(state="done", pid=None, finished=finished, error=None, name=path.name,
                  seconds=round(time.monotonic() - began),
                  last={"name": path.name, "created": stamp_iso(path.name[16:32]), "finished": finished})
        save_base_status(st)
    return 0


def stop_base_parts(cfg: Dict[str, str]) -> None:
    """Drop what an unfinished base backup left behind: its .part archive and staging folder."""
    folder = P(cfg["BACKUP_DIR"])
    for part in folder.glob(f"aquarium-backup-*{BASE_SUFFIX}*.part"):
        with contextlib.suppress(FileNotFoundError):
            part.unlink()
    for staging in folder.glob(".staging-base-*"):
        shutil.rmtree(staging, ignore_errors=True)


def cmd_backup(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    if getattr(args, "base", False):
        return run_base_backup(cfg)
    with admin_lock():
        step("Backup")
        target = make_backup(cfg, label=args.label, to=Path(args.to) if args.to else None)
        st = load_state()
        st["last_backup"] = real(target)
        if state_path().parent.exists():
            save_state(st)
    return 0


# --------------------------------------------------------------------------- restore


def open_backup(path: Path, key: Path, dest: Path) -> Dict:
    """Decrypt and unpack into ``dest`` (root-only), then check every file's checksum."""
    genv = gpg_env()
    try:
        gpg = subprocess.Popen(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase-file",
                                str(key), "--decrypt", str(path)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=genv)
        assert gpg.stdout is not None
        try:
            with tarfile.open(fileobj=gpg.stdout, mode="r|gz") as tar:
                tar.extractall(dest, filter="tar")
        except (tarfile.TarError, EOFError, OSError) as error:
            gpg.kill()
            raise Fail(f"cannot open the backup ({error.__class__.__name__})",
                       "Wrong backup key, or the file is damaged/incomplete.")
        if gpg.wait() != 0:
            raise Fail("cannot decrypt the backup: " + gpg.stderr.read().decode(errors="replace").strip()[-200:],
                       "Wrong backup key (use --key-file with the key saved when the backup was made), or a damaged file.")
    finally:
        shutil.rmtree(genv["GNUPGHOME"], ignore_errors=True)
    try:
        manifest = json.loads((dest / "manifest.json").read_text())
    except (OSError, ValueError):
        raise Fail("the backup has no manifest; it was not made by `aquarium backup` or is incomplete")
    inherited = set(manifest.get("inherited") or ()) if manifest.get("kind") == "delta" else set()
    bad = [name for name, digest in manifest.get("files", {}).items()
           if name not in inherited and (not (dest / name).is_file() or sha256_file(dest / name) != digest)]
    if bad:
        raise Fail(f"{len(bad)} file(s) in the backup are damaged, e.g. {bad[0]}", "Use another backup.")
    if manifest.get("kind") == "delta":
        _apply_base(path, key, dest, manifest)
    return manifest


def _apply_base(path: Path, key: Path, dest: Path, manifest: Dict) -> None:
    """Complete an opened delta backup from its base: every file of the delta's file list that the
    delta does not hold comes from the base (checksum-checked). Files deleted since the base are
    not in that list, so ``dest`` ends up exactly like a full backup made at the delta's time."""
    ref = manifest.get("base") or {}
    name = str(ref.get("name") or "")
    if not re.fullmatch(r"aquarium-backup-\d{8}T\d{6}Z\+base\.tar\.gz\.gpg", name):
        raise Fail("the backup names no valid base backup")
    base = path.parent / name
    if not base.is_file():
        raise Fail(f"this backup holds only the changes since {name}, which is missing",
                   f"Put {name} next to {path.name}, or use a full backup.")
    if sha256_file(base) != ref.get("sha256"):
        raise Fail(f"the base backup {name} is damaged or was replaced", "Use a full backup.")
    wanted = {arc: manifest["files"][arc] for arc in manifest.get("inherited") or ()}
    genv = gpg_env()
    try:
        gpg = subprocess.Popen(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase-file",
                                str(key), "--decrypt", str(base)], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, env=genv)
        assert gpg.stdout is not None
        try:  # only the inherited files: the base's own database dumps are never unpacked
            with tarfile.open(fileobj=gpg.stdout, mode="r|gz") as tar:
                for member in tar:
                    if member.isfile() and member.name in wanted:
                        tar.extract(member, dest, filter="tar")
            with open(os.devnull, "wb") as sink:  # read to the end so gpg never blocks on a full pipe
                shutil.copyfileobj(gpg.stdout, sink)
        except (tarfile.TarError, EOFError, OSError) as error:
            gpg.kill()
            raise Fail(f"cannot open the base backup {name} ({error.__class__.__name__})", "Use a full backup.")
        if gpg.wait() != 0:
            raise Fail(f"cannot decrypt the base backup {name}", "Use a full backup.")
    finally:
        shutil.rmtree(genv["GNUPGHOME"], ignore_errors=True)
    bad = [arc for arc, digest in wanted.items()
           if not (dest / arc).is_file() or sha256_file(dest / arc) != digest]
    if bad:
        raise Fail(f"the base backup {name} does not hold {bad[0]} as expected", "Use a full backup.")


def check_backup_complete(path: Path) -> None:
    """Before anything changes: a delta's base must be next to it and unchanged."""
    m = DELTA_RE.search(path.name)
    if not m:
        return
    base = path.parent / f"aquarium-backup-{m.group(1)}{BASE_SUFFIX}"
    raw = _gpg_read(Path(str(base) + ".index.gpg"), backup_key(create=False)) if base.is_file() else None
    try:
        digest = json.loads(raw)["sha256"] if raw else None
    except (ValueError, KeyError, TypeError):
        digest = None
    if not digest or sha256_file(base) != digest:
        raise Fail(f"{path.name} holds only the changes since {base.name}, which is missing or damaged",
                   "Nothing was changed. Restore a full backup with `aquarium restore`.")


def pg_restore_into(cfg: Dict[str, str], dump: Path, dbname: str, clean: bool) -> int:
    argv = ["docker", "exec", "-i", cfg["DB_CONTAINER"], "pg_restore", "-U", "supabase_admin", "-d", dbname]
    if clean:
        argv += ["--clean", "--if-exists"]
    with open(dump, "rb") as fh:
        p = subprocess.run(argv, stdin=fh, capture_output=True, check=False)
    errors = len(re.findall(rb"pg_restore: error:", p.stderr))
    return errors


def compare_counts(expected: Dict[str, int], actual: Dict[str, int]) -> List[str]:
    return [f"{t}: backup {n}, restored {actual.get(t)}" for t, n in sorted(expected.items()) if actual.get(t) != n]


def psql(cfg: Dict[str, str], sql: str, db: str = "postgres") -> subprocess.CompletedProcess:
    return run(["docker", "exec", cfg["DB_CONTAINER"], "psql", "-U", "supabase_admin", "-d", db,
                "-v", "ON_ERROR_STOP=1", "-At", "-c", sql], check=False, timeout=600)


def restore_test(cfg: Dict[str, str], manifest: Dict, staging: Path) -> List[str]:
    """Restore the database into a scratch database, compare row counts, drop it."""
    problems: List[str] = []
    if not manifest.get("db"):
        return problems
    url_env = None if db_running(cfg) else db_admin_env()
    if url_env is not None:
        return restore_test_url(url_env, manifest, staging)
    if not db_running(cfg):
        return ["the database is not running here, so the dump could not be test-restored"]
    scratch = "aquarium_restore_test"
    psql(cfg, f"DROP DATABASE IF EXISTS {scratch}")
    if psql(cfg, f"CREATE DATABASE {scratch}").returncode != 0:
        return ["could not create the scratch database for the test"]
    try:
        errors = pg_restore_into(cfg, staging / "db/postgres.dump", scratch, clean=False)
        diff = compare_counts(manifest["db"]["tables"], db_counts(cfg, scratch))
        if diff:
            problems += [f"row count differs: {d}" for d in diff[:20]]
        say(f"  database: {len(manifest['db']['tables'])} tables restored into a scratch copy"
            + (f" ({errors} pg_restore warnings, row counts decide)" if errors else ""))
    finally:
        psql(cfg, f"DROP DATABASE IF EXISTS {scratch}")
    return problems


def restore_test_url(env: Dict[str, str], manifest: Dict, staging: Path) -> List[str]:
    """Same test through the db-admin.env owner: a scratch database on that server, then dropped."""
    scratch = "aquarium_restore_test"

    def sql(text: str) -> subprocess.CompletedProcess:
        return run(["psql", "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-At", "-c", text], check=False,
                   timeout=600, env=env)

    sql(f"DROP DATABASE IF EXISTS {scratch}")
    if sql(f"CREATE DATABASE {scratch}").returncode != 0:
        return ["could not create the scratch database for the test"]
    try:
        with open(staging / "db/postgres.dump", "rb") as fh:
            subprocess.run(["pg_restore", "--no-owner", "-d", scratch], stdin=fh, capture_output=True,
                           env=env, check=False)
        diff = compare_counts(manifest["db"]["tables"], url_counts(env, scratch))
        say(f"  database: {len(manifest['db']['tables'])} tables restored into a scratch copy")
        return [f"row count differs: {d}" for d in diff[:20]]
    finally:
        sql(f"DROP DATABASE IF EXISTS {scratch}")


def supabase_others(cfg: Dict[str, str]) -> List[str]:
    names = out(["docker", "ps", "--format", "{{.Names}}"], check=False).split()
    return [n for n in names if n.startswith("supabase-") and n != cfg["DB_CONTAINER"]]


def cmd_restore(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    path = Path(args.file)
    if not path.is_file():
        raise Fail(f"{args.file} not found")
    key = Path(args.key_file) if args.key_file else backup_key(create=False)
    with admin_lock():
        stop_base_backup(cfg)
        base = P(cfg["BACKUP_DIR"])
        base.mkdir(parents=True, exist_ok=True)
        os.chmod(base, 0o700)
        staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=base))
        try:
            step(f"Opening {path.name}")
            manifest = open_backup(path, key, staging)
            say(f"  made {manifest['created']} on {manifest.get('hostname')} (release {manifest.get('release')}, "
                f"label {manifest.get('label')}); {len(manifest['files'])} files, checksums ok")
            if args.app:
                return cmd_restore_app(cfg, args, manifest, staging)
            if args.test:
                step("Restore test (nothing on this server is changed)")
                problems = restore_test(cfg, manifest, staging) + restore_test_apps(cfg, manifest, staging)
                if problems:
                    for p in problems:
                        say(f"  FAIL  {p}")
                    raise Fail("the restore test found problems", "Use another backup, and check the database health.")
                say("\nRestore test passed: the backup opens, every file matches, the database restores.")
                audit(f"restore --test {real(path)}: ok")
                return 0
            say("\nThis will REPLACE on this server:")
            for p in manifest["paths"]:
                say(f"  {p}")
            if manifest.get("db"):
                say(f"  the whole database ({len(manifest['db']['tables'])} app/auth/storage tables)")
            for entry in manifest.get("apps_db") or []:
                say(f"  app database {entry['database']} ({entry['mode']} apps cluster)")
            if not args.yes:
                say("\nNothing changed. Re-run with --yes to restore (a safety backup of the current state is taken first).")
                return 0
            return _restore_apply(cfg, manifest, staging, args)
        finally:
            shutil.rmtree(staging, ignore_errors=True)


def _restore_apply(cfg: Dict[str, str], manifest: Dict, staging: Path, args: argparse.Namespace) -> int:
    stamp = utcnow()
    if not args.no_safety_backup:
        step("Safety backup of the current state")
        make_backup(cfg, label="pre-restore")
    units = service_units()
    required = running_units(units)
    step("Stopping services")
    for unit in reversed(units):
        systemctl("stop", unit, check=False)
    others = supabase_others(cfg) if manifest.get("db") and db_running(cfg) else []
    for name in others:
        run(["docker", "stop", name], check=False)
    try:
        step("Putting files back")
        moved = []
        for p in manifest["paths"]:
            src = staging / ("root" + p)
            dest = P(p)
            if not src.exists() and not src.is_symlink():
                continue
            if dest.exists() or dest.is_symlink():
                aside = dest.with_name(f"{dest.name}.pre-restore-{stamp}")
                os.rename(dest, aside)
                moved.append(real(aside))
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            say(f"  {p}")
        if manifest.get("db"):
            step("Restoring the database")
            errors = pg_restore_into(cfg, staging / "db/postgres.dump", "postgres", clean=True)
            diff = compare_counts(manifest["db"]["tables"], db_counts(cfg, "postgres"))
            say(f"  pg_restore finished ({errors} warnings); "
                + ("row counts match the backup" if not diff else f"{len(diff)} tables differ"))
            for d in diff[:20]:
                say(f"  FAIL  {d}")
        if manifest.get("apps_db"):
            step("Restoring app databases")
        for entry in manifest.get("apps_db") or []:
            if not apps_cluster_running(apps_target(cfg, entry["mode"])):
                say(f"  SKIP  {entry['database']}: the {entry['mode']} apps cluster is not running; "
                    f"later: aquarium apps cluster up {entry['mode']}, then restore --app {entry['slug']} "
                    f"--mode {entry['mode']}")
                continue
            for d in restore_app_db(cfg, manifest, staging, entry)[:20]:
                say(f"  FAIL  {entry['database']}: {d}")
    finally:
        for name in others:
            run(["docker", "start", name], check=False)
    rel = manifest.get("release")
    if rel and LABEL_RE.match(rel) and P(f"{AQ}/releases/{rel}").is_dir() and rel != current_release():
        say(f"  switching code back to {rel} (the version the backup was made with)")
        symlink_swap(P(f"{AQ}/current"), f"releases/{rel}")
    elif rel and rel != current_release():
        say(f"  note: the backup was made with {rel}, which is not installed; keeping {current_release()}")
    step("Starting services")
    restart_services(units)
    failed = wait_healthy(cfg, required)
    audit(f"restore {manifest.get('created')}: {'ok' if not failed else 'health check failed'}")
    if moved:
        say("\nThe replaced files/folders were kept next to the originals:")
        for m in moved:
            say(f"  {m}")
    if failed:
        raise Fail("restored, but the health check fails: " + ", ".join(failed),
                   "Run `aquarium doctor` and `aquarium logs <service>`.")
    say("\nRestore finished; everything is healthy.")
    return 0


# --------------------------------------------------------------------------- local app databases (FG-33)
#
# Every local app gets one database per mode on a dedicated Postgres cluster (B2, decisions 1/2):
# `prod` databases on the apps cluster, `dev` databases on the separate dev instance (decision 18).
# Nothing here touches Aquarium's own database except reading one approval row. The service user
# reaches these verbs only through the sudoers argv `aquarium apps db <verb> <mode>`, with the slug
# and any other input in a JSON object on stdin (root may also pass the slug in argv). See deploy/install/apps-db/README.md.

APP_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
APP_MODES = ("prod", "dev")
APP_DB_VERBS = ("create", "migrate", "status", "suspend", "resume", "drop", "archive", "restore")
APP_DB_NAME_RE = re.compile(r"^lapp_[a-z0-9_]{1,30}_[0-9a-f]{8}_(?:prod|dev)$")
APPROVAL_REF_RE = re.compile(r"^apr_[0-9a-f]{32}$")
MIGRATION_NAME_RE = re.compile(r"^[0-9]{1,20}_[A-Za-z0-9_.-]{1,80}\.sql$")
APP_SCHEMA_RE = re.compile(r"^app_[a-z0-9_]{1,40}$")
APPS_COMPOSE = "deploy/install/apps-db/docker-compose.yml"
APPS_SPEC_MAX = 8 * 2**20
APPROVAL_MAX_AGE_HOURS = 24
APP_ROLE_KINDS = ("owner", "rw", "ro")


def apps_slug(slug: str) -> str:
    if not APP_SLUG_RE.match(slug or "") or "--" in slug or slug.endswith("-"):
        raise Fail(f"invalid app slug {slug!r}", "Use 1-40 lowercase letters, digits and single dashes, starting with a letter.")
    return slug


def apps_mode(mode: str) -> str:
    if mode not in APP_MODES:
        raise Fail(f"invalid mode {mode!r}", "Use prod or dev.")
    return mode


def app_db_name(slug: str, mode: str) -> str:
    """lapp_<id>_<mode>; the hash keeps `a-b` and `a_b`-like slugs apart and fits role names in 63 bytes."""
    digest = hashlib.sha256(apps_slug(slug).encode()).hexdigest()[:8]
    return f"lapp_{slug.replace('-', '_')[:30]}_{digest}_{apps_mode(mode)}"


def app_roles(db: str) -> Dict[str, str]:
    return {kind: f"{db}_{kind}" for kind in APP_ROLE_KINDS}


def apps_target(cfg: Dict[str, str], mode: str) -> Dict[str, str]:
    key = "PROD" if apps_mode(mode) == "prod" else "DEV"
    return {"name": mode, "container": cfg[f"APPS_DB_{key}_CONTAINER"], "port": cfg[f"APPS_DB_{key}_PORT"],
            "mem": cfg[f"APPS_DB_{key}_MEM"], "data": f"{cfg['APPS_BASE'].rstrip('/')}/db/{mode}",
            "env": f"{ETC}/apps-db-{mode}.env"}


def app_dsn_dir(slug: str) -> Path:
    return P(f"{ETC}/apps/{apps_slug(slug)}")


def app_dsn_path(slug: str, mode: str, kind: str) -> Path:
    return app_dsn_dir(slug) / f"db-{apps_mode(mode)}-{kind}.dsn"


def sql_lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def sql_ident(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def apps_psql(container: str, sql: str, db: str = "postgres", user: str = "supabase_admin",
              tcp: bool = False, timeout: float = 600) -> subprocess.CompletedProcess:
    """psql inside an apps cluster container, SQL on stdin (never argv: it may hold password verifiers).

    ``tcp`` connects over the container's loopback so ``user`` is the session user (no superuser)."""
    argv = ["docker", "exec", "-i", "-u", "postgres", container, "psql", "-X", "-q", "-At", "-F", "|",
            "-v", "ON_ERROR_STOP=1", "-U", user, "-d", db] + (["-h", "127.0.0.1"] if tcp else []) + ["-f", "-"]
    return run(argv, input=sql.encode(), check=False, timeout=timeout)


def apps_sql_ok(container: str, sql: str, db: str = "postgres", what: str = "the database command") -> str:
    proc = apps_psql(container, sql, db)
    if proc.returncode != 0:
        tail = (proc.stderr or b"").decode(errors="replace").strip().splitlines()[-3:]
        raise Fail(f"{what} failed: " + " / ".join(tail)[-400:])
    return proc.stdout.decode(errors="replace")


def apps_cluster_running(target: Dict[str, str]) -> bool:
    return have("docker") and run(["docker", "inspect", "-f", "{{.State.Running}}", target["container"]],
                                  check=False).stdout.strip() == b"true"


def apps_require_cluster(target: Dict[str, str]) -> None:
    if not apps_cluster_running(target):
        raise Fail(f"the {target['name']} apps database cluster ({target['container']}) is not running",
                   f"Run `aquarium apps cluster up {target['name']}` as root.")


def app_db_exists(target: Dict[str, str], db: str) -> bool:
    return apps_sql_ok(target["container"], f"SELECT 1 FROM pg_database WHERE datname = {sql_lit(db)};",
                       what="looking up the database").strip() == "1"


def list_app_dbs(target: Dict[str, str]) -> List[str]:
    rows = apps_sql_ok(target["container"], "SELECT datname FROM pg_database WHERE datname LIKE 'lapp\\_%' "
                       "ORDER BY 1;", what="listing app databases").split()
    return [r for r in rows if APP_DB_NAME_RE.match(r)]


def scram_verifier(password: str, iterations: int = 4096) -> str:
    """A SCRAM-SHA-256 verifier, so the plain password never reaches the server or its logs."""
    salt = secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    stored = hashlib.sha256(hmac.new(salted, b"Client Key", "sha256").digest()).digest()
    server = hmac.new(salted, b"Server Key", "sha256").digest()

    def b64(data: bytes) -> str:
        return base64.b64encode(data).decode()
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored)}:{b64(server)}"


def read_apps_spec(allowed: Sequence[str]) -> Dict:
    """The one JSON object the caller may pipe on stdin; unknown keys are refused."""
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    raw = sys.stdin.buffer.read(APPS_SPEC_MAX + 1)
    if len(raw) > APPS_SPEC_MAX:
        raise Fail("the request on stdin is too large")
    if not raw.strip():
        return {}
    try:
        spec = json.loads(raw)
    except ValueError:
        raise Fail("stdin is not a JSON object")
    if not isinstance(spec, dict):
        raise Fail("stdin is not a JSON object")
    extra = sorted(set(spec) - set(allowed))
    if extra:
        raise Fail(f"unexpected keys on stdin: {', '.join(extra)}")
    return spec


def apps_approvals_path() -> Path:
    return P("/var/lib/aquarium/apps-db-approvals.json")


def require_prod_approval(cfg: Dict[str, str], slug: str, verb: str, spec: Dict) -> str:
    """Prod verbs need an approved C6 record for this tool; each approval works once per verb."""
    ref = spec.get("approval_ref")
    if not isinstance(ref, str) or not APPROVAL_REF_RE.match(ref):
        raise Fail(f"`{verb}` on a prod database needs an approved approval_ref on stdin",
                   'Pipe {"approval_ref": "apr_..."} from the promotion that was approved.')
    schema = cfg["APPS_APPROVALS_SCHEMA"]
    if not APP_SCHEMA_RE.match(schema):
        raise Fail(f"APPS_APPROVALS_SCHEMA={schema!r} is not a valid schema name")
    used_path = apps_approvals_path()
    used = json.loads(used_path.read_text()) if used_path.is_file() else {}
    if verb in used.get(ref, []):
        raise Fail(f"approval {ref} was already used for `{verb}`", "Ask for a new approval.")
    proc = psql(cfg, f"SELECT count(*) FROM {schema}.approvals WHERE id = {sql_lit(ref)} "
                     f"AND target_ref = {sql_lit('tool:' + slug)} AND decision = 'approved' "
                     f"AND created_at > now() - interval '{APPROVAL_MAX_AGE_HOURS} hours'")
    if proc.returncode != 0 or proc.stdout.decode(errors="replace").strip() != "1":
        raise Fail(f"approval {ref} is not an approved, recent approval for tool:{slug}",
                   "Promotion must be approved (C6) before prod databases change.")
    used.setdefault(ref, []).append(verb)
    write_private(used_path, (json.dumps(used, sort_keys=True) + "\n").encode())
    return ref


def apps_answer(data: Dict) -> int:
    print(json.dumps(data, sort_keys=True), flush=True)
    return 0 if data.get("ok") else 1


def harden_apps_cluster(target: Dict[str, str]) -> None:
    """No app role may connect to anything but its own database (not even `postgres`)."""
    apps_sql_ok(target["container"], """
DO $aq$
DECLARE d text;
BEGIN
  FOR d IN SELECT datname FROM pg_database WHERE datallowconn LOOP
    EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', d);
  END LOOP;
END
$aq$;
""", what="hardening the apps cluster")


def app_role_sql(cfg: Dict[str, str], role: str, kind: str, verifier: Optional[str]) -> str:
    limit = int(cfg["APPS_DB_CONN_LIMIT"])
    timeout = cfg["APPS_DB_STATEMENT_TIMEOUT"]
    if not re.match(r"^[0-9]{1,6}(?:ms|s|min)$", timeout):
        raise Fail(f"APPS_DB_STATEMENT_TIMEOUT={timeout!r} is not like 30s")
    sql = (f"DO $aq$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {sql_lit(role)}) "
           f"THEN CREATE ROLE {sql_ident(role)}; END IF; END $aq$;\n"
           f"ALTER ROLE {sql_ident(role)} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
           f"NOBYPASSRLS NOINHERIT CONNECTION LIMIT {limit}"
           + (f" PASSWORD {sql_lit(verifier)}" if verifier else "") + ";\n"
           f"ALTER ROLE {sql_ident(role)} SET statement_timeout = {sql_lit(timeout)};\n"
           f"ALTER ROLE {sql_ident(role)} SET idle_in_transaction_session_timeout = '60s';\n"
           f"ALTER ROLE {sql_ident(role)} SET search_path = public, extensions;\n")
    if kind == "ro":
        sql += f"ALTER ROLE {sql_ident(role)} SET default_transaction_read_only = on;\n"
    return sql


def app_grants_sql(db: str) -> str:
    """Inside the app database: who may do what (re-run after restores; idempotent)."""
    r = {k: sql_ident(v) for k, v in app_roles(db).items()}
    return f"""
CREATE SCHEMA IF NOT EXISTS extensions;
REVOKE ALL ON SCHEMA extensions FROM PUBLIC;
GRANT USAGE ON SCHEMA extensions TO {r['owner']}, {r['rw']}, {r['ro']};
CREATE EXTENSION IF NOT EXISTS pgcrypto SCHEMA extensions;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp" SCHEMA extensions;
CREATE SCHEMA IF NOT EXISTS aquarium_meta;
REVOKE ALL ON SCHEMA aquarium_meta FROM PUBLIC;
CREATE TABLE IF NOT EXISTS aquarium_meta.app (slug text NOT NULL, mode text NOT NULL);
CREATE TABLE IF NOT EXISTS aquarium_meta.migrations (
  name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now());
CREATE SCHEMA IF NOT EXISTS supabase_migrations;
REVOKE ALL ON SCHEMA supabase_migrations FROM PUBLIC;
CREATE TABLE IF NOT EXISTS supabase_migrations.schema_migrations (
  version text PRIMARY KEY, statements text[], name text);
GRANT USAGE ON SCHEMA supabase_migrations TO {r['rw']}, {r['ro']};
GRANT SELECT ON supabase_migrations.schema_migrations TO {r['rw']}, {r['ro']};
ALTER SCHEMA public OWNER TO {r['owner']};
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO {r['rw']}, {r['ro']};
ALTER DEFAULT PRIVILEGES FOR ROLE {r['owner']} IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {r['rw']};
ALTER DEFAULT PRIVILEGES FOR ROLE {r['owner']} IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {r['rw']};
ALTER DEFAULT PRIVILEGES FOR ROLE {r['owner']} IN SCHEMA public GRANT SELECT ON TABLES TO {r['ro']};
ALTER DEFAULT PRIVILEGES FOR ROLE {r['owner']} IN SCHEMA public GRANT SELECT ON SEQUENCES TO {r['ro']};
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {r['rw']};
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {r['rw']};
GRANT SELECT ON ALL TABLES IN SCHEMA public TO {r['ro']};
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO {r['ro']};
"""


def ensure_app_db(cfg: Dict[str, str], target: Dict[str, str], slug: str, mode: str,
                  rotate: bool = False) -> Tuple[bool, Dict[str, str]]:
    """Create (or repair) database, roles, grants and DSN files. Existing passwords are kept."""
    db = app_db_name(slug, mode)
    roles = app_roles(db)
    harden_apps_cluster(target)
    existing = set(apps_sql_ok(target["container"], "SELECT rolname FROM pg_roles WHERE rolname IN ("
                               + ", ".join(sql_lit(r) for r in roles.values()) + ");", what="looking up roles").split())
    sql = "SET log_statement = 'none';\n"
    new_dsns: Dict[str, str] = {}
    for kind, role in roles.items():
        path = app_dsn_path(slug, mode, kind)
        verifier = None
        if rotate or role not in existing or not path.is_file():
            password = secrets.token_urlsafe(32)
            verifier = scram_verifier(password)
            new_dsns[kind] = (f"postgresql://{role}:{password}@{cfg['APPS_DB_HOST']}:{target['port']}/{db}"
                              "?sslmode=disable")
        sql += app_role_sql(cfg, role, kind, verifier)
    apps_sql_ok(target["container"], sql, what="creating the app roles")
    created = not app_db_exists(target, db)
    if created:
        apps_sql_ok(target["container"], f"CREATE DATABASE {sql_ident(db)} OWNER {sql_ident(roles['owner'])} "
                    "ENCODING 'UTF8' TEMPLATE template0;", what="creating the database")
    apps_sql_ok(target["container"],
                f"REVOKE ALL ON DATABASE {sql_ident(db)} FROM PUBLIC;\n"
                f"GRANT CONNECT, TEMPORARY ON DATABASE {sql_ident(db)} TO "
                + ", ".join(sql_ident(r) for r in roles.values()) + ";", what="granting connect")
    apps_sql_ok(target["container"], app_grants_sql(db)
                + "DELETE FROM aquarium_meta.app;\n"
                f"INSERT INTO aquarium_meta.app (slug, mode) VALUES ({sql_lit(slug)}, {sql_lit(mode)});\n",
                db=db, what="setting up the database")
    folder = app_dsn_dir(slug)
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    for kind, dsn in new_dsns.items():
        write_private(app_dsn_path(slug, mode, kind), (dsn + "\n").encode())
    return created, {k: real(app_dsn_path(slug, mode, k)) for k in APP_ROLE_KINDS}


def app_db_dump(target: Dict[str, str], db: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        p = subprocess.run(["docker", "exec", "-u", "postgres", target["container"], "pg_dump", "-U", "supabase_admin",
                            "-d", db, "-Fc"], stdout=fh, stderr=subprocess.PIPE, check=False)
    if p.returncode != 0:
        with contextlib.suppress(FileNotFoundError):
            dest.unlink()
        raise Fail(f"dumping {db} failed: " + p.stderr.decode(errors="replace").strip()[-300:])


def app_safety_dump(cfg: Dict[str, str], target: Dict[str, str], db: str, why: str) -> str:
    folder = P(f"{cfg['APPS_BASE'].rstrip('/')}/db-backups")
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    dest = folder / f"{db}-{utcnow()}-{why}.dump"
    app_db_dump(target, db, dest)
    return real(dest)


def app_archive_dump(cfg: Dict[str, str], db: str, ref: object, need: bool = True) -> Optional[Path]:
    """The archive copy ``archive`` wrote for ``db`` (``backup_ref``); nothing else may be restored.

    With ``need=False`` a copy that is gone (``apps copies prune``) is ``None`` instead of an error."""
    folder = P(f"{cfg['APPS_BASE'].rstrip('/')}/db-backups")
    name = Path(ref).name if isinstance(ref, str) else ""
    if (not isinstance(ref, str) or real(folder / name) != ref
            or not re.fullmatch(re.escape(db) + r"-[0-9]{8}T[0-9]{6}Z-archive\.dump", name)):
        raise Fail(f"backup_ref {ref!r} is not an archive copy of {db}",
                   "Pass the backup_ref that `apps db archive` returned.")
    dump = folder / name
    if not need and not os.path.lexists(dump):
        return None
    if dump.is_symlink() or not dump.is_file():
        raise Fail(f"the archive copy {ref} is missing", "Restore the app database from a backup instead.")
    return dump


def app_counts(target: Dict[str, str], db: str) -> Dict[str, int]:
    proc = apps_psql(target["container"], COUNT_SQL + ";", db, timeout=900)
    counts: Dict[str, int] = {}
    for line in proc.stdout.decode(errors="replace").splitlines():
        name, _, value = line.partition("|")
        if value.strip().isdigit():
            counts[name] = int(value)
    return counts


def app_migrations(spec: Dict) -> List[Tuple[str, str]]:
    items = spec.get("migrations")
    if items is None:
        return []
    if not isinstance(items, list):
        raise Fail("migrations must be a list")
    seen: Dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {"name", "sql"} or not isinstance(item["sql"], str):
            raise Fail('each migration must be {"name": ..., "sql": ...}')
        name = item["name"]
        if not isinstance(name, str) or not MIGRATION_NAME_RE.match(name):
            raise Fail(f"bad migration file name {name!r}", "Name them like 20260101120000_create_notes.sql.")
        if name in seen:
            raise Fail(f"migration {name} is listed twice")
        seen[name] = item["sql"]
    return sorted(seen.items())


def apply_migration(target: Dict[str, str], db: str, name: str, sql: str) -> None:
    """Run one migration as the owner role in a single transaction, then record it.

    The text is wrapped in a dollar-quoted EXECUTE with a random tag, so psql meta-commands
    (``\\!`` and friends) inside a migration are just SQL text the server rejects."""
    tag = "aqm_" + secrets.token_hex(8)
    if f"${tag}$" in sql:
        raise Fail("migration text collides with the wrapper; try again")
    owner = app_roles(db)["owner"]
    wrapped = (f"BEGIN;\nSET LOCAL statement_timeout = '15min';\n"
               f"DO ${tag}_do$ BEGIN EXECUTE ${tag}${sql}${tag}$; END ${tag}_do$;\nCOMMIT;\n")
    proc = apps_psql(target["container"], wrapped, db, user=owner, tcp=True, timeout=1200)
    if proc.returncode != 0:
        tail = (proc.stderr or b"").decode(errors="replace").strip().splitlines()[-3:]
        raise Fail(f"migration {name} failed (nothing from it was applied): " + " / ".join(tail)[-400:])
    # aquarium_meta is the authority; supabase_migrations.schema_migrations mirrors it in the
    # Supabase CLI shape, so the app's /api/health can report it and `supabase db push`
    # after a move to supabase.com sees what is applied.
    version, _, label = name[: -len(".sql")].partition("_")
    apps_sql_ok(target["container"], "INSERT INTO aquarium_meta.migrations (name, sha256) VALUES ("
                f"{sql_lit(name)}, {sql_lit(hashlib.sha256(sql.encode()).hexdigest())});\n"
                "INSERT INTO supabase_migrations.schema_migrations (version, name) VALUES ("
                f"{sql_lit(version)}, {sql_lit(label)}) ON CONFLICT (version) DO NOTHING;", db,
                what="recording the migration")
    apps_sql_ok(target["container"], app_grants_sql(db), db, what="re-granting")


def app_db_status(cfg: Dict[str, str], target: Dict[str, str], slug: str, mode: str) -> Dict:
    db = app_db_name(slug, mode)
    base = {"ok": True, "verb": "status", "slug": slug, "mode": mode, "database": db,
            "target": target["container"], "cluster_running": apps_cluster_running(target)}
    if not base["cluster_running"]:
        return {**base, "exists": False}
    if not app_db_exists(target, db):
        return {**base, "exists": False}
    roles = app_roles(db)
    rows = apps_sql_ok(target["container"], "SELECT rolname, rolconnlimit FROM pg_roles WHERE rolname IN ("
                       + ", ".join(sql_lit(r) for r in roles.values()) + ");", what="reading roles")
    limits = dict(line.split("|") for line in rows.splitlines() if "|" in line)
    size = apps_sql_ok(target["container"], f"SELECT pg_database_size({sql_lit(db)});", what="reading size").strip()
    applied = apps_sql_ok(target["container"], "SELECT name FROM aquarium_meta.migrations ORDER BY 1;", db,
                          what="reading migrations").split()
    return {**base, "exists": True, "size_bytes": int(size or 0), "migrations": applied,
            "suspended": bool(limits) and all(v == "0" for v in limits.values()),
            "connection_limits": {k: int(limits.get(r, -1)) for k, r in roles.items()}}


def set_conn_limit(target: Dict[str, str], db: str, limit: int) -> None:
    sql = "".join(f"ALTER ROLE {sql_ident(r)} CONNECTION LIMIT {limit};\n" for r in app_roles(db).values())
    if limit == 0:
        sql += (f"SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = {sql_lit(db)} "
                "AND pid <> pg_backend_pid();\n")
    apps_sql_ok(target["container"], sql, what="changing the connection limit")


def apps_db_verb(cfg: Dict[str, str], verb: str, slug: Optional[str], mode: str) -> Dict:
    mode = apps_mode(mode)
    allowed = ["slug"] + {"create": ["approval_ref"], "migrate": ["approval_ref", "migrations"], "status": [],
               "suspend": ["approval_ref"], "resume": ["approval_ref"], "drop": ["approval_ref", "confirm"],
               "archive": ["approval_ref"], "restore": ["approval_ref", "backup_ref"]}[verb]
    spec = read_apps_spec(allowed)
    if slug is not None and "slug" in spec:
        raise Fail("the slug was given twice", "Pass it either in argv or as \"slug\" on stdin.")
    if slug is None:
        slug = spec.pop("slug", None)
        if not isinstance(slug, str):
            raise Fail("no app slug", "Pass it as \"slug\" in the JSON object on stdin.")
    slug = apps_slug(slug)
    target = apps_target(cfg, mode)
    db = app_db_name(slug, mode)
    if verb == "status":
        return app_db_status(cfg, target, slug, mode)
    if verb == "drop" and spec.get("confirm") != slug:
        raise Fail(f"dropping {db} deletes its data for good; confirmation missing",
                   f'Pipe {{"confirm": "{slug}"}} after the member confirmed.')
    apps_require_cluster(target)
    if verb == "create":
        approval = require_prod_approval(cfg, slug, verb, spec) if mode == "prod" else None
        created, dsns = ensure_app_db(cfg, target, slug, mode)
        audit(f"apps db create {slug} {mode}: {db} ({'new' if created else 'repaired'})")
        return {"ok": True, "verb": verb, "slug": slug, "mode": mode, "database": db, "target": target["container"],
                "created": created, "dsn_files": dsns, "approval_ref": approval}
    if verb == "restore":
        return app_db_unarchive(cfg, target, slug, mode, spec)
    if not app_db_exists(target, db):
        raise Fail(f"{db} does not exist", f"Run `aquarium apps db create {slug} {mode}` first.")
    if verb == "migrate":
        wanted = app_migrations(spec)
        rows = apps_sql_ok(target["container"], "SELECT name, sha256 FROM aquarium_meta.migrations;", db,
                           what="reading applied migrations")
        applied = dict(line.split("|", 1) for line in rows.splitlines() if "|" in line)
        pending = []
        for name, sql in wanted:
            digest = hashlib.sha256(sql.encode()).hexdigest()
            if name in applied:
                if applied[name] != digest:
                    raise Fail(f"migration {name} changed after it was applied",
                               "Never edit an applied migration; add a new one.")
                continue
            if any(name < done for done in applied):
                raise Fail(f"migration {name} sorts before one already applied",
                           "Give new migrations a later timestamp prefix.")
            pending.append((name, sql))
        approval = require_prod_approval(cfg, slug, verb, spec) if mode == "prod" and pending else None
        backup = app_safety_dump(cfg, target, db, "pre-migrate") if mode == "prod" and pending else None
        done = []
        for name, sql in pending:
            apply_migration(target, db, name, sql)
            done.append(name)
        audit(f"apps db migrate {slug} {mode}: {len(done)} applied")
        return {"ok": True, "verb": verb, "slug": slug, "mode": mode, "database": db, "applied": done,
                "already_applied": sorted(applied), "backup_ref": backup, "approval_ref": approval}
    approval = require_prod_approval(cfg, slug, verb, spec) if mode == "prod" else None
    if verb in ("suspend", "resume"):
        set_conn_limit(target, db, 0 if verb == "suspend" else int(cfg["APPS_DB_CONN_LIMIT"]))
        audit(f"apps db {verb} {slug} {mode}")
        return {"ok": True, "verb": verb, "slug": slug, "mode": mode, "database": db, "approval_ref": approval}
    if verb == "archive":
        # The copy comes first: if it fails, nothing is suspended (Fail propagates).
        backup = app_safety_dump(cfg, target, db, "archive")
        size = P(backup).stat().st_size
        set_conn_limit(target, db, 0)
        audit(f"apps db archive {slug} {mode}: {db}, copy {backup} ({size} bytes), suspended")
        return {"ok": True, "verb": verb, "slug": slug, "mode": mode, "database": db, "backup_ref": backup,
                "size_bytes": size, "approval_ref": approval}
    backup = app_safety_dump(cfg, target, db, "pre-drop")
    apps_sql_ok(target["container"], f"DROP DATABASE {sql_ident(db)} WITH (FORCE);", what="dropping the database")
    apps_sql_ok(target["container"], "".join(f"DROP ROLE IF EXISTS {sql_ident(r)};\n" for r in app_roles(db).values()),
                what="dropping the roles")
    for kind in APP_ROLE_KINDS:
        with contextlib.suppress(FileNotFoundError):
            app_dsn_path(slug, mode, kind).unlink()
    with contextlib.suppress(OSError):
        app_dsn_dir(slug).rmdir()
    audit(f"apps db drop {slug} {mode}: {db}, final dump {backup}")
    return {"ok": True, "verb": verb, "slug": slug, "mode": mode, "database": db, "backup_ref": backup,
            "approval_ref": approval}


def app_db_unarchive(cfg: Dict[str, str], target: Dict[str, str], slug: str, mode: str, spec: Dict) -> Dict:
    """Undo ``archive``: reload the archive copy when the database is gone or has no rows, then resume."""
    db = app_db_name(slug, mode)
    app_archive_dump(cfg, db, spec.get("backup_ref"), need=False)
    approval = require_prod_approval(cfg, slug, "restore", spec) if mode == "prod" else None
    exists = app_db_exists(target, db)
    rows = sum(v for k, v in app_counts(target, db).items() if k.startswith("public.")) if exists else 0
    restored = not exists or rows == 0
    # The copy is needed only to reload; a database that still has data just resumes.
    dump = app_archive_dump(cfg, db, spec.get("backup_ref"), need=restored)
    if dump is not None:
        os.utime(dump)  # used: the prune clock starts again
    if restored:
        replace_app_db(cfg, target, slug, mode, dump)
    set_conn_limit(target, db, int(cfg["APPS_DB_CONN_LIMIT"]))
    audit(f"apps db restore {slug} {mode}: {db} " + (f"reloaded from {real(dump)}" if restored else "resumed"))
    return {"ok": True, "verb": "restore", "slug": slug, "mode": mode, "database": db, "restored": restored,
            "existed": exists, "backup_ref": real(dump) if dump is not None else spec.get("backup_ref"),
            "approval_ref": approval}


def apps_copies_prune(cfg: Dict[str, str], days: Optional[int] = None, dry_run: bool = False) -> Dict:
    """Delete app database copies in ``<APPS_BASE>/db-backups/`` nobody made or used for ``days`` days.

    Archive copies, pre-migrate/pre-drop dumps and purge's final dump all live there; restore
    touches the copy it reads. Only regular ``*.dump`` files directly in the folder are deleted;
    each one gets an audit line."""
    keep = int(days if days is not None else cfg.get("APPS_DB_COPY_KEEP_DAYS", DEFAULTS["APPS_DB_COPY_KEEP_DAYS"]))
    if keep < 1:
        raise Fail("the copy retention must be at least 1 day")
    folder = P(f"{cfg['APPS_BASE'].rstrip('/')}/db-backups")
    cutoff = time.time() - keep * 86400
    deleted: List[Dict] = []
    kept = 0
    if folder.is_dir() and not folder.is_symlink():
        for path in sorted(folder.iterdir()):
            if path.is_symlink() or not path.is_file() or path.suffix != ".dump":
                continue
            st = path.stat()
            if st.st_mtime >= cutoff:
                kept += 1
                continue
            item = {"path": real(path), "size_bytes": st.st_size,
                    "last_used": _dt.datetime.fromtimestamp(st.st_mtime, _dt.timezone.utc).isoformat(timespec="seconds")}
            if not dry_run:
                path.unlink()
                audit(f"apps copies prune: deleted {item['path']} ({st.st_size} bytes, unused since "
                      f"{item['last_used']}, older than {keep} days)")
            deleted.append(item)
    return {"ok": True, "verb": "prune", "keep_days": keep, "dry_run": dry_run, "deleted": deleted,
            "kept": kept, "freed_bytes": sum(d["size_bytes"] for d in deleted)}


def apps_cluster_targets(cfg: Dict[str, str], which: str) -> List[Dict[str, str]]:
    return [apps_target(cfg, m) for m in (APP_MODES if which == "all" else (apps_mode(which),))]


def apps_cluster_up(cfg: Dict[str, str], target: Dict[str, str]) -> None:
    compose = code_dir(cfg) / APPS_COMPOSE
    if not compose.is_file():
        raise Fail(f"{real(compose)} is missing", "Update Aquarium to a release with local apps.")
    env_path = P(target["env"])
    secrets_env = read_kv(env_path)
    if not secrets_env.get("POSTGRES_PASSWORD"):
        secrets_env["POSTGRES_PASSWORD"] = secrets.token_urlsafe(32)
        write_private(env_path, f"POSTGRES_PASSWORD={secrets_env['POSTGRES_PASSWORD']}\n".encode())
    data = P(target["data"])
    data.mkdir(parents=True, exist_ok=True)
    os.chmod(data, 0o700)
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
           "POSTGRES_PASSWORD": secrets_env["POSTGRES_PASSWORD"], "APPS_DB_CONTAINER": target["container"],
           "APPS_DB_PORT": target["port"], "APPS_DB_DATA": str(data), "APPS_DB_MEM": target["mem"],
           "APPS_DB_MAX_CONNECTIONS": cfg["APPS_DB_MAX_CONNECTIONS"],
           "APPS_DB_CGROUP_PARENT": cfg["APPS_DB_CGROUP_PARENT"]}
    for key in ("HOME", "DOCKER_HOST", "DOCKER_CONFIG"):
        if key in os.environ:
            env[key] = os.environ[key]
    run(["docker", "compose", "-p", f"aquarium-apps-db-{target['name']}", "-f", str(compose), "up", "-d",
         "--wait"], env=env, timeout=600)
    harden_apps_cluster(target)


def cmd_apps(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    if args.area == "db":
        try:
            path = P("/run/aquarium-apps-db.lock")
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fcntl.flock(fh, fcntl.LOCK_EX)
                return apps_answer(apps_db_verb(cfg, args.verb, args.slug, args.mode))
        except Fail as error:
            return apps_answer({"ok": False, "verb": args.verb, "error": str(error), "fix": error.fix})
    if args.area == "copies":
        try:
            return apps_answer(apps_copies_prune(cfg, args.days, args.dry_run))
        except Fail as error:
            return apps_answer({"ok": False, "verb": args.verb, "error": str(error), "fix": error.fix})
    for target in apps_cluster_targets(cfg, args.target):
        if args.verb == "up":
            with admin_lock():
                step(f"Apps database cluster: {target['name']} ({target['container']})")
                apps_cluster_up(cfg, target)
            say("  running; app roles can reach only their own databases")
        elif args.verb == "down":
            run(["docker", "stop", target["container"]], check=False)
            say(f"  {target['container']}: stopped")
        else:
            up = apps_cluster_running(target)
            dbs = list_app_dbs(target) if up else []
            say(f"  {target['name']}: {target['container']} 127.0.0.1:{target['port']} "
                f"{'running' if up else 'not running'}, {len(dbs)} app databases")
    return 0


def backup_app_dbs(cfg: Dict[str, str], staging: Path) -> List[Dict]:
    """Dump every app database on both clusters; a running cluster that cannot be dumped fails the backup."""
    entries: List[Dict] = []
    for mode in APP_MODES:
        target = apps_target(cfg, mode)
        if not apps_cluster_running(target):
            continue
        for db in list_app_dbs(target):
            say(f"  app database {db}")
            app_db_dump(target, db, staging / "db" / "apps" / f"{db}.dump")
            meta = apps_psql(target["container"], "SELECT slug, mode FROM aquarium_meta.app LIMIT 1;", db)
            slug, _, _ = meta.stdout.decode(errors="replace").strip().partition("|")
            entries.append({"database": db, "slug": slug or None, "mode": mode, "target": target["container"],
                            "file": f"db/apps/{db}.dump", "tables": app_counts(target, db)})
    return entries


def restore_test_apps(cfg: Dict[str, str], manifest: Dict, staging: Path) -> List[str]:
    problems: List[str] = []
    for entry in manifest.get("apps_db") or []:
        target = apps_target(cfg, entry["mode"])
        if not apps_cluster_running(target):
            problems.append(f"{entry['database']}: the {entry['mode']} apps cluster is not running here")
            continue
        scratch = "aquarium_restore_test_app"
        apps_psql(target["container"], f"DROP DATABASE IF EXISTS {scratch} WITH (FORCE);")
        if apps_psql(target["container"], f"CREATE DATABASE {scratch} TEMPLATE template0;").returncode != 0:
            problems.append(f"{entry['database']}: could not create a scratch database")
            continue
        try:
            with open(staging / entry["file"], "rb") as fh:
                subprocess.run(["docker", "exec", "-i", "-u", "postgres", target["container"], "pg_restore",
                                "-U", "supabase_admin", "--no-owner", "--no-privileges", "-d", scratch],
                               stdin=fh, capture_output=True, check=False)
            diff = compare_counts(entry["tables"], app_counts(target, scratch))
            problems += [f"{entry['database']} row count differs: {d}" for d in diff[:20]]
            say(f"  app database {entry['database']}: {len(entry['tables'])} tables restored into a scratch copy")
        finally:
            apps_psql(target["container"], f"DROP DATABASE IF EXISTS {scratch} WITH (FORCE);")
    return problems


def restore_app_db(cfg: Dict[str, str], manifest: Dict, staging: Path, entry: Dict) -> List[str]:
    """Put back one app database: safety dump, recreate it empty with its roles, restore as the owner."""
    slug, mode, db = entry["slug"], entry["mode"], entry["database"]
    if not slug or app_db_name(slug, mode) != db:
        raise Fail(f"the backup entry for {db} does not name its app")
    target = apps_target(cfg, mode)
    apps_require_cluster(target)
    replace_app_db(cfg, target, slug, mode, staging / entry["file"])
    diff = compare_counts({k: v for k, v in entry["tables"].items() if k.startswith("public.")}, app_counts(target, db))
    say(f"  app database {db}: " + ("row counts match the backup" if not diff else f"{len(diff)} tables differ"))
    audit(f"restore app db {db} from {manifest.get('created')}")
    return diff


def replace_app_db(cfg: Dict[str, str], target: Dict[str, str], slug: str, mode: str, dump: Path) -> None:
    """Recreate one app database from a pg_dump (a safety dump of the current one first)."""
    db = app_db_name(slug, mode)
    if app_db_exists(target, db):
        say(f"  safety dump: {app_safety_dump(cfg, target, db, 'pre-restore')}")
        apps_sql_ok(target["container"], f"DROP DATABASE {sql_ident(db)} WITH (FORCE);", what="clearing the database")
    ensure_app_db(cfg, target, slug, mode)
    owner = app_roles(db)["owner"]
    with open(dump, "rb") as fh:
        subprocess.run(["docker", "exec", "-i", "-u", "postgres", target["container"], "pg_restore", "-U",
                        "supabase_admin", "--no-owner", "--no-privileges", f"--role={owner}", "-n", "public",
                        "-d", db], stdin=fh, capture_output=True, check=False)
    apps_sql_ok(target["container"], app_grants_sql(db), db, what="re-granting")
    apps_sql_ok(target["container"], "TRUNCATE aquarium_meta.migrations, supabase_migrations.schema_migrations;", db,
                what="clearing migration history")
    for schema, table in (("aquarium_meta", "migrations"), ("supabase_migrations", "schema_migrations")):
        with open(dump, "rb") as fh:
            subprocess.run(["docker", "exec", "-i", "-u", "postgres", target["container"], "pg_restore", "-U",
                            "supabase_admin", "--data-only", "-n", schema, "-t", table, "-d", db],
                           stdin=fh, capture_output=True, check=False)
    apps_sql_ok(target["container"], app_grants_sql(db), db, what="re-granting")


def apps_slug_arg(slug: str) -> str:
    if not APP_SLUG_RE.match(slug or ""):
        raise argparse.ArgumentTypeError(f"invalid app slug {slug!r}")
    return slug


def cmd_restore_app(cfg: Dict[str, str], args: argparse.Namespace, manifest: Dict, staging: Path) -> int:
    db = app_db_name(args.app, args.mode or "prod")
    entry = next((e for e in manifest.get("apps_db") or [] if e.get("database") == db), None)
    if entry is None:
        raise Fail(f"the backup has no {db}", "Pick a backup made after the app's database existed.")
    say(f"\nThis will REPLACE only the app database {db} ({len(entry['tables'])} tables); "
        "Aquarium's own database and files are not touched.")
    if not args.yes:
        say("\nNothing changed. Re-run with --yes (the current database is dumped first).")
        return 0
    diff = restore_app_db(cfg, manifest, staging, entry)
    if diff:
        raise Fail(f"restored, but {len(diff)} tables differ from the backup: {diff[0]}")
    return 0


# --------------------------------------------------------------------------- offsite backups
#
# `aquarium offsite ...` copies encrypted backups to S3-compatible storage (Backblaze B2, Amazon
# S3, MinIO, ...). Nothing here runs until the owner saves a target (`offsite configure`): until
# then there is no settings file, no timer and no unit. The dashboard calls the five verbs in
# deploy/sudoers.d/hermes-backup through sudo with exact arguments; settings arrive as JSON on
# stdin and every verb answers with one JSON line. The storage keys stay in a root-only file and
# never leave it; the dashboard reads progress and results from OFFSITE_STATUS (no secrets).

OFFSITE_CONF = f"{ETC}/offsite.json"
OFFSITE_ENV = f"{ETC}/offsite.env"
OFFSITE_STATUS = "/var/lib/aquarium/offsite-status.json"
OFFSITE_BACKUP_UNIT = "hermes-offsite-backup"
OFFSITE_TEST_UNIT = "hermes-offsite-restore-test"
OFFSITE_PROVIDERS = ("b2", "s3", "other")
OFFSITE_PART = 64 * 2**20
B2_AUTHORIZE_URL = "https://api.backblazeb2.com/b2api/v3/b2_authorize_account"
OFFSITE_NAME_RE = re.compile(r"^aquarium-backup-(\d{8}T\d{6}Z)-offsite\.tar\.gz\.gpg$")


class OffsiteError(Fail):
    pass


def _q(text: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(text, safe=safe)


class S3:
    """A small S3 (signature v4) client: enough for put/get/list/delete. stdlib only."""

    def __init__(self, endpoint: str, region: str, bucket: str, key_id: str, secret: str) -> None:
        url = urllib.parse.urlsplit(endpoint)
        if url.scheme not in ("https", "http") or not url.hostname:
            raise OffsiteError("the storage address must look like https://s3.example.com")
        if url.scheme == "http" and not test_mode():
            raise OffsiteError("the storage address must start with https://")
        self.scheme, self.region, self.bucket = url.scheme, region or "us-east-1", bucket
        self.key_id, self.secret = key_id, secret
        host = url.netloc
        # Amazon wants the bucket in the host name; B2, MinIO and the rest take it in the path.
        if host.endswith("amazonaws.com") and "." not in bucket:
            self.host, self.base = f"{bucket}.{host}", ""
        else:
            self.host, self.base = host, "/" + bucket

    def _sign(self, method: str, path: str, query: Dict[str, str], headers: Dict[str, str],
              payload_hash: str) -> Dict[str, str]:
        amzdate = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        date = amzdate[:8]
        hdrs = {k.lower(): str(v).strip() for k, v in headers.items()}
        hdrs.update({"host": self.host, "x-amz-date": amzdate, "x-amz-content-sha256": payload_hash})
        canon_qs = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(query.items()))
        signed = ";".join(sorted(hdrs))
        canon = "\n".join([method, _q(path, "/-_.~"), canon_qs,
                           "".join(f"{k}:{hdrs[k]}\n" for k in sorted(hdrs)), signed, payload_hash])
        scope = f"{date}/{self.region}/s3/aws4_request"
        to_sign = "\n".join(["AWS4-HMAC-SHA256", amzdate, scope, hashlib.sha256(canon.encode()).hexdigest()])
        k = ("AWS4" + self.secret).encode()
        for part in (date, self.region, "s3", "aws4_request"):
            k = hmac.new(k, part.encode(), hashlib.sha256).digest()
        sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
        hdrs["authorization"] = (f"AWS4-HMAC-SHA256 Credential={self.key_id}/{scope}, "
                                 f"SignedHeaders={signed}, Signature={sig}")
        return hdrs

    def request(self, method: str, key: str = "", *, query: Optional[Dict[str, str]] = None,
                body: bytes = b"", sink: Optional[Callable[[bytes], None]] = None,
                ok: Sequence[int] = (200, 204)) -> Tuple[int, Dict[str, str], bytes]:
        query = dict(query or {})
        path = self.base + ("/" + key if key else ("/" if not self.base else ""))
        headers = self._sign(method, path, query, {"content-length": str(len(body))} if body or method in
                             ("PUT", "POST") else {}, hashlib.sha256(body).hexdigest())
        target = _q(path, "/-_.~") + ("?" + "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(query.items()))
                                      if query else "")
        cls = http.client.HTTPSConnection if self.scheme == "https" else http.client.HTTPConnection
        kw = {"context": ssl.create_default_context()} if self.scheme == "https" else {}
        try:
            conn = cls(self.host, timeout=300, **kw)
            conn.request(method, target, body=body or None, headers=headers)
            resp = conn.getresponse()
            status, rh = resp.status, {k.lower(): v for k, v in resp.getheaders()}
            data = b""
            if sink is not None and status in ok:
                while True:
                    chunk = resp.read(2**20)
                    if not chunk:
                        break
                    sink(chunk)
            else:
                data = resp.read()
            conn.close()
        except (OSError, http.client.HTTPException) as error:
            raise OffsiteError(f"could not reach the storage service ({error.__class__.__name__})",
                               "Check the storage address and that this server can reach the internet.")
        if status not in ok:
            raise OffsiteError(_s3_error(status, data))
        return status, rh, data

    # -- operations
    def put(self, key: str, data: bytes) -> None:
        self.request("PUT", key, body=data)

    def get(self, key: str) -> bytes:
        return self.request("GET", key)[2]

    def delete(self, key: str) -> None:
        self.request("DELETE", key)

    def size(self, key: str) -> int:
        return int(self.request("HEAD", key)[1].get("content-length") or -1)

    def list(self, prefix: str) -> List[Tuple[str, int]]:
        found: List[Tuple[str, int]] = []
        token = ""
        while True:
            query = {"list-type": "2", "prefix": prefix}
            if token:
                query["continuation-token"] = token
            root = _xml(self.request("GET", query=query)[2])
            for item in _children(root, "Contents"):
                found.append((_text(item, "Key"), int(_text(item, "Size") or 0)))
            token = _text(root, "NextContinuationToken")
            if _text(root, "IsTruncated") != "true" or not token:
                return found

    def upload(self, key: str, path: Path, progress: Callable[[int], None]) -> None:
        total = path.stat().st_size
        if total <= OFFSITE_PART:
            self.put(key, path.read_bytes())
            progress(100)
            return
        upload_id = _text(_xml(self.request("POST", key, query={"uploads": ""})[2]), "UploadId")
        parts: List[Tuple[int, str]] = []
        try:
            with open(path, "rb") as fh:
                n = 0
                while True:
                    chunk = fh.read(OFFSITE_PART)
                    if not chunk:
                        break
                    n += 1
                    rh = self.request("PUT", key, query={"partNumber": str(n), "uploadId": upload_id},
                                      body=chunk)[1]
                    parts.append((n, rh.get("etag", "")))
                    progress(min(99, int(fh.tell() * 100 / total)))
            body = ("<CompleteMultipartUpload>" + "".join(
                f"<Part><PartNumber>{n}</PartNumber><ETag>{etag}</ETag></Part>" for n, etag in parts)
                + "</CompleteMultipartUpload>").encode()
            data = self.request("POST", key, query={"uploadId": upload_id}, body=body)[2]
            if b"<Error>" in data:
                raise OffsiteError(_s3_error(500, data))
        except BaseException:
            with contextlib.suppress(Fail):
                self.request("DELETE", key, query={"uploadId": upload_id})
            raise
        progress(100)

    def download(self, key: str, path: Path, total: int, progress: Callable[[int], None]) -> None:
        done = [0]
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            def sink(chunk: bytes) -> None:
                fh.write(chunk)
                done[0] += len(chunk)
                progress(min(99, int(done[0] * 100 / max(total, 1))))
            self.request("GET", key, sink=sink)
        progress(100)


def _xml(data: bytes):
    import xml.etree.ElementTree as ET  # noqa: S405 - responses from the owner's own storage
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise OffsiteError("the storage service sent an answer this tool does not understand")


def _children(node, tag: str) -> list:
    return [c for c in list(node) if c.tag.rsplit("}", 1)[-1] == tag]


def _text(node, tag: str) -> str:
    found = _children(node, tag)
    return (found[0].text or "") if found else ""


def _s3_error(status: int, data: bytes) -> str:
    code = ""
    with contextlib.suppress(Exception):
        code = _text(_xml(data), "Code") if data else ""
    if code == "NoSuchBucket" or (status == 404 and not code):
        return "the bucket was not found: check the bucket name"
    if code in ("InvalidAccessKeyId", "SignatureDoesNotMatch", "InvalidToken") or status == 401:
        return "the storage service did not accept the key: check the Key ID and Secret key"
    if status == 403 or code == "AccessDenied":
        return "the key may not use this bucket: give the key read, write and delete access to it"
    return f"the storage service refused the request ({code or status})"


def offsite_status_path() -> Path:
    return P(OFFSITE_STATUS)


def load_offsite_status() -> Dict:
    try:
        return json.loads(offsite_status_path().read_text())
    except (OSError, ValueError):
        return {}


def save_offsite_status(st: Dict) -> None:
    _write_status(offsite_status_path(), st)


def update_offsite_status(**changes) -> Dict:
    st = load_offsite_status()
    st.update(changes)
    save_offsite_status(st)
    return st


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def load_offsite() -> Tuple[Dict, Dict[str, str]]:
    try:
        conf = json.loads(P(OFFSITE_CONF).read_text())
    except (OSError, ValueError):
        raise OffsiteError("no offsite storage is set up yet")
    creds = read_kv(P(OFFSITE_ENV))
    if not creds.get("AQUARIUM_OFFSITE_KEY_ID") or not creds.get("AQUARIUM_OFFSITE_SECRET_KEY"):
        raise OffsiteError("the storage key is missing: save the storage settings again")
    return conf, creds


def offsite_client(conf: Dict, creds: Dict[str, str]) -> S3:
    return S3(conf["endpoint"], conf.get("region", ""), conf["bucket"],
              creds["AQUARIUM_OFFSITE_KEY_ID"], creds["AQUARIUM_OFFSITE_SECRET_KEY"])


def _public_target(conf: Dict, key_id: str) -> Dict:
    return {"provider": conf["provider"], "bucket": conf["bucket"], "prefix": conf.get("prefix", ""),
            "endpoint": conf["endpoint"], "region": conf.get("region", ""),
            "key_id_hint": ("…" + key_id[-4:]) if len(key_id) > 4 else "…"}


def _validate_offsite(raw: Dict, old_creds: Dict[str, str]) -> Tuple[Dict, str, str]:
    provider = str(raw.get("provider") or "")
    if provider not in OFFSITE_PROVIDERS:
        raise OffsiteError("choose where to keep copies")
    bucket = str(raw.get("bucket") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,61}[A-Za-z0-9]", bucket):
        raise OffsiteError("enter the bucket name (letters, digits, dots and dashes)")
    key_id = str(raw.get("key_id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9+/=._-]{4,256}", key_id):
        raise OffsiteError("enter the Key ID")
    secret = str(raw.get("secret") or "").strip()
    if not secret and old_creds.get("AQUARIUM_OFFSITE_KEY_ID") == key_id:
        secret = old_creds.get("AQUARIUM_OFFSITE_SECRET_KEY", "")
    if not secret or len(secret) > 512 or not all(33 <= ord(c) < 127 for c in secret):
        raise OffsiteError("enter the Secret key")
    prefix = str(raw.get("prefix") if raw.get("prefix") is not None else "aquarium/").strip().lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9._/-]{0,100}", prefix) or ".." in prefix:
        raise OffsiteError("the folder name may use letters, digits, dots, dashes and /")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    at = str(raw.get("time") or "03:00")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
        raise OffsiteError("the backup time must look like 03:00")
    try:
        keep_days = int(raw["keep_days"] if raw.get("keep_days") is not None else 30)
    except (TypeError, ValueError):
        keep_days = 0
    if not 1 <= keep_days <= 3650:
        raise OffsiteError("keep copies for 1 to 3650 days")
    endpoint = str(raw.get("endpoint") or "").strip().rstrip("/")
    region = str(raw.get("region") or "").strip()
    if region and not re.fullmatch(r"[a-z0-9-]{2,40}", region):
        raise OffsiteError("the region must look like us-west-004 or eu-central-1")
    if provider == "other" and not endpoint:
        raise OffsiteError("enter the storage address, e.g. https://s3.example.com")
    conf = {"provider": provider, "bucket": bucket, "prefix": prefix, "endpoint": endpoint, "region": region,
            "time": at, "keep_days": keep_days, "schedule": bool(raw.get("schedule", True))}
    return conf, key_id, secret


def _resolve_endpoint(conf: Dict, key_id: str, secret: str) -> None:
    """Fill in the S3 address and region the owner did not have to type."""
    if conf["provider"] == "b2" and not conf["endpoint"]:
        req = urllib.request.Request(B2_AUTHORIZE_URL, headers={
            "Authorization": "Basic " + base64.b64encode(f"{key_id}:{secret}".encode()).decode()})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed https URL
                info = json.loads(resp.read())
        except urllib.error.HTTPError as error:
            raise OffsiteError("Backblaze did not accept the key: check the Key ID and Secret key"
                               if error.code in (401, 403) else f"Backblaze refused the key ({error.code})")
        except (OSError, ValueError):
            raise OffsiteError("could not reach Backblaze", "Check that this server can reach the internet.")
        api = info.get("apiInfo", {}).get("storageApi", info)
        conf["endpoint"] = str(api.get("s3ApiUrl") or "").rstrip("/")
        if not conf["endpoint"]:
            raise OffsiteError("Backblaze did not say where the bucket lives")
    if conf["provider"] == "s3" and not conf["endpoint"]:
        region = conf["region"]
        if not region:
            try:
                req = urllib.request.Request(f"https://s3.amazonaws.com/{_q(conf['bucket'])}", method="HEAD")
                with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
                    region = resp.headers.get("x-amz-bucket-region", "")
            except urllib.error.HTTPError as error:
                region = error.headers.get("x-amz-bucket-region", "") if error.headers else ""
            except OSError:
                region = ""
        conf["region"] = region or "us-east-1"
        conf["endpoint"] = f"https://s3.{conf['region']}.amazonaws.com"
    if not conf["region"]:
        m = re.match(r"^https?://s3\.([a-z0-9-]+)\.backblazeb2\.com", conf["endpoint"])
        conf["region"] = m.group(1) if m else "us-east-1"


def offsite_check(client: S3, prefix: str) -> None:
    """Write, read back and delete a small file: proves the key may do what backups need."""
    key = f"{prefix}.aquarium-check-{secrets.token_hex(4)}"
    data = f"aquarium check {now_iso()}\n".encode()
    client.put(key, data)
    try:
        if client.get(key) != data:
            raise OffsiteError("the storage service gave back a different file than was written")
    finally:
        client.delete(key)


def offsite_units() -> Dict[str, str]:
    cmd = SELF_INSTALL
    hardening = ("Nice=10\nIOSchedulingClass=idle\nPrivateTmp=yes\nNoNewPrivileges=yes\n")
    return {
        f"{OFFSITE_BACKUP_UNIT}.service": (
            "[Unit]\nDescription=Aquarium offsite backup (set up in Get ready)\n"
            "Wants=network-online.target\nAfter=network-online.target docker.service\n\n"
            f"[Service]\nType=oneshot\nExecStart={cmd} offsite run --foreground\n{hardening}"),
        f"{OFFSITE_BACKUP_UNIT}.timer": "",
        f"{OFFSITE_TEST_UNIT}.service": (
            "[Unit]\nDescription=Aquarium offsite restore test (set up in Get ready)\n"
            "Wants=network-online.target\nAfter=network-online.target docker.service\n\n"
            f"[Service]\nType=oneshot\nExecStart={cmd} offsite restore-test --foreground\n{hardening}"),
    }


def write_offsite_units(conf: Dict) -> None:
    units = offsite_units()
    units[f"{OFFSITE_BACKUP_UNIT}.timer"] = (
        "[Unit]\nDescription=Nightly Aquarium offsite backup\n\n"
        f"[Timer]\nOnCalendar=*-*-* {conf['time']}:00\nPersistent=true\nRandomizedDelaySec=300\n\n"
        "[Install]\nWantedBy=timers.target\n")
    for name, text in units.items():
        path = P(f"{SYSTEMD}/{name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.chmod(path, 0o644)
    systemctl("daemon-reload", check=False)
    timer = f"{OFFSITE_BACKUP_UNIT}.timer"
    if conf.get("schedule", True):
        systemctl("enable", "--now", timer)
    else:
        systemctl("disable", "--now", timer, check=False)


def _offsite_answer(data: Dict, code: int = 0) -> int:
    sys.stdout.write(json.dumps(data, sort_keys=True) + "\n")
    sys.stdout.flush()
    return code


def _offsite_public_status() -> Dict:
    st = load_offsite_status()
    if not _running_alive(st):
        st["running"] = None
    st["configured"] = P(OFFSITE_CONF).exists()
    st["key_exists"] = P(f"{ETC}/backup.key").exists()
    return st


def offsite_configure(cfg: Dict[str, str]) -> int:
    try:
        raw = json.loads(sys.stdin.read(65536) or "{}")
        if not isinstance(raw, dict):
            raise ValueError
    except ValueError:
        return _offsite_answer({"ok": False, "error": "the settings could not be read"}, 1)
    try:
        conf, key_id, secret = _validate_offsite(raw, read_kv(P(OFFSITE_ENV)))
        _resolve_endpoint(conf, key_id, secret)
        offsite_check(S3(conf["endpoint"], conf["region"], conf["bucket"], key_id, secret), conf["prefix"])
    except Fail as error:
        update_offsite_status(last_check={"at": now_iso(), "ok": False, "error": str(error)})
        return _offsite_answer({"ok": False, "error": str(error)}, 1)
    with admin_lock():
        key_path = P(f"{ETC}/backup.key")
        new_key = None
        if not key_path.exists():
            new_key = backup_key().read_text().strip()
        write_private(P(OFFSITE_ENV), (f"AQUARIUM_OFFSITE_KEY_ID={key_id}\n"
                                       f"AQUARIUM_OFFSITE_SECRET_KEY={secret}\n").encode())
        write_private(P(OFFSITE_CONF), (json.dumps(conf, indent=1, sort_keys=True) + "\n").encode())
        write_offsite_units(conf)
        st = update_offsite_status(target=_public_target(conf, key_id),
                                   schedule={"enabled": conf["schedule"], "time": conf["time"],
                                             "keep_days": conf["keep_days"]},
                                   last_check={"at": now_iso(), "ok": True, "error": ""})
        audit(f"offsite configure {conf['provider']} bucket={conf['bucket']}")
    answer = {"ok": True, "status": dict(st, configured=True, key_exists=True)}
    if new_key:
        answer["new_key"] = new_key  # shown once in Get ready so the owner can keep it elsewhere
    return _offsite_answer(answer)


def offsite_test(cfg: Dict[str, str]) -> int:
    try:
        conf, creds = load_offsite()
        offsite_check(offsite_client(conf, creds), conf.get("prefix", ""))
    except Fail as error:
        update_offsite_status(last_check={"at": now_iso(), "ok": False, "error": str(error)})
        return _offsite_answer({"ok": False, "error": str(error)}, 1)
    st = update_offsite_status(last_check={"at": now_iso(), "ok": True, "error": ""})
    return _offsite_answer({"ok": True, "status": st})


def offsite_remove(cfg: Dict[str, str]) -> int:
    """Stop offsite backups: timer and units go, the key file goes. Copies in the bucket stay."""
    with admin_lock():
        systemctl("disable", "--now", f"{OFFSITE_BACKUP_UNIT}.timer", check=False)
        for name in offsite_units():
            with contextlib.suppress(FileNotFoundError):
                P(f"{SYSTEMD}/{name}").unlink()
        systemctl("daemon-reload", check=False)
        for f in (OFFSITE_ENV, OFFSITE_CONF):
            with contextlib.suppress(FileNotFoundError):
                P(f).unlink()
        st = load_offsite_status()
        for k in ("target", "schedule", "running"):
            st.pop(k, None)
        save_offsite_status(st)
        audit("offsite remove")
    return _offsite_answer({"ok": True})


def _running_alive(st: Dict) -> bool:
    running = st.get("running")
    if not running:
        return False
    pid = running.get("pid")
    if pid:
        try:
            os.kill(int(pid), 0)  # windows-footgun: ok — Linux-only server CLI
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    started = running.get("started", "")
    try:  # "starting": systemd has not launched the job yet; give it two minutes
        age = (_dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromisoformat(started)).total_seconds()
    except ValueError:
        return False
    return age < 120


def offsite_start(cfg: Dict[str, str], kind: str) -> int:
    """Ask systemd to run the job (so it survives the web request) and return at once."""
    try:
        load_offsite()
    except Fail as error:
        return _offsite_answer({"ok": False, "error": str(error)}, 1)
    st = load_offsite_status()
    if _running_alive(st):
        return _offsite_answer({"ok": True, "started": False, "status": _offsite_public_status()})
    if kind == "restore-test" and not (st.get("last_good_backup") or {}).get("name"):
        return _offsite_answer({"ok": False, "error": "there is no copy to test yet: run a backup first"}, 1)
    update_offsite_status(running={"kind": kind, "phase": "starting", "percent": 0, "started": now_iso(),
                                   "pid": None})
    unit = OFFSITE_BACKUP_UNIT if kind == "backup" else OFFSITE_TEST_UNIT
    proc = systemctl("start", "--no-block", f"{unit}.service", check=False)
    if proc.returncode != 0:
        update_offsite_status(running=None)
        return _offsite_answer({"ok": False, "error": "could not start the job on this server"}, 1)
    return _offsite_answer({"ok": True, "started": True, "status": _offsite_public_status()})


class _Progress:
    def __init__(self, kind: str) -> None:
        self.kind, self.started, self.last = kind, now_iso(), 0.0
        self.set("starting", 0, force=True)

    def set(self, phase: str, percent: int, *, force: bool = False) -> None:
        if not force and time.monotonic() - self.last < 1.0:
            return
        self.last = time.monotonic()
        update_offsite_status(running={"kind": self.kind, "phase": phase, "percent": int(percent),
                                       "started": self.started, "pid": os.getpid()})


def offsite_backup_now(cfg: Dict[str, str]) -> int:
    conf, creds = load_offsite()
    client = offsite_client(conf, creds)
    began = time.monotonic()
    prog = _Progress("backup")
    work = P(cfg["BACKUP_DIR"]) / "offsite"
    path: Optional[Path] = None
    try:
        with admin_lock():
            # make_backup reports database (0-30%), files (30-60%); upload is 60-100%
            path = make_backup(cfg, label="offsite", to=work,
                               progress=lambda phase, pct: prog.set(phase, pct, force=phase != "files"))
            name = path.name
            size = path.stat().st_size
            key = conf.get("prefix", "") + name
            prog.set("uploading", 60, force=True)
            client.upload(key, path, lambda pct: prog.set("uploading", 60 + pct * 40 // 100))
            if client.size(key) != size:
                raise OffsiteError("the copy in storage is not complete; it will be tried again")
            prog.set("cleanup", 99, force=True)
            removed = offsite_prune(client, conf)
            copies = len([k for k, _ in client.list(conf.get("prefix", "")) if OFFSITE_NAME_RE.match(
                k.rsplit("/", 1)[-1])])
    except Fail as error:
        update_offsite_status(running=None, last_backup={"at": now_iso(), "ok": False, "error": str(error)})
        audit(f"offsite backup failed: {error}")
        raise
    finally:
        if path is not None:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
    result = {"at": now_iso(), "ok": True, "error": "", "name": name, "size": size,
              "seconds": int(time.monotonic() - began)}
    update_offsite_status(running=None, last_backup=result, last_good_backup=result, copies=copies)
    audit(f"offsite backup {name} ({size} bytes) uploaded, {removed} old copies removed")
    say(f"Offsite backup done: {name}")
    return 0


def offsite_prune(client: S3, conf: Dict) -> int:
    """Delete copies older than keep_days; the newest copy is always kept."""
    prefix = conf.get("prefix", "")
    names = sorted(k for k, _ in client.list(prefix) if OFFSITE_NAME_RE.match(k[len(prefix):]))
    cutoff = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=int(conf.get("keep_days", 30))))
    removed = 0
    for k in names[:-1]:
        stamp = OFFSITE_NAME_RE.match(k[len(prefix):]).group(1)  # type: ignore[union-attr]
        made = _dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=_dt.timezone.utc)
        if made < cutoff:
            client.delete(k)
            removed += 1
    return removed


def offsite_restore_test_now(cfg: Dict[str, str]) -> int:
    conf, creds = load_offsite()
    client = offsite_client(conf, creds)
    prefix = conf.get("prefix", "")
    prog = _Progress("restore-test")
    work = Path(tempfile.mkdtemp(prefix=".restore-test-", dir=_scratch_parent(cfg)))
    os.chmod(work, 0o700)
    name = ""
    try:
        copies = sorted((k, s) for k, s in client.list(prefix) if OFFSITE_NAME_RE.match(k[len(prefix):]))
        if not copies:
            raise OffsiteError("there is no copy in storage to test yet")
        key, size = copies[-1]
        name = key[len(prefix):]
        archive = work / name
        prog.set("downloading", 0, force=True)
        client.download(key, archive, size, lambda pct: prog.set("downloading", pct * 50 // 100))
        prog.set("checking", 50, force=True)
        staging = work / "unpacked"
        staging.mkdir(mode=0o700)
        manifest = open_backup(archive, backup_key(create=False), staging)
        archive.unlink()
        prog.set("checking", 70, force=True)
        problems = restore_test(cfg, manifest, staging)
        if problems:
            raise OffsiteError("; ".join(problems[:3]))
    except Fail as error:
        update_offsite_status(running=None, last_restore_test={"at": now_iso(), "ok": False, "name": name,
                                                               "error": str(error)})
        audit(f"offsite restore test failed: {error}")
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    result = {"at": now_iso(), "ok": True, "name": name, "error": "", "files": len(manifest.get("files", {})),
              "tables": len((manifest.get("db") or {}).get("tables", {}))}
    update_offsite_status(running=None, last_restore_test=result)
    audit(f"offsite restore test {name}: ok")
    say(f"Restore test passed: {name}")
    return 0


def _scratch_parent(cfg: Dict[str, str]) -> Path:
    """Scratch space for a restore test: under the backup folder, never under live data."""
    parent = P(cfg["BACKUP_DIR"]) / "restore-test"
    parent.mkdir(parents=True, exist_ok=True)
    os.chmod(parent, 0o700)
    return parent


def cmd_offsite(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    verb = args.verb
    if verb == "status":
        return _offsite_answer(_offsite_public_status())
    if verb == "configure":
        return offsite_configure(cfg)
    if verb == "test":
        return offsite_test(cfg)
    if verb == "remove":
        return offsite_remove(cfg)
    kind = "backup" if verb == "run" else "restore-test"
    if not args.foreground:
        return offsite_start(cfg, kind)
    step("Offsite backup" if kind == "backup" else "Offsite restore test (nothing live is changed)")
    return offsite_backup_now(cfg) if kind == "backup" else offsite_restore_test_now(cfg)


# --------------------------------------------------------------------------- upgrade
# Settings → Software upgrade (agent-home) is a front end to `aquarium update` (release
# installs) and the git-checkout deploy script (DATA_ROOT/deploy-hermes.sh --ref <tag>).
# The dashboard (user hermes) reaches only the verbs in deploy/sudoers.d/aquarium-upgrade:
# status, releases, check, start, rollback. `start`/`rollback` read a small JSON request on
# stdin, check it against the cached release list / upgrade history, then hand the job to
# a transient systemd unit running `aquarium upgrade run` (root; not in sudoers), so it
# survives the restarts of the web services it performs. Answers carry no secrets; the
# dashboard also strips paths from error text and the log before the browser sees them.

UPGRADE_STATUS = "/var/lib/aquarium/upgrade-status.json"
UPGRADE_CHECK = "/var/lib/aquarium/upgrade-check.json"
UPGRADE_REQUEST = "/var/lib/aquarium/upgrade-request.json"
UPGRADE_RELEASES = "/var/lib/aquarium/upgrade-releases.json"
UPGRADE_BEHIND_SHOWN = 20
UPGRADE_LOG_DIR = "/var/log/aquarium-upgrade"
UPGRADE_DOWNLOADS = "/var/lib/aquarium/upgrade-downloads"
UPGRADE_UNIT = "aquarium-upgrade"
UPGRADE_FLOW = {
    # `aquarium update` downloads and verifies before it spends time on a backup.
    "release": ("download", "backup", "install", "build", "database", "restart", "checks"),
    "git": ("backup", "download", "install", "build", "database", "restart", "checks"),
}
#: After an older job installed this release: put its system helpers in place.
FINISH_FLOW = ("download", "install", "checks")
UPGRADE_START_LOCK = "/var/lib/aquarium/upgrade-start.lock"
UPGRADE_MIN_FREE_GB = 5
ROLLBACK_FLOW = ("backup", "download", "install", "build", "database", "restart", "restore", "checks")
UPGRADE_RELEASES_MAX_AGE = 6 * 3600
UPGRADE_NOTES_MAX = 20000
UPGRADE_LOG_LINES = 300
UPGRADE_HISTORY_KEEP = 50
UPGRADE_HISTORY_SHOWN = 20
COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
BY_STRIP = re.compile(r"[^\w .@'-]")

# deploy-hermes.sh prints "== <stage> ==" lines; the job turns them into steps.
DEPLOY_MARKERS = (
    ("== fetching", "download"),
    ("== reinstalling package", "install"),
    ("== rebuilding dashboard", "build"),
    ("== building dashboard", "build"),
    ("== rebuilding agent-home", "build"),
    ("== building agent-home", "build"),
    ("== migrating database", "database"),
    ("== restarting services", "restart"),
)


def deploy_step_for_line(line: str) -> Optional[str]:
    text = line.strip()
    for prefix, key in DEPLOY_MARKERS:
        if text.startswith(prefix):
            return key
    return None


def _stamp_iso(stamp: str) -> str:
    """A utcnow() stamp (20261101T090000Z) as ISO 8601; '' when unreadable."""
    try:
        when = _dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=_dt.timezone.utc)
    except (TypeError, ValueError):
        return ""
    return when.isoformat(timespec="seconds")


def _age_seconds(at: str) -> Optional[float]:
    try:
        return (_dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromisoformat(at)).total_seconds()
    except (TypeError, ValueError):
        return None


def _git_out(cfg: Dict[str, str], *args: str) -> str:
    proc = run(["git", "-c", "safe.directory=*", "-C", str(compat_path(cfg)), *args], check=False)
    return proc.stdout.decode(errors="replace").strip() if proc.returncode == 0 else ""


def installed_info(cfg: Dict[str, str]) -> Dict:
    """What runs now: version (a release tag, or None for a branch checkout), commit, when, by whom."""
    lay = layout(cfg)
    info: Dict = {"layout": lay, "version": None, "commit": None, "branch": None,
                  "channel": cfg["CHANNEL"], "installed_at": "", "by": ""}
    if lay == "release":
        info["version"] = current_release()
    elif lay == "git":
        info["commit"] = _git_out(cfg, "rev-parse", "--short", "HEAD") or None
        tag = _git_out(cfg, "describe", "--tags", "--exact-match", "HEAD")
        info["version"] = tag if VERSION_RE.match(tag) else None
        info["branch"] = _git_out(cfg, "symbolic-ref", "--short", "-q", "HEAD") or None
        try:
            base = (compat_path(cfg) / "VERSION").read_text().strip()
        except OSError:
            base = ""
        info["base_version"] = base if VERSION_RE.match(base) else None
    state = load_state()
    here = {info["version"], info["commit"]} - {None}
    for rec in reversed(state.get("upgrades", [])):
        if rec.get("result") == "ok" and ({rec.get("to"), rec.get("to_commit")} & here):
            info["installed_at"], info["by"] = rec.get("finished", ""), rec.get("by", "")
            return info
    for rec in reversed(state.get("history", [])):
        if rec.get("result") == "ok" and rec.get("version") == info["version"]:
            info["installed_at"] = _stamp_iso(rec.get("at", ""))
            break
    return info


def installed_label(info: Dict) -> str:
    if info.get("version"):
        return info["version"]
    return f"{info.get('branch') or 'commit'}@{info.get('commit') or '?'}"


def _trim_release(raw: Dict) -> Optional[Dict]:
    tag = str(raw.get("tag_name", ""))
    if raw.get("draft") or not VERSION_RE.match(tag):
        return None
    names = {a.get("name") for a in raw.get("assets") or [] if isinstance(a, dict)}
    return {"tag": tag, "name": str(raw.get("name") or tag)[:200],
            "published_at": str(raw.get("published_at") or ""), "prerelease": bool(raw.get("prerelease")),
            "url": str(raw.get("html_url") or "")[:300], "notes": str(raw.get("body") or "")[:UPGRADE_NOTES_MAX],
            "packaged": TARBALL.format(version=tag) in names}


def checkout_behind(cfg: Dict[str, str]) -> Optional[Dict]:
    """For a git checkout on a branch: the branch's commits on GitHub that it does not run yet."""
    if layout(cfg) != "git":
        return None
    commit = _git_out(cfg, "rev-parse", "HEAD")
    branch = _git_out(cfg, "symbolic-ref", "--short", "-q", "HEAD")
    if not commit or not branch:
        return None
    info: Dict = {"commit": commit, "branch": branch, "behind": None, "tip": None, "commits": [], "error": ""}
    try:
        raw = api_get(f"{cfg['RELEASE_API']}/compare/{commit}...{urllib.parse.quote(branch, safe='')}")
    except Fail as error:
        info["error"] = str(error)
        return info
    if not isinstance(raw, dict):
        info["error"] = "GitHub sent an unexpected answer"
        return info
    behind = raw.get("ahead_by")  # commits the branch has that this checkout lacks
    info["behind"] = behind if isinstance(behind, int) and behind >= 0 else None
    commits = [c for c in raw.get("commits") or [] if isinstance(c, dict)]
    info["tip"] = (str(commits[-1].get("sha") or "")[:9] or None) if commits else None
    info["commits"] = [{"sha": str(c.get("sha") or "")[:9],
                        "title": str(((c.get("commit") or {}).get("message") or "")).split("\n", 1)[0][:200],
                        "date": str(((c.get("commit") or {}).get("committer") or {}).get("date") or "")}
                       for c in reversed(commits[-UPGRADE_BEHIND_SHOWN:])]
    return info


def refresh_releases(cfg: Dict[str, str]) -> Dict:
    raw = api_get(f"{cfg['RELEASE_API']}/releases?per_page=50")
    rels = [r for r in (_trim_release(x) for x in (raw if isinstance(raw, list) else []) if isinstance(x, dict)) if r]
    rels.sort(key=lambda r: version_key(r["tag"]), reverse=True)
    data = {"checked_at": now_iso(), "releases": rels, "error": "", "checkout": checkout_behind(cfg)}
    write_private(P(UPGRADE_RELEASES), json.dumps(data, sort_keys=True).encode())
    return data


def cached_releases(cfg: Dict[str, str], *, refresh: bool = False) -> Dict:
    """The published releases, newest first: from GitHub at most every six hours (or now)."""
    try:
        data = json.loads(P(UPGRADE_RELEASES).read_text())
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        data = {}
    age = _age_seconds(data.get("checked_at", ""))
    if not refresh and layout(cfg) == "git":  # a deploy since the last check makes "behind" stale
        refresh = (data.get("checkout") or {}).get("commit") != (_git_out(cfg, "rev-parse", "HEAD") or None)
    if refresh or age is None or age > UPGRADE_RELEASES_MAX_AGE:
        try:
            return refresh_releases(cfg)
        except Fail as error:  # keep showing the last list we had
            data["error"] = str(error)
    data.setdefault("checked_at", "")
    data.setdefault("releases", [])
    data.setdefault("error", "")
    data.setdefault("checkout", None)
    return data


def load_upgrade_status() -> Dict:
    try:
        data = json.loads(P(UPGRADE_STATUS).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_upgrade_status(job: Dict) -> None:
    write_private(P(UPGRADE_STATUS), json.dumps(job, sort_keys=True).encode())


def _job_alive(job: Dict) -> bool:
    if not job or job.get("phase") not in ("starting", "running"):
        return False
    return _running_alive({"running": job})


def _log_tail(job_id: str) -> List[str]:
    if not re.match(r"^\d{8}T\d{6}Z$", job_id or ""):
        return []
    try:
        lines = P(f"{UPGRADE_LOG_DIR}/{job_id}.log").read_text(errors="replace").splitlines()
    except OSError:
        return []
    return [line[:500] for line in lines[-UPGRADE_LOG_LINES:]]


def _public_record(rec: Dict) -> Dict:
    keep = ("id", "kind", "from", "to", "by", "started", "finished", "seconds", "result", "error")
    out = {k: rec.get(k) for k in keep}
    out["has_backup"] = bool(rec.get("backup"))
    return out


def _base_present(path: Path) -> bool:
    m = DELTA_RE.search(path.name)
    return not m or (path.parent / f"aquarium-backup-{m.group(1)}{BASE_SUFFIX}").is_file()


def rollback_target(cfg: Dict[str, str], info: Optional[Dict] = None) -> Optional[Dict]:
    """The newest finished change, if it was an upgrade to what runs now and its backup is still here."""
    info = info or installed_info(cfg)
    here = {info["version"], info["commit"]} - {None}
    saved: List[str] = []  # newest first: a finish's saved copies, then the upgrade's own
    for rec in reversed(load_state().get("upgrades", [])):
        if rec.get("kind") == "finish":
            if rec.get("result") == "ok" and rec.get("root_copies"):
                saved.append(rec["root_copies"])
            continue
        if rec.get("result") not in ("ok", "rolled back"):
            continue
        if (rec.get("result") == "ok" and rec.get("kind") == "upgrade"
                and ({rec.get("to"), rec.get("to_commit")} & here) and rec.get("from_ref")
                and rec.get("backup") and Path(rec["backup"]).is_file() and _base_present(Path(rec["backup"]))):
            return {"to": rec.get("from"), "ref": rec["from_ref"], "backup": rec["backup"], "id": rec.get("id"),
                    "root_copies": saved + ([rec["root_copies"]] if rec.get("root_copies") else [])}
        return None
    return None


def upgrade_public_status(cfg: Dict[str, str]) -> Dict:
    info = installed_info(cfg)
    job = load_upgrade_status()
    if job:
        alive = _job_alive(job)
        if job.get("phase") in ("starting", "running") and not alive:
            job = {**job, "phase": "finished", "result": "interrupted",
                   "error": job.get("error") or "the upgrade job stopped without finishing"}
        job = {k: v for k, v in job.items() if k not in ("backup", "pid", "root_copies")}
        job["alive"] = alive
        job["log"] = _log_tail(str(job.get("id", "")))
    try:
        checked = json.loads(P(UPGRADE_RELEASES).read_text()).get("checked_at", "")
    except (OSError, ValueError, AttributeError):
        checked = ""
    rb = rollback_target(cfg, info)
    state = load_state()
    upgrades = state.get("upgrades", [])
    failed = state.get("finish_failed") or {}
    finish = None
    if failed.get("version") and failed.get("version") == info.get("version") and finish_needed(cfg, retry=True):
        finish = {"failed": True, "error": str(failed.get("error") or ""), "at": str(failed.get("at") or "")}
    check = load_check_progress()
    return {"ok": True, "installed": {**info, "label": installed_label(info)}, "job": job or None,
            "history": [_public_record(r) for r in reversed(upgrades[-UPGRADE_HISTORY_SHOWN:])],
            "releases_checked_at": checked,
            "rollback": {"to": rb["to"]} if rb else None, "finish": finish,
            "check": check if check.get("version") else None,
            "base_backup": base_backup_public()}


def base_backup_public() -> Optional[Dict]:
    st = load_base_status()
    if not st.get("state"):
        return None
    state = st["state"]
    pid = int(st.get("pid") or 0)
    if state in ("queued", "running") and pid and _pid_state(pid) in (None, "Z"):
        state = "failed"  # the job died without recording why
    return {"state": state, "reason": st.get("reason"), "after_job": st.get("after_job"),
            "queued": st.get("queued"), "started": st.get("started"), "finished": st.get("finished"),
            "error": st.get("error") if state in ("failed", "stopped") else None,
            "last": (st.get("last") or {}).get("created")}


def _read_request() -> Dict:
    raw = json.loads(sys.stdin.read(4096) or "{}")
    if not isinstance(raw, dict):
        raise ValueError
    return raw


def deploy_script(cfg: Dict[str, str]) -> Path:
    """The root-owned git-checkout deploy script, if it can deploy a chosen release."""
    path = P(f"{cfg['DATA_ROOT']}/deploy-hermes.sh")
    if not path.is_file():
        raise Fail("the deploy script of this checkout install is missing", "Re-run install-aquarium.sh.")
    if not test_mode():
        for item in (path, path.parent):
            st = item.stat()
            if st.st_uid != 0 or st.st_mode & 0o022:
                raise Fail(f"{real(item)} must be owned by root and writable only by root (it runs as root)",
                           f"sudo chown root:root {real(item)} && sudo chmod go-w {real(item)}")
    if "--ref" not in path.read_text(errors="replace"):
        raise Fail("the installed deploy script is too old to deploy a chosen release",
                   f"sudo install -m 755 -o root -g root {real(compat_path(cfg))}/deploy/hermes-deploy.sh {real(path)}")
    return path


def upgrade_start(cfg: Dict[str, str], kind: str) -> int:
    def refuse(message: str) -> int:
        return _offsite_answer({"ok": False, "error": message}, 1)

    try:
        req = _read_request()
    except ValueError:
        return refuse("the request could not be read")
    by = BY_STRIP.sub("", str(req.get("by") or ""))[:64].strip()
    if _job_alive(load_upgrade_status()):
        return refuse("an upgrade is already running")
    lay = layout(cfg)
    if lay not in ("release", "git"):
        return refuse("no Aquarium installation found")
    info = installed_info(cfg)
    if kind == "upgrade" and req.get("finish") is True:
        if not finish_needed(cfg, retry=True):
            return refuse("the system helpers already match the version that runs now")
        with _start_lock() as mine:
            if not mine or _job_alive(load_upgrade_status()):
                return refuse("an upgrade is already running")
            problem = _launch_job(cfg, "finish", lay, info, info["version"], info["version"], by, FINISH_FLOW)
        if problem:
            return refuse(problem)
        return _offsite_answer({"ok": True, "started": True, "status": upgrade_public_status(cfg)})
    if kind == "upgrade":
        version = str(req.get("version") or "")
        if not VERSION_RE.match(version):
            return refuse("pick a release like v1.2.3")
        release = {r["tag"]: r for r in cached_releases(cfg)["releases"]}.get(version)
        if not release:
            return refuse(f"{version} is not a published release")
        if lay == "release" and not release.get("packaged"):
            return refuse(f"{version} has no server package")
        if version == info["version"]:
            return refuse(f"{version} is already installed")
        here = version_key(info["version"] or info.get("base_version") or "")
        if here == version_key(""):
            return refuse("the version running now is unknown, so no release can be checked as newer")
        if version_key(version) <= here:
            return refuse(f"{version} is older than what runs now; only a newer release can be installed")
        target, target_ref = version, version
    else:
        rb = rollback_target(cfg, info)
        if not rb:
            return refuse("there is no upgrade to roll back")
        target, target_ref = rb["to"], rb["ref"]
    if not (VERSION_RE.match(target_ref) or COMMIT_RE.match(target_ref)):
        return refuse("that version can't be installed from here")
    if lay == "git":
        try:
            deploy_script(cfg)
        except Fail as error:
            return refuse(str(error))
    if kind == "upgrade":
        blocked = [r["message"] for r in upgrade_preflight(cfg) if r["status"] != "ok"]
        if blocked:
            return refuse(blocked[0])
    with _start_lock() as mine:
        if not mine or _job_alive(load_upgrade_status()):
            return refuse("an upgrade is already running")
        flow = ROLLBACK_FLOW if kind == "rollback" else UPGRADE_FLOW[lay]
        problem = _launch_job(cfg, kind, lay, info, target, target_ref, by, flow)
    if problem:
        return refuse(problem)
    return _offsite_answer({"ok": True, "started": True, "status": upgrade_public_status(cfg)})


class UpgradeJob:
    """Step bookkeeping for one job; every change is written to UPGRADE_STATUS."""

    def __init__(self, job: Dict) -> None:
        self.job = job
        self.began = time.monotonic()

    def _save(self) -> None:
        save_upgrade_status(self.job)

    def _step(self, key: str) -> Optional[Dict]:
        return next((s for s in self.job["steps"] if s["key"] == key), None)

    def reached(self, key: str) -> bool:
        st = self._step(key)
        return bool(st and st["state"] != "pending")

    def mark(self, key: str) -> None:
        """`key` starts now; the step running before it is done."""
        target = self._step(key)
        if target is None:
            target = {"key": key, "state": "pending"}
            self.job["steps"].append(target)
        if target["state"] in ("running", "done"):
            return
        for st in self.job["steps"]:
            if st["state"] == "running":
                st.update(state="done", finished=now_iso())
        target.update(state="running", started=now_iso())
        self._save()

    def fail_current(self) -> None:
        for st in self.job["steps"]:
            if st["state"] == "running":
                st.update(state="failed", finished=now_iso())
        self._save()

    def finish(self, result: str, error: str = "") -> None:
        for st in self.job["steps"]:
            if st["state"] == "running":
                st.update(state="failed" if result == "failed" else "done", finished=now_iso())
            elif st["state"] == "pending" and result == "ok":
                st["state"] = "skipped"
        self.job.update(phase="finished", result=result, error=error, finished=now_iso(),
                        seconds=int(time.monotonic() - self.began))
        self._save()


def _run_deploy(cfg: Dict[str, str], ref: str, mark: Callable[[str], None]) -> None:
    script = deploy_script(cfg)
    proc = subprocess.Popen([str(script), "--ref", ref], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, cwd="/")
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.decode(errors="replace")
        sys.stdout.write(line)
        sys.stdout.flush()
        key = deploy_step_for_line(line)
        if key:
            mark(key)
    code = proc.wait()
    if code != 0:
        raise Fail(f"the deploy of {ref} failed (exit {code})", "The technical log shows the step that failed.")


def _restore_backup(cfg: Dict[str, str], backup: str) -> None:
    step("Restoring the backup taken before the upgrade (database and settings)")
    cmd_restore(argparse.Namespace(file=backup, test=False, yes=True, key_file=None, no_safety_backup=True,
                                   app=None, mode=None), cfg)


def _upgrade_release(cfg: Dict[str, str], tracker: UpgradeJob, ref: str, force: bool) -> None:
    args = argparse.Namespace(version=ref, channel=None, force=force, no_backup=False, progress=tracker.mark,
                              backup_plan=lambda since: tracker.job.update(backup_since=since))
    try:
        cmd_update(args, cfg)
    finally:
        if getattr(args, "backup_path", None):
            tracker.job["backup"] = args.backup_path
        if getattr(args, "root_copies", None):
            tracker.job["root_copies"] = args.root_copies
        tracker._save()


def git_root_sources(cfg: Dict[str, str], ref: str) -> Optional[Path]:
    """The signed release package of tag ``ref``, verified, its deploy/ files unpacked root-only.

    A checkout is the service user's to write, so root copies never come from it. None when
    ``ref`` is not a release with a server package (the root copies then stay as they are)."""
    if not VERSION_RE.match(ref):
        return None
    if not find_cosign():
        say(f"  note: cosign is not installed, so {ref}'s signed package can't be checked and the "
            "system helpers are left as they are. To update them, run as root from the checkout:")
        for inst, source, _label, kind in ROOT_COPIES:
            if P(inst).exists():
                mode = "0440" if kind == "sudoers" else "0755"
                check = f"visudo -cf {source} && " if kind == "sudoers" else ""
                say(f"        {check}install -m {mode} -o root -g root {source} {inst}")
        return None
    folder = P(f"{UPGRADE_DOWNLOADS}/{ref}")
    tarball = verified_package(cfg, ref, folder)
    if tarball is None:
        say(f"  note: {ref} has no signed server package, so the system helpers are left as they are")
        return None
    src = root_sources(cfg, tarball, folder / "root-sources")
    tarball.unlink()
    return src


def verified_package(cfg: Dict[str, str], version: str, folder: Path) -> Optional[Path]:
    """The release's tarball in ``folder``, signature and checksum checked (downloaded when
    missing or not matching). None when the release has no signed server package."""
    try:
        return verify_release(cfg, folder, version)
    except (Fail, OSError):
        pass
    release = pick_release(cfg, version, None)
    assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    names = [TARBALL.format(version=version), "SHA256SUMS", "SHA256SUMS.sig", "SHA256SUMS.pem"]
    if any(n not in assets for n in names):
        return None
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder.parent, 0o700)
    for n in names:
        download(assets[n], folder / n)
    tarball = verify_release(cfg, folder, version)
    say("  signature ok, checksum ok")
    return tarball


def _upgrade_git(cfg: Dict[str, str], tracker: UpgradeJob, ref: str, label: str) -> None:
    with admin_lock():
        step("Backup before the upgrade")
        base = pick_base(cfg)
        tracker.job["backup_since"] = stamp_iso(base["created"]) if base else None
        tracker.mark("backup")
        tracker.job["backup"] = str(make_backup(cfg, label=label, base=base))
        tracker._save()
    tracker.mark("download")
    step(f"Downloading the signed package of {ref} (for the system helpers)")
    src = git_root_sources(cfg, ref)
    required = running_units(service_units())
    _run_deploy(cfg, ref, tracker.mark)
    if src is not None:
        saved = root_copies_save_dir(cfg, ref)
        installed = install_root_copies(cfg, src, saved)
        if installed:
            tracker.job["root_copies"] = str(saved)
            tracker._save()
            restart_app_mcp_for_ledger(installed)  # the deploy already restarted it
    if not tracker.reached("restart"):
        tracker.mark("restart")
    tracker.mark("checks")
    step("Health check")
    failed = wait_healthy(cfg, required) or post_upgrade_problems(cfg, src)
    if failed:
        raise Fail(f"the new version did not pass the health check ({', '.join(failed)})")
    prune_root_copies(cfg)


def upgrade_run(cfg: Dict[str, str]) -> int:
    """The job itself (root, in the transient unit `upgrade start` asked systemd for)."""
    try:
        req = json.loads(P(UPGRADE_REQUEST).read_text())
        P(UPGRADE_REQUEST).unlink()
    except (OSError, ValueError):
        raise Fail("no upgrade was requested", "Start one from Settings → Software upgrade.")
    job = load_upgrade_status()
    if not isinstance(req, dict) or job.get("id") != req.get("id") or job.get("phase") != "starting":
        raise Fail("the upgrade request does not match its status")
    log_dir = P(UPGRADE_LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(log_dir, 0o700)
    log = open(log_dir / f"{job['id']}.log", "a", encoding="utf-8")
    os.dup2(log.fileno(), 1)
    os.dup2(log.fileno(), 2)
    job.update(phase="running", pid=os.getpid())
    tracker = UpgradeJob(job)
    tracker._save()
    kind, lay, ref = job["kind"], job["layout"], job["to_ref"]
    say(f"{kind} {job['from']} -> {job['to']} (requested by {job.get('by') or '?'})")
    audit(f"upgrade {kind} {job['from']} -> {job['to']}: started")
    result, error = "ok", ""
    try:
        if kind == "upgrade" and lay == "release":
            _upgrade_release(cfg, tracker, ref, force=False)
        elif kind == "upgrade":
            _upgrade_git(cfg, tracker, ref, label=f"pre-upgrade-{ref}")
        elif kind == "finish":
            _finish_upgrade(cfg, tracker, ref)
        else:
            rb = rollback_target(cfg)
            if not rb or rb["ref"] != ref:
                raise Fail("the upgrade to roll back is no longer the newest change")
            check_backup_complete(Path(rb["backup"]))
            if lay == "release":
                _upgrade_release(cfg, tracker, ref, force=True)
            else:
                _upgrade_git(cfg, tracker, ref, label=f"pre-rollback-{job['from']}")
            tracker.mark("restore")
            _restore_backup(cfg, rb["backup"])
            for saved in rb.get("root_copies") or []:
                restore_root_copies(saved)
            tracker.mark("checks")
            failed = wait_healthy(cfg, running_units(service_units()))
            if failed:
                raise Fail(f"after the rollback {', '.join(failed)} still fail", "Look at `aquarium logs`.")
    except Fail as failure:
        result, error = "failed", str(failure)
        say(f"\nERROR: {failure}")
        tracker.fail_current()
        if kind == "upgrade":
            result = "rolled back"
            try:
                _undo_upgrade(cfg, tracker, job)
            except Fail as undo:
                result, error = "failed", f"{failure}; putting the old version back also failed: {undo}"
                say(f"\nERROR: {undo}")
        elif kind == "finish":
            if restore_root_copies(tracker.job.get("root_copies")):
                result = "rolled back"
            state = load_state()
            state["finish_failed"] = {"version": ref, "error": error, "at": now_iso()}
            save_state(state)
    if result == "ok" and kind in ("upgrade", "rollback"):
        job["base_backup"] = True
        start_base_backup(cfg, kind, after_job=job["id"])
    tracker.finish(result, error)
    if result == "ok" and lay == "git":
        job["to_commit"] = _git_out(cfg, "rev-parse", "--short", "HEAD") or None
    state = load_state()
    upgrades = state.setdefault("upgrades", [])
    upgrades.append({k: job.get(k) for k in ("id", "kind", "from", "from_ref", "to", "to_ref", "to_commit", "by",
                                             "started", "finished", "seconds", "result", "error", "backup",
                                             "root_copies")})
    del upgrades[:-UPGRADE_HISTORY_KEEP]
    save_state(state)
    tracker._save()
    audit(f"upgrade {kind} {job['from']} -> {job['to']}: {result}" + (f" ({error})" if error else ""))
    say(f"\n{kind} finished: {result}")
    return 0 if result == "ok" else 1


def _finish_upgrade(cfg: Dict[str, str], tracker: UpgradeJob, version: str) -> None:
    """Install the system helpers of the release that runs now (an older job put it in place
    but did not install them), from its verified package; then check them."""
    if current_release() != version:
        raise Fail(f"{version} is no longer the version that runs here")
    tracker.mark("download")
    step(f"Checking the signed package of {version}")
    folder = P(f"{AQ}/downloads/{version}")
    tarball = verified_package(cfg, version, folder)
    if tarball is None:
        raise Fail(f"{version} has no signed server package to take the system helpers from")
    src = root_sources(cfg, tarball, folder / "root-sources")
    tracker.mark("install")
    saved = root_copies_save_dir(cfg, version)
    installed = install_root_copies(cfg, src, saved)
    if installed:
        tracker.job["root_copies"] = str(saved)
        tracker._save()
        restart_app_mcp_for_ledger(installed)
    else:
        say("  the system helpers already match this release")
    tracker.mark("checks")
    problems = post_upgrade_problems(cfg, src)
    if problems:
        raise Fail(f"the system helpers of {version} did not pass the check ({'; '.join(problems)})")
    state = load_state()
    state["root_copies_for"] = version
    state.pop("finish_failed", None)
    save_state(state)
    prune_root_copies(cfg)


def finish_needed(cfg: Dict[str, str], *, retry: bool = False) -> bool:
    """A release install whose system helpers an older upgrade job left behind.

    Cheap (status polls call it): the release tree only decides whether to look; the job
    installs from the verified package. A failed try is not repeated until asked."""
    if layout(cfg) != "release":
        return False
    version = current_release()
    if not version or not VERSION_RE.match(version):
        return False
    state = load_state()
    if state.get("root_copies_for") == version:
        return False
    if not retry and (state.get("finish_failed") or {}).get("version") == version:
        return False
    rel = P(f"{AQ}/releases/{version}")
    try:
        return any(_differs(P(inst), src) for inst, src, _l, _k in root_copies(cfg, rel))
    except OSError:
        return False


@contextlib.contextmanager
def _start_lock() -> Iterator[bool]:
    """Single flight for starting jobs: True when this caller holds the lock."""
    path = P(UPGRADE_START_LOCK)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def maybe_start_finish(cfg: Dict[str, str]) -> None:
    """From `upgrade status`: start the finish job by itself when it is needed (no click)."""
    try:
        if _job_alive(load_upgrade_status()) or not finish_needed(cfg):
            return
        with _start_lock() as mine:
            if mine and not _job_alive(load_upgrade_status()) and finish_needed(cfg):
                _launch_job(cfg, "finish", "release", installed_info(cfg), current_release() or "",
                            current_release() or "", "", FINISH_FLOW)
    except (Fail, OSError, ValueError):
        pass  # status must still answer; the next poll tries again


def _launch_job(cfg: Dict[str, str], kind: str, lay: str, info: Dict, target: str, target_ref: str,
                by: str, flow: Sequence[str]) -> Optional[str]:
    """Record the job and hand it to a transient systemd unit; None on success, else the reason."""
    job_id = utcnow()
    job = {"id": job_id, "kind": kind, "layout": lay, "from": installed_label(info),
           "from_ref": info["commit"] if lay == "git" else info["version"], "to": target, "to_ref": target_ref,
           "by": by, "started": now_iso(), "finished": "", "phase": "starting", "result": "", "error": "",
           "pid": None, "steps": [{"key": k, "state": "pending"} for k in flow]}
    save_upgrade_status(job)
    write_private(P(UPGRADE_REQUEST), json.dumps({"id": job_id}).encode())
    proc = run(["systemd-run", f"--unit={UPGRADE_UNIT}-{job_id.lower()}", "--collect", "--no-block",
                "--quiet", "--description=Aquarium software upgrade", "--property=Type=exec",
                SELF_INSTALL, "upgrade", "run"], check=False)
    if proc.returncode != 0:
        save_upgrade_status({**job, "phase": "finished", "result": "failed",
                             "error": "could not start the upgrade job on this server", "finished": now_iso()})
        return "could not start the upgrade job on this server"
    audit(f"upgrade {kind} {job['from']} -> {target} requested by {by or '?'}")
    return None


def _check_progress_write(progress: Dict, version: Optional[str]) -> None:
    """The page polls these rows while `upgrade check` is still running (one synchronous
    helper call used to leave every spinner pending until it all finished)."""
    if version:
        write_private(P(UPGRADE_CHECK), json.dumps(progress, sort_keys=True).encode())


def load_check_progress() -> Dict:
    try:
        data = json.loads(P(UPGRADE_CHECK).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def upgrade_preflight(cfg: Dict[str, str], version: Optional[str] = None) -> List[Dict[str, str]]:
    """Checks before an upgrade may start: [{key, status ok|fail, message}] in plain words."""
    rows: List[Dict[str, str]] = []
    progress = {"version": version, "started": now_iso(), "done": False, "checks": rows}
    _check_progress_write(progress, version)

    def _upsert(key: str, status: str, message: str) -> None:
        for row in rows:
            if row["key"] == key:
                row.update({"status": status, "message": message})
                break
        else:
            rows.append({"key": key, "status": status, "message": message})
        _check_progress_write(progress, version)

    def note(key: str, message: str) -> None:
        _upsert(key, "running", message)

    def add(key: str, ok: bool, message: str) -> None:
        _upsert(key, "ok" if ok else "fail", message)

    note("disk", "Reading the free disk space.")
    where = P(AQ) if layout(cfg) == "release" else P(cfg["DATA_ROOT"])
    try:
        free = shutil.disk_usage(where if where.exists() else P("/")).free / 2**30
        add("disk", free >= UPGRADE_MIN_FREE_GB,
            f"{free:.0f} GB of disk space is free." if free >= UPGRADE_MIN_FREE_GB else
            f"Only {free:.1f} GB of disk space is free; an upgrade needs at least {UPGRADE_MIN_FREE_GB} GB. "
            "Delete old backups or give the server a bigger disk, then check again.")
    except OSError:
        add("disk", False, "The free disk space could not be read.")
    note("backup", "Making sure a backup can be written first.")
    backups = P(cfg["BACKUP_DIR"])
    try:
        backups.mkdir(parents=True, exist_ok=True)
        probe = backups / f".upgrade-check-{os.getpid()}"
        probe.write_bytes(b"ok")
        probe.unlink()
        add("backup", True, "The backup folder can be written to.")
    except OSError:
        add("backup", False, "The backup folder can't be written to, so no backup could be taken first. "
            "Ask whoever manages the server to fix the backup folder.")
    note("services", "Asking every service if it is healthy.")
    units = service_units()
    failed = [name for name, fn in health_checks(cfg, units) if not _safe(fn)]
    add("services", not failed, "All services are running and answer." if not failed else
        f"Not healthy now: {', '.join(failed)}. Fix that first, so the check after the upgrade can be trusted.")
    if version:
        note("release", "Asking GitHub about the release.")
        add("release", *_release_verifiable(cfg, version, note))
    progress["done"] = True
    _check_progress_write(progress, version)
    return rows


def _safe(fn: Callable[[], bool]) -> bool:
    try:
        return bool(fn())
    except Exception:  # noqa: BLE001 — a crashing check counts as failed
        return False


def _release_verifiable(cfg: Dict[str, str], version: str,
                        note: Optional[Callable[[str, str], None]] = None) -> Tuple[bool, str]:
    """The release is downloadable and its signed checksum list checks out (not the tarball)."""
    if not VERSION_RE.match(version):
        return False, "Pick a release like v1.2.3."
    try:
        release = pick_release(cfg, version, None)
        assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
        names = ["SHA256SUMS", "SHA256SUMS.sig", "SHA256SUMS.pem"]
        if TARBALL.format(version=version) not in assets or any(n not in assets for n in names):
            if layout(cfg) == "git":
                return True, f"{version} is published (it has no server package; the checkout is updated from git)."
            return False, f"{version} has no signed server package, so it can't be installed here."
        if layout(cfg) == "git" and not find_cosign():
            return True, (f"{version} is published; cosign isn't installed, so the checkout is updated "
                          "from git and the system helpers are left as they are.")
        folder = P(f"{UPGRADE_DOWNLOADS}/check-{version}")
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder.parent, 0o700)
        for n in names:
            if note:
                note("release", f"Downloading {n} from the release.")
            download(assets[n], folder / n)
        if note:
            note("release", "Verifying the release's signature.")
        verify_sums(cfg, folder, version)
        shutil.rmtree(folder, ignore_errors=True)
    except Fail as error:
        return False, f"{version} can't be checked right now: {error}."
    return True, f"{version} can be downloaded and its signature is valid."


def _undo_upgrade(cfg: Dict[str, str], tracker: UpgradeJob, job: Dict) -> None:
    """A failed upgrade puts the old version back and, once the database was touched, the backup."""
    touched = tracker.reached("database")
    if job["layout"] == "git" and tracker.reached("download") and job.get("from_ref"):
        tracker.mark("restore")
        step(f"Putting back {job['from']}")
        _run_deploy(cfg, job["from_ref"], lambda key: None)
    # (release installs: `aquarium update` already switched back to the old release)
    if restore_root_copies(tracker.job.get("root_copies")):
        tracker.mark("restore")
    if touched and job.get("backup"):
        tracker.mark("restore")
        _restore_backup(cfg, job["backup"])
    if tracker.reached("restore"):
        failed = wait_healthy(cfg, running_units(service_units()))
        if failed:
            raise Fail(f"{', '.join(failed)} still fail after putting the old version back")


def cmd_upgrade(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    verb = args.verb
    if verb == "run":
        return upgrade_run(cfg)
    if verb == "status":
        maybe_start_finish(cfg)
        return _offsite_answer(upgrade_public_status(cfg))
    if verb == "releases":
        return _offsite_answer({"ok": True, **cached_releases(cfg)})
    if verb == "check":
        try:
            version = str(_read_request().get("version") or "")
        except ValueError:
            version = ""
        answer = {"ok": True, **cached_releases(cfg, refresh=True)}
        if version:
            answer["preflight"] = {"version": version, "checks": upgrade_preflight(cfg, version)}
        return _offsite_answer(answer)
    return upgrade_start(cfg, "upgrade" if verb == "start" else "rollback")


# --------------------------------------------------------------------------- doctor

OK, WARN, FAILED = "ok", "warn", "fail"


def check_disk(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    rows = []
    for mount in sorted({"/", cfg["DATA_ROOT"]}):
        if not P(mount).exists():
            continue
        du = shutil.disk_usage(P(mount))
        free_gb, pct = du.free / 2**30, 100 * (du.total - du.free) / du.total
        status = FAILED if free_gb < 5 else WARN if free_gb < 15 or pct > 90 else OK
        rows.append((status, f"disk {mount}: {free_gb:.0f} GB free ({pct:.0f}% used)",
                     "" if status == OK else "Delete old backups in /var/backups/aquarium, `docker image prune`, "
                     "or resize the server's disk."))
    return rows


def cert_days_left(domain: str) -> float:
    ctx = ssl.create_default_context()
    with socket.create_connection(("127.0.0.1", 443), timeout=10) as sock:
        with ctx.wrap_socket(sock, server_hostname=domain) as tls:
            not_after = tls.getpeercert()["notAfter"]
    return (ssl.cert_time_to_seconds(not_after) - time.time()) / 86400


def caddy_domains() -> List[str]:
    try:
        text = P(CADDYFILE).read_text()
    except OSError:
        return []
    return [m.group(1) for m in re.finditer(r"^([A-Za-z0-9.-]+\.[A-Za-z]{2,})\s*\{", text, re.M)]


def check_certs(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    domains = [d for d in (cfg["HOME_DOMAIN"], cfg["DASHBOARD_DOMAIN"]) if d] or caddy_domains()
    rows = []
    for d in domains:
        try:
            days = cert_days_left(d)
        except (OSError, ssl.SSLError, KeyError, ValueError) as error:
            rows.append((FAILED, f"certificate {d}: cannot get a valid certificate ({error.__class__.__name__})",
                         f"Check that DNS for {d} points at this server and ports 80/443 are open; "
                         "then `journalctl -u caddy` shows why Let's Encrypt refused."))
            continue
        status = FAILED if days < 7 else WARN if days < 20 else OK
        rows.append((status, f"certificate {d}: {days:.0f} days left",
                     "" if status == OK else "Caddy renews automatically from 30 days before expiry; if it is "
                     "this close, renewal is failing: `journalctl -u caddy`, check DNS and ports 80/443."))
    if not domains:
        rows.append((WARN, "certificates: no domain configured", "Set HOME_DOMAIN in /etc/aquarium/aquarium.conf."))
    return rows


def check_services(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    rows = []
    for unit in service_units():
        state = systemctl("is-active", unit, check=False).stdout.decode().strip() or "unknown"
        rows.append((OK if state == "active" else FAILED, f"service {unit}: {state}",
                     "" if state == "active" else f"See why: `aquarium logs {unit}`; start it: `systemctl restart {unit}`."))
    return rows


def check_db(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    if not have("docker"):
        return [(FAILED, "database: docker is not installed", "Re-run install-aquarium.sh.")]
    rows = []
    unhealthy = out(["docker", "ps", "--filter", "health=unhealthy", "--format", "{{.Names}}"], check=False).split()
    rows.append((FAILED if unhealthy else OK,
                 "supabase containers: " + (f"unhealthy: {', '.join(unhealthy)}" if unhealthy else "healthy"),
                 f"cd {cfg['SUPABASE_DIR']} && docker compose up -d; then `docker logs <name>`." if unhealthy else ""))
    ok = db_ready(cfg)
    rows.append((OK if ok else FAILED, "database: " + ("accepting connections" if ok else "not answering"),
                 "" if ok else f"cd {cfg['SUPABASE_DIR']} && docker compose up -d, then `docker logs {cfg['DB_CONTAINER']}`."))
    return rows


def check_http(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    rows = []
    code = http_status(cfg["AGENT_HOME_URL"])
    rows.append((OK if code == 200 else FAILED, f"agent-home: HTTP {code}",
                 "" if code == 200 else "`aquarium logs agent-home`; a missing build shows as 'Could not find a production build'."))
    code = http_status(cfg["DASHBOARD_URL"])
    rows.append((OK if code in (200, 302, 401) else FAILED, f"dashboard API: HTTP {code}",
                 "" if code in (200, 302, 401) else "`aquarium logs hermes-dashboard`."))
    if "hermes-embed.service" in service_units():
        code = http_status(cfg["EMBED_URL"], data=b'{"texts":["ok"]}', timeout=30)
        rows.append((OK if code == 200 else FAILED, f"embedding service: HTTP {code}",
                     "" if code == 200 else "`aquarium logs hermes-embed`; first start loads the model (~1 min)."))
    if "hermes-stt.service" in service_units():
        code = http_status(cfg["STT_URL"], timeout=30)
        rows.append((OK if code == 200 else FAILED, f"stt service: HTTP {code}",
                     "" if code == 200 else "`aquarium logs hermes-stt`; first start loads the model."))
    return rows


def check_whatsapp(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    rows = []
    for unit in bridge_units():
        port = unit_port(unit)
        status = None
        if port:
            with contextlib.suppress(urllib.error.URLError, OSError, ValueError):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                    status = json.loads(resp.read().decode()).get("status")
        name = re.sub(r"^hermes-wa-bridge[-@]", "", unit)[:-len(".service")]
        if status == "connected":
            rows.append((OK, f"WhatsApp {name}: paired and connected", ""))
        elif status is None:
            rows.append((FAILED, f"WhatsApp {name}: bridge not answering",
                         f"`systemctl restart {unit}` and look at `aquarium logs {unit}`."))
        else:
            rows.append((FAILED, f"WhatsApp {name}: {status} (phone not linked)",
                         "Open Settings → WhatsApp in Aquarium and scan the QR code with the phone again."))
    return rows


def check_vpn(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    rows = []
    stale = dict(stale_helpers(code_dir(cfg)))
    for installed, _source, label in ROOT_HELPERS:
        if not P(installed).exists():
            rows.append((OK, f"{label}: not installed" + (" (only needed for VPN and network folders)"
                                                            if "VPN" in label else ""), ""))
        elif label in stale:
            rows.append((FAILED, f"{label}: older than the installed Aquarium version", stale[label]))
        else:
            rows.append((OK, f"{label}: matches this version", ""))
    return rows


def check_self(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    rows = []
    lay = layout(cfg)
    rows.append((OK if lay == "release" else WARN, f"layout: {lay}",
                 "" if lay == "release" else "Move to the release layout: `aquarium migrate-layout --dry-run`."))
    src = code_dir(cfg) / "deploy/aquarium.py"
    if src.exists() and P(SELF_INSTALL).exists() and src.read_bytes() != P(SELF_INSTALL).read_bytes():
        rows.append((WARN, "the aquarium command differs from the installed version's copy",
                     f"install -m 755 -o root -g root {real(src)} {SELF_INSTALL}"))
    for unit in service_units():
        for f in unit_env_files(unit):
            path = P(f.lstrip("-"))
            if not path.exists():
                continue
            st = path.stat()
            if any(real(path).startswith(h.rstrip("/") + "/") for h in hermes_homes(cfg)):
                continue  # $HERMES_HOME/.env is written by the app itself
            if st.st_mode & 0o077 or (os.geteuid() == 0 and st.st_uid != 0):  # windows-footgun: ok — POSIX-only root admin tooling
                rows.append((WARN, f"settings file {real(path)} is readable by others (mode {st.st_mode & 0o777:o})",
                             f"chown root:root {real(path)} && chmod 600 {real(path)} (systemd reads it as root)."))
    return rows


def check_backups(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    files = sorted(P(cfg["BACKUP_DIR"]).glob("aquarium-backup-*.tar.gz.gpg")) if P(cfg["BACKUP_DIR"]).is_dir() else []
    if not files:
        return [(WARN, "backups: none yet", "Run `aquarium backup`, then copy it and /etc/aquarium/backup.key off the server.")]
    age = (time.time() - files[-1].stat().st_mtime) / 86400
    return [(OK if age < 8 else WARN, f"backups: newest is {age:.0f} days old ({files[-1].name})",
             "" if age < 8 else "Run `aquarium backup` (and schedule it).")]


def check_probes(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    rows = []
    rel = code_dir(cfg)
    for name in ("model-key", "google"):
        _, results = run_probe(cfg, rel, name, timeout=120)
        for r in results:
            status = r.get("status") if r.get("status") in (OK, WARN, FAILED) else WARN
            rows.append((status, f"{r.get('check', name)}: {r.get('message', '')}", r.get("fix", "")))
    return rows


PHP2SHELL_FIXED = {(8, 2): 35, (8, 3): 36, (8, 4): 27, (8, 5): 12}
PHP_DIRS = ("/usr/bin", "/usr/sbin", "/usr/local/bin", "/usr/local/sbin")
PHP_NAME_RE = re.compile(r"^(php(\d+(\.\d+)?)?|php-fpm[\d.]*|php-cgi[\d.]*|frankenphp)$")
PHP_IMAGE_RE = re.compile(r"php|wordpress|nextcloud|drupal|joomla|matomo|moodle|mediawiki", re.I)
PHP_FIX = ("Install PHP 8.2.35, 8.3.36, 8.4.27 or 8.5.12 or newer (or your distribution's backport), restart "
           "every PHP worker, and set session.upload_progress.enabled = Off (CVE-2026-115560 is not fixed by "
           "those releases). If nothing here needs PHP, remove it.")


def _php_backported(major: int, minor: int) -> bool:
    """A distribution package whose changelog lists the PHP2Shell fix (backports keep the old version number)."""
    for log in P("/usr/share/doc").glob(f"php{major}.{minor}*/changelog.Debian.gz"):
        with contextlib.suppress(OSError, EOFError):
            with gzip.open(log, "rt", errors="replace") as fh:
                text = fh.read()
            if "CVE-2026-109618" in text and "CVE-2026-109619" in text:
                return True
    return False


def check_php(cfg: Dict[str, str]) -> List[Tuple[str, str, str]]:
    """PHP2Shell (CVE-2026-109618/109619): any PHP runtime on the host or in a container."""
    rows, seen = [], set()
    for d in PHP_DIRS:
        base = P(d)
        if not base.is_dir():
            continue
        for f in sorted(base.iterdir()):
            if not PHP_NAME_RE.match(f.name) or not f.is_file() or not os.access(f, os.X_OK):
                continue
            target = f.resolve()
            if target in seen:
                continue
            seen.add(target)
            banner = run([str(f), "-v"], check=False, timeout=10).stdout.decode(errors="replace")
            m = re.search(r"PHP (\d+)\.(\d+)\.(\d+)(-\S+)?", banner)
            if not m:
                rows.append((WARN, f"PHP {real(f)}: version unknown", PHP_FIX))
                continue
            major, minor, patch = (int(x) for x in m.groups()[:3])
            version = f"{major}.{minor}.{patch}"
            fixed = PHP2SHELL_FIXED.get((major, minor))
            if (major, minor) > (8, 5) or (fixed is not None and patch >= fixed):
                rows.append((OK, f"PHP {real(f)}: {version}, has the PHP2Shell fixes", ""))
            elif m.group(4) and _php_backported(major, minor):
                rows.append((OK, f"PHP {real(f)}: {version}{m.group(4)}, distribution backport of the PHP2Shell fixes", ""))
            else:
                rows.append((FAILED, f"PHP {real(f)}: {version} is open to PHP2Shell remote code execution "
                                     "(CVE-2026-109618/109619)", PHP_FIX))
    if have("docker"):
        listing = run(["docker", "ps", "--format", "{{.Names}}\t{{.Image}}"], check=False, timeout=20).stdout
        for line in listing.decode(errors="replace").splitlines():
            name, _, image = line.partition("\t")
            if image and PHP_IMAGE_RE.search(image):
                rows.append((WARN, f"container {name} ({image}) may run PHP",
                             f"Check `docker exec {name} php -v`. " + PHP_FIX))
    return rows or [(OK, "PHP: not installed (PHP2Shell, CVE-2026-109618/109619, does not apply)", "")]


DOCTOR = [check_disk, check_self, check_services, check_db, check_http, check_certs,
          check_probes, check_whatsapp, check_vpn, check_php, check_backups]


def cmd_doctor(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    failed = warned = 0
    as_json = getattr(args, "json", False)
    found: List[Dict[str, str]] = []
    for check in DOCTOR:
        try:
            rows = check(cfg)
        except Fail as error:
            rows = [(FAILED, str(error), error.fix)]
        except Exception as error:  # one broken check must not hide the others
            rows = [(WARN, f"{check.__name__}: could not run ({error.__class__.__name__}: {error})", "")]
        for status, text, fix in rows:
            found.append({"status": status, "text": text, "fix": fix if status != OK else ""})
            if not as_json:
                say(f"  {'ok  ' if status == OK else 'WARN' if status == WARN else 'FAIL'}  {text}")
                if status != OK and fix:
                    say(f"        Fix: {fix}")
            failed += status == FAILED
            warned += status == WARN
    if as_json:
        # One line for deploy/hermes-security-check (Get ready → Security basics).
        print(json.dumps({"rows": found, "failed": failed, "warned": warned}), flush=True)
    else:
        say(f"\n{failed} problem(s), {warned} warning(s).")
    return 1 if failed else 0


# --------------------------------------------------------------------------- status / logs


def cmd_status(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    state = load_state()
    lay = layout(cfg)
    say(f"Layout:    {lay}")
    say(f"Version:   {current_release() or '-'}" + ("" if lay == "release" else " (git checkout)"))
    say(f"Previous:  {state.get('previous') or '-'}")
    say(f"Channel:   {cfg['CHANNEL']}")
    say(f"Backup:    {state.get('last_backup') or '-'}")
    if lay == "release" and not args.offline:
        with contextlib.suppress(Fail):
            latest = pick_release(cfg, None, None)["tag_name"]
            newer = version_key(latest) > version_key(current_release() or "")
            say(f"Latest:    {latest}" + ("  (update available: `aquarium update`)" if newer else ""))
    say("Services:")
    for unit in service_units():
        state_text = systemctl("is-active", unit, check=False).stdout.decode().strip() or "unknown"
        say(f"  {unit:42} {state_text}")
    return 0


def resolve_unit(name: str) -> str:
    known = sorted(set(service_units()) | set(bridge_units()))
    for cand in (name, f"{name}.service", f"hermes-{name}.service", f"hermes-wa-bridge-{name}.service"):
        if cand in known:
            return cand
    raise Fail(f"unknown service '{name}'", "Known: " + ", ".join(u[:-8] for u in known))


def cmd_logs(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    lines = str(max(1, min(args.lines, 100000)))
    if args.service:
        unit = resolve_unit(args.service)
        logfile = unit_log_file(unit)
        argv = (["tail", "-n", lines] + (["-f"] if args.follow else []) + [logfile]) if logfile else \
            (["journalctl", "-u", unit, "-n", lines, "--no-pager"] + (["-f"] if args.follow else []))
    else:
        argv = ["journalctl", "-n", lines, "--no-pager"] + (["-f"] if args.follow else [])
        for unit in service_units():
            argv += ["-u", unit]
    return subprocess.call(argv)


# --------------------------------------------------------------------------- migrate-layout

# Sorts after drop-ins already on a box (e.g. 10-unprivileged.conf), so its reset wins.
DROPIN = "99-aquarium-env.conf"


def git_label(checkout: Path) -> Tuple[str, List[str]]:
    # Root reading a service-user-owned repo: never run its hooks or fsmonitor (F13).
    git = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
           "-c", f"safe.directory={checkout}", "-C", str(checkout)]
    sha = out(git + ["rev-parse", "--short=12", "HEAD"]).strip()
    mods = [line for line in out(git + ["status", "--porcelain", "--untracked-files=normal"]).splitlines() if line]
    return f"git-{sha}", mods


def plan_layout(cfg: Dict[str, str]) -> Dict:
    checkout = compat_path(cfg)
    if layout(cfg) != "git":
        raise Fail("nothing to migrate: " + ("already on the release layout" if layout(cfg) == "release"
                                             else f"{real(checkout)} not found"))
    if not (checkout / ".git").exists():
        raise Fail(f"{real(checkout)} is not a git checkout")
    label, mods = git_label(checkout)
    units = service_units()
    homes = hermes_homes(cfg)
    env_moves: Dict[str, str] = {}
    dropins: Dict[str, List[str]] = {}
    for unit in units:
        files = unit_env_files(unit)
        new = []
        for f in files:
            optional, path = f.startswith("-"), f.lstrip("-")
            if not path.startswith(real(checkout).rstrip("/") + "/"):
                # Outside the code tree (/opt/data/hermes-*.env, $HERMES_HOME/.env, /etc/aquarium):
                # left exactly where it is, so scripts that source it keep working.
                new.append(f)
                continue
            if path not in env_moves:
                name = Path(path).name
                if name in {Path(v).name for v in env_moves.values()}:
                    name = f"{unit[:-8]}-{name}"
                env_moves[path] = f"{ETC}/{name}"
            new.append(("-" if optional else "") + env_moves[path])
        if new != files:
            dropins[unit] = new
    inside = list(env_moves)
    return {"checkout": real(checkout), "label": label, "local_changes": mods, "units": units,
            "required": running_units(units),
            "env_moves": env_moves, "dropins": dropins, "skip": inside, "homes": homes}


def print_plan(plan: Dict) -> None:
    ck = plan["checkout"]
    say(f"Plan for moving {ck} to the release layout (version label {plan['label']}):")
    say("  1. full backup (database, data folders, settings) — `aquarium backup`")
    say(f"  2. copy {ck} (without .git and without the env files below) to {AQ}/releases/{plan['label']},")
    say("     owned by root and read-only to the service user; agent-home/.next stays writable")
    say("  3. copy the env files that live inside the checkout to /etc/aquarium (root, mode 0600);")
    say("     the originals stay in the old checkout, other env files are not touched:")
    for src, dst in plan["env_moves"].items():
        say(f"       {src} -> {dst}")
    if not plan["env_moves"]:
        say("       (none)")
    say("  4. point the services at them with a drop-in file (old unit files are not edited):")
    for unit in plan["dropins"]:
        say(f"       {SYSTEMD}/{unit}.d/{DROPIN}")
    say(f"  5. rename {ck} -> {ck}.pre-release-<time> and make {ck} a link to {AQ}/current")
    say(f"  6. restart {len(plan['units'])} services and run the health checks; if any check fails, steps 2-5 are undone")
    if plan["local_changes"]:
        say("\n  Note: the checkout has local changes; they are copied as they are:")
        for m in plan["local_changes"][:30]:
            say(f"       {m}")
    say("\n  After this, /opt/data/deploy-hermes.sh (and the sudo rule that runs it) no longer deploys:")
    say("  there is no git checkout any more. Updates come from signed releases with `aquarium update`.")
    say("  Undo later with `aquarium migrate-layout --undo`.")


def cmd_migrate_layout(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    if args.undo:
        with admin_lock():
            return undo_layout(cfg)
    plan = plan_layout(cfg)
    print_plan(plan)
    if args.dry_run or not args.yes:
        say("\nDry run: nothing changed." + ("" if args.dry_run else " Re-run with --yes to do it."))
        return 0
    with admin_lock():
        return apply_layout(cfg, plan)


def apply_layout(cfg: Dict[str, str], plan: Dict) -> int:
    checkout, label, stamp = P(plan["checkout"]), plan["label"], utcnow()
    rel = P(f"{AQ}/releases/{label}")
    step("1. Backup")
    backup = make_backup(cfg, label="pre-migrate-layout")
    P(f"{AQ}/releases").mkdir(parents=True, exist_ok=True)
    os.chmod(P(AQ), 0o755)
    record = {"label": label, "at": stamp, "old_dir": f"{plan['checkout']}.pre-release-{stamp}",
              "dropins": [], "env_copies": [], "backup": real(backup), "release_created": not rel.exists()}
    state = load_state()
    state["migrate_layout"] = record
    save_state(state)
    skip = {P(s) for s in plan["skip"]}
    try:
        step(f"2. Copying the code to {AQ}/releases/{label}")
        if not rel.exists():
            partial = P(f"{AQ}/releases/.{label}.partial")
            if partial.exists():
                shutil.rmtree(partial)

            def ignore(d: str, names: List[str]) -> List[str]:
                return [n for n in names if (d == str(checkout) and n == ".git") or Path(d, n) in skip]
            shutil.copytree(checkout, partial, symlinks=True, ignore=ignore)
            seal_release(cfg, partial)
            os.rename(partial, rel)
        step("3. Env files to /etc/aquarium")
        P(ETC).mkdir(parents=True, exist_ok=True)
        os.chmod(P(ETC), 0o711)  # traverse-only: env files are 0600, the quota policy 0644
        for src, dst in plan["env_moves"].items():
            if not P(dst).exists():
                write_private(P(dst), P(src).read_bytes())
                record["env_copies"].append(dst)
            say(f"  {dst}")
        step("4. systemd drop-ins")
        for unit, files in plan["dropins"].items():
            path = P(f"{SYSTEMD}/{unit}.d/{DROPIN}")
            body = (f"# Written by `aquarium migrate-layout` at {stamp}. Undo: `aquarium migrate-layout --undo`.\n"
                    "[Service]\nEnvironmentFile=\n" + "".join(f"EnvironmentFile={f}\n" for f in files))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
            os.chmod(path, 0o644)
            record["dropins"].append(real(path))
            say(f"  {real(path)}")
        step("5. Switching the code path")
        symlink_swap(P(f"{AQ}/current"), f"releases/{label}")
        os.rename(checkout, P(record["old_dir"]))
        os.symlink(str(P(f"{AQ}/current")), checkout)
        save_state(state)
        step("6. Restarting and checking")
        restart_services(plan["units"])
        failed = wait_healthy(cfg, plan["required"])
        if failed:
            raise Fail("health check failed after the move: " + ", ".join(failed))
    except Exception as error:
        step("Undoing the move")
        _undo(cfg, record, plan["units"], plan["required"])
        state = load_state()
        state.pop("migrate_layout", None)
        save_state(state)
        audit(f"migrate-layout {label}: failed and undone ({error})")
        if isinstance(error, Fail):
            raise Fail(f"{error} — everything was put back as it was", "`aquarium logs <service>` shows why.")
        raise
    state.update(layout="release", current=label, previous=None)
    state.setdefault("history", []).append({"version": label, "from": "git checkout", "at": stamp, "result": "ok"})
    save_state(state)
    audit(f"migrate-layout {label}: ok")
    say(f"\nDone. The code now runs from {AQ}/releases/{label}; the old checkout is at {record['old_dir']}.")
    say("Update from now on with `aquarium update`. Undo with `aquarium migrate-layout --undo`.")
    return 0


def _undo(cfg: Dict[str, str], record: Dict, units: Sequence[str],
          required: Optional[Sequence[str]] = None) -> None:
    checkout, old = compat_path(cfg), P(record["old_dir"])
    if old.is_dir():
        if checkout.is_symlink():
            checkout.unlink()
        if not checkout.exists():
            os.rename(old, checkout)
    for d in record.get("dropins", []):
        with contextlib.suppress(FileNotFoundError):
            P(d).unlink()
    for e in record.get("env_copies", []):
        with contextlib.suppress(FileNotFoundError):
            P(e).unlink()
    with contextlib.suppress(FileNotFoundError):
        P(f"{AQ}/current").unlink()
    if record.get("release_created"):
        shutil.rmtree(P(f"{AQ}/releases/{record['label']}"), ignore_errors=True)
        shutil.rmtree(P(f"{AQ}/releases/.{record['label']}.partial"), ignore_errors=True)
    restart_services(units)
    wait_healthy(cfg, units if required is None else required)


def undo_layout(cfg: Dict[str, str]) -> int:
    state = load_state()
    record = state.get("migrate_layout")
    if not record:
        raise Fail("no layout migration to undo")
    if current_release() != record["label"]:
        raise Fail(f"an update ran since the migration (now on {current_release()})",
                   f"First go back with `aquarium update --version` is not possible for a git label; restore the "
                   f"pre-migration backup instead: {record.get('backup')}")
    if not P(record["old_dir"]).is_dir():
        raise Fail(f"the old checkout {record['old_dir']} is gone; cannot undo")
    step("Putting the git checkout back")
    units = service_units()
    _undo(cfg, record, units, running_units(units))
    state.pop("migrate_layout", None)
    state.update(layout="git", current=None)
    save_state(state)
    audit(f"migrate-layout --undo {record['label']}")
    say("Back on the git checkout layout.")
    return 0


# --------------------------------------------------------------------------- uninstall


def cmd_uninstall(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    units = sorted(set(service_units()) | set(bridge_units()) | set(enabled_units("hermes-*.timer"))
                   | {p.name for p in P(SYSTEMD).glob("hermes-offsite-*")}
                   | {p.name for p in P(SYSTEMD).glob("hermes-appmcp-*")})
    data = [cfg["SUPABASE_DIR"].rsplit("/docker", 1)[0]] + hermes_homes(cfg) + [
        ETC, f"{cfg['DATA_ROOT']}/hermes-embed", f"{cfg['DATA_ROOT']}/recordings"]
    say("This removes Aquarium from this server:")
    say(f"  stop and remove {len(units)} services: {', '.join(units)}")
    say(f"  remove {AQ}, {real(compat_path(cfg))}, {SELF_INSTALL}, {VPN_HELPER} and /etc/sudoers.d/hermes-*")
    if args.purge_data:
        say("  DELETE ALL DATA: the database (docker compose down -v) and " + ", ".join(data))
    else:
        say("  keeps the data (database, " + ", ".join(data[1:]) + ")")
    say(f"  a final backup goes to {cfg['BACKUP_DIR']} first (kept), together with your backup key")
    if not args.yes:
        say("\nNothing changed. Re-run with --yes to uninstall.")
        return 0
    with admin_lock():
        if not args.no_backup:
            step("Final backup")
            make_backup(cfg, label="pre-uninstall")
            shutil.copy2(backup_key(create=False), P(cfg["BACKUP_DIR"]) / "backup.key")
        step("Removing services")
        for unit in units:
            systemctl("disable", "--now", unit, check=False)
            with contextlib.suppress(FileNotFoundError):
                P(f"{SYSTEMD}/{unit}").unlink()
            shutil.rmtree(P(f"{SYSTEMD}/{unit}.d"), ignore_errors=True)
        systemctl("daemon-reload", check=False)
        compat = compat_path(cfg)
        if compat.is_symlink():
            compat.unlink()
        elif compat.is_dir():
            shutil.rmtree(compat)
        shutil.rmtree(P(AQ), ignore_errors=True)
        for f in [P(VPN_HELPER)] + sorted(P("/etc/sudoers.d").glob("hermes*")):
            with contextlib.suppress(FileNotFoundError):
                f.unlink()
        if args.purge_data:
            step("Deleting data")
            if P(cfg["SUPABASE_DIR"]).is_dir():
                run(["docker", "compose", "down", "-v"], check=False, cwd=P(cfg["SUPABASE_DIR"]))
            for d in data:
                shutil.rmtree(P(d), ignore_errors=True)
        audit("uninstall" + (" --purge-data" if args.purge_data else ""))
        with contextlib.suppress(FileNotFoundError):
            P(SELF_INSTALL).unlink()
    say("\nAquarium is removed. Docker, Node, Caddy and the hermes account were left installed.")
    say(f"Backups and the key are in {cfg['BACKUP_DIR']}.")
    return 0


# --------------------------------------------------------------------------- fleet
#
# Settings → Fleet (agent-home, owner only): the boxes this server manages, over SSH.
# The whole feature is config-gated: it exists only where /etc/aquarium/fleet.json is
# present — that file names the managed boxes and the SSH key to reach them, lives
# root:root 0600, and is never part of a release (hosts stay out of the repo).
#
#   aquarium fleet status   each box's `aquarium upgrade status` (JSON)
#   aquarium fleet job      layout-switch jobs: local record + remote unit state
#   aquarium fleet switch   one JSON line on stdin: {"box","layout","by"}
#
# Only these three verbs appear in deploy/sudoers.d/aquarium-fleet; the dashboard
# (user hermes) cannot read the fleet key or reach a box any other way. A switch
# runs as a transient systemd unit ON THE TARGET BOX (aquarium-fleet-switch), so it
# survives SSH drops and the dashboard's own restart — same pattern as `upgrade run`.

FLEET_CONF = f"{ETC}/fleet.json"
FLEET_JOBS = "/var/lib/aquarium/fleet-jobs.json"
FLEET_SWITCH_UNIT = "aquarium-fleet-switch"
FLEET_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
FLEET_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,60}$")


def load_fleet() -> Optional[Dict]:
    """The fleet inventory, or None when this server manages no boxes."""
    try:
        data = json.loads(P(FLEET_CONF).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("boxes"), list):
        return None
    return data


def fleet_boxes(conf: Dict) -> List[Dict]:
    """Validated box entries: ssh details stay server-side and are never answered out."""
    ssh = conf.get("ssh") or {}
    boxes = []
    for raw in conf["boxes"]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "")
        self_box = bool(raw.get("self"))
        host = str(raw.get("host") or "")
        if not FLEET_NAME_RE.match(name) or (not self_box and not host):
            continue
        branch = str(raw.get("branch") or "develop")
        if not FLEET_BRANCH_RE.match(branch):
            branch = "develop"
        boxes.append({"name": name, "label": str(raw.get("label") or name)[:80],
                      "host": host, "self": self_box, "branch": branch,
                      "user": str(raw.get("user") or ssh.get("user") or "root")})
    return boxes


def _fleet_ssh(box: Dict, conf: Dict, remote_argv: Sequence[str], *,
               input: Optional[bytes] = None, timeout: float = 60) -> subprocess.CompletedProcess:
    ssh = conf.get("ssh") or {}
    identity = str(ssh.get("identity") or f"{ETC}/fleet_id_ed25519")
    connect = int(ssh.get("connect_timeout") or 8)
    return run(["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={connect}",
                "-o", "StrictHostKeyChecking=accept-new",
                "-i", identity, f"{box['user']}@{box['host']}", *remote_argv],
               check=False, input=input, timeout=timeout)


def _fleet_ssh_text(proc: subprocess.CompletedProcess) -> str:
    lines = (proc.stderr or proc.stdout or b"").decode(errors="replace").strip().splitlines()
    return lines[-1] if lines else ""


def _last_json_line(text: str) -> Optional[Dict]:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def fleet_box_status(cfg: Dict, box: Dict, conf: Dict) -> Dict:
    """One row of the fleet table: what the box runs and whether it answers."""
    row: Dict = {"name": box["name"], "label": box["label"], "self": box["self"],
                 "reachable": False, "installed": None, "job": None, "error": ""}
    if box["self"]:
        try:
            answer = upgrade_public_status(cfg)
            row["reachable"], row["error"] = True, ""
        except Exception as error:  # the local status failing must not hide the fleet
            row["error"] = str(error)
            answer = None
    else:
        proc = _fleet_ssh(box, conf, ["aquarium", "upgrade", "status"], timeout=45)
        if proc.returncode != 0:
            row["error"] = _fleet_ssh_text(proc) or "ssh failed"
            answer = None
        else:
            answer = _last_json_line(proc.stdout.decode(errors="replace"))
            if answer is None:
                row["error"] = "the box answered nothing the fleet understands"
            else:
                row["reachable"] = bool(answer.get("ok", True))
                row["error"] = str(answer.get("error") or "")
    if isinstance(answer, dict):
        row["installed"] = answer.get("installed")
        job = answer.get("job")
        if isinstance(job, dict):
            row["job"] = {k: job.get(k) for k in ("id", "kind", "phase", "result", "to", "seconds")}
        elif job:
            row["job"] = job
    return row


def _load_fleet_jobs() -> Dict:
    try:
        data = json.loads(P(FLEET_JOBS).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_fleet_jobs(jobs: Dict) -> None:
    write_private(P(FLEET_JOBS), json.dumps(jobs, indent=2, sort_keys=True).encode())


@contextlib.contextmanager
def _fleet_lock() -> Iterator[None]:
    path = P(FLEET_JOBS + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def _unit_view(text: str) -> Dict:
    kv = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    active = kv.get("ActiveState", "")
    return {"state": {"active": "running", "activating": "running"}.get(active, "finished"),
            "active": active,
            "exit": int(kv["ExecMainStatus"]) if kv.get("ExecMainStatus", "").isdigit() else None,
            "result": kv.get("Result", "")}


def fleet_unit_view(cfg: Dict, box: Dict, conf: Dict, unit: str) -> Dict:
    """Active state + exit + log tail of a fleet-switch unit, local or remote."""
    show = ["systemctl", "show", "-p", "ActiveState,ExecMainStatus,Result", f"{unit}.service"]
    tail = ["journalctl", "-u", f"{unit}.service", "-n", "60", "--no-pager", "-o", "cat"]
    if box["self"]:
        proc_show = run(show, check=False)
        proc_tail = run(tail, check=False)
    else:
        proc_show = _fleet_ssh(box, conf, show, timeout=30)
        proc_tail = _fleet_ssh(box, conf, tail, timeout=30)
    view = _unit_view(proc_show.stdout.decode(errors="replace")) if proc_show.returncode == 0 \
        else {"state": "unknown", "active": "", "exit": None, "result": ""}
    view["log"] = [line[:500] for line in proc_tail.stdout.decode(errors="replace").splitlines()[-60:]]
    return view


def fleet_box_job(cfg: Dict, box: Dict, conf: Dict, jobs: Dict) -> Optional[Dict]:
    """The switch job recorded for this box, merged with the unit's live state."""
    rec = jobs.get(box["name"])
    if not rec:
        return None
    job = {k: rec.get(k) for k in ("id", "to", "by", "started", "finished")}
    if rec.get("state") == "running":
        view = fleet_unit_view(cfg, box, conf, rec.get("unit") or FLEET_SWITCH_UNIT)
        job.update(log=view["log"], active=view["active"])
        if view["state"] == "finished":
            job["state"] = "ok" if view.get("exit") == 0 else "failed"
            job["finished"] = now_iso()
            rec.update(state=job["state"], finished=job["finished"])
            return job
        job["state"] = "running" if view["state"] == "running" else rec.get("state")
    else:
        job["state"] = rec.get("state")
    return job


def fleet_switch_script(box: Dict, layout: str, cfg: Dict) -> str:
    """The script the target box runs as `aquarium-fleet-switch` (detached unit)."""
    if layout == "git":
        url = f"https://raw.githubusercontent.com/{cfg['REPO']}/{box['branch']}/install-aquarium.sh"
        return f"""#!/usr/bin/env bash
set -euo pipefail
APP=/opt/data/hermes-agent
if [ ! -L "$APP" ]; then
  echo "fleet-switch: $APP is not a release-install symlink; nothing to do"
  exit 3
fi
curl -fsSL -o /root/install-aquarium.sh {url}
rm "$APP"
bash /root/install-aquarium.sh --from-branch {box['branch']} --yes
"""
    return """#!/usr/bin/env bash
set -euo pipefail
/usr/local/sbin/aquarium migrate-layout --yes
CONF=/etc/aquarium/aquarium.conf
if grep -q '^INSTALL_SOURCE=' "$CONF"; then
  sed -i 's/^INSTALL_SOURCE=.*/INSTALL_SOURCE=release/' "$CONF"
else
  echo 'INSTALL_SOURCE=release' >> "$CONF"
fi
"""


def _fleet_refuse(message: str) -> int:
    return _offsite_answer({"ok": False, "error": message}, 1)


def fleet_switch(cfg: Dict, conf: Dict, boxes: List[Dict]) -> int:
    try:
        req = _read_request()
    except ValueError:
        return _fleet_refuse("the request could not be read")
    name = str(req.get("box") or "")
    layout = str(req.get("layout") or "")
    by = BY_STRIP.sub("", str(req.get("by") or ""))[:64].strip()
    box = next((b for b in boxes if b["name"] == name), None)
    if box is None:
        return _fleet_refuse("unknown box")
    if layout not in ("git", "release"):
        return _fleet_refuse("layout must be 'git' (direct deploy) or 'release' (software upgrade)")
    row = fleet_box_status(cfg, box, conf)
    if not row["reachable"]:
        return _fleet_refuse(f"{box['label']} is not reachable: {row['error'] or 'ssh failed'}")
    current = (row.get("installed") or {}).get("layout")
    if current == layout:
        return _fleet_refuse(f"{box['label']} already runs on the {'git checkout' if layout == 'git' else 'release'} layout")
    if current not in ("release", "git"):
        return _fleet_refuse(f"{box['label']} does not report a layout it can switch from")
    with _fleet_lock():
        jobs = _load_fleet_jobs()
        rec = jobs.get(name)
        if rec and rec.get("state") == "running":
            view = fleet_unit_view(cfg, box, conf, rec.get("unit") or FLEET_SWITCH_UNIT)
            if view["state"] == "running":
                return _fleet_refuse(f"a switch is already running on {box['label']}")
            rec["state"] = "failed"
        script = fleet_switch_script(box, layout, cfg)
        job_id = utcnow()
        if box["self"]:
            script_path = P(f"/var/lib/aquarium/{FLEET_SWITCH_UNIT}.sh")
            write_private(script_path, script.encode())
            proc = run(["systemd-run", "--unit", FLEET_SWITCH_UNIT, "--collect",
                        "--description", "Aquarium fleet layout switch",
                        "bash", real(script_path)], check=False)
        else:
            push = _fleet_ssh(box, conf, ["cat", ">", "/root/fleet-switch.sh"],
                              input=script.encode(), timeout=30)
            if push.returncode != 0:
                return _fleet_refuse(f"could not send the switch to {box['label']}: {_fleet_ssh_text(push)}")
            proc = _fleet_ssh(box, conf,
                              ["systemd-run", "--unit", FLEET_SWITCH_UNIT, "--collect",
                               "--description", "Aquarium fleet layout switch",
                               "bash", "/root/fleet-switch.sh"], timeout=30)
        if proc.returncode != 0:
            return _fleet_refuse(f"the switch could not be started on {box['label']}")
        jobs[name] = {"id": job_id, "unit": FLEET_SWITCH_UNIT, "to": layout, "by": by,
                      "started": now_iso(), "state": "running"}
        _save_fleet_jobs(jobs)
    audit(f"fleet switch {name} -> {layout}: started (by {by or '?'})")
    return _offsite_answer({"ok": True, "started": True, "box": name, "layout": layout,
                            "job": jobs[name]})


def cmd_fleet(args: argparse.Namespace, cfg: Dict[str, str]) -> int:
    conf = load_fleet()
    boxes = fleet_boxes(conf) if conf else []
    if args.verb == "probe":
        # The Settings index's cheap check: does this server manage a fleet at all?
        return _offsite_answer({"ok": True, "available": bool(boxes)})
    if conf is None:
        return _offsite_answer({"ok": True, "available": False, "boxes": []})
    if args.verb == "switch":
        if not boxes:
            return _fleet_refuse("no boxes are configured")
        return fleet_switch(cfg, conf, boxes)
    if args.verb == "job":
        with _fleet_lock():
            jobs = _load_fleet_jobs()
        answer = {b["name"]: fleet_box_job(cfg, b, conf, jobs) for b in boxes if jobs.get(b["name"])}
        with _fleet_lock():
            fresh = _load_fleet_jobs()
            for name, rec in jobs.items():
                if name in fresh:
                    fresh[name] = rec
            _save_fleet_jobs(fresh)
        return _offsite_answer({"ok": True, "available": True, "jobs": answer})
    with _fleet_lock():
        jobs = _load_fleet_jobs()

    def _row(box: Dict) -> Dict:
        row = fleet_box_status(cfg, box, conf)
        row["switch"] = fleet_box_job(cfg, box, conf, jobs)
        return row

    # One SSH probe per box, in parallel: a hung box costs one timeout, not N.
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(boxes)))) as pool:
        rows = list(pool.map(_row, boxes))
    with _fleet_lock():
        # Merge probe results without clobbering a switch that started meanwhile.
        fresh = _load_fleet_jobs()
        for name, rec in jobs.items():
            if name in fresh:
                fresh[name] = rec
        _save_fleet_jobs(fresh)
    return _offsite_answer({"ok": True, "available": True, "boxes": rows})


# --------------------------------------------------------------------------- main


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="aquarium", description="Aquarium server admin (run as root).")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("status", help="installed version, services, last backup")
    p.add_argument("--offline", action="store_true", help="don't ask GitHub for the latest version")
    p = sub.add_parser("update", help="install a newer verified release, roll back on failure")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--version")
    g.add_argument("--channel", choices=["stable", "beta"])
    p.add_argument("--force", action="store_true", help="reinstall even if already on that version")
    p.add_argument("--no-backup", action="store_true", help=argparse.SUPPRESS)
    p = sub.add_parser("backup", help="encrypted backup of database, data folders and settings")
    p.add_argument("--to", help="folder to write to (default /var/backups/aquarium)")
    p.add_argument("--label", default="manual")
    p.add_argument("--base", action="store_true",
                   help="background base backup that later upgrades back up changes against (low priority)")
    p = sub.add_parser("restore", help="put a backup back (or --test it without changing anything)")
    p.add_argument("file")
    p.add_argument("--test", action="store_true", help="check the backup opens and restores into a scratch database")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--key-file")
    p.add_argument("--no-safety-backup", action="store_true")
    p.add_argument("--app", type=apps_slug_arg, help="restore only this local app's database")
    p.add_argument("--mode", choices=list(APP_MODES), help="with --app: prod (default) or dev")
    p = sub.add_parser("apps", help="local app databases (FG-33): clusters and per-app provisioning")
    apps = p.add_subparsers(dest="area", required=True)
    q = apps.add_parser("db", help="one app's database: aquarium apps db <verb> [<slug>] <prod|dev>")
    q.add_argument("verb", choices=list(APP_DB_VERBS))
    q.add_argument("slug", nargs="?", help='omit to pass it as "slug" in the JSON on stdin (the sudoers form)')
    q.add_argument("mode", choices=list(APP_MODES))
    q = apps.add_parser("copies", help="app database copies in <APPS_BASE>/db-backups/ (root timer prunes daily)")
    q.add_argument("verb", choices=["prune"])
    q.add_argument("--days", type=int, help="delete copies unused this many days (default APPS_DB_COPY_KEEP_DAYS, 90)")
    q.add_argument("--dry-run", action="store_true", help="list what would be deleted, delete nothing")
    q = apps.add_parser("cluster", help="the apps Postgres clusters (prod, and the separate dev instance)")
    q.add_argument("verb", choices=["up", "down", "status"])
    q.add_argument("target", nargs="?", default="all", choices=["all", *APP_MODES])
    p = sub.add_parser("offsite", help="encrypted copies in S3-compatible storage (set up in Get ready)")
    p.add_argument("verb", choices=["status", "configure", "test", "run", "restore-test", "remove"])
    p.add_argument("--foreground", action="store_true", help=argparse.SUPPRESS)
    p = sub.add_parser("upgrade", help="Settings → Software upgrade: status, releases, start, rollback (JSON)")
    p.add_argument("verb", choices=["status", "releases", "check", "start", "rollback", "run"])
    p = sub.add_parser("fleet", help="Settings → Fleet: managed-box status and layout switch (JSON)")
    p.add_argument("verb", choices=["status", "job", "switch", "probe"])
    p = sub.add_parser("doctor", help="check everything and say how to fix what fails")
    p.add_argument("--json", action="store_true", help="print the results as one JSON line")
    p = sub.add_parser("logs", help="service logs")
    p.add_argument("service", nargs="?")
    p.add_argument("-n", "--lines", type=int, default=200)
    p.add_argument("-f", "--follow", action="store_true")
    p = sub.add_parser("migrate-layout", help="move a git-checkout install to the release layout (once)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--yes", action="store_true")
    g.add_argument("--undo", action="store_true")
    p = sub.add_parser("uninstall", help="remove Aquarium (keeps data unless --purge-data)")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--purge-data", action="store_true")
    p.add_argument("--no-backup", action="store_true")
    return ap


COMMANDS = {"status": cmd_status, "update": cmd_update, "backup": cmd_backup, "restore": cmd_restore,
            "doctor": cmd_doctor, "logs": cmd_logs, "migrate-layout": cmd_migrate_layout,
            "uninstall": cmd_uninstall, "offsite": cmd_offsite, "apps": cmd_apps,
            "upgrade": cmd_upgrade, "fleet": cmd_fleet}


def main(argv: Optional[List[str]] = None) -> int:
    args = parser().parse_args(argv)
    if os.geteuid() != 0 and not test_mode():  # windows-footgun: ok — POSIX-only root admin tooling
        say("aquarium must run as root: sudo aquarium " + " ".join(sys.argv[1:]))
        return 2
    os.umask(0o022)
    try:
        return COMMANDS[args.command](args, load_config())
    except Fail as error:
        say(f"\nERROR: {error}")
        if error.fix:
            say(f"What to do: {error.fix}")
        return 1
    except KeyboardInterrupt:
        say("\nInterrupted.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
