"""Imports from a browser folder's local copy (hermes_cli/folder_copy_api.py)."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any, Dict, List

import pytest

from hermes_cli import folder_copy_api, vpn, vpn_folders
from hermes_cli.access import Principal


class FakeStorage:
    bucket = "agent-home-media"

    def __init__(self):
        self.objects: Dict[str, bytes] = {}

    async def upload_stream(self, path, chunks, *, size, content_type):
        data = b"".join([c async for c in chunks])
        assert len(data) == size
        self.objects[path] = data
        return path


class FakeRegistry:
    def __init__(self):
        self.rows: List[Dict[str, Any]] = []

    async def initialize(self):
        return None

    async def register(self, principal, **fields):
        self.rows.append({"owner": principal.user_id, **fields})

        class Asset:
            id = "asset-1"
            filename = fields["filename"]

        return Asset()


@pytest.fixture
def copy_tree(tmp_path, monkeypatch):
    async def principal(user_id):
        return Principal(user_id=user_id, display=user_id, role="owner")

    monkeypatch.setattr(vpn_folders, "_principal_for", principal)
    key = hashlib.sha256(b"leo_owner").hexdigest()[:32]
    files = tmp_path / key / "fabc1" / "files"
    (files / "quotes").mkdir(parents=True)
    (files / "quotes" / "Bid.pdf").write_bytes(b"%PDF-1.7 bid")
    return tmp_path


def run(coro):
    return asyncio.run(coro)


def test_imports_the_copy_into_the_users_files(copy_tree):
    storage, registry = FakeStorage(), FakeRegistry()
    out = run(folder_copy_api.import_from_copy(
        {"user": "leo_owner", "folderId": "fabc1", "path": "quotes/Bid.pdf", "label": "Quotes",
         "approved": True},
        root=copy_tree, storage=storage, registry=registry))
    assert out["ok"] is True and out["folderId"] == "fabc1"
    assert list(storage.objects.values()) == [b"%PDF-1.7 bid"]
    assert registry.rows[0]["owner"] == "leo_owner"


def test_another_users_copy_is_not_found(copy_tree):
    with pytest.raises(vpn.VpnNotFound):
        run(folder_copy_api.import_from_copy(
            {"user": "bob", "folderId": "fabc1", "path": "quotes/Bid.pdf"}, root=copy_tree))


@pytest.mark.parametrize("fid", ["../x", "net-tenders", "", None])
def test_folder_ids_are_browser_ids_only(copy_tree, fid):
    with pytest.raises(vpn.VpnNotFound):
        folder_copy_api.copy_files_dir("leo_owner", fid, copy_tree)


def test_paths_cannot_escape_the_copy(copy_tree):
    (copy_tree / "secret.txt").write_text("no")
    with pytest.raises(vpn.VpnError):
        run(folder_copy_api.import_from_copy(
            {"user": "leo_owner", "folderId": "fabc1", "path": "../../../secret.txt"},
            root=copy_tree, storage=FakeStorage(), registry=FakeRegistry()))


def test_symlinks_in_the_copy_are_refused(copy_tree):
    target = copy_tree / "outside.txt"
    target.write_text("no")
    link = copy_tree / hashlib.sha256(b"leo_owner").hexdigest()[:32] / "fabc1" / "files" / "l.txt"
    link.symlink_to(target)
    with pytest.raises(vpn.VpnError):
        run(folder_copy_api.import_from_copy(
            {"user": "leo_owner", "folderId": "fabc1", "path": "l.txt"},
            root=copy_tree, storage=FakeStorage(), registry=FakeRegistry()))


def test_an_unapproved_import_is_refused(copy_tree):
    out = run(folder_copy_api.import_from_copy(
        {"user": "leo_owner", "folderId": "fabc1", "path": "quotes/Bid.pdf", "approved": False},
        root=copy_tree))
    assert out["needsApproval"] is True


def test_root_comes_from_config_yaml(monkeypatch, tmp_path):
    monkeypatch.setattr("hermes_cli.config.load_config_readonly",
                        lambda: {"folder_bridge": {"local_copy_root": str(tmp_path)}})
    assert folder_copy_api.copy_root() == Path(tmp_path)
