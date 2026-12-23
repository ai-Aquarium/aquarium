"""deploy/hermes-tools-exec: agent terminal commands run as their own user.

Real path when the machine allows it (passwordless sudo, as on the Devin VM and
CI runners): the reviewed helper and sudoers rule are installed for real, and a
command started by `hermes` runs as `hermes-tools`, keeps the environment it was
handed, and cannot read the gateway's /proc/<pid>/environ or hermes's home.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HELPER = REPO / "deploy/hermes-tools-exec"
RULE = REPO / "deploy/sudoers.d/hermes-tools"


def test_helper_refuses_the_wrong_user_and_arguments():
    out = subprocess.run(["bash", str(HELPER), "bash", "-c", "true"], capture_output=True, text=True)
    assert out.returncode == 2 and "must run as hermes-tools" in out.stderr


def test_rule_switches_to_hermes_tools_never_root():
    text = RULE.read_text()
    assert "hermes ALL=(hermes-tools) NOPASSWD: /usr/local/sbin/hermes-tools-exec" in text
    assert all("SETENV" not in line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "(root)" not in text


def test_installer_and_deploy_ship_it():
    install = (REPO / "install-aquarium.sh").read_text()
    assert "useradd --system --create-home --home-dir /home/hermes-tools" in install
    assert "bash deploy/hermes-tools-setup" in install
    setup = (REPO / "deploy/hermes-tools-setup").read_text()
    assert 'deploy/hermes-tools-exec" /usr/local/sbin/hermes-tools-exec' in setup
    assert 'visudo -cf "$REPO/deploy/sudoers.d/hermes-tools"' in setup
    assert "TOOLS HELPER STALE" in (REPO / "deploy/hermes-deploy.sh").read_text()


def _sudo_ok() -> bool:
    return shutil.which("sudo") is not None and subprocess.run(
        ["sudo", "-n", "true"], capture_output=True
    ).returncode == 0


@pytest.mark.skipif(not _sudo_ok(), reason="needs passwordless sudo to install the helper")
def test_command_runs_as_hermes_tools_and_cannot_read_the_gateway():
    setup = (
        "id hermes >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/hermes "
        "--shell /usr/sbin/nologin hermes; "
        "id hermes-tools >/dev/null 2>&1 || useradd --system --create-home --home-dir "
        "/home/hermes-tools --shell /usr/sbin/nologin hermes-tools; "
        "chmod 700 /home/hermes; "
        f"install -m 0755 -o root -g root {HELPER} /usr/local/sbin/hermes-tools-exec; "
        f"visudo -cf {RULE} >/dev/null; "
        f"install -m 0440 -o root -g root {RULE} /etc/sudoers.d/hermes-tools"
    )
    subprocess.run(["sudo", "-n", "bash", "-c", setup], check=True)
    sentinel = f"hermes_sudo_nolog_{os.getpid()}"
    marker = f"probe_{os.getpid()}"
    inner = (
        f'# {marker}\n'
        'id -un; echo "env=$PASSED"; '
        'cat /proc/$PPID/environ >/dev/null 2>&1 && echo parent-readable || echo parent-blocked; '
        'ls /home/hermes >/dev/null 2>&1 && echo home-readable || echo home-blocked'
    )
    # Pass the script on stdin so the outer test `sudo -u hermes bash` never
    # carries the sentinel value in its own logged argv; only the inner
    # `sudo -n -u hermes-tools /usr/local/sbin/hermes-tools-exec` sees it in its env.
    hermes_script = (
        f"export PASSED={sentinel}; "
        f"cd /tmp && sudo -n -u hermes-tools /usr/local/sbin/hermes-tools-exec bash -c '{inner}'"
    )
    out = subprocess.run(
        ["sudo", "-n", "-u", "hermes", "bash"],
        input=hermes_script,
        capture_output=True, text=True, check=True,
    ).stdout.split()
    assert out == ["hermes-tools", f"env={sentinel}", "parent-blocked", "home-blocked"]

    # Verify the inner sudo call did not write ENV=... or the sentinel value to the system log.
    log_sources = []
    if shutil.which("journalctl"):
        j = subprocess.run(
            ["sudo", "-n", "journalctl", "-n", "40", "_COMM=sudo", "--no-pager"],
            capture_output=True, text=True, check=False,
        )
        if j.returncode == 0 and j.stdout.strip():
            log_sources.append(j.stdout)
    auth_log = Path("/var/log/auth.log")
    if auth_log.exists():
        tail = subprocess.run(
            ["sudo", "-n", "tail", "-n", "40", str(auth_log)],
            capture_output=True, text=True, check=False,
        )
        if tail.returncode == 0 and tail.stdout.strip():
            log_sources.append(tail.stdout)
    for log_text in log_sources:
        assert sentinel not in log_text, log_text
        exec_lines = [
            line for line in log_text.splitlines()
            if "/usr/local/sbin/hermes-tools-exec" in line and marker in line
        ]
        assert all("ENV=" not in line for line in exec_lines), exec_lines


def test_rule_keeps_path_and_process_group():
    text = RULE.read_text()
    assert 'Defaults!/usr/local/sbin/hermes-tools-exec !use_pty, !secure_path, env_keep += "*"' in text
    deploy = (REPO / "deploy/hermes-deploy.sh").read_text()
    assert "TOOLS SUDOERS RULE synced" in deploy
    assert "TOOLS SUDOERS RULE STALE" in deploy
    assert 'visudo -cf "$REPO/deploy/sudoers.d/hermes-tools"' in deploy
    assert "usermod -aG hermes-tools hermes" in (REPO / "deploy/hermes-tools-setup").read_text()


@pytest.mark.skipif(not _sudo_ok(), reason="needs passwordless sudo to install the helper")
def test_coder_can_commit_in_an_app_source_hermes_owns(tmp_path):
    """App sources are hermes-owned, group-shared folders; git must still commit there."""
    setup = (
        "id hermes >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/hermes "
        "--shell /usr/sbin/nologin hermes; "
        "id hermes-tools >/dev/null 2>&1 || useradd --system --create-home --home-dir "
        "/home/hermes-tools --shell /usr/sbin/nologin hermes-tools; "
        "usermod -aG hermes-tools hermes; "
        f"install -m 0755 -o root -g root {HELPER} /usr/local/sbin/hermes-tools-exec; "
        f"visudo -cf {RULE} >/dev/null; "
        f"install -m 0440 -o root -g root {RULE} /etc/sudoers.d/hermes-tools"
    )
    subprocess.run(["sudo", "-n", "bash", "-c", setup], check=True)
    app = f"/srv/hermes-tools-git-test-{os.getpid()}"
    scaffold = (
        f"install -d -o hermes -g hermes-tools -m 2770 {app} && cd {app} && "
        "sudo -u hermes git init -q -b dev && sudo -u hermes sh -c 'echo v1 > page.txt' && "
        "sudo -u hermes git add page.txt && "
        "sudo -u hermes git -c user.name=scaffold -c user.email=s@x commit -qm scaffold && "
        f"chgrp -R hermes-tools {app} && chmod -R g+rwX {app}"
    )
    subprocess.run(["sudo", "-n", "bash", "-c", scaffold], check=True)
    try:
        inner = f"cd {app} && echo v2 > page.txt && git add page.txt && git commit -qm v2 && git log --format=%s -1"
        out = subprocess.run(
            ["sudo", "-n", "-u", "hermes", "bash"],
            input=f"cd /tmp && sudo -n -u hermes-tools /usr/local/sbin/hermes-tools-exec bash -c '{inner}'",
            capture_output=True, text=True,
        )
        assert out.returncode == 0, out.stderr
        assert out.stdout.split() == ["v2"]
    finally:
        subprocess.run(["sudo", "-n", "rm", "-rf", app], check=False)
