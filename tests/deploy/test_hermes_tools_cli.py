"""deploy/hermes-tools-cli: the agent's `hermes ...` calls, run as hermes from an allowlist.

The allowlist checks run everywhere. The real path (passwordless sudo, Docker
and a checkout hermes can read, as on the Devin VM) runs deploy/hermes-tools-setup
on a temp HERMES_HOME, then a gateway-side Python process as ``hermes`` with
``terminal.run_as: hermes-tools`` drives the skills' commands through the real
shim, sudo rule and helper against a throwaway Postgres, and finally runs the
generated rollback.sh.
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CLI = REPO / "deploy/hermes-tools-cli"


def _load():
    loader = importlib.machinery.SourceFileLoader("hermes_tools_cli", str(CLI))
    spec = importlib.util.spec_from_loader("hermes_tools_cli", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


cli = _load()


@pytest.mark.parametrize("argv,path", [
    (["tool", "new", "demo"], ["tool", "new"]),
    (["tool", "--mode", "dev", "new", "demo", "--shared"], ["tool", "new"]),
    (["tool", "config", "demo", "--json={\"a\": 1}"], ["tool", "config"]),
    (["promote", "tool:demo", "--approve", "--actor", "leo"], ["promote"]),
    (["owner", "transfer", "u1", "--approve"], ["owner", "transfer"]),
    (["cron", "list"], ["cron", "list"]),
    (["cron", "create", "0 9 * * *", "check the inbox", "--name", "daily"], ["cron", "create"]),
    (["kanban", "--board", "ops", "create", "Fix it", "--body", "details"], ["kanban", "create"]),
    (["kanban", "create", "Title", "--priority=-1"], ["kanban", "create"]),
    (["vpn", "status", "--json"], ["vpn", "status"]),
    (["skills", "install", "official/productivity/telephony", "--yes"], ["skills", "install"]),
    (["memory", "status"], ["memory", "status"]),
    (["memory", "rag", "ingest-files", "-", "--source-kind", "notes", "--verbose"],
     ["memory", "rag", "ingest-files"]),
    (["memory", "rag", "--mode", "dev", "ingest-files", "-", "--project=p12"],
     ["memory", "rag", "ingest-files"]),
    (["memory", "rag", "documents", "--json"], ["memory", "rag", "documents"]),
    (["memory", "rag", "delete", "0b5b6f3e-6a49-4d3c-9a7e-5c4f8d2e1a00"],
     ["memory", "rag", "delete"]),
    (["memory", "rag", "remember-file", "0b5b6f3e-6a49-4d3c-9a7e-5c4f8d2e1a00",
      "--remembered-by", "email-triage", "--force"], ["memory", "rag", "remember-file"]),
    (["files", "publish", "-", "--name", "Q3 報告.pdf", "--conversation", "Q3 summary"],
     ["files", "publish"]),
    (["files", "publish", "-", "--name=chart.html", "--content-type=text/html"],
     ["files", "publish"]),
    (["files", "get", "84bb093f-cd3e-4e41-b32c-1ee2706f6125"], ["files", "get"]),
    (["files", "--mode", "prod", "get", "84bb093f-cd3e-4e41-b32c-1ee2706f6125"],
     ["files", "get"]),
    (["incomings", "list", "--surface", "whatsapp,email", "--since", "7d", "--limit", "50"],
     ["incomings", "list"]),
    (["incomings", "search", "invoice", "--surface=email", "--json"], ["incomings", "search"]),
    (["incomings", "show", "0b5b6f3e-6a49-4d3c-9a7e-5c4f8d2e1a00"], ["incomings", "show"]),
    (["incomings", "remember", "0b5b6f3e-6a49-4d3c-9a7e-5c4f8d2e1a00"],
     ["incomings", "remember"]),
    (["tool", "new", "--help"], ["tool", "new"]),
    (["projects", "create", "Weekly report", "--description", "-", "--output", "Report",
      "--from-chat", "2", "--chat-summary", "Leo asked for it.", "--json"], ["projects", "create"]),
    (["projects", "create", "Goal", "--description=-", "--output=O"], ["projects", "create"]),
    (["projects", "--actor", "leo", "playbook", "p12", "draft", "show"], ["projects", "playbook"]),
    (["projects", "playbook", "p12", "draft", "patch-step", "review#2", "{}"],
     ["projects", "playbook"]),
    (["projects", "create", "--help"], ["projects", "create"]),
    (["projects", "playbook", "p12"], ["projects", "playbook"]),
    (["projects", "playbook", "p12", "show", "3", "--json"], ["projects", "playbook"]),
    (["projects", "playbook", "p12", "save", "-", "--note", "v1"], ["projects", "playbook"]),
    (["projects", "playbook", "p12", "draft"], ["projects", "playbook"]),
    (["projects", "playbook", "p12", "draft", "set", '{"body": "b", "steps": []}',
      "--from-rev", "2"], ["projects", "playbook"]),
    (["projects", "playbook", "p12", "draft", "patch-step", "pull", '{"title": "Pull"}',
      "--after", "load", "--expected-version", "4"], ["projects", "playbook"]),
    (["projects", "playbook", "p12", "draft", "discard"], ["projects", "playbook"]),
    (["projects", "outputs", "p7"], ["projects", "outputs"]),
    (["projects", "outputs", "p7", "list", "--json"], ["projects", "outputs"]),
    (["projects", "outputs", "p7", "add", "The finished workbook", "--spec", "s",
      "--optional", "--recurring"], ["projects", "outputs"]),
    (["projects", "outputs", "p7", "deliver", "o_136eea456bb9",
      "--ref", "/opt/data/x.xlsx", "--note", "run 4", "--task", "t_15426c76",
      "--run", "run_97a813187769"], ["projects", "outputs"]),
    (["projects", "--actor", "leo", "outputs", "p7", "deliver", "o_1",
      "--ref", "/x"], ["projects", "outputs"]),
    (["app", "clone", "spec", "clone_0123456789abcdef"], ["app", "clone", "spec"]),
    (["app", "clone", "spec", "clone_0123456789abcdef",
      "--app-dir", "/var/lib/hermes/.hermes/tools/demo", "--json"], ["app", "clone", "spec"]),
    (["app", "clone", "compare", "demo", "--clone-id", "clone_0123456789abcdef",
      "--app-dir", "/var/lib/hermes/.hermes/tools/demo",
      "--brand", "OldBrand", "--logo-name", "old.svg", "--owns-original", "--json"],
     ["app", "clone", "compare"]),
])
def test_allowed(argv, path):
    assert cli.check(argv) == path


@pytest.mark.parametrize("argv", [
    [],
    ["config", "show"],
    ["config", "set", "security.terminal_database_credentials", "true"],
    ["auth", "list"],
    ["dashboard"],
    ["gateway", "run"],
    ["-p", "other", "tool", "list"],
    ["tool", "list", "-p", "other"],
    ["tool", "list", "--profile=other"],
    ["--ignore-user-config", "tool", "list"],
    ["tool", "--as", "someone", "list"],
    ["tool", "new", "x", "--root", "/tmp"],
    ["tool", "config", "demo", "--file", "/opt/data/hermes-home/.env"],
    ["tool", "config", "demo", "--fi", "/etc/shadow"],
    ["tool", "config", "demo", "--json"],
    ["tool", "config", "demo", "--json", "--file"],
    ["tool", "list", "--"],
    ["tool", "list", "--shared=1"],
    ["cron", "tick"],
    ["cron", "--accept-hooks", "run", "job1"],
    ["cron", "run", "job1", "--accept-hooks"],
    ["kanban", "daemon"],
    ["kanban", "create", "t", "--body", "-p"],
    ["skills", "install", "x", "--force"],
    ["owner", "init", "u1"],
    ["memory", "reset"],
    ["vpn", "migrate"],
    ["tool"],
    ["tool", "list", "x\x00y"],
    # projects: only create + playbook propose/show/draft, as the chatting person
    ["projects", "--as-human", "playbook", "p"],
    ["projects", "-p", "other", "playbook", "p"],
    ["projects", "playbook", "p", "--profile", "other"],
    ["projects", "create", "g", "--description", "/opt/data/hermes-home/.env", "--output", "o"],
    ["projects", "create", "g", "--description", "-", "--output", "o", "--host-profile", "../x"],
    ["projects", "create", "g", "--description", "-", "--output", "o", "--host-profile", "sales"],
    ["projects", "playbook", "../x", "draft", "show"],
    ["projects", "playbook", "p/../q", "show"],
    ["projects", "playbook", "p", "draft", "patch-step", "../x", "{}"],
    ["projects", "playbook", "p", "draft", "patch-step", "a/b", "{}"],
    ["projects", "create", "g", "--description", "-", "--output", "o", "--from-chat", "9"],
    ["projects", "create", "g", "h", "--description", "-", "--output", "o"],
    ["projects", "create", "g", "--description", "-", "--output", "o", "--home", "/tmp"],
    ["projects", "playbook", "p", "save", "/opt/data/hermes-home/.env"],
    ["projects", "playbook", "p", "save"],
    ["projects", "playbook", "p", "activate", "1"],
    ["projects", "playbook", "p", "toolsets"],
    ["projects", "playbook", "p", "show", "../x"],
    ["projects", "playbook", "p", "draft", "set", "/etc/shadow"],
    ["projects", "playbook", "p", "draft", "patch-step", "pull", "~/.env"],
    ["projects", "playbook", "p", "draft", "save"],
    ["projects", "link", "clone-example-com", "--kind", "clone_source", "--ref", "https://example.com/"],
    ["app", "clone", "spec", "clone_0123456789abcdef", "--out", "/tmp/leak"],
    ["app", "clone", "spec"],
    ["app", "clone", "compare", "demo", "--clone-id", "clone_0123456789abcdef",
     "--clone-capture", "/etc/passwd"],
    ["app", "clone", "compare", "demo", "--clone-id", "clone_0123456789abcdef",
     "--captured-scripts", "/etc/passwd"],
    ["app", "clone", "compare", "demo", "--clone-id", "../escape"],
    ["projects", "playbook"],
    ["projects", "delete", "p"],
    ["projects", "archive", "p"],
    ["projects", "restore", "p"],
    ["projects", "members", "p", "--add", "x"],
    ["projects", "list"],
    # outputs: list/add/deliver only — accept is a human's act
    ["projects", "outputs"],
    ["projects", "outputs", "../x", "list"],
    ["projects", "outputs", "p", "accept", "o_1"],
    ["projects", "outputs", "p", "remove", "o_1"],
    ["projects", "outputs", "p", "deliver"],
    ["projects", "outputs", "p", "deliver", "../o_1", "--ref", "/x"],
    ["projects", "outputs", "p", "deliver", "o_1", "--file", "/x"],
    ["projects", "outputs", "p", "list", "extra"],
    ["projects", "outputs", "p", "add"],
    # Knowledge base and file publishing: never a caller's --as, never a path
    # the helper would open as hermes, only the agreed verbs.
    ["memory", "rag", "--as", "root", "documents"],
    ["memory", "rag", "documents", "--as=root"],
    ["memory", "rag", "ingest-files", "-", "--as", "root"],
    ["memory", "rag", "ingest-files", "/opt/data/.env"],
    ["memory", "rag", "ingest-files", "-", "/etc/shadow"],
    ["memory", "rag", "ingest-files"],
    ["memory", "rag", "ingest-files", "-", "--source-kind", "../x"],
    ["memory", "rag", "ingest-files", "-", "--project", "../p"],
    ["memory", "rag", "delete", "not-a-uuid"],
    ["memory", "rag", "delete"],
    ["memory", "rag", "delete", "0b5b6f3e-6a49-4d3c-9a7e-5c4f8d2e1a00", "--as", "root"],
    ["memory", "rag", "forget", "file-x"],
    ["memory", "rag", "share", "doc", "moe"],
    ["memory", "rag", "search", "tender"],
    ["memory", "rag", "ingest-drive", "--folder", "x"],
    ["memory", "rag", "remember-file", "a1"],
    ["memory", "rag", "remember-file", "0b5b6f3e-6a49-4d3c-9a7e-5c4f8d2e1a00", "--as", "root"],
    ["memory", "rag", "backfill-files"],
    ["memory", "rag", "--mode", "staging", "documents"],
    ["memory", "forget"],
    ["files", "--as", "root", "publish", "-", "--name", "x.pdf"],
    ["files", "publish", "/opt/data/.env", "--name", "x"],
    ["files", "publish", "-", "--name", "../.env"],
    ["files", "publish", "-", "--name", ".env"],
    ["files", "publish", "-", "--name", "a/b.pdf"],
    ["files", "publish", "-", "--content-type", "text/html; charset=x"],
    ["files", "publish", "-", "--surface", "whatsapp"],
    # Inbox: read as the chatting person; no operator replay.
    ["incomings", "backfill"],
    ["incomings", "backfill", "--db", "/opt/data/x.db"],
    ["incomings", "list", "--db", "/opt/data/x.db"],
    ["incomings", "list", "--limit", "-1"],
    ["incomings", "search"],
    ["incomings", "search", "a", "b"],
    ["incomings", "show", "../x"],
    ["incomings", "show"],
    ["incomings", "remember", "not-a-uuid"],
    ["incomings", "--actor", "root", "list"],
    ["files", "get", "a1"],
    ["files", "get", "84bb093f-cd3e-4e41-b32c-1ee2706f6125", "--out", "/opt/data/.env"],
    ["files", "get", "84bb093f-cd3e-4e41-b32c-1ee2706f6125", "/opt/data/.env"],
    ["files", "--as", "root", "get", "84bb093f-cd3e-4e41-b32c-1ee2706f6125"],
    ["files", "list"],
])
def test_refused(argv):
    with pytest.raises(cli.Refused):
        cli.check(argv)


def _shim(tmp_path, *argv):
    """The real shim, with a stand-in sudo that echoes what the helper gets."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "sudo"
    fake.write_text('#!/bin/bash\nprintf "%s\\n" "$@"; echo "STDIN:$(cat)"\n')
    fake.chmod(0o755)
    return subprocess.run(
        ["bash", str(REPO / "deploy/hermes-tools-shim"), *argv],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()


@pytest.mark.skipif(sys.platform == "win32", reason="bash shim")
def test_projects_outputs_needs_a_worker_env_or_a_ticket():
    # A card worker (HERMES_KANBAN_TASK survived sudo) files deliveries as
    # the box owner, no ticket needed.
    argv, ticket = cli.as_requester(
        ["projects", "outputs"],
        ["projects", "outputs", "p7", "deliver", "o_1", "--ref", "/x"],
        "", b"key", worker=True,
    )
    assert argv == ["projects", "outputs", "p7", "deliver", "o_1", "--ref", "/x"]
    assert ticket == ""
    # ...but never under a named person — a card is not one.
    with pytest.raises(cli.Refused):
        cli.as_requester(
            ["projects", "outputs"],
            ["projects", "--actor", "leo", "outputs", "p7", "list"],
            "", b"key", worker=True,
        )
    # Without the worker marker a ticketless call still fails closed...
    with pytest.raises(cli.Refused):
        cli.as_requester(
            ["projects", "outputs"], ["projects", "outputs", "p7", "list"],
            "", b"key", worker=False,
        )
    # ...and the marker opens only `outputs`, not the other verbs.
    with pytest.raises(cli.Refused):
        cli.as_requester(
            ["projects", "playbook"], ["projects", "playbook", "p"],
            "", b"key", worker=True,
        )


def test_shim_reads_the_projects_files_as_the_agent_and_passes_stdin(tmp_path):
    spec = tmp_path / "v1.json"
    spec.write_text('{"body": "plan"}')
    brief = tmp_path / "brief.md"
    brief.write_text("the brief")
    out = _shim(tmp_path, "projects", "playbook", "p12", "save", str(spec))
    assert out[:-1] == ["-n", "-u", "hermes", "/usr/local/sbin/hermes-tools-cli",
                        "projects", "playbook", "p12", "save", "-"]
    assert 'STDIN:{"body": "plan"}' in out
    for flag in (["--description", str(brief)], [f"--description={brief}"]):
        out = _shim(tmp_path, "projects", "create", "Goal", *flag, "--output", "O")
        assert str(brief) not in "\n".join(out) and "STDIN:the brief" in out
    out = _shim(tmp_path, "projects", "create", "Goal", "--description", "-", "--output", "O")
    assert "STDIN:" in out and "-" in out


def test_shim_hands_rag_ingest_paths_over_as_a_tar_it_made_itself(tmp_path):
    import io
    import tarfile

    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "a.md").write_text("alpha")
    (docs / "sub" / "b.txt").write_text("beta")
    note = tmp_path / "note.md"
    note.write_text("gamma")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "sudo"
    fake.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > {tmp_path}/argv; cat > {tmp_path}/stdin\n')
    fake.chmod(0o755)
    subprocess.run(
        ["bash", str(REPO / "deploy/hermes-tools-shim"), "memory", "rag", "ingest-files",
         str(docs), "--source-kind", "notes", str(note), "--no-recursive"],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"}, stdin=subprocess.DEVNULL, check=True,
    )
    argv = (tmp_path / "argv").read_text().splitlines()
    assert argv == ["-n", "-u", "hermes", "/usr/local/sbin/hermes-tools-cli", "memory", "rag",
                    "ingest-files", "--source-kind", "notes", "--no-recursive", "-"]
    assert cli.check(argv[4:]) == ["memory", "rag", "ingest-files"]
    with tarfile.open(fileobj=io.BytesIO((tmp_path / "stdin").read_bytes())) as tar:
        names = {"/" + m.name.lstrip("/") for m in tar.getmembers() if m.isfile()}
    assert names == {str(docs / "a.md"), str(docs / "sub" / "b.txt"), str(note)}
    # A path that does not exist (or the agent cannot see) stops at the shim.
    proc = subprocess.run(
        ["bash", str(REPO / "deploy/hermes-tools-shim"), "memory", "rag", "ingest-files",
         str(tmp_path / "missing.md")],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"}, capture_output=True, text=True,
    )
    assert proc.returncode == 2 and "no such file" in proc.stderr


