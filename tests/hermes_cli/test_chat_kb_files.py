"""Knowledge-base writes and file publishing from chat, as the requester.

From the agent's terminal (``deploy/hermes-tools-cli`` sets ``HERMES_TOOLS_CLI``
and passes the chat's principal ticket) ``hermes memory rag`` and ``hermes
files`` act only as the ticket's person: no ticket, a forged one, or an
``--as`` naming someone else is refused before any store is touched. Paths the
agent names arrive as a tar the shim made as hermes-tools; nothing is extracted.
"""

from __future__ import annotations

import argparse
import io
import subprocess
import sys
import tarfile
import time
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from hermes_cli import files_cmd, rag_cmd
from hermes_cli import principal_ticket as pt
from hermes_cli.access import Principal, project_visibility
from hermes_cli.rag_files import MAX_BYTES, read_tar
from plugins.memory.supabase_pgvector.rag import IngestResult, may_delete_document

REPO = Path(__file__).resolve().parents[2]
MIA = Principal(user_id="mia", display="Mia", role="member")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.delenv(pt.ENV_VAR, raising=False)
    monkeypatch.delenv("HERMES_TOOLS_CLI", raising=False)
    pt._CURRENT.set(None)
    return tmp_path


def _ticket(user_id: str, seconds: int = 60) -> str:
    pt.mint("bootstrap")  # creates the key
    return pt.sign(user_id, pt._read_key(pt.key_file()), int(time.time() * 1000) + seconds * 1000)


def _tar(entries: dict[str, bytes | None]) -> io.BytesIO:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    buf.seek(0)
    return buf


# --- who the call acts as ------------------------------------------------------


class _Principals:
    async def get(self, user_id):
        return Principal(user_id=user_id, display=user_id, role="member")


class _Rag:
    def __init__(self):
        self.calls = []

    async def initialize(self):
        pass

    async def ingest(self, principal, **kwargs):
        self.calls.append((principal.user_id, kwargs["source_ref"], kwargs["text"]))
        return IngestResult("doc-1", 1, False)

    async def delete_document(self, principal, document_id):
        self.calls.append((principal.user_id, document_id))
        return 2


def _rag_args(**kw):
    base = dict(acting_as="mia", mode=None, paths=["-"], no_recursive=False,
                source_kind="local", verbose=False, project=None, personal=True)
    return argparse.Namespace(**{**base, **kw})


@pytest.mark.parametrize("ticket", [None, "", "garbage", "forged", "expired", "someone-else"])
def test_agent_rag_calls_without_the_requesters_ticket_are_refused(monkeypatch, ticket):
    monkeypatch.setenv("HERMES_TOOLS_CLI", "memory rag delete")
    value = {"forged": pt.sign("mia", b"guessed" * 8, int(time.time() * 1000) + 60_000),
             "expired": _ticket("mia", -60), "someone-else": _ticket("root")}.get(ticket, ticket)
    if value is not None:
        monkeypatch.setenv(pt.ENV_VAR, value)
    rag = _Rag()
    monkeypatch.setattr(rag_cmd, "_stores", lambda args: (rag, _Principals()))
    with pytest.raises(SystemExit) as exc:
        rag_cmd.cmd_rag_delete(_rag_args(document_id="0b5b6f3e-6a49-4d3c-9a7e-5c4f8d2e1a00"))
    assert "refused" in str(exc.value.code)
    assert rag.calls == []


def test_agent_rag_ingest_reads_the_tar_and_acts_as_the_requester(monkeypatch):
    monkeypatch.setenv("HERMES_TOOLS_CLI", "memory rag ingest-files")
    monkeypatch.setenv(pt.ENV_VAR, _ticket("mia"))
    rag = _Rag()
    monkeypatch.setattr(rag_cmd, "_stores", lambda args: (rag, _Principals()))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=_tar({"/w/a.md": b"alpha"})))
    rag_cmd.cmd_rag_ingest_files(_rag_args())
    assert rag.calls == [("mia", "/w/a.md", "alpha")]


def test_a_person_at_the_box_still_chooses_as(monkeypatch):
    rag = _Rag()
    monkeypatch.setattr(rag_cmd, "_stores", lambda args: (rag, _Principals()))
    rag_cmd.cmd_rag_delete(_rag_args(acting_as="leo", document_id="d1"))
    assert rag.calls == [("leo", "d1")]


