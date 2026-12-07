"""google_workspace tool: Google APIs on the person's own accounts, token kept gateway-side.

Real file credential store under the per-test HERMES_HOME; only Google's
HTTP endpoints are faked.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import urllib.error
import urllib.parse
from email.message import Message
from pathlib import Path

import pytest

import tools.google_workspace_tool as tool
from hermes_cli.access import Principal
from hermes_cli.credential_store import FileCredentialStore
from tools.access_policy import acting_as


def _payload(refresh: str) -> dict:
    return {
        "type": "authorized_user", "token_uri": "https://oauth2.googleapis.com/token", "client_id": "cid", "client_secret": "csecret",
        "refresh_token": refresh, "token": "", "scopes": ["https://www.googleapis.com/auth/drive"],
    }


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = FileCredentialStore(tmp_path / "creds")
    owner = Principal(user_id="owner", display="owner", role="owner")
    u1 = Principal(user_id="u1", display="u1", role="member")

    async def seed():
        await s.put(u1, provider="google", name="ada@example.com", kind="google-oauth2",
                    payload=_payload("r-ada"), services=["drive", "email"])
        await s.put(u1, provider="google", name="ada.work@example.com", kind="google-oauth2",
                    payload=_payload("r-work"), services=["drive"])
        # The owner's own account, shared: visible to the generic store, never to u1's tool.
        await s.put(owner, provider="google", name="leo@example.com", kind="google-oauth2",
                    payload=_payload("r-leo"), services=["drive"], visibility="shared")

    asyncio.run(seed())
    import hermes_cli.credential_store as cs

    monkeypatch.setattr(cs, "default_credential_store", lambda *a, **k: s)
    tool._tokens.clear()
    return s


@pytest.fixture
def google(monkeypatch):
    """Fake Google: OAuth refresh plus a scripted HTTP responder."""
    refreshes: list = []
    calls: list = []
    routes: dict = {}

    def refresh(*, client_id, client_secret, refresh_token):
        refreshes.append(refresh_token)
        return {"access_token": f"at-{refresh_token}-{len(refreshes)}", "expires_in": 3599,
                "refresh_token": refresh_token + "-rotated"}

    import hermes_cli.google_oauth as go

    monkeypatch.setattr(go, "refresh_access_token", refresh)

    class Resp:
        def __init__(self, status, body, headers):
            self.status, self._buf, self.headers = status, io.BytesIO(body), headers

        def read(self, n=-1):
            return self._buf.read(n)

        def close(self):
            pass

    def opener(req):
        parts = urllib.parse.urlsplit(req.full_url)
        calls.append({
            "method": req.get_method(), "url": req.full_url, "host": parts.hostname,
            "path": parts.path, "query": dict(urllib.parse.parse_qsl(parts.query)),
            "auth": req.get_header("Authorization"), "data": req.data,
        })
        handler = routes.get((req.get_method(), parts.path))
        status, body, headers = handler(req) if callable(handler) else (handler or (404, b'{"error": {"message": "nope"}}', {}))
        headers = {"Content-Type": "application/json", **headers}
        if status >= 300:
            msg = Message()
            for k, v in headers.items():
                msg[k] = v
            raise urllib.error.HTTPError(req.full_url, status, "x", msg, io.BytesIO(body))
        return Resp(status, body, headers)

    monkeypatch.setattr(tool, "_open", opener)
    return {"refreshes": refreshes, "calls": calls, "routes": routes}


def _folder(user: str) -> Path:
    from tools.access_policy import files_root

    root = files_root(user, "member")
    assert root is not None
    return root


def _run(args, user="u1", role="member"):
    with acting_as(user, role):
        return json.loads(asyncio.run(tool.google_workspace_tool(args)))


def test_lists_only_the_callers_own_accounts_even_for_the_owner(store, google):
    mine = _run({"action": "list_accounts"})
    assert sorted(a["account"] for a in mine["accounts"]) == ["ada.work@example.com", "ada@example.com"]
    owner = _run({"action": "list_accounts"}, user="owner", role="owner")
    assert [a["account"] for a in owner["accounts"]] == ["leo@example.com"]
    assert "r-" not in json.dumps(mine) + json.dumps(owner)


def test_unbound_gateway_call_is_refused(store, google):
    with acting_as(None, None):
        out = json.loads(asyncio.run(tool.google_workspace_tool({"action": "list_accounts"})))
    assert out["success"] is False and "signed-in" in out["error"]


def test_several_accounts_need_an_explicit_one_and_others_are_unreachable(store, google):
    out = _run({"action": "request", "url": "gmail/v1/users/me/profile"})
    assert out["success"] is False and "ada@example.com" in out["error"]
    out = _run({"action": "request", "account": "leo@example.com", "url": "gmail/v1/users/me/profile"})
    assert out["success"] is False and "leo@example.com" not in out["error"]
    assert google["calls"] == [] and google["refreshes"] == []


def test_request_applies_a_refreshed_token_gateway_side_and_writes_it_back(store, google):
    google["routes"][("GET", "/gmail/v1/users/me/messages")] = (200, b'{"messages": [{"id": "m1"}]}', {})
    args = {"action": "request", "account": "Ada@Example.com",
            "url": "gmail/v1/users/me/messages", "params": {"q": "is:unread", "maxResults": 5}}
    out = _run(args)
    assert out["success"] and out["account"] == "ada@example.com"
    assert out["response"] == {"messages": [{"id": "m1"}]}
    call = google["calls"][0]
    assert call["host"] == "www.googleapis.com" and call["query"] == {"q": "is:unread", "maxResults": "5"}
    assert call["auth"] == "Bearer at-r-ada-1"
    assert "at-r-ada" not in json.dumps(out)
    saved = asyncio.run(store.get(Principal(user_id="u1", display="u1", role="member"), "google", "ada@example.com"))
    assert saved.payload["refresh_token"] == "r-ada-rotated" and saved.payload["token"] == "at-r-ada-1"
    _run(args)
    assert google["refreshes"] == ["r-ada"]  # the live token is reused


def test_stale_token_is_refreshed_once(store, google):
    seen = []

    def profile(req):
        seen.append(req.get_header("Authorization"))
        return (401, b'{"error": {"message": "expired"}}', {}) if len(seen) == 1 else (200, b'{"emailAddress": "ada@example.com"}', {})

    google["routes"][("GET", "/gmail/v1/users/me/profile")] = profile
    tool._tokens[("u1", "ada@example.com", hashlib.sha256(b"r-ada").hexdigest())] = ("stale", 1e12)
    out = _run({"action": "request", "account": "ada@example.com", "url": "gmail/v1/users/me/profile"})
    assert out["success"] and seen == ["Bearer stale", "Bearer at-r-ada-1"]


@pytest.mark.parametrize("url,params", [
    ("https://evil.example.com/drive/v3/files", None),
    ("http://www.googleapis.com/drive/v3/files", None),
    ("https://oauth2.googleapis.com/token", None),
    ("https://www.googleapis.com/oauth2/v4/token", None),
    ("https://www.googleapis.com@evil.example.com/x", None),
    ("drive/v3/files", {"access_token": "x"}),
])
def test_token_is_only_ever_sent_to_google_api_hosts(store, google, url, params):
    out = _run({"action": "request", "account": "ada@example.com", "url": url, "params": params})
    assert out["success"] is False
    assert google["calls"] == []


def test_drive_copy_and_create_go_through(store, google):
    google["routes"][("POST", "/drive/v3/files/F1/copy")] = (200, b'{"id": "F2"}', {})
    out = _run({"action": "request", "account": "ada@example.com", "method": "POST",
                "url": "https://www.googleapis.com/drive/v3/files/F1/copy", "body": {"name": "Copy"}})
    assert out["success"] and out["response"] == {"id": "F2"}
    assert json.loads(google["calls"][0]["data"]) == {"name": "Copy"}


@pytest.mark.parametrize("method,url,body", [
    ("DELETE", "drive/v3/files/F1", None),
    ("PATCH", "drive/v3/files/F1", {"trashed": True}),
    ("POST", "drive/v3/files/F1/permissions", {"role": "reader", "type": "anyone"}),
    ("DELETE", "calendar/v3/calendars/primary/events/E1", None),
    ("POST", "gmail/v1/users/me/messages/M1/trash", None),
    ("POST", "calendar/v3/calendars/primary/clear", None),
])
def test_deleting_and_sharing_need_the_persons_approval(store, google, monkeypatch, method, url, body):
    asked = []
    monkeypatch.setattr(tool, "_approve", lambda entry, m, u, b: asked.append((entry.name, m)) or "not approved")
    out = _run({"action": "request", "account": "ada@example.com", "method": method, "url": url, "body": body})
    assert out["success"] is False and "not approved" in out["error"]
    assert asked == [("ada@example.com", method)] and google["calls"] == []

    monkeypatch.setattr(tool, "_approve", lambda *a: None)
    google["routes"][(method, "/" + url)] = (204, b"", {})
    assert _run({"action": "request", "account": "ada@example.com", "method": method, "url": url, "body": body})["success"]


def test_binary_download_lands_in_the_persons_own_folder(store, google, tmp_path):
    data = bytes(range(256)) * 9000
    google["routes"][("GET", "/drive/v3/files/F1")] = lambda req: (
        (200, data, {"Content-Type": "application/octet-stream"}) if "alt=media" in req.full_url
        else (200, b'{"id": "F1", "name": "scan.pdf", "mimeType": "application/pdf"}', {})
    )
    out = _run({"action": "download", "account": "ada@example.com", "file_id": "F1"})
    assert out["success"], out
    path = Path(out["path"])
    assert path.parent == _folder("u1") and path.name == "scan.pdf"
    assert path.read_bytes() == data and out["bytes"] == len(data)
    assert [c["auth"] for c in google["calls"]] == ["Bearer at-r-ada-1"] * 2


def test_google_doc_is_exported(store, google):
    google["routes"][("GET", "/drive/v3/files/D1")] = (
        200, b'{"id": "D1", "name": "Plan", "mimeType": "application/vnd.google-apps.document"}', {})
    google["routes"][("GET", "/drive/v3/files/D1/export")] = (200, b"%PDF-1.7", {"Content-Type": "application/pdf"})
    out = _run({"action": "download", "account": "ada@example.com", "file_id": "D1", "path": "out/plan.pdf"})
    assert out["success"] and Path(out["path"]).read_bytes() == b"%PDF-1.7"
    assert google["calls"][-1]["query"] == {"mimeType": "application/pdf"}


def test_redirected_download_drops_the_token_off_api_hosts(store, google, monkeypatch):
    google["routes"][("GET", "/drive/v3/files/F9/export")] = (
        302, b"", {"Location": "https://doc-0.googleusercontent.com/blob"})

    def blob(req):
        assert req.get_header("Authorization") is None
        return 200, b"exported", {"Content-Type": "application/octet-stream"}

    real = tool._open

    def opener(req):
        if urllib.parse.urlsplit(req.full_url).hostname.endswith("googleusercontent.com"):
            status, body, headers = blob(req)
            return type("R", (), {"status": status, "headers": headers,
                                  "read": io.BytesIO(body).read, "close": lambda self: None})()
        return real(req)

    monkeypatch.setattr(tool, "_open", opener)
    out = _run({"action": "download", "account": "ada@example.com", "path": "a.bin",
                "url": "drive/v3/files/F9/export", "params": {"mimeType": "text/plain"}})
    assert out["success"], out
    assert Path(out["path"]).read_bytes() == b"exported"


def test_gmail_attachment_is_saved_as_its_bytes(store, google):
    import base64

    pdf = b"%PDF-1.4 \xff\xfe binary"
    encoded = base64.urlsafe_b64encode(pdf).decode().rstrip("=")
    google["routes"][("GET", "/gmail/v1/users/me/messages/M1/attachments/A1")] = (
        200, json.dumps({"size": len(pdf), "data": encoded}).encode(), {})
    out = _run({"action": "download", "account": "ada@example.com", "path": "invoice.pdf",
                "url": "gmail/v1/users/me/messages/M1/attachments/A1"})
    assert out["success"], out
    assert Path(out["path"]).read_bytes() == pdf and out["bytes"] == len(pdf)


def test_files_outside_the_persons_folder_are_refused(store, google, tmp_path):
    other = _folder("u2") / "theirs.txt"
    other.write_text("private")
    for args in (
        {"action": "download", "file_id": "F1", "path": str(tmp_path / "x.bin")},
        {"action": "download", "file_id": "F1", "path": "../u2/x.bin"},
        {"action": "upload", "path": str(other)},
    ):
        out = _run({"account": "ada@example.com", **args})
        assert out["success"] is False, args
    assert all(c["path"] == "/drive/v3/files/F1" for c in google["calls"])  # metadata only


def test_upload_sends_a_local_file_with_a_resumable_session(store, google):
    src = _folder("u1") / "report.csv"
    src.write_bytes(b"a,b\n1,2\n")
    session = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id=XYZ"
    google["routes"][("POST", "/upload/drive/v3/files")] = (200, b"", {"Location": session})
    google["routes"][("PUT", "/upload/drive/v3/files")] = (200, b'{"id": "N1", "name": "report.csv"}', {})
    out = _run({"action": "upload", "account": "ada.work@example.com", "path": "report.csv", "parent": "P1"})
    assert out["success"] and out["file"]["id"] == "N1" and out["bytes"] == 8
    start, put = google["calls"]
    assert json.loads(start["data"]) == {"name": "report.csv", "parents": ["P1"]}
    assert put["data"] == b"a,b\n1,2\n" and put["auth"] == "Bearer at-r-work-1"


def test_registered_in_the_default_chat_toolsets_and_gated_on_a_google_client(monkeypatch):
    from toolsets import _HERMES_CORE_TOOLS, TOOLSETS, resolve_toolset
    from tools.registry import registry

    assert "google_workspace" in _HERMES_CORE_TOOLS
    assert TOOLSETS["google_workspace"]["tools"] == ["google_workspace"]
    assert "google_workspace" in resolve_toolset("hermes-api-server")
    entry = registry.get_entry("google_workspace") if hasattr(registry, "get_entry") else None
    assert entry is None or entry.check_fn is tool.check_google_requirements
    import hermes_cli.google_oauth as go

    monkeypatch.setattr(go, "resolve_google_client", lambda: None)
    assert tool.check_google_requirements() is False
    monkeypatch.setattr(go, "resolve_google_client", lambda: {"client_id": "c", "client_secret": "s"})
    assert tool.check_google_requirements() is True


def test_local_cli_acts_on_the_owners_accounts(store, google):
    with acting_as(None, None, trusted_local=True):
        out = json.loads(asyncio.run(tool.google_workspace_tool({"action": "list_accounts"})))
    assert [a["account"] for a in out["accounts"]] == ["leo@example.com"]


def test_viewer_cannot_save_downloads(store, google):
    google["routes"][("GET", "/drive/v3/files/F1")] = (200, b"data", {})
    out = _run({"action": "download", "account": "ada@example.com", "path": "x.bin",
                "url": "drive/v3/files/F1"}, role="viewer")
    assert out["success"] is False and "role" in out["error"]
    assert google["calls"] == []


def test_reconnected_account_does_not_reuse_the_old_grant(store, google):
    google["routes"][("GET", "/gmail/v1/users/me/profile")] = (200, b"{}", {})
    args = {"action": "request", "account": "ada@example.com", "url": "gmail/v1/users/me/profile"}
    assert _run(args)["success"]
    u1 = Principal(user_id="u1", display="u1", role="member")
    asyncio.run(store.put(u1, provider="google", name="ada@example.com", kind="google-oauth2",
                          payload=_payload("r-new"), services=["drive"]))
    assert _run(args)["success"]
    assert google["refreshes"] == ["r-ada", "r-new"]
    assert google["calls"][-1]["auth"] == "Bearer at-r-new-2"


def test_download_without_path_keeps_an_existing_file(store, google):
    folder = _folder("u1")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "scan.pdf").write_bytes(b"mine")
    google["routes"][("GET", "/drive/v3/files/F1")] = lambda req: (
        (200, b"remote", {}) if "alt=media" in req.full_url
        else (200, b'{"id": "F1", "name": "scan.pdf", "mimeType": "application/pdf"}', {})
    )
    out = _run({"action": "download", "account": "ada@example.com", "file_id": "F1"})
    assert out["success"] and Path(out["path"]).name == "scan (1).pdf"
    assert (folder / "scan.pdf").read_bytes() == b"mine"
    assert Path(out["path"]).read_bytes() == b"remote"


def test_short_download_is_not_saved(store, google):
    google["routes"][("GET", "/drive/v3/files/F1")] = (200, b"half", {"Content-Length": "10"})
    out = _run({"action": "download", "account": "ada@example.com", "path": "cut.bin",
                "url": "drive/v3/files/F1"})
    assert out["success"] is False and "stopped early" in out["error"]
    assert not (_folder("u1") / "cut.bin").exists()


def test_gmail_api_off_points_to_email_mailbox(monkeypatch):
    import asyncio as _asyncio
    import json as _json
    from types import SimpleNamespace as _NS

    import tools.google_workspace_tool as gw

    raw = _json.dumps({"error": {"message": (
        "Gmail API has not been used in project 981 before or it is disabled."
    )}}).encode()

    async def call(entry, method, url, **kw):
        return 403, {}, None

    monkeypatch.setattr(gw, "_call", call)
    monkeypatch.setattr(gw, "_read_capped", lambda resp, cap: raw)
    entry = _NS(name="leo@gmail.example", payload={})
    with pytest.raises(gw.GoogleToolError) as err:
        _asyncio.run(gw._request(entry, {"url": "https://gmail.googleapis.com/gmail/v1/users/me/drafts", "method": "GET"}))
    assert "email_mailbox" in str(err.value) and "leo@gmail.example" in str(err.value)