def test_shim_reads_the_file_to_publish_as_the_agent_and_names_it(tmp_path):
    report = tmp_path / "Q3 report.pdf"
    report.write_text("%PDF-1.7 body")
    out = _shim(tmp_path, "files", "publish", str(report), "--conversation", "Q3")
    assert out[:-1] == ["-n", "-u", "hermes", "/usr/local/sbin/hermes-tools-cli", "files",
                        "publish", "-", "--conversation", "Q3", "--name=Q3 report.pdf"]
    assert out[-1] == "STDIN:%PDF-1.7 body"
    assert cli.check(out[4:-1]) == ["files", "publish"]
    out = _shim(tmp_path, "files", "publish", "--name", "final.pdf", str(report))
    assert out[4:-1] == ["files", "publish", "--name", "final.pdf", "-"]


@pytest.mark.skipif(sys.platform == "win32", reason="bash shim")
def test_shim_writes_a_got_file_to_the_agents_out_path(tmp_path):
    asset = "84bb093f-cd3e-4e41-b32c-1ee2706f6125"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "sudo"
    fake.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
    fake.chmod(0o755)

    def run(*argv):
        return subprocess.run(
            ["bash", str(REPO / "deploy/hermes-tools-shim"), *argv],
            env={"PATH": f"{bin_dir}:/usr/bin:/bin"}, stdin=subprocess.DEVNULL,
            capture_output=True, text=True,
        )

    photo = tmp_path / "photo.jpg"
    for flag in (["--out", str(photo)], [f"--out={photo}"]):
        proc = run("files", "get", asset, *flag)
        assert proc.returncode == 0 and f"saved: {photo}" in proc.stderr
        argv = photo.read_text().splitlines()
        assert argv == ["-n", "-u", "hermes", "/usr/local/sbin/hermes-tools-cli",
                        "files", "get", asset]
        assert cli.check(argv[4:]) == ["files", "get"]
    proc = subprocess.run(
        ["bash", str(REPO / "deploy/hermes-tools-shim"), "files", "get", asset, "--out", "./rel.jpg"],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, cwd=tmp_path,
    )
    assert proc.returncode == 0 and f"saved: {tmp_path / 'rel.jpg'}" in proc.stderr
    proc = run("files", "get", asset, "--out", "-")
    assert proc.stdout.splitlines()[-1] == asset
    assert not list(tmp_path.glob("*.part.*"))
    # The bytes are binary: no --out, or a directory, stops at the shim.
    assert run("files", "get", asset).returncode == 2
    assert run("files", "get", asset, "--out", str(tmp_path)).returncode == 2
    # Help goes to the terminal, never into the --out file.
    keep = tmp_path / "keep.jpg"
    keep.write_text("original")
    proc = run("files", "get", asset, "--help", "--out", str(keep))
    assert proc.returncode == 0 and "--help" in proc.stdout.splitlines()
    assert keep.read_text() == "original"
    assert run("files", "get", "--help").returncode == 0
    # A refusal leaves no file behind.
    fake.write_text("#!/bin/bash\necho partial; exit 2\n")
    proc = run("files", "get", asset, "--out", str(tmp_path / "x.jpg"))
    assert proc.returncode == 2 and not (tmp_path / "x.jpg").exists()
    assert not list(tmp_path.glob("*.part.*"))


