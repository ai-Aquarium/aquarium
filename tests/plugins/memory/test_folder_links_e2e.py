"""FG-40 F1: folder links kept in memory, against a real pgvector Postgres."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

from hermes_cli import folder_links
from hermes_cli.folder_links import FolderLink, FolderLinkError
from hermes_cli.project_memory import ProjectScope
from plugins.memory.supabase_pgvector.rag import RAG_DOCUMENTS_TABLE
from tests.plugins.memory.test_rag_store_e2e import (  # noqa: F401
    ADMIN,
    MEMBER,
    _fresh,
    postgres_dsn,
)

PROJECT = ProjectScope(id="p1", creator_user_id="moe", name="HKIA tender")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    from hermes_cli import browse_api

    root = tmp_path / "workspace"
    (root / "tender" / "sub").mkdir(parents=True)
    (root / "tender" / "Archive").mkdir()
    monkeypatch.setattr(browse_api, "workspace_root", lambda _user: root)
    monkeypatch.setattr(folder_links, "_project_folders", lambda _pid: [])
    folder = root / "tender"
    (folder / "brief.md").write_text("# Brief\nThe tender closes on Friday.")
    (folder / "sub" / "pricing.txt").write_text("Unit price is 42 per metre.")
    (folder / "Archive" / "old.md").write_text("An old draft.")
    (folder / ".hidden.md").write_text("hidden")
    (folder / "scratch.tmp").write_text("temp")
    (folder / "photo.png").write_bytes(b"\x89PNG")
    return folder


async def _docs(rag, link_id: str) -> dict:
    conn = await rag._connect()
    try:
        rows = await conn.fetch(
            f"SELECT source_ref, visibility, project_id, source_removed_at "
            f"FROM {RAG_DOCUMENTS_TABLE} WHERE folder_link_id = $1::uuid",
            link_id,
        )
    finally:
        await conn.close()
    return {r["source_ref"].split(":", 1)[1]: r for r in rows}


def _touch(path, text: str) -> None:
    path.write_text(text)
    later = datetime.now().timestamp() + 5
    os.utime(path, (later, later))


@pytest.mark.asyncio
async def test_personal_box_folder_adds_changes_marks_and_restores(  # noqa: F811
    postgres_dsn: str, workspace
) -> None:
    rag = await _fresh(postgres_dsn)
    link = await folder_links.create_link(
        rag, MEMBER, source_kind="box", source_id=str(workspace), skip_patterns=["*.tmp", "Archive/"]
    )
    assert link.label == "tender" and link.project_id is None

    first = await folder_links.sync_link(rag, MEMBER, link)
    assert (first["added"], first["skipped"], first["complete"]) == (2, 1, True)
    docs = await _docs(rag, link.id)
    assert set(docs) == {"brief.md", "sub/pricing.txt"}
    assert {d["visibility"] for d in docs.values()} == {"private:mia"}

    _touch(workspace / "sub" / "pricing.txt", "Unit price is 45 per metre.")
    second = await folder_links.sync_link(rag, MEMBER, link)
    assert (second["changed"], second["unchanged"], second["added"]) == (1, 1, 0)

    brief = (workspace / "brief.md").read_text()
    (workspace / "brief.md").unlink()
    third = await folder_links.sync_link(rag, MEMBER, link)
    assert third["removed"] == 1
    docs = await _docs(rag, link.id)
    assert docs["brief.md"]["source_removed_at"] is not None  # kept, marked
    hits = await rag.search(MEMBER, "tender closes on Friday", top_k=3)
    assert any("Friday" in h.text for h in hits)

    (workspace / "brief.md").write_text(brief)
    fourth = await folder_links.sync_link(rag, MEMBER, link)
    assert fourth["restored"] == 1
    assert (await _docs(rag, link.id))["brief.md"]["source_removed_at"] is None


@pytest.mark.asyncio
async def test_project_link_files_documents_under_the_project(  # noqa: F811
    postgres_dsn: str, workspace, monkeypatch
) -> None:
    from hermes_cli import project_memory

    rag = await _fresh(postgres_dsn)
    monkeypatch.setattr(folder_links, "_project_for_link", lambda _p, _ref: PROJECT)
    monkeypatch.setattr(project_memory, "resolve_project", lambda _ref: PROJECT)
    link = await folder_links.create_link(
        rag, MEMBER, source_kind="box", source_id=str(workspace), project_ref="p1"
    )
    await folder_links.sync_link(rag, MEMBER, link)
    docs = await _docs(rag, link.id)
    assert docs and {d["project_id"] for d in docs.values()} == {"p1"}
    assert {d["visibility"] for d in docs.values()} == {PROJECT.visibility}

    with pytest.raises(FolderLinkError):
        await folder_links.create_link(
            rag, MEMBER, source_kind="box", source_id=str(workspace), project_ref="p1"
        )
    await folder_links.unlink(rag, MEMBER, link.id)
    assert await folder_links.list_links(rag, MEMBER) == []
    assert await _docs(rag, link.id)  # unlinking keeps the documents


@pytest.mark.asyncio
async def test_a_pass_cut_short_marks_nothing_removed(  # noqa: F811
    postgres_dsn: str, workspace
) -> None:
    rag = await _fresh(postgres_dsn)
    link = await folder_links.create_link(rag, MEMBER, source_kind="box", source_id=str(workspace))
    partial = await folder_links.sync_link(rag, MEMBER, link, limit=1)
    assert partial["complete"] is False and partial["removed"] == 0
    link = await folder_links.get_link(rag, MEMBER, link.id)
    assert folder_links.is_due(link, None, datetime.now(timezone.utc))


@pytest.mark.asyncio
async def test_box_folder_outside_the_workspace_is_refused(  # noqa: F811
    postgres_dsn: str, workspace, tmp_path
) -> None:
    rag = await _fresh(postgres_dsn)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(FolderLinkError):
        await folder_links.create_link(rag, MEMBER, source_kind="box", source_id=str(outside))
    with pytest.raises(FolderLinkError):
        await folder_links.create_link(rag, MEMBER, source_kind="ftp", source_id="x")


def test_skip_patterns() -> None:
    skip = folder_links.skipped_by
    assert skip("a/.git", True, []) and skip("~$draft.docx", False, [])
    assert skip("Archive", True, ["Archive/"]) and not skip("Archive", False, ["Archive/"])
    assert skip("x/y.tmp", False, ["*.tmp"]) and skip("x/y.md", False, ["x/*.md"])
    assert not skip("x/y.md", False, ["*.tmp"])


def test_due_rules() -> None:
    now = datetime.now(timezone.utc)
    base = dict(
        id="l", owner_user_id="mia", source_kind="box", source_id="/x", label="x",
        project_id=None, last_run_at=now - timedelta(hours=1),
        last_result={"complete": True},
    )
    assert not folder_links.is_due(FolderLink(**base), None, now)
    assert folder_links.is_due(FolderLink(**{**base, "interval_hours": 1}), None, now)
    assert folder_links.is_due(FolderLink(**base, sync_requested_at=now), None, now)
    assert folder_links.is_due(FolderLink(**{**base, "last_version": 1.0}), 2.0, now)
    assert not folder_links.is_due(FolderLink(**{**base, "last_version": 2.0}), 2.0, now)
    errored = {**base, "last_result": {"complete": False, "error": "unreachable"}}
    assert not folder_links.is_due(FolderLink(**errored), None, now)


def _browser_copy(root, user: str, folder_id: str, meta: dict):
    import hashlib
    import json

    base = root / hashlib.sha256(user.encode()).hexdigest()[:32] / folder_id
    (base / "files").mkdir(parents=True)
    (base / "meta.json").write_text(json.dumps({"folderId": folder_id, **meta}))
    return base


@pytest.mark.asyncio
async def test_browser_folder_follows_its_local_copy(  # noqa: F811
    postgres_dsn: str, tmp_path, monkeypatch
) -> None:
    import json

    from hermes_cli import folder_copy_api

    root = tmp_path / "copies"
    monkeypatch.setattr(folder_copy_api, "copy_root", lambda: root)
    base = _browser_copy(root, "mia", "fabc", {"label": "Contracts", "lastSyncAt": 100.0})
    (base / "files" / "nda.md").write_text("The NDA lasts two years.")
    rag = await _fresh(postgres_dsn)

    with pytest.raises(FolderLinkError):
        await folder_links.create_link(rag, MEMBER, source_kind="browser", source_id="fnone")
    link = await folder_links.create_link(rag, MEMBER, source_kind="browser", source_id="fabc")
    assert link.label == "Contracts"
    first = await folder_links.sync_link(rag, MEMBER, link)
    assert first["added"] == 1
    link = await folder_links.get_link(rag, MEMBER, link.id)
    now = datetime.now(timezone.utc)
    assert not folder_links.is_due(link, 100.0, now)
    assert folder_links.is_due(link, 200.0, now)

    # Mid-sync the copy is not read, so nothing is mistaken for removed.
    meta = json.loads((base / "meta.json").read_text())
    (base / "meta.json").write_text(json.dumps({**meta, "syncStartedAt": 150.0}))
    (base / "files" / "nda.md").unlink()
    busy = await folder_links.sync_link(rag, MEMBER, link)
    assert busy["error"] and busy["removed"] == 0


@pytest.mark.asyncio
async def test_folder_links_api_links_lists_syncs_and_unlinks(  # noqa: F811
    postgres_dsn: str, workspace, monkeypatch
) -> None:
    import asyncio

    import httpx

    from hermes_cli import folder_links_api, web_server

    rag = await _fresh(postgres_dsn)

    class _Principals:
        async def get(self, user_id):
            return MEMBER if user_id == MEMBER.user_id else None

    async def _as_member(request, *, allow_as=False):
        return MEMBER

    monkeypatch.setattr(folder_links, "_default_stores", lambda: (rag, _Principals()))
    monkeypatch.setattr(web_server, "_comms_resolve_principal", _as_member)
    transport = httpx.ASGITransport(app=web_server.app)
    headers = {web_server._SESSION_HEADER_NAME: web_server._SESSION_TOKEN}
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=headers) as c:
        bad = await c.post("/api/memory/folder-links", json={"source_kind": "box", "source_id": "/etc"})
        assert bad.status_code == 422
        made = await c.post(
            "/api/memory/folder-links",
            json={"source_kind": "box", "source_id": str(workspace), "skip_patterns": ["*.tmp", "Archive/"]},
        )
        assert made.status_code == 200, made.text
        link_id = made.json()["id"]
        listed = (await c.get("/api/memory/folder-links?project=personal")).json()["links"]
        assert [link["id"] for link in listed] == [link_id]
        assert (await c.get("/api/memory/folder-links?project=p1")).json()["links"] == []

        assert (await c.post(f"/api/memory/folder-links/{link_id}/sync")).json()["syncing"] is True
        await asyncio.wait_for(folder_links_api._running[link_id], timeout=30)
        assert set(await _docs(rag, link_id)) == {"brief.md", "sub/pricing.txt"}

        assert (await c.delete(f"/api/memory/folder-links/{link_id}")).status_code == 200
        assert (await c.get("/api/memory/folder-links")).json()["links"] == []
        assert (await c.delete("/api/memory/folder-links/nope")).status_code == 404


class _FakeDrive:
    """A Drive folder tree in memory: ``{rel path: (modified, text)}``."""

    def __init__(self, files):
        self.files = files

    def folder(self, folder_id):
        from hermes_cli.rag_drive import DriveError, DriveFile

        if folder_id != "F1":
            raise DriveError("not found")
        return DriveFile(id="F1", name="Tender", mime_type="folder", modified_time="")

    def list_folder(self, folder_id, *, skip):
        from hermes_cli.rag_drive import DriveFile

        out = []
        for rel, (modified, text) in sorted(self.files.items()):
            parts = rel.split("/")
            if any(skip("/".join(parts[: i + 1]), True) for i in range(len(parts) - 1)):
                continue
            if skip(rel, False):
                continue
            out.append((rel, DriveFile(id=rel, name=parts[-1], mime_type="text/plain",
                                       modified_time=modified, size=len(text))))
        return out, True

    def download(self, file):
        return self.files[file.id][1].encode(), False


@pytest.fixture
def drive(monkeypatch):
    fake = _FakeDrive({
        "brief.md": ("2026-12-01T10:00:00Z", "# Brief\nBids close Friday."),
        "Archive/old.md": ("2026-01-01T10:00:00Z", "old"),
        "sub/pricing.txt": ("2026-12-01T11:00:00Z", "Unit price 42."),
    })
    monkeypatch.setattr(folder_links, "_drive_reader", lambda _account: fake)

    async def _accounts(principal):
        return ["mia@example.com"] if principal.user_id == MEMBER.user_id else []

    monkeypatch.setattr(folder_links, "drive_accounts", _accounts)
    return fake


@pytest.mark.asyncio
async def test_drive_folder_adds_changes_and_marks_removed(postgres_dsn: str, drive) -> None:  # noqa: F811
    rag = await _fresh(postgres_dsn)
    link = await folder_links.create_link(
        rag, MEMBER, source_kind="drive",
        source_id="mia@example.com:https://drive.google.com/drive/folders/F1?usp=sharing",
        skip_patterns=["Archive/"],
    )
    assert (link.source_id, link.label) == ("mia@example.com:F1", "Tender")
    first = await folder_links.sync_link(rag, MEMBER, link)
    assert (first["added"], first["complete"]) == (2, True)
    assert set(await _docs(rag, link.id)) == {"brief.md", "sub/pricing.txt"}

    drive.files["sub/pricing.txt"] = ("2026-12-02T09:00:00Z", "Unit price 45.")
    del drive.files["brief.md"]
    second = await folder_links.sync_link(rag, MEMBER, link)
    assert (second["changed"], second["removed"]) == (1, 1)
    docs = await _docs(rag, link.id)
    assert docs["brief.md"]["source_removed_at"] is not None


@pytest.mark.asyncio
async def test_drive_folder_refuses_accounts_and_folders_you_cannot_use(postgres_dsn: str, drive) -> None:  # noqa: F811
    rag = await _fresh(postgres_dsn)
    with pytest.raises(FolderLinkError, match="No connected Google account"):
        await folder_links.create_link(rag, MEMBER, source_kind="drive", source_id="leo@example.com:F1")
    with pytest.raises(FolderLinkError, match="Can't open"):
        await folder_links.create_link(rag, MEMBER, source_kind="drive", source_id="mia@example.com:F2")
    with pytest.raises(FolderLinkError, match="<account>:"):
        await folder_links.create_link(rag, MEMBER, source_kind="drive", source_id="F1")


def test_parse_drive_source_accepts_ids_and_links() -> None:
    assert folder_links.parse_drive_source("Mia@Example.com:abc_D-1") == ("mia@example.com", "abc_D-1")
    assert folder_links.parse_drive_source(
        "m@x.io:https://drive.google.com/drive/u/0/folders/XYZ123"
    ) == ("m@x.io", "XYZ123")


class _FakeGraph:
    """A OneDrive tree: folder item id -> children (Graph driveItem dicts)."""

    def __init__(self):
        self.tree = {
            "ROOT": [
                {"id": "a", "name": "spec.md", "file": {}, "size": 9, "lastModifiedDateTime": "2026-12-01T10:00:00Z"},
                {"id": "S", "name": "Archive", "folder": {}},
                {"id": "D", "name": "drawings", "folder": {}},
            ],
            "S": [{"id": "b", "name": "old.md", "file": {}, "size": 3, "lastModifiedDateTime": "2026-01-01T00:00:00Z"}],
            "D": [{"id": "c", "name": "notes.txt", "file": {}, "size": 5, "lastModifiedDateTime": "2026-12-01T11:00:00Z"}],
        }
        self.text = {"a": "Spec v1", "b": "old", "c": "Notes"}
        self.broken = set()

    async def get_json(self, path, params=None):
        if path.startswith("/shares/u!"):
            return {"id": "ROOT", "name": "Tender", "folder": {}, "parentReference": {"driveId": "b!x"}}
        if path == "/drives/b!x/items/FILE":
            return {"id": "FILE", "name": "a.docx", "file": {}, "parentReference": {"driveId": "b!x"}}
        raise AssertionError(path)

    async def collect_paginated(self, path, params=None):
        item = path.split("/items/")[1].split("/")[0]
        if item in self.broken:
            raise RuntimeError("boom")
        return self.tree[item]


@pytest.fixture
def graph(monkeypatch):
    fake = _FakeGraph()
    monkeypatch.setattr(folder_links, "_graph_client", lambda: fake)
    monkeypatch.setattr(folder_links, "onedrive_available", lambda p: p.user_id == ADMIN.user_id)

    def _reader(_client, _drive, item_id, _rel):
        async def read():
            return fake.text[item_id], None

        return read

    monkeypatch.setattr(folder_links, "_onedrive_reader", _reader)
    return fake


@pytest.mark.asyncio
async def test_onedrive_folder_syncs_and_keeps_removals_partial_safe(postgres_dsn: str, graph) -> None:  # noqa: F811
    rag = await _fresh(postgres_dsn)
    link = await folder_links.create_link(
        rag, ADMIN, source_kind="onedrive",
        source_id="https://contoso.sharepoint.com/:f:/s/tender/EabC", skip_patterns=["Archive/"],
    )
    assert (link.source_id, link.label) == ("drives/b!x/items/ROOT", "Tender")
    first = await folder_links.sync_link(rag, ADMIN, link)
    assert (first["added"], first["complete"]) == (2, True)
    assert set(await _docs(rag, link.id)) == {"spec.md", "drawings/notes.txt"}

    graph.tree["ROOT"] = [c for c in graph.tree["ROOT"] if c["id"] != "a"]
    graph.broken.add("D")
    partial = await folder_links.sync_link(rag, ADMIN, link)
    assert (partial["complete"], partial["removed"]) == (False, 0)

    graph.broken.clear()
    full = await folder_links.sync_link(rag, ADMIN, link)
    assert (full["complete"], full["removed"]) == (True, 1)


@pytest.mark.asyncio
async def test_onedrive_folder_is_admin_only_and_must_be_a_folder(postgres_dsn: str, graph) -> None:  # noqa: F811
    rag = await _fresh(postgres_dsn)
    with pytest.raises(FolderLinkError, match="Only admins"):
        await folder_links.create_link(rag, MEMBER, source_kind="onedrive", source_id="drives/b!x/items/ROOT")
    with pytest.raises(FolderLinkError, match="not a folder"):
        await folder_links.create_link(rag, ADMIN, source_kind="onedrive", source_id="drives/b!x/items/FILE")
    with pytest.raises(FolderLinkError, match="sharing link"):
        await folder_links.create_link(rag, ADMIN, source_kind="onedrive", source_id="not-a-ref")


def test_graph_permission_errors_name_the_missing_permission() -> None:
    class _E(Exception):
        status_code = 403

    assert "Files.Read.All" in folder_links._graph_error(_E())


@pytest.mark.asyncio
async def test_sharing_link_refused_names_the_permission(monkeypatch) -> None:
    class _Denied(Exception):
        status_code = 403

    class _Client:
        async def get_json(self, path, params=None):
            raise _Denied()

    monkeypatch.setattr(folder_links, "_graph_client", lambda: _Client())
    with pytest.raises(folder_links.FolderLinkError, match="Files.ReadWrite.All"):
        await folder_links._onedrive_folder("https://contoso.sharepoint.com/:f:/s/x")


@pytest.mark.asyncio
async def test_unreadable_types_do_not_spend_the_pass_budget(postgres_dsn: str, drive) -> None:  # noqa: F811
    rag = await _fresh(postgres_dsn)
    drive.files.update({f"img{i:02}.png": ("2026-12-01T10:00:00Z", "x") for i in range(5)})
    link = await folder_links.create_link(
        rag, MEMBER, source_kind="drive", source_id="mia@example.com:F1", skip_patterns=["Archive/"]
    )
    result = await folder_links.sync_link(rag, MEMBER, link, limit=2)
    assert (result["added"], result["skipped"], result["complete"]) == (2, 5, True)


@pytest.mark.asyncio
async def test_oversized_files_do_not_spend_the_pass_budget(postgres_dsn: str, drive, monkeypatch) -> None:  # noqa: F811
    rag = await _fresh(postgres_dsn)
    monkeypatch.setattr(folder_links, "MAX_FILE_BYTES", 40)
    drive.files.update({f"big{i:02}.md": ("2026-12-01T10:00:00Z", "x" * 50) for i in range(5)})
    link = await folder_links.create_link(
        rag, MEMBER, source_kind="drive", source_id="mia@example.com:F1", skip_patterns=["Archive/"]
    )
    result = await folder_links.sync_link(rag, MEMBER, link, limit=2)
    assert (result["added"], result["skipped"], result["complete"]) == (2, 5, True)


@pytest.mark.asyncio
async def test_same_named_drive_files_stay_separate_documents(postgres_dsn: str, drive, monkeypatch) -> None:  # noqa: F811
    from hermes_cli.rag_drive import DriveFile

    rag = await _fresh(postgres_dsn)
    drive.files.update({"n1": ("2026-12-01T10:00:00Z", "first copy"), "n2": ("2026-12-01T10:00:00Z", "second copy")})
    ids = ["n1", "n2"]
    monkeypatch.setattr(drive, "list_folder", lambda folder_id, *, skip: ([
        ("notes.md", DriveFile(id=i, name="notes.md", mime_type="text/plain",
                               modified_time=drive.files[i][0], size=10)) for i in ids
    ], True))
    link = await folder_links.create_link(rag, MEMBER, source_kind="drive", source_id="mia@example.com:F1")
    assert (await folder_links.sync_link(rag, MEMBER, link))["added"] == 2
    ids.remove("n1")
    await folder_links.sync_link(rag, MEMBER, link)
    docs = await _docs(rag, link.id)
    assert docs["n1"]["source_removed_at"] is not None
    assert docs["n2"]["source_removed_at"] is None


@pytest.mark.asyncio
async def test_renamed_drive_folder_updates_document_paths(postgres_dsn: str, drive, monkeypatch) -> None:  # noqa: F811
    from hermes_cli.rag_drive import DriveFile

    rag = await _fresh(postgres_dsn)
    drive.files["p1"] = ("2026-12-01T10:00:00Z", "Unit price 42.")
    folder = ["sub"]
    monkeypatch.setattr(drive, "list_folder", lambda folder_id, *, skip: ([
        (f"{folder[0]}/pricing.txt", DriveFile(id="p1", name="pricing.txt", mime_type="text/plain",
                                               modified_time=drive.files["p1"][0], size=14))
    ], True))
    link = await folder_links.create_link(rag, MEMBER, source_kind="drive", source_id="mia@example.com:F1")
    await folder_links.sync_link(rag, MEMBER, link)
    folder[0] = "Pricing 2026"
    assert (await folder_links.sync_link(rag, MEMBER, link))["changed"] == 1
    conn = await rag._connect()
    try:
        title = await conn.fetchval(
            f"SELECT title FROM {RAG_DOCUMENTS_TABLE} WHERE folder_link_id = $1::uuid", link.id
        )
    finally:
        await conn.close()
    assert title == "Pricing 2026/pricing.txt"


def test_same_named_drive_siblings_get_distinct_paths() -> None:
    from hermes_cli.rag_drive import GoogleDriveReader

    reader = GoogleDriveReader({"refresh_token": "r", "client_id": "c", "client_secret": "s"})
    pages = {"F1": [
        {"id": "a1", "name": "notes.md", "mimeType": "text/plain"},
        {"id": "a2", "name": "notes.md", "mimeType": "text/plain"},
        {"id": "b", "name": "brief.md", "mimeType": "text/plain", "modifiedTime": "", "size": "1"},
    ]}
    reader._children = lambda folder: iter(  # type: ignore[method-assign]
        __import__("hermes_cli.rag_drive", fromlist=["DriveFile"]).DriveFile(
            id=e["id"], name=e["name"], mime_type=e["mimeType"], modified_time="", size=1,
        ) for e in pages[folder]
    )
    listed, complete = reader.list_folder("F1")
    # Both namesakes are listed under their own path; sync keys each on its Drive id.
    assert complete and [(rel, f.id) for rel, f in listed] == [
        ("brief.md", "b"), ("notes.md", "a1"), ("notes.md", "a2")
    ]

    pages["F1"] += [
        {"id": "x1", "name": "Archive", "mimeType": "application/vnd.google-apps.folder"},
        {"id": "x2", "name": "Archive", "mimeType": "application/vnd.google-apps.folder"},
    ]
    pages["x1"] = pages["x2"] = [{"id": "o", "name": "old.md", "mimeType": "text/plain"}]
    listed, _ = reader.list_folder(
        "F1", skip=lambda rel, is_dir: folder_links.skipped_by(rel, is_dir, ["Archive/", "brief.md"])
    )
    assert [f.id for _, f in listed] == ["a1", "a2"]