def test_files_publish_refuses_an_agent_call_that_is_not_the_requester(monkeypatch):
    monkeypatch.setenv("HERMES_TOOLS_CLI", "files publish")
    with pytest.raises(SystemExit, match="no valid principal ticket"):
        files_cmd.acting_user("mia")
    monkeypatch.setenv(pt.ENV_VAR, _ticket("mia"))
    with pytest.raises(SystemExit, match="does not match"):
        files_cmd.acting_user("root")
    assert files_cmd.acting_user("mia") == ("mia", True)


def test_files_publish_from_stdin_needs_a_name(monkeypatch):
    args = argparse.Namespace(acting_as="mia", mode=None, path="-", name=None,
                              content_type=None, conversation=None)
    with pytest.raises(SystemExit, match="needs --name"):
        files_cmd.cmd_files_publish(args)


class _Assets:
    def __init__(self, asset):
        self.asset = asset
        self.asked = []

    async def get(self, principal, asset_id):
        self.asked.append((principal.user_id, asset_id))
        return self.asset if principal.user_id == self.asset.owner_user_id else None


class _Bucket:
    def __init__(self, objects, bucket="agent-home-media"):
        self.objects = objects
        self.bucket = bucket
        self.read = []

    async def download(self, path):
        self.read.append((self.bucket, path))
        return self.objects[path]


def _asset(data=b"\xff\xd8jpeg", **kw):
    base = dict(id="84bb093f-cd3e-4e41-b32c-1ee2706f6125", owner_user_id="mia",
                filename="img.jpg", content_type="image/jpeg", byte_size=len(data),
                sha256=files_cmd.sha256(data), storage_bucket="agent-home-media",
                storage_path="mia/files/b4/img.jpg")
    return SimpleNamespace(**{**base, **kw})


def _fetch(principal, asset, storage):
    import asyncio

    return asyncio.run(files_cmd.fetch(principal, asset.id, registry=_Assets(asset), storage=storage))


def test_files_get_returns_a_visible_files_verified_bytes():
    asset = _asset()
    got, data = _fetch(MIA, asset, _Bucket({asset.storage_path: b"\xff\xd8jpeg"}))
    assert got is asset and data == b"\xff\xd8jpeg"


def test_files_get_treats_someone_elses_file_as_absent():
    leo = Principal(user_id="leo", display="Leo", role="member")
    storage = _Bucket({})
    with pytest.raises(LookupError, match="visible to leo"):
        _fetch(leo, _asset(), storage)
    assert storage.read == []


def test_files_get_refuses_bytes_that_differ_from_the_registry():
    asset = _asset()
    with pytest.raises(RuntimeError, match="sha256"):
        _fetch(MIA, asset, _Bucket({asset.storage_path: b"tampered"}))


def test_files_get_reads_the_bucket_the_file_was_stored_in():
    from hermes_cli.filestore import SupabaseStorage

    asset = _asset(storage_bucket="older-bucket")
    seen = []

    class _Storage(SupabaseStorage):
        async def download(self, path):
            seen.append((self.bucket, path))
            return b"\xff\xd8jpeg"

    _fetch(MIA, asset, _Storage(url="http://x", service_key="k"))
    assert seen == [("older-bucket", asset.storage_path)]


def test_files_get_writes_to_out_and_reports_on_stderr(monkeypatch, tmp_path, capsys):
    asset = _asset()

    async def context(user, mode, *, agent):
        return MIA, _Assets(asset), _Bucket({asset.storage_path: b"\xff\xd8jpeg"})

    monkeypatch.setattr(files_cmd, "_context", context)
    out = tmp_path / "photo.jpg"
    files_cmd.cmd_files_get(argparse.Namespace(acting_as="mia", mode=None,
                                               asset_id=asset.id, out=str(out)))
    assert out.read_bytes() == b"\xff\xd8jpeg"
    err = capsys.readouterr().err
    assert '"content_type": "image/jpeg"' in err and '"verified": true' in err