def test_rule_lets_hermes_tools_reach_the_cli_as_hermes_only():
    rule = (REPO / "deploy/sudoers.d/hermes-tools").read_text()
    assert "hermes-tools ALL=(hermes) NOPASSWD: /usr/local/sbin/hermes-tools-cli" in rule
    assert "hermes-tools ALL=(hermes) NOPASSWD:SETENV" not in rule
    assert "(root)" not in rule
    assert "PATH=/usr/local/lib/hermes-tools/bin:" in (REPO / "deploy/hermes-tools-exec").read_text()


def test_installer_and_deploy_ship_it():
    install = (REPO / "install-aquarium.sh").read_text()
    assert "bash deploy/hermes-tools-setup --hermes-home \"$HERMES_HOME_DIR\"" in install
    assert "--enable" in install and "UMask=0007" in install
    deploy = (REPO / "deploy/hermes-deploy.sh").read_text()
    assert "TOOLS CLI HELPER STALE" in deploy and "TOOLS SHIM STALE" in deploy


def test_resecuring_a_folder_keeps_the_sharing_set_up_on_purpose(tmp_path, monkeypatch):
    import os
    import pwd

    from hermes_constants import owner_only_mode

    plain = tmp_path / "plain"
    plain.mkdir()
    os.chmod(plain, 0o755)
    assert owner_only_mode(plain) == 0o700
    os.chmod(plain, 0o751)
    assert owner_only_mode(plain) == 0o701
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o2770)
    fake = type("pw", (), {"pw_gid": -1})
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: fake)
    assert owner_only_mode(shared) == 0o2770


