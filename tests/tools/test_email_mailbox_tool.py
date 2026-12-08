"""email_mailbox tool: the person's own IMAP/SMTP mailboxes (no network)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import tools.email_mailbox_tool as tool
from tools.access_policy import acting_as

PAYLOAD = {
    "imap_host": "imap.corp.example", "imap_port": 993, "imap_security": "ssl",
    "smtp_host": "smtp.corp.example", "smtp_port": 587, "smtp_security": "starttls",
    "username": "ops", "password": "s3cret-pw",
}
RAW = (
    b"From: Ada <ada@example.com>\r\nTo: ops@corp.example\r\n"
    b"Subject: Quote\r\nMessage-ID: <m1@example.com>\r\n"
    b"Date: Mon, 10 Aug 2026 09:30:00 +0000\r\n\r\nthe quote\r\n"
)


def _entry(name="ops@corp.example"):
    return SimpleNamespace(name=name, owner_user_id="u1", payload=dict(PAYLOAD))


@pytest.fixture
def entries(monkeypatch):
    found = [_entry()]

    async def own(principal):
        assert principal.user_id == "u1"
        return found

    import hermes_cli.email_mailboxes as mb

    monkeypatch.setattr(mb, "_own_entries", own)
    return found


@pytest.fixture
def imap(monkeypatch):
    conn = MagicMock()
    conn.select.return_value = ("OK", [b"1"])

    def uid(cmd, *args):
        if cmd == "SEARCH":
            return ("OK", [b"5 7"])
        if cmd == "FETCH":
            return ("OK", [(b"x", RAW)])
        return ("OK", [b""])

    conn.uid.side_effect = uid
    conn.list.return_value = ("OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren) "/" "Archive"'])
    import hermes_cli.email_mailboxes as mb

    monkeypatch.setattr(mb, "open_imap", lambda payload: conn)
    return conn


@pytest.fixture
def smtp(monkeypatch):
    conn = MagicMock()
    monkeypatch.setattr(tool.smtplib, "SMTP", MagicMock(return_value=conn))
    return conn


def _call(_role="member", **args):
    with acting_as("u1", _role):
        return json.loads(asyncio.run(tool.email_mailbox_tool(args)))


def test_registered_in_core_toolset():
    from toolsets import _HERMES_CORE_TOOLS, TOOLSETS

    assert "email_mailbox" in _HERMES_CORE_TOOLS
    assert TOOLSETS["email_mailbox"]["tools"] == ["email_mailbox"]


def test_requires_bound_person(entries):
    out = json.loads(asyncio.run(tool.email_mailbox_tool({"action": "list_mailboxes"})))
    assert out["success"] is False


def test_list_never_returns_password(entries):
    out = _call(action="list_mailboxes")
    assert out["mailboxes"][0]["address"] == "ops@corp.example"
    assert "s3cret-pw" not in json.dumps(out)


def test_no_mailbox_explains_settings(entries):
    entries.clear()
    out = _call(action="search")
    assert out["success"] is False and "Settings" in out["error"]


def test_several_mailboxes_need_a_choice(entries, imap):
    entries.append(_entry("sales@corp.example"))
    assert _call(action="search")["success"] is False
    assert _call(action="search", mailbox="Sales@corp.example")["mailbox"] == "sales@corp.example"


def test_search_newest_first(entries, imap):
    out = _call(action="search", query="UNSEEN", limit=5)
    assert [m["uid"] for m in out["messages"]] == ["7", "5"]
    assert out["messages"][0]["subject"] == "Quote"
    imap.select.assert_called_with('"INBOX"', readonly=True)
    assert imap.uid.call_args_list[0].args == ("SEARCH", None, "UNSEEN")


def test_read_returns_body(entries, imap):
    out = _call(action="read", uid="7")
    assert out["message"]["body"].strip() == "the quote"
    assert out["message"]["from"] == "Ada <ada@example.com>"


def test_send_uses_starttls_and_login(entries, smtp):
    out = _call(action="send", to=["bob@example.com"], subject="Hi", body="hello")
    assert out["sent"] is True
    smtp.starttls.assert_called_once()
    smtp.login.assert_called_once_with("ops", "s3cret-pw")
    msg = smtp.send_message.call_args.args[0]
    assert msg["From"] == "ops@corp.example" and msg["To"] == "bob@example.com"


def test_send_requires_recipient(entries, smtp):
    assert _call(action="send", subject="Hi")["success"] is False
    smtp.send_message.assert_not_called()


def test_reply_threads_the_message(entries, imap, smtp):
    out = _call(action="reply", uid="7", body="thanks")
    msg = smtp.send_message.call_args.args[0]
    assert msg["To"] == "Ada <ada@example.com>"
    assert msg["Subject"] == "Re: Quote"
    assert msg["In-Reply-To"] == "<m1@example.com>"
    assert out["in_reply_to"] == "<m1@example.com>"


def test_folders(entries, imap):
    assert _call(action="folders")["folders"] == ["INBOX", "Archive"]


def test_modify_marks_and_moves(entries, imap):
    out = _call(action="modify", uid="7", seen=True, move_to="Archive")
    assert "moved to Archive" in out["changes"]
    imap.uid.assert_any_call("STORE", "7", "+FLAGS", "(\\Seen)")
    imap.uid.assert_any_call("COPY", "7", '"Archive"')
    imap.expunge.assert_called_once()


def test_login_failure_is_plain_and_hides_password(entries, monkeypatch):
    import hermes_cli.email_mailboxes as mb

    def boom(payload):
        raise mb.imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials")

    monkeypatch.setattr(mb, "open_imap", boom)
    out = _call(action="search")
    assert out["success"] is False
    assert "s3cret-pw" not in out["error"]


def test_send_attaches_files(entries, smtp, tmp_path):
    page = tmp_path / "chart.html"
    page.write_text("<html>chart</html>")
    out = _call(_role="admin", action="send", to=["bob@example.com"], subject="Chart",
                body="see attached", attachments=[str(page)])
    assert out["attachments"] == ["chart.html"]
    msg = smtp.send_message.call_args.args[0]
    (part,) = list(msg.iter_attachments())
    assert part.get_filename() == "chart.html"
    assert part.get_content_type() == "text/html"
    assert b"chart" in part.get_payload(decode=True)


def test_unshareable_attachment_is_refused(entries, smtp, tmp_path):
    out = _call(_role="admin", action="send", to=["bob@example.com"],
                attachments=[str(tmp_path / "gone.pdf")])
    assert out["success"] is False and "gone.pdf" in out["error"]
    smtp.send_message.assert_not_called()


def test_member_cannot_attach_outside_own_folder(entries, smtp, tmp_path):
    other = tmp_path / "someone-else.pdf"
    other.write_bytes(b"%PDF-1.4")
    out = _call(action="send", to=["bob@example.com"], attachments=[str(other)])
    assert out["success"] is False and "own folder" in out["error"]
    smtp.send_message.assert_not_called()


def test_too_many_attachments_are_refused(entries, smtp, tmp_path):
    out = _call(action="send", to=["bob@example.com"],
                attachments=[str(tmp_path / f"f{i}.txt") for i in range(tool.MAX_ATTACHMENTS + 1)])
    assert out["success"] is False
    smtp.send_message.assert_not_called()


def test_app_links_become_full_links(entries, smtp, monkeypatch):
    import gateway.secret_links as links

    monkeypatch.setattr(links, "public_base_url", lambda config=None: "https://home.example.com")
    _call(action="send", to=["bob@example.com"],
          body="Open [chart](/view/abc-1) or /api/files/9/content?download=1. Keep https://x.io/view/2.",
          html='<a href="/view/abc-1">chart</a>')
    msg = smtp.send_message.call_args.args[0]
    text = msg.get_body(("plain",)).get_content()
    assert "[chart](https://home.example.com/view/abc-1)" in text
    assert "https://home.example.com/api/files/9/content?download=1" in text
    assert "https://x.io/view/2" in text
    assert 'href="https://home.example.com/view/abc-1"' in msg.get_body(("html",)).get_content()


def test_app_links_unchanged_without_public_url(entries, smtp, monkeypatch):
    import gateway.secret_links as links

    monkeypatch.setattr(links, "public_base_url", lambda config=None: None)
    _call(action="send", to=["bob@example.com"], body="Open /view/abc-1")
    msg = smtp.send_message.call_args.args[0]
    assert msg.get_body(("plain",)).get_content().strip() == "Open /view/abc-1"


# ---------------------------------------------------------------- Gmail over IMAP

GMAIL_SCOPE = "https://mail.google.com/"


def _google(name="leo@gmail.example", scopes=(GMAIL_SCOPE,)):
    return SimpleNamespace(
        name=name, owner_user_id="u1", provider="google", kind="google-oauth2",
        payload={"refresh_token": "rt-secret", "scopes": list(scopes)},
    )


@pytest.fixture
def google(monkeypatch, entries):
    entries.clear()
    found = [_google()]
    import tools.google_workspace_tool as gw

    async def own(principal):
        assert principal.user_id == "u1"
        return found

    async def token(entry):
        return "at-fresh"

    monkeypatch.setattr(gw, "own_accounts", own)
    monkeypatch.setattr(gw, "_access_token", token)
    return found


@pytest.fixture
def gmail_imap(monkeypatch):
    conn = MagicMock()
    conn.select.return_value = ("OK", [b"1"])
    conn.uid.side_effect = lambda cmd, *a: ("OK", [(b"x", RAW)]) if cmd == "FETCH" else ("OK", [b"7"])
    conn.list.return_value = ("OK", [
        b'(\\HasNoChildren) "/" "INBOX"',
        b'(\\Drafts \\HasNoChildren) "/" "[Gmail]/Drafts"',
    ])
    conn.append.return_value = ("OK", [b""])
    seen = {}
    import hermes_cli.email_mailboxes as mb

    def opener(payload):
        seen.update(payload)
        return conn

    monkeypatch.setattr(mb, "open_imap", opener)
    conn.seen = seen
    return conn


def test_google_account_is_a_mailbox_without_secrets(google):
    out = _call(action="list_mailboxes")
    assert out["mailboxes"] == [{
        "address": "leo@gmail.example", "kind": "google",
        "imap_host": "imap.gmail.com", "smtp_host": "smtp.gmail.com",
    }]
    assert "rt-secret" not in json.dumps(out) and "at-fresh" not in json.dumps(out)


def test_google_account_without_mail_scope_is_not_a_mailbox(google):
    google[0] = _google(scopes=("https://www.googleapis.com/auth/gmail.readonly",))
    out = _call(action="list_mailboxes")
    assert out["mailboxes"] == []


def test_draft_lands_in_gmail_drafts_over_xoauth2(google, gmail_imap):
    out = _call(action="draft", to="dino@example.com", subject="Correction", body="Revised figures")
    assert out["drafted"] is True and out["folder"] == "[Gmail]/Drafts"
    assert gmail_imap.seen["imap_host"] == "imap.gmail.com"
    assert gmail_imap.seen["xoauth2_token"] == "at-fresh"
    assert "password" not in gmail_imap.seen
    folder, flags, _when, raw = gmail_imap.append.call_args.args
    assert folder == '"[Gmail]/Drafts"' and flags == "(\\Draft)"
    assert b"To: dino@example.com" in raw and b"Revised figures" in raw
    assert "at-fresh" not in json.dumps(out)


def test_draft_needs_no_recipient(google, gmail_imap):
    out = _call(action="draft", subject="Notes", body="later")
    assert out["drafted"] is True and out["to"] == ""


def test_draft_reply_keeps_the_thread(google, gmail_imap):
    out = _call(action="draft", uid="7", body="Thanks")
    assert out["in_reply_to"] == "<m1@example.com>"
    assert out["subject"] == "Re: Quote" and "ada@example.com" in out["to"]


def test_draft_without_drafts_flag_uses_drafts(entries, imap):
    imap.append.return_value = ("OK", [b""])
    out = _call(action="draft", to="a@example.com", subject="s", body="b")
    assert out["folder"] == "Drafts"
    assert imap.append.call_args.args[0] == '"Drafts"'


def test_gmail_send_authenticates_with_xoauth2(google, monkeypatch):
    # 587 + STARTTLS: cloud hosts (Hetzner among them) block outbound 465.
    conn = MagicMock()
    monkeypatch.setattr(tool.smtplib, "SMTP", MagicMock(return_value=conn))
    monkeypatch.setattr(tool.smtplib, "SMTP_SSL", MagicMock(side_effect=AssertionError("port 465")))
    out = _call(action="send", to="dino@example.com", subject="s", body="b")
    assert out["sent"] is True
    assert tool.smtplib.SMTP.call_args.args[:2] == ("smtp.gmail.com", 587)
    conn.starttls.assert_called_once()
    mech, auth = conn.auth.call_args.args
    assert mech == "XOAUTH2"
    assert auth() == "user=leo@gmail.example\x01auth=Bearer at-fresh\x01\x01"
    conn.login.assert_not_called()


def test_gmail_token_failure_is_plain(google, monkeypatch):
    import tools.google_workspace_tool as gw

    async def broken(entry):
        raise gw.GoogleToolError("reconnect leo@gmail.example in Settings")

    monkeypatch.setattr(gw, "_access_token", broken)
    out = _call(action="search")
    assert out["success"] is False and "reconnect" in out["error"]


def test_open_imap_uses_xoauth2_for_google(monkeypatch):
    import hermes_cli.email_mailboxes as mb

    conn = MagicMock()
    monkeypatch.setattr(mb.imaplib, "IMAP4_SSL", MagicMock(return_value=conn))
    mb.open_imap({
        "imap_host": "imap.gmail.com", "imap_port": 993, "imap_security": "ssl",
        "username": "leo@gmail.example", "xoauth2_token": "at-fresh",
    })
    mech, auth = conn.authenticate.call_args.args
    assert mech == "XOAUTH2"
    assert auth(b"") == b"user=leo@gmail.example\x01auth=Bearer at-fresh\x01\x01"
    conn.login.assert_not_called()
