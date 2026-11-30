"""Local copy of browser folders: the store, and the real sync + fallback
path over the folder WebSocket against temp dirs."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import time
from pathlib import Path

import pytest
import pytest_asyncio
import websockets

from app_mcp import localcopy as lc
from app_mcp import netfolders as nf
from app_mcp import server
from app_mcp.hub import Hub

USER = "leo_owner"
FID = "fabc1"


def chunk(header: dict, data: bytes) -> bytes:
    return lc.encode_chunk(header, data)


# -- the store -----------------------------------------------------------------


def test_copy_root_prefers_the_systemd_state_directory(tmp_path):
    assert lc.copy_root({"STATE_DIRECTORY": "/var/lib/app-mcp"}) == Path("/var/lib/app-mcp/folder-copies")
    assert lc.copy_root({"HERMES_HOME": "/opt/data"}) == Path("/opt/data/app-mcp/folder-copies")
    assert lc.copy_root({}) is None


def test_no_root_means_a_clear_error_not_a_crash():
    store = lc.CopyStore(None)
    reply = store.handle(USER, {"op": "enable", "folderId": FID, "label": "Docs"})
    assert reply["ok"] is False and "state folder" in reply["detail"]
    assert store.get(USER, FID) is None


@pytest.mark.parametrize("hours", [0, 721, 1.5, "24", True])
def test_interval_must_be_1_to_720_whole_hours(tmp_path, hours):
    store = lc.CopyStore(tmp_path)
    reply = store.handle(USER, {"op": "enable", "folderId": FID, "intervalHours": hours})
    assert reply["ok"] is False


def test_enable_defaults_to_24_hours_and_is_due_until_first_sync(tmp_path):
    store = lc.CopyStore(tmp_path)
    view = store.handle(USER, {"op": "enable", "folderId": FID, "label": "Docs"})["copy"]
    assert view["intervalHours"] == 24 and view["lastSyncAt"] is None and view["due"] is True
    view = store.handle(USER, {"op": "update", "folderId": FID, "intervalHours": 720})["copy"]
    assert view["intervalHours"] == 720


@pytest.mark.parametrize("fid", ["net-share", "../x", "F1", "", None])
def test_only_browser_folder_ids(tmp_path, fid):
    store = lc.CopyStore(tmp_path)
    assert store.handle(USER, {"op": "enable", "folderId": fid})["ok"] is False


@pytest.mark.parametrize("path", ["../x", "a/../../x", "/abs", "a//b", "a\\b", "", "a/./b"])
def test_chunk_paths_cannot_escape_the_copy(tmp_path, path):
    store = lc.CopyStore(tmp_path)
    store.enable(USER, FID, "Docs", None)
    _, reply = store.handle_chunk(USER, chunk(
        {"id": "c1", "folderId": FID, "path": path, "offset": 0, "size": 1, "mtime": 0}, b"x"))
    assert reply["ok"] is False
    assert not (tmp_path / "x").exists()


def test_users_do_not_share_copies(tmp_path):
    store = lc.CopyStore(tmp_path)
    store.enable(USER, FID, "Docs", None)
    assert store.get("someone_else", FID) is None
    assert [c.folder_id for c in store.list(USER)] == [FID]


def test_chunked_upload_resumes_from_the_servers_offset(tmp_path):
    store = lc.CopyStore(tmp_path)
    store.enable(USER, FID, "Docs", None)
    store.begin(USER, FID)
    head = {"folderId": FID, "path": "a/b.txt", "size": 6, "mtime": 1_700_000_000_000}
    assert store.write_chunk(USER, {**head, "offset": 0}, b"abc") == {"ok": True, "received": 3}
    # A retried chunk at the wrong offset is told where the server is.
    assert store.write_chunk(USER, {**head, "offset": 0}, b"abc")["received"] == 3
    assert store.write_chunk(USER, {**head, "offset": 3}, b"def")["done"] is True
    target = store.require(USER, FID).files / "a" / "b.txt"
    assert target.read_bytes() == b"abcdef"
    assert target.stat().st_mtime_ns // 1_000_000 == 1_700_000_000_000
    assert lc.manifest(store.require(USER, FID).files) == {
        "files": {"a/b.txt": [6, 1_700_000_000_000]}, "dirs": ["a"]}


def test_empty_file_lands_with_one_empty_chunk(tmp_path):
    store = lc.CopyStore(tmp_path)
    store.enable(USER, FID, "Docs", None)
    reply = store.write_chunk(USER, {"folderId": FID, "path": "e", "offset": 0, "size": 0, "mtime": 0}, b"")
    assert reply["done"] is True and (store.require(USER, FID).files / "e").read_bytes() == b""


def test_a_file_can_replace_a_folder_and_back(tmp_path):
    store = lc.CopyStore(tmp_path)
    store.enable(USER, FID, "Docs", None)
    files = store.require(USER, FID).files
    store.mkdirs(USER, FID, ["x/y"])
    store.write_chunk(USER, {"folderId": FID, "path": "x", "offset": 0, "size": 1, "mtime": 0}, b"1")
    assert (files / "x").is_file()
    store.write_chunk(USER, {"folderId": FID, "path": "x/z", "offset": 0, "size": 1, "mtime": 0}, b"2")
    assert (files / "x" / "z").read_bytes() == b"2"


def test_disk_full_stops_the_sync_and_is_kept_for_the_page(tmp_path, monkeypatch):
    store = lc.CopyStore(tmp_path)
    store.enable(USER, FID, "Docs", None)
    store.begin(USER, FID)

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("builtins.open", full)
    reply = store.write_chunk(USER, {"folderId": FID, "path": "big", "offset": 0, "size": 9, "mtime": 0}, b"x")
    monkeypatch.undo()
    assert reply["ok"] is False and "disk is full" in reply["detail"]
    view = store.require(USER, FID).view()
    assert "disk is full" in view["lastError"] and view["syncing"] is False


def test_disable_deletes_the_copy(tmp_path):
    store = lc.CopyStore(tmp_path)
    store.enable(USER, FID, "Docs", None)
    store.write_chunk(USER, {"folderId": FID, "path": "f", "offset": 0, "size": 1, "mtime": 0}, b"1")
    assert store.handle(USER, {"op": "disable", "folderId": FID}) == {"ok": True}
    assert store.get(USER, FID) is None and not any(tmp_path.rglob("f"))


def test_malformed_chunk_frames_are_refused(tmp_path):
    store = lc.CopyStore(tmp_path)
    assert store.handle_chunk(USER, b"\x00")[1]["ok"] is False
    assert store.handle_chunk(USER, b"\x00\x00\x00\x09{}")[1]["ok"] is False


# -- E2E: a browser over the real folder WebSocket, then the tab closes ----------


def ticket(user: str, secret: str) -> str:
    expires = int(time.time() * 1000) + 60_000
    payload = f"{user}.{expires}".encode()
    sig = base64.urlsafe_b64encode(hmac.new(secret.encode(), payload, hashlib.sha256).digest())
    return f"{user}.{expires}.{sig.rstrip(b'=').decode()}"


class FakeBrowser:
    """Plays transport.ts + localCopy.ts against a real folder on disk."""

    def __init__(self, source: Path) -> None:
        self.source = source
        self.ws = None
        self.waiting: dict[str, asyncio.Future] = {}
        self.seq = 0
        self.task = None

    async def connect(self, port: int, secret: str) -> None:
        self.ws = await websockets.connect(
            f"ws://127.0.0.1:{port}/app-mcp/folders/ws?ticket={ticket(USER, secret)}")
        self.task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        async for raw in self.ws:
            msg = json.loads(raw)
            if msg.get("type") == "copyResult":
                self.waiting.pop(msg["id"]).set_result(msg)
            elif msg.get("type") == "cmd":
                await self.ws.send(json.dumps({"type": "result", "id": msg["id"], **self._run(msg["command"])}))

    def _run(self, cmd: dict) -> dict:
        if cmd["type"] == "listFolders":
            return {"ok": True, "folders": [
                {"id": FID, "label": "Docs", "permission": "granted", "trusted": False}]}
        if cmd["type"] == "readFile":
            return nf.read_file(self.source, FID, cmd["path"], cmd["maxBytes"])
        if cmd["type"] == "listDirectory":
            return nf.list_directory(self.source, FID, cmd["path"])
        return {"ok": False, "detail": "unsupported in the fake"}

    async def _send(self, frame, msg_id: str) -> dict:
        fut = asyncio.get_running_loop().create_future()
        self.waiting[msg_id] = fut
        await self.ws.send(frame)
        return await asyncio.wait_for(fut, 5)

    async def copy(self, op: str, **payload) -> dict:
        self.seq += 1
        msg_id = f"c{self.seq}"
        return await self._send(json.dumps({"type": "copy", "id": msg_id, "op": op, **payload}), msg_id)

    async def sync(self, chunk_bytes: int = 4) -> dict:
        begun = await self.copy("begin", folderId=FID)
        files, dirs = {}, []
        for path in sorted(self.source.rglob("*")):
            rel = path.relative_to(self.source).as_posix()
            if path.is_dir():
                dirs.append(rel)
            else:
                st = path.stat()
                files[rel] = [st.st_size, st.st_mtime_ns // 1_000_000]
        have = begun["files"]
        upload = [p for p, v in files.items() if have.get(p) != v]
        added = sum(1 for p in upload if p not in have)
        gone = sorted([p for p in have if p not in files] + [d for d in begun["dirs"] if d not in dirs])
        removed = [p for i, p in enumerate(gone) if not any(p.startswith(q + "/") for q in gone[:i])]
        assert (await self.copy("remove", folderId=FID, paths=removed))["ok"]
        assert (await self.copy("mkdirs", folderId=FID, paths=[d for d in dirs if d not in begun["dirs"]]))["ok"]
        for rel in upload:
            data = (self.source / rel).read_bytes()
            offset = 0
            while True:
                part = data[offset:offset + chunk_bytes]
                self.seq += 1
                msg_id = f"c{self.seq}"
                header = {"id": msg_id, "folderId": FID, "path": rel, "offset": offset,
                          "size": len(data), "mtime": files[rel][1]}
                reply = await self._send(chunk(header, part), msg_id)
                assert reply["ok"], reply
                offset = reply["received"]
                if reply.get("done"):
                    break
        return await self.copy("commit", folderId=FID, files=len(files),
                               bytes=sum(v[0] for v in files.values()), added=added,
                               changed=len(upload) - added, removed=len(removed))

    async def close(self) -> None:
        await self.ws.close()
        await self.task


@pytest_asyncio.fixture
async def bridge(tmp_path, monkeypatch):
    secret = "test-secret"
    store = lc.CopyStore(tmp_path / "copies")
    monkeypatch.setattr(server, "TICKET_SECRET", secret)
    monkeypatch.setattr(server, "copies", store)
    hub = Hub(timeout=5)
    monkeypatch.setattr(server, "folder_hub", hub)
    monkeypatch.setitem(server.WS_ROUTES, "/app-mcp/folders/ws", hub)
    monkeypatch.setattr(server, "_caller", lambda: USER)

    async def no_network():
        return [], None

    monkeypatch.setattr(server, "_network_folders", no_network)
    source = tmp_path / "source"
    (source / "quotes" / "old").mkdir(parents=True)
    (source / "quotes" / "q1.txt").write_text("quote one: steel beams")
    (source / "quotes" / "old" / "q0.txt").write_text("old quote")
    (source / "readme.md").write_text("hello")
    (source / "empty.txt").write_text("")
    async with websockets.serve(server._ws_handler, "127.0.0.1", 0, max_size=server.WS_MAX_MESSAGE) as ws_server:
        port = ws_server.sockets[0].getsockname()[1]
        browser = FakeBrowser(source)
        await browser.connect(port, secret)
        yield browser, store, source, port, secret


async def wait_connected() -> None:
    for _ in range(50):
        if server.folder_hub.is_connected(USER):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("browser never attached")


@pytest.mark.asyncio
async def test_sync_then_fallback_to_the_copy_when_the_tab_closes(bridge, monkeypatch):
    browser, store, source, _port, _secret = bridge
    await wait_connected()
    enabled = await browser.copy("enable", folderId=FID, label="Docs", intervalHours=24)
    assert enabled["ok"] and enabled["copy"]["lastSyncAt"] is None

    first = await browser.sync()
    assert first["copy"]["lastResult"] == {"added": 4, "changed": 0, "removed": 0}
    assert first["copy"]["files"] == 4 and first["copy"]["due"] is False
    copy_files = store.require(USER, FID).files
    assert (copy_files / "quotes" / "q1.txt").read_text() == "quote one: steel beams"

    # Live first: while the tab is connected the agent reads the live folder.
    (source / "readme.md").write_text("hello live")
    live = await server.folder_bridge_read_file(FID, "readme.md")
    assert live["content"] == "hello live" and "copyAsOf" not in live

    # Delta: one added, one changed, a removed file and a removed folder.
    (source / "quotes" / "q2.txt").write_text("quote two")
    os.utime(source / "readme.md", (time.time() + 10, time.time() + 10))
    (source / "quotes" / "old" / "q0.txt").unlink()
    (source / "quotes" / "old").rmdir()
    (source / "empty.txt").unlink()
    second = await browser.sync()
    assert second["copy"]["lastResult"] == {"added": 1, "changed": 1, "removed": 2}
    assert not (copy_files / "quotes" / "old").exists()
    assert not (copy_files / "empty.txt").exists()
    assert sorted(p.relative_to(copy_files).as_posix() for p in copy_files.rglob("*")) == [
        "quotes", "quotes/q1.txt", "quotes/q2.txt", "readme.md"]
    status = await browser.copy("status")
    assert [c["folderId"] for c in status["copies"]] == [FID]

    # The tab closes: every folder tool now answers from the copy.
    await browser.close()
    for _ in range(50):
        if not server.folder_hub.is_connected(USER):
            break
        await asyncio.sleep(0.01)
    as_of = second["copy"]["lastSyncAt"]

    listed = await server.folder_bridge_list_folders()
    assert listed["ok"] and listed["folders"] == [lc.folder_record(store.require(USER, FID))]
    assert listed["folders"][0]["copyAsOf"] == as_of

    directory = await server.folder_bridge_list_directory(FID, "quotes")
    assert directory["ok"] and directory["copyAsOf"] == as_of
    assert sorted(e["name"] for e in directory["entries"]) == ["q1.txt", "q2.txt"]

    read = await server.folder_bridge_read_file(FID, "readme.md")
    assert read["ok"] and read["content"] == "hello live" and read["source"] == "local-copy"
    assert read["copyAsOf"] == as_of

    meta = await server.folder_bridge_get_file_metadata(FID, "quotes/q2.txt")
    assert meta["ok"] and meta["size"] == len("quote two") and meta["copyAsOf"] == as_of

    found = await server.folder_bridge_search_files([FID], "quote")
    assert found["ok"] and {m["path"] for m in found["matches"]} >= {"quotes/q1.txt", "quotes/q2.txt"}
    assert all(m["copyAsOf"] == as_of for m in found["matches"])

    needs = await server.folder_bridge_import_file(FID, "quotes/q1.txt")
    assert needs["ok"] is False and needs["needsApproval"] is True

    calls = []

    async def fake_request(method, path, **kwargs):
        calls.append((method, path, kwargs["json"]))
        return {"ok": True, "folderId": FID, "fileId": "file-1", "path": "/files/q1.txt"}

    monkeypatch.setattr(server.hermes, "_request", fake_request)
    imported = await server.folder_bridge_import_file_approved(FID, "quotes/q1.txt")
    assert imported["ok"] and imported["copyAsOf"] == as_of and imported["fileId"] == "file-1"
    assert calls == [("POST", "/api/internal/folder-copies/import",
                      {"user": USER, "folderId": FID, "path": "quotes/q1.txt", "label": "Docs"})]


@pytest.mark.asyncio
async def test_without_a_copy_a_closed_tab_still_says_not_connected(bridge):
    browser, _store, _source, _port, _secret = bridge
    await wait_connected()
    await browser.close()
    await asyncio.sleep(0.05)
    result = await server.folder_bridge_read_file(FID, "readme.md")
    assert result["ok"] is False and result["detail"] == server.NOT_CONNECTED_HINT


@pytest.mark.asyncio
async def test_a_copy_that_never_finished_says_so(bridge):
    browser, _store, _source, _port, _secret = bridge
    await wait_connected()
    await browser.copy("enable", folderId=FID, label="Docs")
    await browser.close()
    await asyncio.sleep(0.05)
    result = await server.folder_bridge_list_directory(FID, "")
    assert result["ok"] is False and "first sync" in result["detail"]
    listed = await server.folder_bridge_list_folders()
    assert listed["ok"] is False or listed["folders"] == []


@pytest.mark.asyncio
async def test_turning_local_copy_off_ends_the_fallback(bridge):
    browser, store, _source, _port, _secret = bridge
    await wait_connected()
    await browser.copy("enable", folderId=FID, label="Docs")
    await browser.sync()
    assert (await browser.copy("disable", folderId=FID))["ok"]
    await browser.close()
    await asyncio.sleep(0.05)
    assert store.get(USER, FID) is None
    result = await server.folder_bridge_read_file(FID, "readme.md")
    assert result["detail"] == server.NOT_CONNECTED_HINT