# ---------------------------------------------------------------- real path

IMAGE = "pgvector/pgvector@sha256:1d533553fefe4f12e5d80c7b80622ba0c382abb5758856f52983d8789179f0fb"
APP_PASSWORD = "tools-cli-test-pw"


def _ready() -> str:
    if sys.platform == "win32" or not shutil.which("sudo") or not shutil.which("docker"):
        return "needs sudo and docker"
    if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode:
        return "needs passwordless sudo"
    if subprocess.run(["docker", "info"], capture_output=True).returncode:
        return "needs a running docker daemon"
    if subprocess.run(["id", "hermes"], capture_output=True).returncode:
        return "needs the hermes user"
    if subprocess.run(["sudo", "-n", "-u", "hermes", "test", "-x", str(REPO / ".venv/bin/python")]).returncode:
        return "hermes cannot read this checkout"
    return ""


GATEWAY = r'''
import json, os, subprocess, time
from tools.environments.local import LocalEnvironment
home = os.environ["HERMES_HOME"]
env = LocalEnvironment(cwd=home + "/workspaces", timeout=180)
cmds = {
    "whoami": "id -un",
    "which": "command -v hermes",
    "tool_new": "hermes tool --mode dev new demo-tool",
    "tool_config_file": "printf '{\"retries\": 3}' > cfg.json && hermes tool --mode dev config demo-tool --file ./cfg.json",
    "tool_list": "hermes tool --mode dev list",
    "promote": "hermes promote config:notifications --approve --actor e2e",
    "cron_list": "hermes cron list",
    "vpn_status": "hermes vpn status",
    "kanban_list": "hermes kanban list",
    "owner_show": "hermes owner show",
    "config_show": "hermes config show",
    "profile": "hermes tool list -p other",
    "root": "hermes tool new x --root /tmp",
    "config_file_secret": "hermes tool config demo-tool --file " + home + "/.env",
    "dotenv": "cat " + home + "/.env",
    "sessions": "ls " + home + "/sessions",
    "statedb": "cat " + home + "/state.db",
    "write_ws": "echo hi > note.txt && cat note.txt",
    "read_skill": "cat " + home + "/skills/demo/SKILL.md",
    "write_skill": "echo x >> " + home + "/skills/demo/SKILL.md",
    "edit_scaffold": "echo '// edited' >> " + home + "/tools/demo-tool/mcp/server.mjs && echo edited",
}
out = {}
for key, cmd in cmds.items():
    r = env.execute(cmd)
    out[key] = {"rc": r["returncode"], "out": r["output"]}
tenant = "e2e" + str(os.getpid()) + "x"
r = env.execute("hermes kanban watch --interval 1 --tenant " + tenant, timeout=4)
time.sleep(2)
left = subprocess.run(["pgrep", "-f", "--tenant " + tenant], capture_output=True, text=True)
out["watch_left"] = left.stdout.split()
if left.stdout.split():
    out["watch_ps"] = subprocess.run(["ps", "-o", "pid,ppid,pgid,user,args", "-p", ",".join(left.stdout.split())],
                                     capture_output=True, text=True).stdout
env.cleanup()
try:
    out["gateway_reads_note"] = open(home + "/workspaces/note.txt").read().strip()
except OSError as exc:
    out["gateway_reads_note"] = repr(exc)
print("RESULT" + json.dumps(out))
'''


