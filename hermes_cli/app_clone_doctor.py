"""Box check (doctor) for REA web-app cloning runtime.

Verifies:
1. Pinned REA runtime installed at ``apps.clone.rea_prefix``, version matches
   ``deploy/rea/package.json``, and lockfile SHA-256 digest matches
   ``deploy/rea/package-lock.json``.
2. Headless Chromium binary discoverable and executable (shared read-only path
   ``apps.clone.browsers_path`` / ``/opt/aquarium/browsers``, system Chrome, or
   Playwright cache).
3. ``/bin/ps`` (or ``/usr/bin/ps``) present — required by REA's Linux worker supervisor.
4. Capture sandbox (``aquarium-capture.slice`` + ``/usr/local/sbin/aquarium-capture-run``).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from hermes_cli.app_clone_safety import get_clone_config

_REPO_ROOT = Path(__file__).resolve().parent.parent


def find_chromium_executable(cfg: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """Return an absolute path to a usable Chrome/Chromium binary, or None."""
    clone_cfg = get_clone_config(cfg)
    candidates: List[str] = []

    env_exec = os.environ.get("AGENT_BROWSER_EXECUTABLE_PATH", "").strip()
    if env_exec:
        candidates.append(env_exec)

    browsers_path = str(clone_cfg.get("browsers_path") or "").strip()
    search_roots = []
    if browsers_path:
        search_roots.append(Path(browsers_path))
    pw_env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if pw_env and pw_env != "0":
        search_roots.append(Path(pw_env))
    search_roots.append(Path("/opt/aquarium/browsers"))
    search_roots.append(Path.home() / ".cache" / "ms-playwright")

    for root in search_roots:
        if not root.is_dir():
            continue
        for pattern in (
            "chromium-*/chrome-linux*/chrome",
            "chromium_headless_shell-*/chrome-linux*/headless_shell",
            "chrome-*/chrome-linux*/chrome",
        ):
            for match in sorted(root.glob(pattern), reverse=True):
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)

    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            candidates.append(found)

    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return os.path.realpath(path)
    return None


def _expected_node_version(deploy_rea_dir: Optional[Path] = None) -> Optional[str]:
    pin = (deploy_rea_dir or (_REPO_ROOT / "deploy" / "rea")) / "node.json"
    try:
        return str(json.loads(pin.read_text(encoding="utf-8"))["version"])
    except Exception:
        return None


def _node_version(node_bin: Path) -> Optional[str]:
    if not (node_bin.is_file() and os.access(node_bin, os.X_OK)):
        return None
    try:
        out = subprocess.run([str(node_bin), "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = out.stdout.strip()
    return version[1:] if out.returncode == 0 and version.startswith("v") else None


def _expected_rea_spec(deploy_rea_dir: Optional[Path] = None) -> tuple[Optional[str], Optional[str]]:
    base = deploy_rea_dir or (_REPO_ROOT / "deploy" / "rea")
    pkg_file = base / "package.json"
    lock_file = base / "package-lock.json"
    expected_ver: Optional[str] = None
    expected_sha: Optional[str] = None
    if pkg_file.is_file():
        try:
            data = json.loads(pkg_file.read_text(encoding="utf-8"))
            expected_ver = (data.get("dependencies") or {}).get("rea-agents")
        except Exception:
            pass
    if lock_file.is_file():
        try:
            expected_sha = hashlib.sha256(lock_file.read_bytes()).hexdigest()
        except Exception:
            pass
    return expected_ver, expected_sha


def check_rea_runtime(
    config: Optional[Mapping[str, Any]] = None,
    *,
    deploy_rea_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run all REA cloning doctor checks and return a structured report."""
    cfg = get_clone_config(config)
    prefix = Path(str(cfg.get("rea_prefix") or "/opt/aquarium/rea"))
    rea_bin = prefix / "node_modules" / ".bin" / "rea"
    pkg_json = prefix / "node_modules" / "rea-agents" / "package.json"
    stamp_file = prefix / ".rea-lock-sha256"

    expected_ver, expected_sha = _expected_rea_spec(deploy_rea_dir)
    problems: List[Dict[str, Any]] = []
    checks: Dict[str, Any] = {}

    # 1. REA binary, version, and lockfile digest
    installed_ver: Optional[str] = None
    if pkg_json.is_file():
        try:
            installed_ver = json.loads(pkg_json.read_text(encoding="utf-8")).get("version")
        except Exception:
            installed_ver = None
    installed_sha = stamp_file.read_text(encoding="utf-8").strip() if stamp_file.is_file() else None

    rea_ok = rea_bin.is_file() and os.access(rea_bin, os.X_OK)
    if not rea_ok:
        problems.append({"kind": "rea_missing", "detail": f"REA binary not found at {rea_bin}"})
    elif expected_ver and installed_ver != expected_ver:
        rea_ok = False
        problems.append({
            "kind": "rea_version_mismatch",
            "detail": f"REA version {installed_ver!r} != pinned {expected_ver!r}",
        })
    if rea_ok and expected_sha and installed_sha != expected_sha:
        rea_ok = False
        problems.append({
            "kind": "rea_digest_mismatch",
            "detail": f"REA lockfile digest mismatch at {stamp_file}",
        })
    checks["rea"] = {
        "ok": rea_ok,
        "prefix": str(prefix),
        "installed_version": installed_ver,
        "expected_version": expected_ver,
        "digest_ok": bool(expected_sha and installed_sha == expected_sha),
    }

    node_bin = Path(str(cfg.get("node_prefix") or "/opt/aquarium/node")) / "bin" / "node"
    expected_node = _expected_node_version(deploy_rea_dir)
    node_version = _node_version(node_bin)
    node_ok = node_version is not None and (expected_node is None or node_version == expected_node)
    if node_version is None:
        problems.append({"kind": "node_missing", "detail": f"REA's Node.js not found at {node_bin}"})
    elif not node_ok:
        problems.append({
            "kind": "node_version_mismatch",
            "detail": f"REA's Node.js {node_version!r} != pinned {expected_node!r}",
        })
    checks["node"] = {
        "ok": node_ok,
        "path": str(node_bin),
        "installed_version": node_version,
        "expected_version": expected_node,
    }

    # 2. Chromium executable
    chromium_path = find_chromium_executable(config)
    chromium_ok = bool(chromium_path)
    if not chromium_ok:
        problems.append({
            "kind": "chromium_missing",
            "detail": f"No executable Chromium found (checked {cfg.get('browsers_path')} and PATH)",
        })
    checks["chromium"] = {"ok": chromium_ok, "path": chromium_path}

    # 3. /bin/ps or /usr/bin/ps (required by REA on Linux)
    ps_path = next(
        (p for p in ("/bin/ps", "/usr/bin/ps", "/run/current-system/sw/bin/ps") if os.path.isfile(p) and os.access(p, os.X_OK)),
        None,
    )
    ps_ok = bool(ps_path)
    if not ps_ok:
        problems.append({"kind": "ps_missing", "detail": "/bin/ps or /usr/bin/ps not found (required by REA)"})
    checks["ps"] = {"ok": ps_ok, "path": ps_path}

    # 4. Capture sandbox slice + runner (advisory on non-systemd dev hosts)
    slice_installed = Path("/etc/systemd/system/aquarium-capture.slice").is_file()
    runner_installed = os.access("/usr/local/sbin/aquarium-capture-run", os.X_OK)
    checks["capture_sandbox"] = {
        "ok": slice_installed and runner_installed,
        "slice_installed": slice_installed,
        "runner_installed": runner_installed,
    }

    return {
        "ok": len(problems) == 0,
        "enabled": bool(cfg.get("enabled", False)),
        "checks": checks,
        "problems": problems,
    }