def test_files_get_from_the_agent_needs_the_requesters_ticket(monkeypatch):
    monkeypatch.setenv("HERMES_TOOLS_CLI", "files get")
    args = argparse.Namespace(acting_as="mia", mode=None,
                              asset_id="84bb093f-cd3e-4e41-b32c-1ee2706f6125", out="-")
    with pytest.raises(SystemExit, match="no valid principal ticket"):
        files_cmd.cmd_files_get(args)
    monkeypatch.setenv(pt.ENV_VAR, _ticket("leo"))
    with pytest.raises(SystemExit, match="does not match"):
        files_cmd.cmd_files_get(args)


@pytest.mark.parametrize("name", ["", ".", "..", "a/b.pdf", "..\\x", "a\nb", "x" * 201])
def test_files_publish_registers_only_one_path_segment(name):
    with pytest.raises(ValueError):
        files_cmd.filename_for(name)


# --- what a delete may take -------------------------------------------------------


@pytest.mark.parametrize("who,owner,visibility,allowed", [
    (MIA, "mia", "private", True),
    (MIA, "moe", "private", False),
    (Principal(user_id="root", display="R", role="owner"), "mia", "private", False),
    (Principal(user_id="ada", display="A", role="admin"), "mia", "shared", True),
    (Principal(user_id="root", display="R", role="owner"), "mia", "shared", True),
    (MIA, "root", "shared", False),
    (MIA, "moe", project_visibility("p1", "mia"), True),
    (MIA, "moe", project_visibility("p1", "moe"), False),
    (Principal(user_id="ada", display="A", role="admin"), "moe", project_visibility("p1"), False),
    (Principal(user_id="mia", display="M", role="member", active=False), "mia", "private", False),
])
def test_delete_is_for_documents_the_person_owns_or_administers(who, owner, visibility, allowed):
    assert may_delete_document(who, owner, visibility) is allowed


# --- the tar the shim hands over ---------------------------------------------------


def test_tar_walk_matches_a_directory_walk():
    docs = read_tar(_tar({
        "/w/docs/": None, "/w/docs/a.md": b"alpha", "/w/docs/photo.jpg": b"\xff\xd8",
        "/w/docs/deep/b.txt": b"beta", "/w/docs/deep/": None, "/w/c.pdf": b"%PDF",
        "/w/empty.md": b"  ",
    }))
    assert docs == {
        PurePosixPath("/w/c.pdf"): ("", ".pdf is not text — convert it first (e.g. to .md/.txt)"),
        PurePosixPath("/w/docs/a.md"): ("alpha", ""),
        PurePosixPath("/w/docs/deep/b.txt"): ("beta", ""),
        PurePosixPath("/w/empty.md"): ("", "empty"),
    }
    flat = read_tar(_tar({"/w/docs/": None, "/w/docs/a.md": b"a", "/w/docs/deep/b.md": b"b"}),
                    recursive=False)
    assert list(flat) == [PurePosixPath("/w/docs/a.md")]


def test_tar_refuses_traversal_and_reports_oversize():
    with pytest.raises(ValueError):
        read_tar(_tar({"../../etc/passwd.md": b"x"}))
    big = read_tar(_tar({"/w/big.md": b"x" * (MAX_BYTES + 1)}))
    assert big[PurePosixPath("/w/big.md")][1].endswith("byte limit")


@pytest.mark.skipif(sys.platform == "win32", reason="bash shim")
def test_shim_tar_reaches_the_cli_as_the_same_documents(tmp_path):
    """Real path: the shim's tar of what the agent named is what the CLI ingests."""
    (tmp_path / "kb/sub").mkdir(parents=True)
    (tmp_path / "kb/a.md").write_text("alpha")
    (tmp_path / "kb/sub/b.rst").write_text("beta")
    (tmp_path / "kb/sub/c.bin").write_bytes(b"\x00\x01")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text(f"#!/bin/bash\ncat > {tmp_path}/stdin\n")
    (bin_dir / "sudo").chmod(0o755)
    subprocess.run(
        ["bash", str(REPO / "deploy/hermes-tools-shim"), "memory", "rag", "ingest-files",
         str(tmp_path / "kb")],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"}, stdin=subprocess.DEVNULL, check=True,
    )
    docs = read_tar(io.BytesIO((tmp_path / "stdin").read_bytes()))
    root = (tmp_path / "kb").resolve()
    assert docs == {PurePosixPath(root / "a.md"): ("alpha", ""),
                    PurePosixPath(root / "sub/b.rst"): ("beta", "")}
