"""Contract tests for event-driven incremental re-indexing (#6) and Quick-Edit (#5 light)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import browse_api, files_api, folder_links


@pytest.mark.asyncio
async def test_sync_loop_wakes_immediately_on_event_and_debounces(monkeypatch):
    """wake_sync_loop() wakes sync_loop immediately instead of sleeping interval=60s."""
    runs: list[float] = []
    loop = asyncio.get_running_loop()

    async def fake_sync_due(rag, principals, *, limit=200):
        runs.append(loop.time())
        return []

    fake_rag = MagicMock()
    fake_rag.initialize = AsyncMock()
    monkeypatch.setattr(folder_links, "_default_stores", lambda: (fake_rag, MagicMock()))
    monkeypatch.setattr(folder_links, "sync_due", fake_sync_due)

    stop = asyncio.Event()
    task = asyncio.create_task(folder_links.sync_loop(stop, interval=60.0, debounce_seconds=0.05))
    try:
        # Wait for initial pass
        for _ in range(50):
            if len(runs) >= 1:
                break
            await asyncio.sleep(0.01)
        assert len(runs) == 1

        # Trigger rapid burst of wakes — should coalesce into one quick pass
        assert folder_links.wake_sync_loop() is True
        await asyncio.sleep(0.01)
        assert folder_links.wake_sync_loop() is True

        for _ in range(50):
            if len(runs) >= 2:
                break
            await asyncio.sleep(0.02)
        assert len(runs) == 2
        assert runs[1] - runs[0] < 2.0
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=2.0)


@pytest.mark.asyncio
async def test_notify_path_changed_matches_box_and_browser_links(tmp_path, monkeypatch):
    """notify_path_changed() marks matching active links and wakes the sync loop."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    doc = ws / "notes" / "plan.md"
    doc.parent.mkdir()
    doc.write_text("# Plan\n", encoding="utf-8")

    now = datetime.now(timezone.utc)
    rows = [
        {
            "id": "11111111-1111-1111-1111-111111111111",
            "owner_user_id": "u-alice",
            "source_kind": "box",
            "source_id": str(ws),
            "label": "Workspace",
            "project_id": None,
            "skip_patterns": [],
            "interval_hours": 24,
            "last_version": None,
            "last_run_at": now,
            "last_result": None,
            "sync_requested_at": None,
            "unlinked_at": None,
        },
        {
            "id": "22222222-2222-2222-2222-222222222222",
            "owner_user_id": "u-alice",
            "source_kind": "browser",
            "source_id": "f123abc",
            "label": "Mac Docs",
            "project_id": None,
            "skip_patterns": [],
            "interval_hours": 24,
            "last_version": None,
            "last_run_at": now,
            "last_result": None,
            "sync_requested_at": None,
            "unlinked_at": None,
        },
    ]

    executed: list[tuple[str, tuple]] = []

    class FakeConn:
        async def fetch(self, sql, *args):
            return rows

        async def execute(self, sql, *args):
            executed.append((sql, args))

        async def fetchval(self, sql, *args):
            return None

        async def close(self):
            pass

    fake_rag = MagicMock()
    fake_rag._connect = AsyncMock(side_effect=lambda: FakeConn())

    wakes: list[bool] = []
    monkeypatch.setattr(folder_links, "wake_sync_loop", lambda: (wakes.append(True) or True))

    matched_box = await folder_links.notify_path_changed(
        "u-alice", source_kind="box", path=str(doc), rag=fake_rag
    )
    assert matched_box == 1
    assert len(wakes) == 1
    assert any(
        "sync_requested_at = NOW()" in sql and args == (["11111111-1111-1111-1111-111111111111"],)
        for sql, args in executed
    )

    executed.clear()
    matched_browser = await folder_links.notify_path_changed(
        "u-alice", source_kind="browser", source_id="f123abc", rag=fake_rag
    )
    assert matched_browser == 1
    assert len(wakes) == 2
    assert any(
        "sync_requested_at = NOW()" in sql and args == (["22222222-2222-2222-2222-222222222222"],)
        for sql, args in executed
    )

    # Unrelated path matches nothing
    executed.clear()
    matched_none = await folder_links.notify_path_changed(
        "u-alice", source_kind="box", path=str(tmp_path / "elsewhere.md"), rag=fake_rag
    )
    assert matched_none == 0
    assert len(wakes) == 2


