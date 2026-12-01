"""Files → Browse: one-level, symlink-refusing listings and scoped places."""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from hermes_cli import browse_api, vpn


@pytest.fixture()
def share(tmp_path):
    root = tmp_path / "share"
    (root / "Offers" / "2026").mkdir(parents=True)
    (root / "Offers" / "2026" / "deep.pdf").write_bytes(b"x" * 5)
    (root / "Offers" / "quote.pdf").write_bytes(b"abc")
    (root / "b.txt").write_text("hi")
    (root / "A-folder").mkdir()
    outside = tmp_path / "secret.env"
    outside.write_text("KEY=1")
    os.symlink(outside, root / "link.env")
    os.symlink(tmp_path, root / "up")
    return root


def test_lists_one_level_folders_first(share):
    out = browse_api.list_dir(str(share), "")
    assert [e["name"] for e in out["entries"]] == ["A-folder", "Offers", "b.txt"]
    assert out["entries"][2]["size"] == 2 and out["entries"][2]["path"] == "b.txt"
    assert out["truncated"] is False


def test_subfolder_paths_are_relative_to_the_place(share):
    out = browse_api.list_dir(str(share), "Offers")
    assert [(e["path"], e["kind"]) for e in out["entries"]] == [
        ("Offers/2026", "directory"), ("Offers/quote.pdf", "file")]


def test_symlinks_are_hidden_and_cannot_be_entered(share):
    names = [e["name"] for e in browse_api.list_dir(str(share), "")["entries"]]
    assert "link.env" not in names and "up" not in names
    with pytest.raises(vpn.VpnError):
        browse_api.list_dir(str(share), "up")


@pytest.mark.parametrize("bad", ["..", "Offers/../..", "a\x00b"])
def test_traversal_is_refused(share, bad):
    with pytest.raises(vpn.VpnError):
        browse_api.list_dir(str(share), bad)


def test_listing_is_capped(share, monkeypatch):
    monkeypatch.setattr(browse_api, "MAX_ENTRIES", 2)
    out = browse_api.list_dir(str(share), "")
    assert len(out["entries"]) == 2 and out["truncated"] is True


def test_workspace_is_the_callers_own_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    mia = SimpleNamespace(user_id="mia")
    where = asyncio.run(browse_api.resolve_place(mia, "workspace"))
    assert where.root == str(tmp_path / "workspaces" / "mia") and where.label == "Workspace"
    assert where.source == "workspace"


def test_unknown_or_other_peoples_folder_is_404(monkeypatch):
    async def none(principal):
        return []

    monkeypatch.setattr(browse_api.vpn_folders, "readable_folders", none)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(browse_api.resolve_place(SimpleNamespace(user_id="mia"), "net-jensen"))
    assert exc.value.status_code == 404


def test_places_lists_readable_folders_then_workspace(monkeypatch):
    own = SimpleNamespace(owner_user_id="mia", name="Mine")
    shared = SimpleNamespace(owner_user_id="root", name="Shared")

    async def readable(principal):
        return [own, shared]

    async def view_of(cred):
        return {"id": f"net-{cred.name.lower()}", "name": cred.name, "vpn": "office",
                "trusted_for_import": False,
                "status": {"mounted": True, "error": None}}

    monkeypatch.setattr(browse_api.vpn_folders, "readable_folders", readable)
    monkeypatch.setattr(browse_api.vpn_folders, "view_of", view_of)
    out = asyncio.run(browse_api.places(SimpleNamespace(user_id="mia")))
    assert [(p["id"], p.get("shared")) for p in out] == [
        ("net-mine", False), ("net-shared", True), ("workspace", None)]


def test_readable_folders_keeps_own_and_shared_only(monkeypatch):
    from hermes_cli import vpn_folders

    def cred(owner, visibility, kind=vpn_folders.KIND):
        return SimpleNamespace(owner_user_id=owner, visibility=visibility, kind=kind,
                               provider=vpn_folders.PROVIDER)

    mine, shared, private = cred("mia", "private"), cred("root", "shared"), cred("root", "private")
    vpn_cred = cred("mia", "private", kind="fortinet-vpn")

    class Store:
        async def list(self, principal):
            return [mine, shared, private, vpn_cred]

    monkeypatch.setattr(vpn_folders, "default_credential_store", lambda: Store())
    got = asyncio.run(vpn_folders.readable_folders(SimpleNamespace(user_id="mia")))
    assert got == [mine, shared]


# -- local copy first ---------------------------------------------------------

SYNCED = "2026-11-30T02:00:00+00:00"


@pytest.fixture()
def mirrored(tmp_path, share, monkeypatch):
    """``net-jensen``: a live share and its local copy on disk, one helper
    ``sstatus`` doc the test sets, and a record of every live mount."""
    copy_root = tmp_path / "copies"
    copy_root.mkdir()
    copy = copy_root / "net-jensen"
    (copy / "Offers").mkdir(parents=True)
    (copy / "Offers" / "quote.pdf").write_bytes(b"from-copy")
    (copy / "only-in-copy.txt").write_text("copy")
    os.symlink(tmp_path / "secret.env", copy / "link.env")
    cred = SimpleNamespace(owner_user_id="mia", name="Jensen", payload={"local_copy": True})
    # The helper's ``exists`` = a sync has finished and the copy folder is there.
    state = {"sstatus": {"state": "idle", "exists": True, "synced_at": SYNCED}}
    mounts = []

    async def readable(principal):
        return [cred]

    async def helper(command, slug, spec=None):
        assert command == "sstatus" and slug == "jensen"
        return state["sstatus"]

    async def ensure(c):
        mounts.append(c.name)
        return {"mount_path": str(share), "status": {"mounted": True, "error": None}}

    monkeypatch.setattr(browse_api.vpn_folders, "COPY_ROOT", str(copy_root))
    monkeypatch.setattr(browse_api.vpn_folders, "readable_folders", readable)
    monkeypatch.setattr(browse_api.vpn_folders, "folder_slug_for", lambda c: "jensen")
    monkeypatch.setattr(browse_api.vpn_folders, "_entry", lambda slug: {})
    monkeypatch.setattr(browse_api.vpn_folders.vpn, "_helper", helper)
    monkeypatch.setattr(browse_api.vpn_folders, "ensure", ensure)
    return SimpleNamespace(cred=cred, state=state, mounts=mounts, share=share, copy=copy)