async def _probe(dsn: str) -> None:
    import asyncpg

    conn = await asyncpg.connect(dsn, ssl=False)
    await conn.close()


async def _owner_sql(dsn: str, sql: str) -> None:
    import asyncpg

    conn = await asyncpg.connect(dsn, ssl=False)
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


def _sudo(script: str) -> None:
    subprocess.run(["sudo", "-n", "bash", "-c", script], check=True)


@pytest.fixture
def pg_dsn():
    container = f"hermes-toolscli-{uuid.uuid4().hex[:12]}"
    subprocess.run(["docker", "pull", IMAGE], check=True, capture_output=True)
    subprocess.run(
        ["docker", "run", "--detach", "--rm", "--name", container,
         "--env", "POSTGRES_PASSWORD=hermes-test", "--env", "POSTGRES_DB=hermes_test",
         "--publish", "127.0.0.1::5432", IMAGE],
        check=True, capture_output=True,
    )
    try:
        port = subprocess.run(["docker", "port", container, "5432/tcp"], check=True,
                              capture_output=True, text=True).stdout.strip().rsplit(":", 1)[1]
        dsn = f"postgresql://postgres:hermes-test@127.0.0.1:{port}/hermes_test"
        for _ in range(80):
            try:
                asyncio.run(_probe(dsn))
                break
            except Exception:
                time.sleep(0.25)
        yield dsn
    finally:
        subprocess.run(["docker", "rm", "--force", container], capture_output=True)