def test_browse_put_workspace_file_saves_and_triggers_reindex(tmp_path, monkeypatch):
    """PUT /api/browse/file atomically updates workspace text files and triggers re-index."""
    ws = tmp_path / "ws"
    ws.mkdir()
    target = ws / "draft.md"
    target.write_text("# Old\n", encoding="utf-8")
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    symlink = ws / "link.md"
    symlink.symlink_to(outside)

    principal = SimpleNamespace(user_id="u-alice", role="member", is_owner=False)
    monkeypatch.setattr(browse_api, "_principal", AsyncMock(return_value=principal))
    monkeypatch.setattr(
        browse_api,
        "resolve_place",
        AsyncMock(
            return_value=browse_api.Resolved(
                root=str(ws),
                label="Workspace",
                source="workspace",
                copy=None,
            )
        ),
    )

    scheduled: list[dict] = []
    monkeypatch.setattr(
        folder_links,
        "schedule_path_changed",
        lambda uid, **kw: scheduled.append({"uid": uid, **kw}),
    )

    app = FastAPI()
    app.include_router(browse_api.router)
    client = TestClient(app)

    # Reject non-workspace places
    r_forbid = client.put(
        "/api/browse/file", json={"place": "net-docs", "path": "draft.md", "text": "x"}
    )
    assert r_forbid.status_code == 403

    # Reject binary suffix
    r_bin = client.put(
        "/api/browse/file", json={"place": "workspace", "path": "photo.png", "text": "x"}
    )
    assert r_bin.status_code == 415

    # Reject symlink traversal
    r_sym = client.put(
        "/api/browse/file", json={"place": "workspace", "path": "link.md", "text": "hacked"}
    )
    assert r_sym.status_code >= 400
    assert outside.read_text(encoding="utf-8") == "secret"

    # Valid edit succeeds and schedules incremental re-index
    r_ok = client.put(
        "/api/browse/file",
        json={"place": "workspace", "path": "draft.md", "text": "# Updated\nHello\n"},
    )
    assert r_ok.status_code == 200
    assert target.read_text(encoding="utf-8") == "# Updated\nHello\n"
    assert len(scheduled) == 1
    assert scheduled[0]["uid"] == "u-alice"
    assert scheduled[0]["source_kind"] == "box"
    assert Path(scheduled[0]["path"]).resolve() == target.resolve()


def test_registry_files_put_content_enforces_owner_and_text_type(monkeypatch):
    """PUT /api/registry/files/{id}/content requires owner and editable text type."""
    principal = SimpleNamespace(user_id="u-alice", role="member", is_owner=False)
    monkeypatch.setattr(files_api, "_resolve_principal", AsyncMock(return_value=principal))
    monkeypatch.setattr(files_api, "_ensure_table", AsyncMock(return_value=True))

    owned_md = SimpleNamespace(
        id="asset-1",
        owner_user_id="u-alice",
        filename="notes.md",
        content_type="text/markdown",
        storage_bucket="files",
        storage_path="alice/files/aa/old-notes.md",
        as_dict=lambda: {"id": "asset-1", "filename": "notes.md", "byte_size": 10},
    )
    other_md = SimpleNamespace(
        id="asset-2",
        owner_user_id="u-bob",
        filename="bob.md",
        content_type="text/markdown",
        storage_bucket="files",
        storage_path="bob/files/bb/bob.md",
    )
    binary_pdf = SimpleNamespace(
        id="asset-3",
        owner_user_id="u-alice",
        filename="doc.pdf",
        content_type="application/pdf",
        storage_bucket="files",
        storage_path="alice/files/cc/doc.pdf",
    )

    assets = {"asset-1": owned_md, "asset-2": other_md, "asset-3": binary_pdf}

    fake_registry = MagicMock()
    fake_registry.get = AsyncMock(side_effect=lambda p, aid: assets.get(aid))
    fake_registry.update_content = AsyncMock(return_value=owned_md)
    monkeypatch.setattr(files_api, "_registry", lambda: fake_registry)

    fake_storage = MagicMock()
    fake_storage.upload = AsyncMock(return_value="new/path")

    app = FastAPI()
    app.include_router(files_api.router)
    client = TestClient(app)

    # Non-owner gets 404 (not 403, matching visibility policy)
    assert client.put("/api/registry/files/asset-2/content", json={"text": "x"}).status_code == 404

    # Binary file gets 415
    assert client.put("/api/registry/files/asset-3/content", json={"text": "x"}).status_code == 415

    # Owner text file succeeds
    with patch("hermes_cli.filestore.SupabaseStorage.from_env", return_value=fake_storage):
        res = client.put("/api/registry/files/asset-1/content", json={"text": "# Edited\n"})
    assert res.status_code == 200
    fake_storage.upload.assert_awaited_once()
    fake_registry.update_content.assert_awaited_once()
