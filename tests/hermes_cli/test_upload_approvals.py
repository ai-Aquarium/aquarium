"""Upload approvals: one approval per upload operation, above the 1 GB limit.

Real SQLite registry and real config.yaml under a throwaway ``HERMES_HOME``;
only the C1 principal resolver is stubbed for the HTTP tests.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from hermes_cli import needs_you as ny
from hermes_cli import upload_approvals as ua

GB = 1024**3
OWNER = SimpleNamespace(user_id="root", display="Owner", role="owner", is_owner=True)
ADMIN = SimpleNamespace(user_id="ann", display="Ann", role="admin", is_owner=False)
MIA = SimpleNamespace(user_id="mia", display="Mia", role="member", is_owner=False)
TOM = SimpleNamespace(user_id="tom", display="Tom", role="member", is_owner=False)
LIMITS = dict(no_approval_max=GB, hard_max=5 * GB)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    return tmp_path


def _ask(who=MIA, files=None, **kw):
    files = files if files is not None else [
        {"name": "a.mov", "size": 2 * GB},
        {"name": "b.mov", "size": GB + 1},
    ]
    return ua.create(who, surface=kw.pop("surface", "chat"), target="s1", files=files, **LIMITS)


def test_one_request_covers_the_whole_operation_and_waits_for_an_admin():
    row = _ask()
    assert row.status == ua.PENDING
    assert row.total_bytes == 3 * GB + 1
    assert [f["name"] for f in row.public()["files"]] == ["a.mov", "b.mov"]
    assert [p.id for p in ua.pending()] == [row.id]
    with pytest.raises(ua.UploadApprovalForbidden):
        ua.consume(row.id, MIA, surface="chat", target="s1", name="a.mov", size=2 * GB)


@pytest.mark.parametrize("who", [OWNER, ADMIN], ids=["owner", "admin"])
def test_owner_and_admin_requests_are_approved_at_once(who):
    row = _ask(who)
    assert row.status == ua.APPROVED and row.decided_by == who.user_id
    assert ua.pending() == []


def test_exactly_the_limit_does_not_need_approval_and_over_5gb_is_refused():
    with pytest.raises(ua.UploadApprovalError, match="does not need approval"):
        _ask(files=[{"name": "x", "size": GB}])
    with pytest.raises(ua.UploadTooLarge):
        _ask(files=[{"name": "x", "size": 5 * GB + 1}])
    assert _ask(files=[{"name": "x", "size": 5 * GB}]).status == ua.PENDING


@pytest.mark.parametrize("files", [[], "a", [{"name": "", "size": 2 * GB}], [{"name": "x", "size": True}]])
def test_malformed_files_are_refused(files):
    with pytest.raises(ua.UploadApprovalError):
        _ask(files=files)


def test_only_owner_or_admin_decides_and_only_once():
    row = _ask()
    with pytest.raises(ua.UploadApprovalForbidden):
        ua.decide(row.id, TOM, approve=True)
    assert ua.decide(row.id, ADMIN, approve=True).status == ua.APPROVED
    with pytest.raises(ua.UploadApprovalConflict):
        ua.decide(row.id, OWNER, approve=False)


def test_two_admins_answering_at_once_have_one_winner():
    row = _ask()
    results: list[str] = []

    def answer(who, approve):
        try:
            ua.decide(row.id, who, approve=approve)
            results.append("won")
        except ua.UploadApprovalConflict:
            results.append("lost")

    threads = [threading.Thread(target=answer, args=(OWNER, True)),
               threading.Thread(target=answer, args=(ADMIN, False))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["lost", "won"]


def test_each_listed_file_is_spent_once_by_the_requester_only():
    row = _ask()
    ua.decide(row.id, ADMIN, approve=True)
    with pytest.raises(ua.UploadApprovalNotFound):
        ua.consume(row.id, TOM, surface="chat", target="s1", name="a.mov", size=2 * GB)
    with pytest.raises(ua.UploadApprovalForbidden, match="not an approved file"):
        ua.consume(row.id, MIA, surface="chat", target="s1", name="a.mov", size=3 * GB)
    ua.consume(row.id, MIA, surface="chat", target="s1", name="a.mov", size=2 * GB, key="imp1")
    # a retry of the same upload is fine; a second upload of the file is not
    ua.consume(row.id, MIA, surface="chat", target="s1", name="a.mov", size=2 * GB, key="imp1")
    with pytest.raises(ua.UploadApprovalForbidden):
        ua.consume(row.id, MIA, surface="chat", target="s1", name="a.mov", size=2 * GB, key="imp2")
    done = ua.consume(row.id, MIA, surface="chat", target="s1", name="b.mov", size=GB + 1)
    assert all(f["used"] for f in done.public()["files"])


def test_denied_and_expired_approvals_cannot_be_spent(monkeypatch):
    denied = _ask()
    ua.decide(denied.id, ADMIN, approve=False)
    with pytest.raises(ua.UploadApprovalForbidden, match="denied"):
        ua.consume(denied.id, MIA, surface="chat", target="s1", name="a.mov", size=2 * GB)
    approved = _ask()
    ua.decide(approved.id, ADMIN, approve=True)
    later = time.time() + ua.APPROVED_TTL_SECONDS + 1
    monkeypatch.setattr(ua.time, "time", lambda: later)
    assert ua.get(approved.id, MIA).live_status == ua.EXPIRED
    with pytest.raises(ua.UploadApprovalForbidden, match="expired"):
        ua.consume(approved.id, MIA, surface="chat", target="s1", name="a.mov", size=2 * GB)


def test_someone_else_cannot_read_a_request():
    row = _ask()
    assert ua.get(row.id, MIA).id == row.id
    assert ua.get(row.id, ADMIN).id == row.id
    with pytest.raises(ua.UploadApprovalNotFound):
        ua.get(row.id, TOM)


def test_needs_you_entry_lists_files_and_posts_to_the_bff():
    row = _ask()
    [entry] = ny.upload_approval_entries(ua.pending())
    assert entry["id"] == f"upload_approval:{row.id}"
    assert entry["severity"] == "approval"
    assert entry["title"] == "Mia wants to upload 2 files (3.0 GB)"
    assert "a.mov (2.0 GB)" in entry["detail"] and "b.mov" in entry["detail"]
    endpoints = {a["id"]: (a["endpoint"], a["body"]) for a in entry["actions"]}
    assert endpoints == {
        "approve": (f"/api/uploads/approvals/{row.id}", {"decision": "approve"}),
        "deny": (f"/api/uploads/approvals/{row.id}", {"decision": "deny"}),
    }
    assert ny.is_upload_approver(ADMIN) and not ny.is_upload_approver(MIA)


# --- HTTP ------------------------------------------------------------------


@pytest.fixture
def acting(monkeypatch):
    from hermes_cli import web_server

    state = {"as": MIA}

    async def _fake_principal(request, *, allow_as=False):
        return state["as"]

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _fake_principal)
    monkeypatch.setattr(web_server, "_comms_session_subject", lambda request: state["as"].user_id)
    return state


@pytest.fixture
def client(acting):
    from starlette.testclient import TestClient

    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    c = TestClient(app)
    c.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    return c


def test_http_round_trip_ask_approve_spend(client, acting):
    resp = client.post("/api/upload-approvals", json={
        "surface": "project", "target": "atlas", "files": [{"name": "big.zip", "size": 2 * GB}],
    })
    assert resp.status_code == 200, resp.text
    approval_id = resp.json()["id"]
    assert resp.json()["status"] == "pending"

    assert client.post(f"/api/upload-approvals/{approval_id}/decision", json={"approve": True}).status_code == 403
    acting["as"] = ADMIN
    items = client.get("/api/needs-you").json()
    items = items.get("items", items) if isinstance(items, dict) else items
    assert any(i["id"] == f"upload_approval:{approval_id}" for i in items)
    resp = client.post(f"/api/upload-approvals/{approval_id}/decision", json={"approve": True})
    assert resp.json()["status"] == "approved"

    acting["as"] = MIA
    assert client.get(f"/api/upload-approvals/{approval_id}").json()["status"] == "approved"
    spend = client.post(f"/api/upload-approvals/{approval_id}/consume", json={
        "name": "big.zip", "size": 2 * GB, "surface": "project", "target": "atlas",
    })
    assert spend.status_code == 200
    again = client.post(f"/api/upload-approvals/{approval_id}/consume", json={
        "name": "big.zip", "size": 2 * GB, "surface": "project", "target": "atlas",
    })
    assert again.status_code == 403


def test_http_refuses_over_the_hard_limit_from_settings(client, acting):
    acting["as"] = OWNER
    assert client.put("/api/agent-home/uploads", json={"approved_max_bytes": 2 * GB}).status_code == 200
    acting["as"] = MIA
    resp = client.post("/api/upload-approvals", json={
        "surface": "chat", "files": [{"name": "big.zip", "size": 3 * GB}],
    })
    assert resp.status_code == 413


def test_an_approval_only_covers_its_own_destination():
    row = _ask()
    ua.decide(row.id, ADMIN, approve=True)
    with pytest.raises(ua.UploadApprovalForbidden, match="different upload destination"):
        ua.consume(row.id, MIA, name="a.mov", size=2 * GB, surface="project", target="s1")
    with pytest.raises(ua.UploadApprovalForbidden, match="different upload destination"):
        ua.consume(row.id, MIA, name="a.mov", size=2 * GB, surface="chat", target="other")
    with pytest.raises(ua.UploadApprovalForbidden, match="different upload destination"):
        ua.consume(row.id, MIA, name="a.mov", size=2 * GB, surface="chat", target=None)
    ua.consume(row.id, MIA, name="a.mov", size=2 * GB, surface="chat", target="s1")


def test_http_a_lower_effective_limit_from_the_bff_can_ask_but_never_raise(client, acting):
    files = [{"name": "mid.zip", "size": 500 * 1024**2}]
    refused = client.post("/api/upload-approvals", json={"surface": "chat", "target": None, "files": files})
    assert refused.status_code == 400 and "does not need approval" in refused.json()["detail"]
    asked = client.post("/api/upload-approvals", json={
        "surface": "chat", "target": None, "files": files, "no_approval_max_bytes": 250 * 1024**2,
    })
    assert asked.status_code == 200, asked.text
    assert asked.json()["status"] == "pending"
    raised = client.post("/api/upload-approvals", json={
        "surface": "chat", "target": None, "files": [{"name": "x", "size": 2 * GB}],
        "no_approval_max_bytes": 4 * GB,
    })
    assert raised.status_code == 200 and raised.json()["status"] == "pending"