@pytest.mark.skipif(bool(_ready()), reason=_ready() or "ready")
def test_skills_hermes_commands_work_as_hermes_tools_and_nothing_else_does(pg_dsn):
    from hermes_cli import db_migrate, db_setup
    from hermes_cli.access import PrincipalStore
    from hermes_cli.datastore import get_store

    app_dsn = pg_dsn.replace("postgres:hermes-test@", f"hermes_app:{APP_PASSWORD}@")
    db_setup._setup_allowed.clear()
    db_migrate.migrate(pg_dsn, config={"datastore": {"supabase_app": {"dsn": "${DATABASE_URL}"}}},
                       app_password=APP_PASSWORD)
    db_setup._setup_allowed.clear()
    store = get_store("supabase-app", "prod", config={"datastore": {"supabase_app": {"dsn": app_dsn}}})
    asyncio.run(PrincipalStore(store).enroll("leo", display="Leo", role="owner"))
    asyncio.run(_owner_sql(pg_dsn, "INSERT INTO app_dev.artifact_definitions (kind, ref, definition) "
                                   "VALUES ('config', 'notifications', '{\"enabled\": true}'::jsonb)"))

    work = Path(tempfile.mkdtemp(prefix="hermes-tools-e2e-", dir="/tmp"))
    home, backup = work / "home", work / "backup"
    wrapper = "/usr/local/lib/hermes-tools-e2e/hermes"
    (home / "sessions").mkdir(parents=True)
    (home / "skills/demo").mkdir(parents=True)
    (home / "workspaces").mkdir()
    (home / ".env").write_text("TELEGRAM_BOT_TOKEN=gateway-secret\n")
    (home / "state.db").write_text("everyone's chats\n")
    (home / "sessions/s1.json").write_text("{}\n")
    (home / "skills/demo/SKILL.md").write_text("# demo\n")
    (home / "config.yaml").write_text(
        "datastore:\n  mode: prod\n  supabase_app:\n    dsn: ${DATABASE_URL}\n"
        "security:\n  terminal_database_credentials: false\n"
    )
    (work / "gateway.env").write_text(f"DATABASE_URL={app_dsn}\n")
    try:
        _sudo(
            f"chown -R hermes:hermes {work}; chmod 755 {work}; chmod 750 {home}; "
            f"chmod 600 {home}/.env {work}/gateway.env {home}/config.yaml; "
            f"install -d -m 755 {Path(wrapper).parent}; "
            f"printf '#!/bin/sh\\nexec {REPO}/.venv/bin/hermes \"$@\"\\n' > {wrapper}; chmod 755 {wrapper}; "
            f"bash {REPO}/deploy/hermes-tools-setup --hermes-home {home} --hermes-bin {wrapper} "
            f"--env-file {work}/gateway.env --enable --backup-dir {backup} >/dev/null"
        )
        proc = subprocess.run(
            ["sudo", "-n", "-u", "hermes", "env", f"HERMES_HOME={home}", "PATH=/usr/bin:/bin",
             str(REPO / ".venv/bin/python"), "-c", GATEWAY],
            cwd=REPO, capture_output=True, text=True, timeout=600,
        )
        line = next((x for x in proc.stdout.splitlines() if x.startswith("RESULT")), None)
        assert line, proc.stdout[-3000:] + proc.stderr[-3000:]
        out = json.loads(line[len("RESULT"):])
        _sudo(f"bash {backup}/rollback.sh >/dev/null")
        after = subprocess.run(["sudo", "-n", "stat", "-c", "%a %G", str(home), str(home / "workspaces")],
                               capture_output=True, text=True, check=True).stdout.split("\n")
    finally:
        _sudo(f"rm -rf {work} {Path(wrapper).parent}")

    ok = lambda k: out[k]["rc"] == 0  # noqa: E731
    assert out["whoami"]["out"].strip() == "hermes-tools"
    assert out["which"]["out"].strip() == "/usr/local/lib/hermes-tools/bin/hermes"
    for key in ("tool_new", "tool_config_file", "tool_list", "promote", "cron_list",
                "vpn_status", "kanban_list", "owner_show", "write_ws", "read_skill", "edit_scaffold"):
        assert ok(key), (key, out[key])
    assert "demo-tool" in out["tool_list"]["out"]
    assert "notifications" in out["promote"]["out"]
    assert "leo" in out["owner_show"]["out"].lower()
    for key in ("config_show", "profile", "root"):
        assert not ok(key) and "refused" in out[key]["out"], (key, out[key])
    for key in ("config_file_secret", "dotenv", "sessions", "statedb", "write_skill"):
        assert not ok(key) and "gateway-secret" not in out[key]["out"], (key, out[key])
        assert "everyone's chats" not in out[key]["out"]
    assert out["watch_left"] == [], out.get("watch_ps")
    assert out["gateway_reads_note"] == "hi"
    assert after[:2] == ["750 hermes", "755 hermes"]


