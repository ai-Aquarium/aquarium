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
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import AbstractSet, Any, Dict, List, Mapping, Optional, Tuple

from hermes_cli.app_clone_safety import get_clone_config
from hermes_cli.app_clone_store import clones_store_root

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_HELPER_PATH = Path("/usr/local/sbin/aquarium-capture-run")
_USERNS_RESTRICT_SYSCTL = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
_CHROMIUM_APPARMOR_PROFILE = Path("/etc/apparmor.d/aquarium-chromium")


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


def chromium_userns_blocked() -> bool:
    try:
        restricted = _USERNS_RESTRICT_SYSCTL.read_text(encoding="utf-8").strip() == "1"
    except OSError:
        return False
    return restricted and not _CHROMIUM_APPARMOR_PROFILE.is_file()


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


def _load_capture_helper_module(helper_path: Path):
    """Load ``aquarium-capture-run`` without executing its CLI entrypoint."""
    loader = importlib.machinery.SourceFileLoader("_aquarium_capture_run_doctor", str(helper_path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    if spec is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def check_clones_root_accepted(
    clones_root: Optional[Path] = None,
    *,
    helper_path: Optional[Path] = None,
    systemd_dir: Optional[Path] = None,
    trusted_uids: Optional[AbstractSet[int]] = None,
) -> Tuple[Optional[bool], Optional[str]]:
    """Return ``(accepted, reason)`` for whether ``aquarium-capture-run`` would accept *clones_root*.

    Returns ``(True, None)`` when accepted, ``(False, reason)`` on a proven
    rejection, or ``(None, reason)`` when non-root doctor cannot read one or
    more root-owned systemd ``EnvironmentFile``s that might declare the home.
    """
    target = Path(clones_root) if clones_root is not None else clones_store_root()
    candidate_helper = helper_path
    if candidate_helper is None:
        if _DEFAULT_HELPER_PATH.is_file() and os.access(_DEFAULT_HELPER_PATH, os.R_OK):
            candidate_helper = _DEFAULT_HELPER_PATH
        else:
            candidate_helper = _REPO_ROOT / "deploy" / "aquarium-capture-run"

    if not candidate_helper.is_file():
        return False, f"Capture helper not found at {candidate_helper}"

    try:
        mod = _load_capture_helper_module(candidate_helper)
    except Exception as exc:
        return False, f"Could not inspect capture helper at {candidate_helper}: {exc}"
    if mod is None:
        return False, f"Could not load capture helper spec from {candidate_helper}"

    resolver = getattr(mod, "resolve_allowed_clones_root", None)
    if callable(resolver):
        kwargs: Dict[str, Any] = {}
        if systemd_dir is not None:
            kwargs["systemd_dir"] = systemd_dir
        if trusted_uids is not None:
            kwargs["trusted_uids"] = trusted_uids
        try:
            resolver(str(target), **kwargs)
            return True, None
        except ValueError as exc:
            err_text = str(exc)
            lower = err_text.lower()
            # Never downgrade definite symlink/traversal/non-absolute rejections to inconclusive,
            # including when HERMES_HOME (or profile dir) is a symlink declared in an unreadable env file.
            home_or_profile_symlink = target.is_symlink() or target.parent.is_symlink()
            if (
                not home_or_profile_symlink
                and target.name == "clones"
                and target.parent.parent.name == "profiles"
            ):
                home_or_profile_symlink = (
                    target.parent.parent.is_symlink()
                    or target.parent.parent.parent.is_symlink()
                )
            if not home_or_profile_symlink and not any(
                tok in lower for tok in ("symlink", "traversal", "non-absolute")
            ):
                unreadable_fn = getattr(mod, "discover_unreadable_trusted_env_files", None)
                if callable(unreadable_fn):
                    unreadable = unreadable_fn(**kwargs)
                    if unreadable:
                        paths = ", ".join(str(p) for p in unreadable)
                        return (
                            None,
                            f"Could not verify clones_root without root (unreadable root-owned "
                            f"EnvironmentFile(s): {paths}); re-run doctor as root to verify",
                        )
            return False, err_text

    # Stale helper installed on disk without allowlist support (hardcoded DEFAULT_CLONES_ROOT).
    default_root = getattr(mod, "DEFAULT_CLONES_ROOT", Path("/home/hermes/.hermes/clones"))
    try:
        if target.resolve() == Path(default_root).resolve() and not target.is_symlink():
            return True, None
    except OSError:
        pass
    return (
        False,
        f"Installed {candidate_helper} only accepts {default_root}, not {target}; "
        "reinstall deploy/aquarium-capture-run",
    )


def check_rea_runtime(
    config: Optional[Mapping[str, Any]] = None,
    *,
    deploy_rea_dir: Optional[Path] = None,
    systemd_dir: Optional[Path] = None,
    helper_path: Optional[Path] = None,
    trusted_uids: Optional[AbstractSet[int]] = None,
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
    userns_blocked = chromium_ok and chromium_userns_blocked()
    if userns_blocked:
        chromium_ok = False
        problems.append({
            "kind": "chromium_sandbox_blocked",
            "detail": (
                "This host restricts unprivileged user namespaces with AppArmor, so Chromium "
                f"cannot start its sandbox. Install {_CHROMIUM_APPARMOR_PROFILE}: "
                "sudo deploy/install-site-browser"
            ),
        })
    checks["chromium"] = {"ok": chromium_ok, "path": chromium_path, "userns_blocked": userns_blocked}

    # 3. /bin/ps or /usr/bin/ps (required by REA on Linux)
    ps_path = next(
        (p for p in ("/bin/ps", "/usr/bin/ps", "/run/current-system/sw/bin/ps") if os.path.isfile(p) and os.access(p, os.X_OK)),
        None,
    )
    ps_ok = bool(ps_path)
    if not ps_ok:
        problems.append({"kind": "ps_missing", "detail": "/bin/ps or /usr/bin/ps not found (required by REA)"})
    checks["ps"] = {"ok": ps_ok, "path": ps_path}

    # 4. Capture sandbox slice + runner + clones_root allowlist check
    #    (missing sandbox is advisory on non-systemd dev hosts; once installed,
    #    an unaccepted clones_root is flagged as a blocking problem).
    slice_installed = Path("/etc/systemd/system/aquarium-capture.slice").is_file()
    runner_path = helper_path if helper_path is not None else _DEFAULT_HELPER_PATH
    runner_installed = runner_path.is_file() and os.access(runner_path, os.X_OK)
    clones_root = clones_store_root()
    clones_root_ok, clones_root_reason = check_clones_root_accepted(
        clones_root,
        helper_path=runner_path if runner_installed else None,
        systemd_dir=systemd_dir,
        trusted_uids=trusted_uids,
    )
    if (runner_installed or systemd_dir is not None) and clones_root_ok is False:
        problems.append({
            "kind": "clones_root_not_allowed",
            "detail": (
                f"Profile clones root {clones_root} is not accepted by aquarium-capture-run: "
                f"{clones_root_reason}"
            ),
        })
    checks["capture_sandbox"] = {
        "ok": slice_installed and runner_installed and (clones_root_ok is not False),
        "slice_installed": slice_installed,
        "runner_installed": runner_installed,
        "clones_root": str(clones_root),
        "clones_root_allowed": clones_root_ok,
        "clones_root_error": clones_root_reason,
    }

    return {
        "ok": len(problems) == 0,
        "enabled": bool(cfg.get("enabled", False)),
        "checks": checks,
        "problems": problems,
    }