def _resolve(source="auto"):
    return asyncio.run(
        browse_api.resolve_place(SimpleNamespace(user_id="mia"), "net-jensen", source))


def test_a_finished_copy_is_read_without_touching_the_vpn(mirrored):
    where = _resolve()
    assert (where.root, where.source) == (str(mirrored.copy), "copy")
    assert where.copy["synced_at"] == SYNCED and where.copy["available"] is True
    assert mirrored.mounts == []
    names = [e["name"] for e in browse_api.list_dir(where.root, "")["entries"]]
    assert names == ["Offers", "only-in-copy.txt"]


def test_the_copy_root_keeps_path_safety(mirrored):
    root = _resolve().root
    for bad in ("..", "Offers/../..", "link.env"):
        with pytest.raises(vpn.VpnError):
            browse_api.list_dir(root, bad)
        with pytest.raises(vpn.VpnError):
            browse_api.vpn_folders.open_inside(root, bad)


def test_a_catch_up_sync_still_reads_the_last_finished_copy(mirrored):
    mirrored.state["sstatus"] = {"state": "syncing", "exists": True, "synced_at": SYNCED,
                                 "progress": {"phase": "delta", "percent": 40}}
    where = _resolve()
    assert where.source == "copy" and where.copy["state"] == "syncing"


def test_an_unfinished_first_sync_is_not_used(mirrored):
    mirrored.state["sstatus"] = {"state": "syncing", "exists": False,
                                 "progress": {"phase": "initial", "percent": 12}}
    where = _resolve()
    assert (where.root, where.source) == (str(mirrored.share), "live")
    assert where.copy == {"available": False, "state": "syncing", "synced_at": None,
                          "progress": {"phase": "initial", "percent": 12,
                                       "files_done": None, "files_total": None}}
    assert mirrored.mounts == ["Jensen"]
    with pytest.raises(HTTPException) as exc:
        _resolve("copy")
    assert exc.value.status_code == 409 and "still being made" in exc.value.detail


def test_a_copy_folder_gone_since_the_last_status_falls_back_to_live(mirrored):
    import shutil

    shutil.rmtree(mirrored.copy)
    assert _resolve().source == "live"


def test_live_is_read_when_asked_for_or_when_copy_is_off(mirrored):
    assert _resolve("live").root == str(mirrored.share)
    mirrored.cred.payload["local_copy"] = False
    where = _resolve()
    assert (where.source, where.copy) == ("live", None)
    assert mirrored.mounts == ["Jensen", "Jensen"]


def test_an_unknown_source_is_refused(mirrored):
    with pytest.raises(HTTPException) as exc:
        _resolve("nas")
    assert exc.value.status_code == 400


def _app(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    async def principal(request):
        return SimpleNamespace(user_id="mia")

    monkeypatch.setattr(browse_api, "_principal", principal)
    app = FastAPI()
    app.include_router(browse_api.router)
    return TestClient(app)


def test_list_and_file_say_which_side_they_read(mirrored, monkeypatch):
    client = _app(monkeypatch)
    body = client.get("/api/browse/list", params={"place": "net-jensen"}).json()
    assert body["source"] == "copy" and body["copy"]["synced_at"] == SYNCED
    res = client.get("/api/browse/file", params={"place": "net-jensen", "path": "Offers/quote.pdf"})
    assert res.content == b"from-copy" and res.headers["x-browse-source"] == "copy"
    res = client.get("/api/browse/file", params={
        "place": "net-jensen", "path": "Offers/quote.pdf", "source": "live"})
    assert res.content == b"abc" and res.headers["x-browse-source"] == "live"
    live = client.get("/api/browse/list", params={"place": "net-jensen", "source": "live"}).json()
    assert live["source"] == "live" and "only-in-copy.txt" not in [e["name"] for e in live["entries"]]


def test_save_from_the_copy_imports_the_copy_bytes(mirrored, monkeypatch):
    stored = {}

    class Storage:
        bucket = "files"

        async def upload_stream(self, key, chunks, size, content_type):
            stored["bytes"] = b"".join([c async for c in chunks])

    class Registry:
        async def initialize(self):
            pass

        async def register(self, principal, **kw):
            stored["meta"] = kw
            return SimpleNamespace(id="asset-1", filename=kw.get("filename"))

    real = browse_api.vpn_folders.store_file

    async def store_file(principal, root, path, *, label):
        stored["root"] = root
        return await real(principal, root, path, label=label, storage=Storage(), registry=Registry())

    monkeypatch.setattr(browse_api.vpn_folders, "store_file", store_file)
    client = _app(monkeypatch)
    res = client.post("/api/browse/save", json={"place": "net-jensen", "path": "Offers/quote.pdf"})
    body = res.json()
    assert res.status_code == 200 and body["ok"] is True, body
    assert stored["root"] == str(mirrored.copy) and stored["bytes"] == b"from-copy"
    assert body["copyAsOf"] == SYNCED