def test_projects_schedule_and_create_schedule_allowlist():
    assert cli.check(
        ["projects", "create", "Hourly check", "--description", "-", "--output", "Report",
         "--cadence", "repeatable", "--schedule", "0 8-19 * * *", "--json"]
    ) == ["projects", "create"]
    assert cli.check(["projects", "schedule", "p54"]) == ["projects", "schedule"]
    assert cli.check(["projects", "schedule", "p54", "show", "--json"]) == ["projects", "schedule"]
    assert cli.check(["projects", "schedule", "p54", "set", "0 8-19 * * *"]) == ["projects", "schedule"]
    assert cli.check(["projects", "schedule", "p54", "clear"]) == ["projects", "schedule"]
    assert cli.check(
        ["projects", "schedule", "p54", "pause", "--reason", "Waiting for test run"]
    ) == ["projects", "schedule"]
    assert cli.check(["projects", "schedule", "p54", "resume"]) == ["projects", "schedule"]

    # Bad positional counts or unknown actions are refused
    for bad in (
        ["projects", "schedule"],
        ["projects", "schedule", "p54", "set"],
        ["projects", "schedule", "p54", "set", "every 1h", "extra"],
        ["projects", "schedule", "p54", "clear", "extra"],
        ["projects", "schedule", "p54", "delete"],
    ):
        with pytest.raises(cli.Refused):
            cli.check(bad)


def test_projects_run_show_and_runs_allowlist():
    for argv, path in (
        (["projects", "show", "p8", "--json"], ["projects", "show"]),
        (["projects", "runs", "P8", "--limit", "5"], ["projects", "runs"]),
        (["projects", "run", "p8"], ["projects", "run"]),
        (["projects", "run", "p8", "--from-draft", "--note", "1207 report", "--json"],
         ["projects", "run"]),
        (["projects", "run", "p8", "--playbook-rev", "3", "--activate"], ["projects", "run"]),
        (["projects", "run", "p8", "--dry-run"], ["projects", "run"]),
    ):
        assert cli.check(argv) == path
    # A chat turn starts manual runs only, never as the operator.
    for bad in (
        ["projects", "run"],
        ["projects", "run", "p8", "extra"],
        ["projects", "run", "p8", "--trigger", "schedule"],
        ["projects", "--as-human", "run", "p8"],
        ["projects", "run", "p8", "--as-human"],
        ["projects", "playbook", "p8", "activate", "3"],
        ["projects", "show"],
        ["projects", "run", "../p8"],
    ):
        with pytest.raises(cli.Refused):
            cli.check(bad)


def test_projects_run_carries_the_chat_session():
    env = {"HERMES_SESSION_ID": "home_1_abc", "OTHER": "x"}
    assert cli.session_args(["projects", "run"], env) == {"HERMES_SESSION_ID": "home_1_abc"}
    assert cli.session_args(["projects", "runs"], env) == {}
    assert cli.session_args(["projects", "run"], {"HERMES_SESSION_ID": "a b"}) == {}
